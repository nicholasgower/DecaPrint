"""
Helpers for resuming a print job from a specific g-code line.

This module contains the file scanning/state reconstruction used to turn a
g-code line number (or a byte offset stored in the recovery data) into a
reviewable "resume preamble" and a safe file position. It is deliberately
free of printer/connection state so it can be unit tested in isolation.

The resume preamble is *not* sent automatically. It has to be reviewed and
confirmed by the user, see :func:`generate_preamble` and
:func:`sanitize_preamble`.
"""

__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2024 The OctoPrint Project - Released under terms of the AGPLv3 License"

import os
import re
from dataclasses import dataclass, field

from octoprint.util import get_bom

RESUME_STATE_VERSION = 1

EXTRUSION_ABSOLUTE = "absolute"
EXTRUSION_RELATIVE = "relative"

#: vertical distance (in mm) the nozzle is lifted before moving to the resume point
SAFE_Z_HOP = 2.0

#: maximum number of lines a user supplied preamble may contain
MAX_PREAMBLE_LINES = 500

#: maximum length of a single user supplied preamble line
MAX_PREAMBLE_LINE_LENGTH = 200

LAYER_CURA = re.compile(r"^\s*;LAYER:(-?\d+)", re.IGNORECASE)
LAYER_CHANGE = re.compile(r"^\s*;LAYER_CHANGE\b", re.IGNORECASE)
LAYER_SLICER = re.compile(r"^\s*;\s*layer[ :]+(-?\d+)", re.IGNORECASE)
LAYER_Z = re.compile(r"^\s*;\s*Z[:=]\s*(-?(?:\d+(?:\.\d*)?|\.\d+))", re.IGNORECASE)
LAYER_Z_SIMPLIFY = re.compile(
    r"^\s*;\s*layer\s+-?\d+\s*,\s*Z\s*=\s*(-?(?:\d+(?:\.\d*)?|\.\d+))",
    re.IGNORECASE,
)

WORD_RE = re.compile(r"([A-Za-z])\s*(-?(?:\d+(?:\.\d*)?|\.\d+))")
COMMAND_RE = re.compile(r"^\s*([A-Za-z])\s*(\d+)")
LINENO_RE = re.compile(r"^\s*N\d+\s+")


class ResumeError(Exception):
    """Base class for all resume related errors."""


class ResumeValidationError(ResumeError):
    """Raised when a resume request payload is invalid."""


class ResumeUnsafeError(ResumeError):
    """Raised when resuming would be unsafe or is impossible."""


@dataclass
class GcodeState:
    """State of a g-code file at the start of a given line."""

    line: int
    pos: int
    file_size: int | None = None

    x: float | None = None
    y: float | None = None
    z: float | None = None
    e: float | None = None

    # position in machine coordinates (G92 changes the logical position without
    # moving the nozzle, so it must not be used for the resume move)
    physical_x: float | None = None
    physical_y: float | None = None
    physical_z: float | None = None

    layer: int | None = None
    layer_z: float | None = None

    absolute_axes: bool = True
    absolute_extrusion: bool = True
    tool: int = 0

    fan_speed: int | None = None
    feedrate_factor: float | None = None
    flowrate_factor: float | None = None
    temperatures: dict[str, float] = field(default_factory=dict)

    @property
    def extrusion_mode(self) -> str:
        if self.absolute_extrusion:
            return EXTRUSION_ABSOLUTE
        return EXTRUSION_RELATIVE

    @property
    def position_known(self) -> bool:
        return (
            self.physical_x is not None
            and self.physical_y is not None
            and self.physical_z is not None
        )

    @property
    def position(self) -> dict:
        return {
            "x": self.physical_x,
            "y": self.physical_y,
            "z": self.physical_z,
            "e": self.e,
        }

    def as_dict(self) -> dict:
        return {
            "line": self.line,
            "pos": self.pos,
            "fileSize": self.file_size,
            "x": self.physical_x,
            "y": self.physical_y,
            "z": self.physical_z,
            "e": self.e,
            "layer": self.layer,
            "layerZ": self.layer_z,
            "absoluteAxes": self.absolute_axes,
            "extrusionMode": self.extrusion_mode,
            "activeTool": self.tool,
            "fanSpeed": self.fan_speed,
            "feedrateFactor": self.feedrate_factor,
            "flowrateFactor": self.flowrate_factor,
            "temperatures": dict(self.temperatures),
        }


