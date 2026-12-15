"""HTTP client, safety guards and teardown for the hardware bench suite.

The bench suite deliberately uses only the standard library (``urllib`` and
``json``) so a dedicated bench host can run it without installing the OctoPrint
client package or exposing a second harness.  All hardware access goes through
an already running DecaPrint/OctoPrint instance's REST API; the client itself
never imports OctoPrint code.

The safety policy lives here rather than in individual test modules:

* heaters are off by default and heating commands are refused unless both
  ``HARDWARE_ALLOW_HEAT=1`` and ``HARDWARE_FIRE_SAFE=1`` are set;
* motion is refused unless ``HARDWARE_ALLOW_MOTION=1`` is set and jogs stay
  within the configured step and the hard ``MAX_JOG_MM`` limit;
* extrusion words (``E``) are never allowed by the command guard or the dry-run
  G-code validator;
* teardown always attempts to cancel an active job, send ``M104 S0`` /
  ``M140 S0`` / ``M18``, verify heater targets are zero, disconnect and verify
  the port is closed, open the optional bench relay and save trace artifacts.
  A failed test still runs every teardown step.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib import error, parse, request

TRUTHY = frozenset({"1", "true", "yes", "on"})
MAX_JOG_MM = 20.0
MAX_JOG_SPEED = 3000
SAFE_TEARDOWN_COMMANDS = ("M104 S0", "M140 S0", "M18")
DEFAULT_LOCK_NAME = "decaprint-hardware-bench-{digest}.lock"

HEATER_COMMANDS = frozenset({"M104", "M109", "M140", "M190", "M141", "M303", "M42"})
ALWAYS_BLOCKED_COMMANDS = frozenset({"M302"})
MOTION_COMMANDS = frozenset({"G0", "G1", "G2", "G3", "G28", "G29"})
DRY_RUN_ALLOWED_COMMANDS = frozenset(
    {"G1", "G21", "G28", "G90", "M83", "M104", "M140", "M400"}
)
GCODE_WORD_RE = re.compile(r"([A-Za-z])\s*(-?(?:\d+(?:\.\d*)?|\.\d+))")
LINENO_RE = re.compile(r"^\s*N\d+\s+")


class BenchError(RuntimeError):
    """Base class for bench configuration, transport and safety errors."""


class BenchConfigurationError(BenchError):
    """Invalid or inconsistent environment configuration."""


class BenchSafetyError(BenchError):
    """An action was refused by the bench safety policy."""


class BenchUnavailableError(BenchError):
    """The DecaPrint server could not be reached."""


class BenchApiError(BenchError):
    """The DecaPrint REST API returned an HTTP error status."""

    def __init__(self, method, path, status, body, message=None):
        self.method = method
        self.path = path
        self.status = status
        self.body = body
        self.description = message or _extract_error_message(body) or body[:300]
        super().__init__(f"{method} {path} failed with HTTP {status}: {self.description}")


def _extract_error_message(body: str) -> str:
    text = (body or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return text[:500]
    if isinstance(data, dict):
        error_value = data.get("error")
        if isinstance(error_value, dict):
            for key in ("message", "error", "description"):
                value = error_value.get(key)
                if isinstance(value, str) and value:
                    return value
        if isinstance(error_value, str) and error_value:
            return error_value
        description = data.get("description")
        if isinstance(description, str) and description:
            return description
    return text[:500]


def _env_flag(environ: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in TRUTHY


def _env_number(
    environ: Mapping[str, str],
    name: str,
    default: float,
    cast: Callable[[str], Any],
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> Any:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError as exc:
        raise BenchConfigurationError(f"{name} must be numeric, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise BenchConfigurationError(f"{name} must be >= {minimum}, got {value!r}")
    if maximum is not None and value > maximum:
        raise BenchConfigurationError(f"{name} must be <= {maximum}, got {value!r}")
    return value


def _env_path(environ: Mapping[str, str], name: str) -> Path | None:
    raw = environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else None


@dataclass(frozen=True)
class BenchConfig:
    """Bench configuration read from ``HARDWARE_*`` environment variables."""

    url: str = ""
    api_key: str = field(default="", repr=False)
    bench_name: str = "bench"
    firmware_family: str | None = None
    connector: str = "serial"
    port: str | None = None
    baudrate: int = 115200
    profile: str | None = None
    allow_motion: bool = False
    allow_heat: bool = False
    fire_safe: bool = False
    allow_estop: bool = False
    jog_step_mm: float = 5.0
    jog_speed: int = 1200
    home_axes: tuple[str, ...] = ("x", "y", "z")
    relay_open_command: str | None = None
    relay_close_command: str | None = None
    connect_timeout: float = 60.0
    job_timeout: float = 180.0
    teardown_timeout: float = 15.0
    request_timeout: float = 10.0
    settle_seconds: float = 1.0
    motion_settle_seconds: float = 5.0
    boot_delay_seconds: float = 3.0
    power_cycle_timeout: float = 60.0
    estop_timeout: float = 15.0
    artifact_dir: Path | None = None
    lock_file: Path | None = None
    fetch_serial_log: bool = True
    storage: str = "printer"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> BenchConfig:
        env = os.environ if environ is None else environ

        url = env.get("HARDWARE_URL", "").strip().rstrip("/")
        api_key = env.get("HARDWARE_API_KEY", "").strip()
        firmware_family = env.get("HARDWARE_FIRMWARE_FAMILY", "").strip() or None
        port = env.get("HARDWARE_PORT", "").strip() or None
        profile = env.get("HARDWARE_PROFILE", "").strip() or None
        connector = env.get("HARDWARE_CONNECTOR", "").strip() or "serial"
        bench_name = env.get("HARDWARE_BENCH_NAME", "").strip() or "bench"
        storage = env.get("HARDWARE_SD_STORAGE", "").strip() or "printer"

        allow_motion = _env_flag(env, "HARDWARE_ALLOW_MOTION")
        allow_heat = _env_flag(env, "HARDWARE_ALLOW_HEAT")
        fire_safe = _env_flag(env, "HARDWARE_FIRE_SAFE")
        if allow_heat and not fire_safe:
            raise BenchConfigurationError(
                "HARDWARE_ALLOW_HEAT=1 requires HARDWARE_FIRE_SAFE=1 and an operator "
                "present; see docs/development/hardware-bench.md"
            )

        relay_open = env.get("HARDWARE_RELAY_OPEN_COMMAND", "").strip() or None
        relay_close = env.get("HARDWARE_RELAY_CLOSE_COMMAND", "").strip() or None
        if bool(relay_open) != bool(relay_close):
            raise BenchConfigurationError(
                "set both HARDWARE_RELAY_OPEN_COMMAND and HARDWARE_RELAY_CLOSE_COMMAND, "
                "or neither"
            )

        home_raw = env.get("HARDWARE_HOME_AXES", "").strip().lower() or "xyz"
        if not home_raw or any(axis not in "xyz" for axis in home_raw):
            raise BenchConfigurationError(
                f"HARDWARE_HOME_AXES must contain only x/y/z, got {home_raw!r}"
            )
        home_axes = tuple(dict.fromkeys(home_raw))

        return cls(
            url=url,
            api_key=api_key,
            bench_name=bench_name,
            firmware_family=firmware_family,
            connector=connector,
            port=port,
            baudrate=_env_number(env, "HARDWARE_BAUDRATE", 115200, int, minimum=1),
            profile=profile,
            allow_motion=allow_motion,
            allow_heat=allow_heat,
            fire_safe=fire_safe,
            allow_estop=_env_flag(env, "HARDWARE_ALLOW_ESTOP"),
            jog_step_mm=_env_number(
                env,
                "HARDWARE_JOG_STEP_MM",
                5.0,
                float,
                minimum=0.001,
                maximum=MAX_JOG_MM,
            ),
            jog_speed=_env_number(
                env,
                "HARDWARE_JOG_SPEED",
                1200,
                int,
                minimum=1,
                maximum=MAX_JOG_SPEED,
            ),
            home_axes=home_axes,
            relay_open_command=relay_open,
            relay_close_command=relay_close,
            connect_timeout=_env_number(
                env, "HARDWARE_CONNECT_TIMEOUT", 60.0, float, minimum=0.001
            ),
            job_timeout=_env_number(
                env, "HARDWARE_JOB_TIMEOUT", 180.0, float, minimum=0.001
            ),
            teardown_timeout=_env_number(
                env, "HARDWARE_TEARDOWN_TIMEOUT", 15.0, float, minimum=0.001
            ),
            request_timeout=_env_number(
                env, "HARDWARE_REQUEST_TIMEOUT", 10.0, float, minimum=0.001
            ),
            settle_seconds=_env_number(
                env, "HARDWARE_TEARDOWN_SETTLE_SECONDS", 1.0, float, minimum=0.0
            ),
            motion_settle_seconds=_env_number(
                env, "HARDWARE_MOTION_SETTLE_SECONDS", 5.0, float, minimum=0.0
            ),
            boot_delay_seconds=_env_number(
                env, "HARDWARE_BOOT_DELAY_SECONDS", 3.0, float, minimum=0.0
            ),
            power_cycle_timeout=_env_number(
                env, "HARDWARE_POWER_CYCLE_TIMEOUT", 60.0, float, minimum=0.001
            ),
            estop_timeout=_env_number(
                env, "HARDWARE_ESTOP_TIMEOUT", 15.0, float, minimum=0.001
            ),
            artifact_dir=_env_path(env, "HARDWARE_ARTIFACT_DIR"),
            lock_file=_env_path(env, "HARDWARE_LOCK_FILE"),
            fetch_serial_log=_env_flag(env, "HARDWARE_FETCH_SERIAL_LOG", default=True),
            storage=storage,
        )

    @property
    def configured(self) -> bool:
        return bool(self.url and self.api_key)

    @property
    def missing_reason(self) -> str:
        if not self.url and not self.api_key:
            return "set HARDWARE_URL and HARDWARE_API_KEY"
        if not self.url:
            return "set HARDWARE_URL"
        if not self.api_key:
            return "set HARDWARE_API_KEY"
        return ""

    @property
    def heat_allowed(self) -> bool:
        return self.allow_heat and self.fire_safe

    @property
    def relay_configured(self) -> bool:
        return bool(self.relay_open_command and self.relay_close_command)

    @property
    def lock_path(self) -> Path:
        if self.lock_file is not None:
            return self.lock_file
        digest = hashlib.sha1(self.url.encode("utf-8")).hexdigest()[:12]
        name = DEFAULT_LOCK_NAME.format(digest=digest)
        return Path(tempfile.gettempdir()) / name


def wait_for(
    predicate: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 0.2,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """Poll ``predicate`` until it returns a truthy value or ``timeout`` passes."""
    deadline = monotonic() + timeout
    while True:
        result = predicate()
        if result:
            return result
        if monotonic() >= deadline:
            return None
        sleep(interval)


@dataclass
class BenchResponse:
    status: int
    body: bytes
    json_data: Any
    headers: dict[str, str]

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class BenchClient:
    """Small dependency-free REST client for the bench printer's DecaPrint server."""

    def __init__(self, config: BenchConfig, *, trace: list[dict] | None = None):
        self.config = config
        self.trace: list[dict] = trace if trace is not None else []
        self._started = time.monotonic()
        # Bench hosts are local; bypass system proxies so a configured proxy
        # cannot intercept requests to the loopback or LAN bench server.
        self._opener = request.build_opener(request.ProxyHandler({}))

    # -- transport ------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        data: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        allow_status: tuple[int, ...] = (),
    ) -> BenchResponse:
        method = method.upper()
        url = self.config.url.rstrip("/") + path
        if params:
            url += "?" + parse.urlencode(
                {key: value for key, value in params.items() if value is not None},
                doseq=True,
            )

        request_headers = {"Accept": "application/json"}
        if self.config.api_key:
            request_headers["X-Api-Key"] = self.config.api_key
        body_bytes = None
        request_summary: dict[str, Any] = {}
        if json_body is not None:
            body_bytes = json.dumps(json_body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
            request_summary = {"json": json_body}
        elif data is not None:
            body_bytes = data
            request_summary = {
                "body_bytes": len(data),
                "content_type": (headers or {}).get("Content-Type"),
            }
        request_headers.update(headers or {})

        http_request = request.Request(
            url, data=body_bytes, headers=request_headers, method=method
        )
        started = time.monotonic()
        status: int | None = None
        response_body = b""
        response_json: Any = None
        error_text: str | None = None
        try:
            with self._opener.open(
                http_request,
                timeout=timeout if timeout is not None else self.config.request_timeout,
            ) as response:
                status = response.status
                response_body = response.read()
                response_headers = dict(response.headers.items())
        except error.HTTPError as exc:
            status = exc.code
            try:
                response_body = exc.read()
            finally:
                exc.close()
            response_headers = dict(exc.headers.items()) if exc.headers else {}
        except (error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            error_text = str(reason)
            self._record_trace(
                method,
                path,
                params,
                request_summary,
                None,
                response_body,
                None,
                started,
                error_text,
            )
            raise BenchUnavailableError(f"{method} {path} failed: {reason}") from exc

        if response_body:
            try:
                response_json = json.loads(response_body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                response_json = None

        self._record_trace(
            method,
            path,
            params,
            request_summary,
            status,
            response_body,
            response_json,
            started,
            None,
        )

        if status >= 400 and status not in allow_status:
            text = response_body.decode("utf-8", errors="replace")
            raise BenchApiError(
                method,
                path,
                status,
                text,
                message=_extract_error_message(text),
            )
        return BenchResponse(status, response_body, response_json, response_headers)

    def _record_trace(
        self,
        method: str,
        path: str,
        params: Mapping[str, Any] | None,
        request_summary: dict[str, Any],
        status: int | None,
        response_body: bytes,
        response_json: Any,
        started: float,
        error_text: str | None,
    ) -> None:
        event: dict[str, Any] = {
            "seq": len(self.trace) + 1,
            "t": round(time.monotonic() - self._started, 3),
            "duration": round(time.monotonic() - started, 3),
            "method": method,
            "path": path,
            "params": dict(params) if params else None,
            "request": request_summary,
            "status": status,
        }
        if response_json is not None:
            rendered = json.dumps(response_json)
            if len(rendered) <= 4000:
                event["response"] = response_json
            else:
                event["response"] = {
                    "truncated": True,
                    "preview": rendered[:4000],
                }
        elif response_body:
            event["response"] = response_body.decode("utf-8", errors="replace")[:4000]
        if error_text is not None:
            event["error"] = error_text
        self.trace.append(event)

    def _get_json(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params).json_data

    def _post_json(self, path: str, payload: Any) -> BenchResponse:
        return self.request("POST", path, json_body=payload)

    # -- connection and state ------------------------------------------

    def get_version(self) -> dict:
        data = self._get_json("/api/version") or {}
        return data if isinstance(data, dict) else {}

    def get_system_info(self) -> dict:
        data = self._get_json("/api/system/info") or {}
        info = data.get("systeminfo", data) if isinstance(data, dict) else {}
        return info if isinstance(info, dict) else {}

    def get_printer(self, exclude: str | None = None) -> dict:
        params = {"exclude": exclude} if exclude else None
        data = self._get_json("/api/printer", params=params) or {}
        return data if isinstance(data, dict) else {}

    def get_printer_error(self) -> dict:
        data = self._get_json("/api/printer/error") or {}
        return data if isinstance(data, dict) else {}

    def is_operational(self) -> bool:
        try:
            self.get_printer()
        except BenchApiError as exc:
            if exc.status == 409:
                return False
            raise
        return True

    def get_connection(self) -> dict:
        data = self._get_json("/api/connection") or {}
        return data if isinstance(data, dict) else {}

    def connect(
        self,
        *,
        port: str | None = None,
        baudrate: int | None = None,
        connector: str | None = None,
        profile: str | None = None,
    ) -> BenchResponse:
        connector_name = connector or "serial"
        parameters: dict[str, Any] = {}
        if port:
            parameters["port"] = port
        if baudrate:
            parameters["baudrate"] = baudrate
        modern: dict[str, Any] = {
            "command": "connect",
            "connector": connector_name,
            "save": False,
        }
        if parameters:
            modern["parameters"] = parameters
        if profile:
            modern["printerProfile"] = profile
        try:
            return self._post_json("/api/connection", modern)
        except BenchApiError as exc:
            if exc.status != 400 or "connector" not in exc.description.lower():
                raise
        # OctoPrint < 2.0 expects the serial parameters at the top level.  The
        # bench suite targets current DecaPrint, but a bench may still be on an
        # older server during an upgrade.
        legacy: dict[str, Any] = {"command": "connect"}
        if port:
            legacy["port"] = port
        if baudrate:
            legacy["baudrate"] = baudrate
        if profile:
            legacy["printerProfile"] = profile
        return self._post_json("/api/connection", legacy)

    def disconnect(self) -> BenchResponse:
        return self._post_json("/api/connection", {"command": "disconnect"})

    # -- commands and motion -------------------------------------------

    def commands(self, *lines: str) -> BenchResponse:
        return self._post_json("/api/printer/command", {"commands": list(lines)})

    def jog(
        self, axes: Mapping[str, float], *, speed: int | None = None
    ) -> BenchResponse:
        payload: dict[str, Any] = {"command": "jog"}
        payload.update(axes)
        if speed is not None:
            payload["speed"] = speed
        return self._post_json("/api/printer/printhead", payload)

    def home(self, axes: list[str] | tuple[str, ...]) -> BenchResponse:
        return self._post_json(
            "/api/printer/printhead", {"command": "home", "axes": list(axes)}
        )

    def set_tool_target(self, tool: str, value: float) -> BenchResponse:
        return self._post_json(
            "/api/printer/tool",
            {"command": "target", "targets": {tool: value}},
        )

    def set_bed_target(self, value: float) -> BenchResponse:
        return self._post_json("/api/printer/bed", {"command": "target", "target": value})

    # -- job control ----------------------------------------------------

    def get_job(self) -> dict:
        data = self._get_json("/api/job") or {}
        return data if isinstance(data, dict) else {}

    def start_job(self) -> BenchResponse:
        return self._post_json("/api/job", {"command": "start"})

    def pause_job(self) -> BenchResponse:
        return self._post_json("/api/job", {"command": "pause", "action": "pause"})

    def resume_job(self) -> BenchResponse:
        return self._post_json("/api/job", {"command": "pause", "action": "resume"})

    def cancel_job(self) -> BenchResponse:
        return self._post_json("/api/job", {"command": "cancel"})

    def get_resume_info(self) -> dict:
        data = self._get_json("/api/job/resume") or {}
        return data if isinstance(data, dict) else {}

    def resume_from_line(
        self, line: int, preamble: list[str] | None = None
    ) -> BenchResponse:
        payload: dict[str, Any] = {
            "command": "start",
            "confirm": True,
            "line": line,
        }
        if preamble is not None:
            payload["preamble"] = preamble
        return self._post_json("/api/job/resume", payload)

    # -- files and storage ---------------------------------------------

    def upload_file(
        self,
        filename: str,
        content: bytes,
        *,
        target: str = "local",
        select: bool = False,
        print_after_select: bool = False,
    ) -> BenchResponse:
        boundary = "----DecaprintBench" + uuid.uuid4().hex
        fields: list[tuple[str, str]] = []
        if select:
            fields.append(("select", "true"))
        if print_after_select:
            fields.append(("print", "true"))
        chunks: list[bytes] = []
        for name, value in fields:
            chunks.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{value}\r\n"
                ).encode()
            )
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                "Content-Type: text/x-gcode\r\n\r\n"
            ).encode()
        )
        chunks.append(content)
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        body = b"".join(chunks)
        return self.request(
            "POST",
            f"/api/files/{parse.quote(target, safe='')}",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )

    def delete_file(self, target: str, filename: str) -> BenchResponse:
        path = parse.quote(filename, safe="")
        return self.request("DELETE", f"/api/files/{parse.quote(target, safe='')}/{path}")

    def list_storage_files(self, storage: str | None = None) -> list[dict] | None:
        storage_name = storage or self.config.storage
        try:
            response = self.request(
                "GET", f"/api/files/{parse.quote(storage_name, safe='')}"
            )
        except BenchApiError as exc:
            if exc.status in (400, 404):
                return None
            raise
        data = response.json_data
        if isinstance(data, dict):
            files = data.get("files")
            if isinstance(files, list):
                return files
            nested = data.get(storage_name)
            if isinstance(nested, dict) and isinstance(nested.get("files"), list):
                return nested["files"]
            return []
        if isinstance(data, list):
            return data
        return []

    def select_file(self, storage: str, filename: str) -> BenchResponse:
        return self._post_json(
            f"/api/files/{parse.quote(storage, safe='')}/"
            f"{parse.quote(filename, safe='')}",
            {"command": "select"},
        )

    def unselect_file(self, storage: str, filename: str = "current") -> BenchResponse:
        return self._post_json(
            f"/api/files/{parse.quote(storage, safe='')}/"
            f"{parse.quote(filename, safe='')}",
            {"command": "unselect"},
        )

    # -- diagnostics ----------------------------------------------------

    def fetch_serial_log(self) -> bytes | None:
        response = self.request(
            "GET",
            "/downloads/logs/serial.log",
            allow_status=(403, 404),
        )
        if response.status != 200:
            return None
        return response.body