def _parse_words(code: str) -> dict[str, float]:
    words = {}
    for letter, value in WORD_RE.findall(code):
        try:
            words[letter.upper()] = float(value)
        except ValueError:  # pragma: no cover - regex guarantees a number
            continue
    return words


def _strip_comment(line: str) -> str:
    line = line.split(";", 1)[0]
    line = line.split("*", 1)[0]
    return LINENO_RE.sub("", line).strip()


def _detect_layer_marker(line: str, state: GcodeState) -> None:
    """Update layer information from a slicer comment, if present."""

    match = LAYER_CURA.match(line) or LAYER_SLICER.match(line)
    if match:
        try:
            state.layer = int(match.group(1))
        except ValueError:  # pragma: no cover - regex guarantees an integer
            pass

    if LAYER_CHANGE.match(line):
        state.layer = 0 if state.layer is None else state.layer + 1

    match = LAYER_Z.match(line) or LAYER_Z_SIMPLIFY.match(line)
    if match:
        try:
            state.layer_z = float(match.group(1))
        except ValueError:  # pragma: no cover - regex guarantees a number
            pass


def _track_line(line: str, state: GcodeState) -> None:
    """Update the reconstructed machine state with one g-code line."""

    _detect_layer_marker(line, state)

    code = _strip_comment(line)
    if not code:
        return

    match = COMMAND_RE.match(code)
    if match is None:
        return

    command = match.group(1).upper()
    subcode = int(match.group(2))
    words = _parse_words(code)

    if command == "G":
        if subcode == 28:
            # homing establishes a known position at the origin for the axes
            # that were homed
            axes = {axis for axis in ("X", "Y", "Z") if axis in words}
            if not axes:
                axes = {"X", "Y", "Z"}
            if "X" in axes:
                state.x = 0.0
                state.physical_x = 0.0
            if "Y" in axes:
                state.y = 0.0
                state.physical_y = 0.0
            if "Z" in axes:
                state.z = 0.0
                state.physical_z = 0.0
                state.layer_z = 0.0

        elif subcode == 90:
            state.absolute_axes = True

        elif subcode == 91:
            state.absolute_axes = False

        elif subcode == 92:
            if not any(axis in words for axis in ("X", "Y", "Z", "E")):
                state.x = state.y = state.z = state.e = 0.0
            else:
                if "X" in words:
                    state.x = words["X"]
                if "Y" in words:
                    state.y = words["Y"]
                if "Z" in words:
                    state.z = words["Z"]
                if "E" in words:
                    state.e = words["E"]

        elif subcode in (0, 1, 2, 3):
            for axis, attr, physical_attr in (
                ("X", "x", "physical_x"),
                ("Y", "y", "physical_y"),
                ("Z", "z", "physical_z"),
            ):
                if axis not in words:
                    continue
                if state.absolute_axes:
                    delta = words[axis] - (getattr(state, attr) or 0.0)
                    setattr(state, attr, words[axis])
                else:
                    delta = words[axis]
                    setattr(state, attr, (getattr(state, attr) or 0.0) + delta)
                setattr(
                    state,
                    physical_attr,
                    (getattr(state, physical_attr) or 0.0) + delta,
                )

            if "Z" in words:
                # track the layer height even if no slicer comment is present
                state.layer_z = state.physical_z

            if "E" in words:
                if state.absolute_extrusion:
                    state.e = words["E"]
                else:
                    state.e = (state.e or 0.0) + words["E"]

    elif command == "M":
        if subcode in (82,):
            state.absolute_extrusion = True
        elif subcode in (83,):
            state.absolute_extrusion = False
        elif subcode in (104, 109):
            tool = int(words.get("T", state.tool))
            temperature = words.get("S", words.get("R"))
            if temperature is not None:
                state.temperatures[f"tool{tool}"] = temperature
        elif subcode in (140, 190):
            temperature = words.get("S", words.get("R"))
            if temperature is not None:
                state.temperatures["bed"] = temperature
        elif subcode in (141, 191):
            temperature = words.get("S", words.get("R"))
            if temperature is not None:
                state.temperatures["chamber"] = temperature
        elif subcode == 106:
            speed = words.get("S")
            if speed is None and "P" in words:
                speed = round(words["P"] * 255.0 / 100.0)
            if speed is not None:
                state.fan_speed = int(max(0, min(255, speed)))
        elif subcode == 107:
            state.fan_speed = 0
        elif subcode == 220:
            if "S" in words:
                state.feedrate_factor = words["S"]
        elif subcode == 221:
            if "S" in words:
                state.flowrate_factor = words["S"]

    elif command == "T":
        state.tool = subcode


def scan_gcode(
    path: str,
    line: int | None = None,
    offset: int | None = None,
) -> GcodeState:
    """
    Scan ``path`` and return the state at the start of a line.

    Exactly one of ``line`` (1-based g-code line number) and ``offset`` (byte
    offset of a line start) must be provided. The scan stops at the requested
    line, so it is O(n) in the number of lines before it and O(1) in memory.
    """

    if (line is None) == (offset is None):
        raise ResumeValidationError("Exactly one of line or offset is required")

    if line is not None:
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            raise ResumeValidationError("line must be an integer >= 1")

    if offset is not None:
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ResumeValidationError("offset must be an integer >= 0")

    if not os.path.isfile(path):
        raise ResumeUnsafeError("The file is no longer available")

    bom = get_bom(path, encoding="utf-8-sig")
    base = len(bom) if bom else 0
    file_size = os.stat(path).st_size

    state = GcodeState(line=1, pos=base, file_size=file_size)
    current_offset = base
    current_line = 1

    with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
        for raw_line in handle:
            if line is not None and current_line == line:
                # include a layer marker on the requested line itself for
                # display purposes
                _detect_layer_marker(raw_line, state)
                state.line = current_line
                state.pos = current_offset
                return state

            if offset is not None:
                if current_offset == offset:
                    _detect_layer_marker(raw_line, state)
                    state.line = current_line
                    state.pos = current_offset
                    return state
                if current_offset > offset:
                    raise ResumeUnsafeError(
                        "The recorded position is not at a line boundary"
                    )

            _track_line(raw_line, state)
            current_offset += len(raw_line.encode("utf-8"))
            current_line += 1

    if line is not None:
        raise ResumeUnsafeError("The g-code line is beyond the end of the file")

    raise ResumeUnsafeError("The recorded position is beyond the end of the file")


def effective_temperatures(
    temperatures: dict[str, float] | None, offsets: dict[str, float] | None
) -> dict[str, float]:
    """Apply OctoPrint's temperature offsets to raw g-code temperatures."""

    result = {}
    offsets = offsets or {}
    for key, value in (temperatures or {}).items():
        if value is None:
            continue
        offset = offsets.get(key)
        result[key] = value + offset if offset else value
    return result


def _format_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _order_tools(temperatures: dict[str, float]) -> list[tuple[int, float]]:
    tools = []
    for key, value in temperatures.items():
        if not key.startswith("tool"):
            continue
        try:
            tool = int(key[4:])
        except ValueError:  # pragma: no cover - keys are generated by us
            continue
        tools.append((tool, value))
    return sorted(tools)