def extract_heater_targets(state: Mapping[str, Any]) -> dict[str, float]:
    """Return the reported target temperature of every heater in ``state``."""
    temperatures = state.get("temperature")
    targets: dict[str, float] = {}
    if not isinstance(temperatures, Mapping):
        return targets
    for key, entry in temperatures.items():
        if key == "history" or not isinstance(entry, Mapping):
            continue
        target = entry.get("target")
        if isinstance(target, (int, float)) and not isinstance(target, bool):
            targets[str(key)] = float(target)
    return targets


# -- command and file safety guards ------------------------------------


def _parse_gcode_words(line: str) -> tuple[str | None, dict[str, float]]:
    code = LINENO_RE.sub("", line)
    code = code.split(";", 1)[0].split("*", 1)[0].strip()
    if not code:
        return None, {}
    words = GCODE_WORD_RE.findall(code)
    if not words:
        return None, {}
    letter, number = words[0]
    try:
        command_number = int(float(number))
    except ValueError:
        return None, {}
    params: dict[str, float] = {}
    for word_letter, word_number in words[1:]:
        try:
            params[word_letter.upper()] = float(word_number)
        except ValueError:
            continue
    return f"{letter.upper()}{command_number}", params


def guard_command(line: str, config: BenchConfig) -> None:
    """Raise :class:`BenchSafetyError` if ``line`` violates bench policy."""
    command, params = _parse_gcode_words(line)
    if command is None:
        return
    if command in ALWAYS_BLOCKED_COMMANDS:
        raise BenchSafetyError(f"command {command} is not allowed by the bench policy")
    if "E" in params:
        raise BenchSafetyError("extrusion commands are not allowed by the bench policy")
    if command in MOTION_COMMANDS:
        raise BenchSafetyError(
            "raw motion commands are not allowed; use the bench home/jog/dry-run "
            "scenarios so limits are enforced"
        )
    if command == "M112":
        if not config.allow_estop:
            raise BenchSafetyError(
                "emergency stop is disabled; set HARDWARE_ALLOW_ESTOP=1 to opt in"
            )
        return
    if command in HEATER_COMMANDS:
        if command in {"M109", "M190"} and not config.heat_allowed:
            raise BenchSafetyError(
                f"{command} is a blocking heating command; heated runs require "
                "HARDWARE_ALLOW_HEAT=1 plus HARDWARE_FIRE_SAFE=1 and supervision"
            )
        # T selects a tool on M104/M109; only S/R are temperatures.  For M42
        # the S parameter is a pin value and is treated as heating as well.
        target_values = [params[key] for key in ("S", "R") if key in params]
        if command in {"M303", "M42"} and not config.heat_allowed:
            raise BenchSafetyError(
                f"{command} is not allowed without HARDWARE_ALLOW_HEAT=1 and "
                "HARDWARE_FIRE_SAFE=1"
            )
        if any(value > 0 for value in target_values) and not config.heat_allowed:
            raise BenchSafetyError(
                f"heating command {line.strip()!r} requires HARDWARE_ALLOW_HEAT=1 "
                "plus HARDWARE_FIRE_SAFE=1 and supervision"
            )