def generate_preamble(
    state: GcodeState,
    *,
    homed_axes=None,
    active_tool: int | None = None,
    temperatures: dict[str, float] | None = None,
    fan_speed: int | None = None,
    feedrate_factor: float | None = None,
    flowrate_factor: float | None = None,
    max_z: float | None = None,
) -> list[str]:
    """
    Generate a reviewable resume preamble for ``state``.

    The preamble restores temperatures, homes the printer, moves to the
    recorded position and restores extrusion mode, fan and rates. It never
    changes the job itself; the caller has to send it and then continue
    streaming from ``state.line``.

    Raises :class:`ResumeUnsafeError` when resuming cannot be done safely.
    """

    if state.line < 1:
        raise ResumeUnsafeError("The g-code line must be at least 1")

    if not state.position_known:
        raise ResumeUnsafeError(
            "The machine position is unknown, refusing to resume from a g-code line"
        )

    homed = {axis.lower() for axis in (homed_axes or ())}
    if not {"x", "y", "z"}.issubset(homed):
        raise ResumeUnsafeError(
            "The printer is not homed. Home all axes before resuming."
        )

    if state.absolute_extrusion and state.e is None:
        raise ResumeUnsafeError(
            "The extruder position is unknown while the file uses absolute "
            "extrusion, refusing to resume"
        )

    temperatures = temperatures if temperatures is not None else state.temperatures
    tool = active_tool if active_tool is not None else state.tool
    fan = fan_speed if fan_speed is not None else state.fan_speed
    feedrate = feedrate_factor if feedrate_factor is not None else state.feedrate_factor
    flowrate = flowrate_factor if flowrate_factor is not None else state.flowrate_factor

    bed = temperatures.get("bed")
    chamber = temperatures.get("chamber")
    tools = _order_tools(temperatures)

    lift = state.physical_z + SAFE_Z_HOP
    if max_z is not None and max_z > 0:
        lift = min(lift, max_z)
    if lift < state.physical_z:
        lift = state.physical_z

    lines = [
        "; DecaPrint resume preamble (generated, review before sending)",
        f"; Resume at g-code line {state.line}",
    ]
    if state.layer is not None:
        lines.append(f"; Layer {state.layer}")
    lines.append(
        f"; Position X{_format_number(state.physical_x)} "
        f"Y{_format_number(state.physical_y)} "
        f"Z{_format_number(state.physical_z)}"
    )

    lines.append("G21")
    lines.append("G90")

    if bed is not None and bed > 0:
        lines.append(f"M140 S{_format_number(bed)}")
    if chamber is not None and chamber > 0:
        lines.append(f"M141 S{_format_number(chamber)}")
    for tool_index, temperature in tools:
        if temperature and temperature > 0:
            lines.append(f"M104 T{tool_index} S{_format_number(temperature)}")

    lines.append("G28")

    if bed is not None and bed > 0:
        lines.append(f"M190 S{_format_number(bed)}")
    if chamber is not None and chamber > 0:
        lines.append(f"M191 S{_format_number(chamber)}")

    if tool is not None:
        lines.append(f"T{int(tool)}")
        tool_temperature = temperatures.get(f"tool{int(tool)}")
        if tool_temperature is not None and tool_temperature > 0:
            lines.append(f"M109 S{_format_number(tool_temperature)}")

    lines.append(f"G1 Z{_format_number(lift)} F600")
    lines.append(
        f"G1 X{_format_number(state.physical_x)} "
        f"Y{_format_number(state.physical_y)} F6000"
    )
    lines.append(f"G1 Z{_format_number(state.physical_z)} F600")

    if state.absolute_extrusion:
        lines.append("M82")
        lines.append(f"G92 E{_format_number(state.e)}")
    else:
        lines.append("M83")
        lines.append("G92 E0")

    if not state.absolute_axes:
        lines.append("G91")

    if fan is not None:
        fan = int(max(0, min(255, fan)))
        if fan == 0:
            lines.append("M107")
        else:
            lines.append(f"M106 S{fan}")

    if feedrate is not None and feedrate != 100:
        lines.append(f"M220 S{_format_number(feedrate)}")
    if flowrate is not None and flowrate != 100:
        lines.append(f"M221 S{_format_number(flowrate)}")

    lines.append("; End of resume preamble")
    return lines


def sanitize_preamble(lines) -> list[str]:
    """Validate and normalize a user supplied preamble."""

    if not isinstance(lines, (list, tuple)):
        raise ResumeValidationError("preamble must be a list of strings")

    if len(lines) > MAX_PREAMBLE_LINES:
        raise ResumeValidationError(
            f"preamble must not contain more than {MAX_PREAMBLE_LINES} lines"
        )

    result = []
    for line in lines:
        if not isinstance(line, str):
            raise ResumeValidationError("preamble lines must be strings")
        if "\n" in line or "\r" in line:
            raise ResumeValidationError("preamble lines must not contain newlines")
        line = line.strip()
        if len(line) > MAX_PREAMBLE_LINE_LENGTH:
            raise ResumeValidationError(
                "preamble lines must not be longer than "
                f"{MAX_PREAMBLE_LINE_LENGTH} characters"
            )
        if not line or line.startswith(";"):
            continue
        result.append(line)

    if not result:
        raise ResumeValidationError("preamble must contain at least one command")

    return result


def validate_request(data) -> dict:
    """Validate a ``POST /api/job/resume`` payload and return it normalized."""

    if not isinstance(data, dict):
        raise ResumeValidationError("Request body must be a JSON object")

    command = data.get("command")
    if command != "start":
        raise ResumeValidationError("command must be 'start'")

    confirm = data.get("confirm")
    if confirm is not True:
        raise ResumeValidationError(
            "confirm must be set to true to acknowledge the resume limitations"
        )

    line = data.get("line")
    if line is not None:
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            raise ResumeValidationError("line must be an integer >= 1")

    preamble = data.get("preamble")
    if preamble is not None:
        preamble = sanitize_preamble(preamble)

    return {"command": command, "confirm": True, "line": line, "preamble": preamble}


def is_safe_line(value) -> bool:
    """Return True if ``value`` is a valid 1-based g-code line number."""

    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 1
        and value <= 2**31 - 1
    )