def build_dry_run_gcode(
    *,
    moves: int = 12,
    extent_mm: float = 10.0,
    feed_rate: int = 1200,
) -> str:
    """Build a small no-extrusion, heaters-off serpentine G-code file."""
    if not 1 <= moves <= 200:
        raise ValueError("moves must be between 1 and 200")
    if not 1.0 <= extent_mm <= MAX_JOG_MM:
        raise ValueError(f"extent_mm must be between 1 and {MAX_JOG_MM}")
    if not 1 <= feed_rate <= 3000:
        raise ValueError("feed_rate must be between 1 and 3000")
    lines = [
        "; DecaPrint hardware bench dry-run; no extrusion, heaters off",
        "G21",
        "G90",
        "M83",
        "G28",
        "M104 S0",
        "M140 S0",
        "G1 Z5.000 F600",
        ";LAYER:0",
    ]
    for index in range(moves):
        if index and index % 20 == 0:
            lines.append(f";LAYER:{index // 20}")
        x = extent_mm if index % 2 == 0 else 0.0
        y = extent_mm * ((index // 2) % 5) / 4.0
        lines.append(f"G1 X{x:.3f} Y{y:.3f} F{feed_rate}")
    lines.extend(
        [
            "G1 X0.000 Y0.000 F1200",
            "M400",
            "M104 S0",
            "M140 S0",
        ]
    )
    text = "\n".join(lines) + "\n"
    validate_dry_run_gcode(text, max_xy=extent_mm)
    return text


def validate_dry_run_gcode(
    text: str,
    *,
    max_xy: float = MAX_JOG_MM,
    max_z: float = 10.0,
) -> None:
    """Refuse any dry-run file with extrusion, heaters or out-of-range motion."""
    saw_move = False
    for number, raw_line in enumerate(text.splitlines(), start=1):
        command, params = _parse_gcode_words(raw_line)
        if command is None:
            continue
        if command not in DRY_RUN_ALLOWED_COMMANDS:
            raise ValueError(f"line {number}: command {command} is not allowed")
        if "E" in params:
            raise ValueError(f"line {number}: extrusion word E is not allowed")
        if command in {"M104", "M140"}:
            target = params.get("S", 0.0)
            if target > 0:
                raise ValueError(f"line {number}: heater target must be zero")
        if command == "G1":
            if any(axis in params for axis in ("X", "Y", "Z")):
                saw_move = True
            x = params.get("X")
            y = params.get("Y")
            z = params.get("Z")
            if x is not None and not 0.0 <= x <= max_xy:
                raise ValueError(f"line {number}: X out of safe range ({x})")
            if y is not None and not 0.0 <= y <= max_xy:
                raise ValueError(f"line {number}: Y out of safe range ({y})")
            if z is not None and not 0.0 <= z <= max_z:
                raise ValueError(f"line {number}: Z out of safe range ({z})")
    if not saw_move:
        raise ValueError("dry-run file contains no XY/Z move")


# -- lock and relay ----------------------------------------------------


class BenchLock:
    """Cross-platform exclusive lock file preventing concurrent bench runs."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\n")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()

    def __enter__(self) -> BenchLock:
        if not self.acquire():
            raise BenchError(f"bench lock is already held: {self.path}")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def split_command(command: str, *, posix: bool | None = None) -> list[str]:
    """Split a relay command without invoking a shell."""
    use_posix = os.name != "nt" if posix is None else posix
    tokens = shlex.split(command, posix=use_posix)
    result = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
            token = token[1:-1]
        result.append(token)
    return result


@dataclass
class RelayResult:
    action: str
    command: str | None
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None

    @property
    def configured(self) -> bool:
        return self.command is not None

    @property
    def ok(self) -> bool:
        if not self.configured:
            return True
        return self.error is None and self.returncode == 0


def run_relay_command(
    command: str | None,
    action: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout: float = 10.0,
    posix: bool | None = None,
) -> RelayResult:
    if not command:
        return RelayResult(action=action, command=None)
    try:
        args = split_command(command, posix=posix)
        if not args:
            raise ValueError("relay command is empty")
        completed = runner(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return RelayResult(
            action=action,
            command=command,
            error=f"relay command timed out after {timeout:g}s",
        )
    except FileNotFoundError as exc:
        return RelayResult(
            action=action, command=command, error=f"relay command not found: {exc}"
        )
    except (OSError, ValueError) as exc:
        return RelayResult(action=action, command=command, error=str(exc))
    return RelayResult(
        action=action,
        command=command,
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


# -- bench orchestration and teardown ----------------------------------


@dataclass
class TeardownReport:
    was_operational: bool | None = None
    job_cancelled: bool = False
    safe_commands_sent: bool = False
    heaters_off: bool | None = None
    disconnect_sent: bool = False
    port_closed: bool | None = None
    relay: RelayResult | None = None
    serial_log_bytes: int | None = None
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    artifact_paths: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        if self.errors:
            return False
        if self.relay is not None and not self.relay.ok:
            return False
        if self.was_operational:
            return (
                self.safe_commands_sent
                and self.heaters_off is True
                and self.port_closed is True
            )
        if self.was_operational is False:
            return self.port_closed is True
        return False

    def summary(self) -> str:
        parts = []
        if self.errors:
            parts.append("errors=" + "; ".join(self.errors))
        if not self.ok and not self.errors:
            parts.append(
                "unverified invariant: was_operational="
                f"{self.was_operational!r} safe_commands_sent="
                f"{self.safe_commands_sent!r} heaters_off={self.heaters_off!r} "
                f"port_closed={self.port_closed!r}"
            )
        return "; ".join(parts) or "safe state verified"

    def to_dict(self) -> dict[str, Any]:
        relay = None
        if self.relay is not None:
            relay = {
                "action": self.relay.action,
                "configured": self.relay.configured,
                "ok": self.relay.ok,
                "returncode": self.relay.returncode,
                "error": self.relay.error,
                "stdout": self.relay.stdout,
                "stderr": self.relay.stderr,
            }
        return {
            "ok": self.ok,
            "was_operational": self.was_operational,
            "job_cancelled": self.job_cancelled,
            "safe_commands_sent": self.safe_commands_sent,
            "heaters_off": self.heaters_off,
            "disconnect_sent": self.disconnect_sent,
            "port_closed": self.port_closed,
            "relay": relay,
            "serial_log_bytes": self.serial_log_bytes,
            "errors": list(self.errors),
            "notes": list(self.notes),
            "artifact_paths": dict(self.artifact_paths),
        }


class HardwareBench:
    """Bench session wrapper enforcing motion/heat guards and teardown."""

    def __init__(
        self,
        config: BenchConfig,
        *,
        artifact_dir: Path | str | None = None,
        client: BenchClient | None = None,
        runner: Callable[..., Any] = subprocess.run,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.config = config
        self.trace: list[dict[str, Any]] = []
        self.client = client or BenchClient(config, trace=self.trace)
        if artifact_dir is not None:
            self.artifact_dir = Path(artifact_dir)
        elif config.artifact_dir is not None:
            self.artifact_dir = config.artifact_dir
        else:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            self.artifact_dir = (
                Path(tempfile.gettempdir())
                / "decaprint-hardware-artifacts"
                / f"{stamp}-{os.getpid()}"
            )
        self._runner = runner
        self._sleep = sleep
        self._monotonic = monotonic
        self.test_name = "bench"
        self.test_started_at: str | None = None
        self._serial_log: bytes | None = None
        self.teardown_report: TeardownReport | None = None

    # -- lifecycle ------------------------------------------------------

    def start_test(self, name: str) -> None:
        self.test_name = name
        self.test_started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.trace.clear()
        self._serial_log = None
        self.teardown_report = None

    def prepare(self) -> RelayResult | None:
        if not self.config.relay_configured:
            return None
        result = run_relay_command(
            self.config.relay_close_command,
            "close",
            runner=self._runner,
            timeout=10.0,
        )
        self._record_relay("close", result)
        if not result.ok:
            detail = result.error or result.stderr
            raise BenchError(f"bench relay close command failed during setup: {detail}")
        return result

    def relay_open(self) -> RelayResult:
        result = run_relay_command(
            self.config.relay_open_command,
            "open",
            runner=self._runner,
            timeout=10.0,
        )
        self._record_relay("open", result)
        if not result.ok:
            raise BenchError(
                f"bench relay open command failed: {result.error or result.stderr}"
            )
        return result

    def relay_close(self) -> RelayResult:
        result = run_relay_command(
            self.config.relay_close_command,
            "close",
            runner=self._runner,
            timeout=10.0,
        )
        self._record_relay("close", result)
        if not result.ok:
            raise BenchError(
                f"bench relay close command failed: {result.error or result.stderr}"
            )
        return result

    def _record_relay(self, action: str, result: RelayResult) -> None:
        self.trace.append(
            {
                "seq": len(self.trace) + 1,
                "t": 0.0,
                "method": "RELAY",
                "path": action,
                "status": 0 if result.ok else None,
                "request": {"command": result.command},
                "response": {
                    "returncode": result.returncode,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "error": result.error,
                },
            }
        )

    # -- connection helpers --------------------------------------------

    def is_operational(self) -> bool:
        return self.client.is_operational()

    def connect(self) -> BenchResponse:
        return self.client.connect(
            port=self.config.port,
            baudrate=self.config.baudrate,
            connector=self.config.connector,
            profile=self.config.profile,
        )

    def wait_until_operational(self, timeout: float | None = None) -> bool:
        limit = self.config.connect_timeout if timeout is None else timeout
        result = wait_for(
            self.is_operational,
            timeout=limit,
            interval=0.25,
            monotonic=self._monotonic,
            sleep=self._sleep,
        )
        return bool(result)

    def connect_with_retry(self, timeout: float | None = None) -> tuple[bool, str | None]:
        limit = self.config.connect_timeout if timeout is None else timeout
        deadline = self._monotonic() + limit
        last_error: str | None = None
        while True:
            try:
                if self.is_operational():
                    return True, last_error
                self.connect()
                if self.wait_until_operational(max(0.0, deadline - self._monotonic())):
                    return True, last_error
            except BenchError as exc:
                last_error = str(exc)
            if self._monotonic() >= deadline:
                return False, last_error
            self._sleep(0.5)

    # -- guarded commands and motion -----------------------------------

    def send_safe_commands(self, *lines: str) -> BenchResponse:
        for line in lines:
            guard_command(line, self.config)
        return self.client.commands(*lines)

    def home(self, axes: list[str] | tuple[str, ...] | None = None) -> BenchResponse:
        if not self.config.allow_motion:
            raise BenchSafetyError(
                "motion is disabled; set HARDWARE_ALLOW_MOTION=1 to opt in"
            )
        selected = list(self.config.home_axes if axes is None else axes)
        if not selected or any(axis not in {"x", "y", "z"} for axis in selected):
            raise BenchSafetyError(f"invalid home axes: {selected!r}")
        return self.client.home(selected)

    def jog(self, axis: str, delta: float, *, speed: int | None = None) -> BenchResponse:
        if not self.config.allow_motion:
            raise BenchSafetyError(
                "motion is disabled; set HARDWARE_ALLOW_MOTION=1 to opt in"
            )
        axis_name = axis.lower()
        if axis_name not in {"x", "y", "z"}:
            raise BenchSafetyError(f"invalid jog axis: {axis!r}")
        if isinstance(delta, bool) or not isinstance(delta, (int, float)):
            raise BenchSafetyError(f"invalid jog delta: {delta!r}")
        if delta == 0 or abs(delta) > self.config.jog_step_mm or abs(delta) > MAX_JOG_MM:
            raise BenchSafetyError(
                f"jog {axis_name}={delta} exceeds the safe step "
                f"{self.config.jog_step_mm}mm (hard limit {MAX_JOG_MM}mm)"
            )
        selected_speed = self.config.jog_speed if speed is None else speed
        if (
            isinstance(selected_speed, bool)
            or not isinstance(selected_speed, int)
            or selected_speed <= 0
            or selected_speed > MAX_JOG_SPEED
        ):
            raise BenchSafetyError(f"invalid jog speed: {selected_speed!r}")
        return self.client.jog({axis_name: float(delta)}, speed=selected_speed)

    def emergency_stop(self) -> BenchResponse:
        if not self.config.allow_estop:
            raise BenchSafetyError(
                "emergency stop is disabled; set HARDWARE_ALLOW_ESTOP=1 to opt in"
            )
        return self.client.commands("M112")

    def heaters_are_off(self) -> bool:
        targets = extract_heater_targets(self.client.get_printer())
        return all(target <= 0 for target in targets.values())

    # -- teardown -------------------------------------------------------

    def teardown(
        self,
        *,
        test_outcome: str | None = None,
        test_error: str | None = None,
    ) -> TeardownReport:
        report = TeardownReport()
        try:
            self._teardown_printer(report)
        except Exception as exc:  # pragma: no cover - defensive invariant
            report.errors.append(f"unexpected teardown error: {exc!r}")
        finally:
            try:
                self._teardown_relay(report)
            except Exception as exc:  # pragma: no cover - defensive invariant
                report.errors.append(f"unexpected relay teardown error: {exc!r}")
            try:
                self._teardown_artifacts(
                    report, test_outcome=test_outcome, test_error=test_error
                )
            except Exception as exc:  # pragma: no cover - defensive invariant
                report.errors.append(f"unexpected artifact error: {exc!r}")
        self.teardown_report = report
        return report

    def _teardown_printer(self, report: TeardownReport) -> None:
        try:
            report.was_operational = self.is_operational()
        except Exception as exc:
            report.was_operational = None
            report.errors.append(f"could not query printer state: {exc}")
            return

        if report.was_operational:
            # Stop any active job before sending the safe command sequence.
            try:
                job = self.client.get_job()
                state = str(job.get("state") or "")
                if state in {"Printing", "Paused", "Pausing", "Cancelling"}:
                    self.client.cancel_job()
                    report.job_cancelled = True
                    wait_for(
                        lambda: str(self.client.get_job().get("state") or "")
                        in {"Operational", "Error"},
                        timeout=min(self.config.teardown_timeout, 15.0),
                        interval=0.2,
                        monotonic=self._monotonic,
                        sleep=self._sleep,
                    )
            except Exception as exc:
                report.errors.append(f"could not cancel active job: {exc}")

            try:
                self.client.commands(*SAFE_TEARDOWN_COMMANDS)
                report.safe_commands_sent = True
            except Exception as exc:
                report.errors.append(f"could not send safe teardown commands: {exc}")

            def heaters_off() -> bool:
                return all(
                    target <= 0
                    for target in extract_heater_targets(
                        self.client.get_printer()
                    ).values()
                )

            try:
                verified = bool(
                    wait_for(
                        heaters_off,
                        timeout=self.config.teardown_timeout,
                        interval=0.1,
                        monotonic=self._monotonic,
                        sleep=self._sleep,
                    )
                )
                report.heaters_off = verified
                if not verified:
                    report.errors.append(
                        "heater targets did not reach zero during teardown"
                    )
            except Exception as exc:
                report.heaters_off = None
                report.errors.append(
                    f"could not verify heater targets during teardown: {exc}"
                )

            if report.safe_commands_sent and self.config.settle_seconds > 0:
                # Give the queued M18 a moment to leave the host before the
                # port is closed; the REST API does not expose queue depth.
                self._sleep(self.config.settle_seconds)

        try:
            self.client.disconnect()
            report.disconnect_sent = True
        except Exception as exc:
            if report.was_operational:
                report.errors.append(f"disconnect failed during teardown: {exc}")
            else:
                report.notes.append(
                    f"disconnect request while already closed failed: {exc}"
                )

        try:

            def port_is_closed() -> bool:
                return not self.is_operational()

            closed = wait_for(
                port_is_closed,
                timeout=self.config.teardown_timeout,
                interval=0.1,
                monotonic=self._monotonic,
                sleep=self._sleep,
            )
            report.port_closed = bool(closed)
            if not closed:
                report.errors.append(
                    "printer still reported operational after teardown disconnect"
                )
        except Exception as exc:
            report.port_closed = None
            report.errors.append(f"could not verify port closed: {exc}")

    def _teardown_relay(self, report: TeardownReport) -> None:
        if not self.config.relay_open_command:
            return
        result = run_relay_command(
            self.config.relay_open_command,
            "open",
            runner=self._runner,
            timeout=10.0,
        )
        report.relay = result
        self._record_relay("open", result)
        if not result.ok:
            report.errors.append(
                "bench relay open failed during teardown: "
                f"{result.error or result.stderr}"
            )

    def _teardown_artifacts(
        self,
        report: TeardownReport,
        *,
        test_outcome: str | None,
        test_error: str | None,
    ) -> None:
        if self.config.fetch_serial_log:
            try:
                serial_log = self.client.fetch_serial_log()
                if serial_log is not None:
                    self._serial_log = serial_log
                    report.serial_log_bytes = len(serial_log)
                else:
                    report.notes.append("serial.log not available on the server")
            except Exception as exc:
                report.notes.append(f"serial.log fetch failed: {exc}")
        try:
            report.artifact_paths = self.save_artifacts(
                report, test_outcome=test_outcome, test_error=test_error
            )
        except Exception as exc:
            report.errors.append(f"could not save artifacts: {exc}")

    def save_artifacts(
        self,
        report: TeardownReport,
        *,
        test_outcome: str | None = None,
        test_error: str | None = None,
    ) -> dict[str, str]:
        directory = self.artifact_dir
        directory.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.test_name).strip("_")
        if not safe_name:
            safe_name = "bench"
        trace_path = directory / f"trace-{safe_name}.jsonl"
        with trace_path.open("w", encoding="utf-8", newline="\n") as handle:
            for event in self.trace:
                handle.write(json.dumps(event, sort_keys=True) + "\n")
        paths = {"trace": str(trace_path)}
        if self._serial_log is not None:
            serial_path = directory / f"serial-{safe_name}.log"
            serial_path.write_bytes(self._serial_log)
            paths["serial_log"] = str(serial_path)
        summary_path = directory / f"summary-{safe_name}.json"
        summary = {
            "test": self.test_name,
            "outcome": test_outcome,
            "error": test_error,
            "bench": self.config.bench_name,
            "url": self.config.url,
            "firmware_family": self.config.firmware_family,
            "started_at": self.test_started_at,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "request_count": len(self.trace),
            "teardown": report.to_dict(),
        }
        summary_path.write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        paths["summary"] = str(summary_path)
        return paths
