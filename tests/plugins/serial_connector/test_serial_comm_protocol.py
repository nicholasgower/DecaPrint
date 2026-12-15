"""Protocol loop tests for :class:`MachineCom`.

The existing tests cover the pure line parsers and the error classifier. This
module drives a real ``MachineCom`` against :class:`FakeSerial`, so the monitor
thread, the send loop, the handshake and the print streaming are exercised
together. Replies are generated from the bytes the connector writes, the same
way a firmware would answer.
"""

from __future__ import annotations

import copy
import os
import re
import threading
import time

import pytest
import serial as pyserial
from _fakes.events import RecordingEventManager
from _fakes.plugins import RecordingPluginManager
from _fakes.serial import FakeSerial

import octoprint.plugins.serial_connector.serial_comm as comm
from octoprint.plugins.serial_connector.config_schema import SerialConfig

STATE = comm.MachineCom

DEFAULT_FIRMWARE = (
    "FIRMWARE_NAME:Marlin 2.1.2 (test build) "
    "SOURCE_CODE_URL:https://example.invalid "
    "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Test "
    "EXTRUDER_COUNT:1 UUID:00000000-0000-0000-0000-000000000000"
)

DEFAULT_CAPABILITIES = [
    "Cap:AUTOREPORT_TEMP:1",
    "Cap:AUTOREPORT_SD_STATUS:1",
    "Cap:AUTOREPORT_POS:1",
    "Cap:EMERGENCY_PARSER:1",
    "Cap:CHAMBER_TEMPERATURE:1",
    "Cap:EXTENDED_M20:1",
    "Cap:LFN_WRITE:1",
]

DEFAULT_POSITION = "X:10.00 Y:20.00 Z:5.00 E:1.50"
# a machine without an extruder, e.g. a CNC mill, reports only X/Y/Z (see #68)
POSITION_WITHOUT_E = "X:10.00 Y:20.00 Z:5.00"

REPETIER_FIRMWARE = (
    "FIRMWARE_NAME:Repetier_0.92.9 "
    "SOURCE_CODE_URL:https://example.invalid "
    "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Test "
    "EXTRUDER_COUNT:1 UUID:00000000-0000-0000-0000-000000000000"
)

NUMBERED = re.compile(r"^N(?P<number>\d+) (?P<command>.*)\*(?P<checksum>\d+)$")


# ---------------------------------------------------------------------------
# settings double
# ---------------------------------------------------------------------------


def _deep_merge(base: dict, overrides: dict | None) -> dict:
    if not overrides:
        return base
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


class FakeSerialSettings:
    """The ``settings`` surface ``MachineCom`` touches, backed by the schema.

    Defaults come from :class:`SerialConfig`, so a test only overrides what it
    cares about. The global tree has to be supplied separately because the
    connector reads ``feature.sdSupport``, ``controls`` and the pause triggers
    from the application wide config.
    """

    def __init__(self, config: dict | None = None, globals_: dict | None = None):
        base = SerialConfig().model_dump(mode="json")
        self._config = _deep_merge(base, config)
        self._globals = copy.deepcopy(globals_ or {})

    @staticmethod
    def _walk(tree, path, default):
        node = tree
        for part in path:
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return copy.deepcopy(node)

    def _get(self, tree, path, default, converter):
        value = self._walk(tree, path, default)
        if value is None:
            return default
        if converter is None:
            return value
        try:
            return converter(value)
        except (TypeError, ValueError):
            return default

    def get(self, path, default=None, **kwargs):
        return self._get(self._config, path, default, None)

    def get_int(self, path, default=0, **kwargs):
        return self._get(self._config, path, default, int)

    def get_float(self, path, default=0.0, **kwargs):
        return self._get(self._config, path, default, float)

    def get_boolean(self, path, default=False, **kwargs):
        return self._get(self._config, path, default, bool)

    def global_get(self, path, default=None, **kwargs):
        return self._get(self._globals, path, default, None)

    def global_get_boolean(self, path, default=False, **kwargs):
        return self._get(self._globals, path, default, bool)

    def loadScript(self, *args, **kwargs):
        return None


# ---------------------------------------------------------------------------
# callback double
# ---------------------------------------------------------------------------


class RecordingCallback(comm.MachineComPrintCallback):
    """Records what the connector reports and offers event based waits."""

    def __init__(self):
        self.states: list[int] = []
        self.state_event = threading.Event()

        self.messages: list[str] = []
        self.message_event = threading.Event()
        self.temperatures: list[tuple] = []
        self.temperature_event = threading.Event()

        self.errors: list[dict] = []
        self.error_event = threading.Event()

        self.progress = 0
        self.progress_event = threading.Event()

        self.print_job_started = threading.Event()
        self.print_job_done = threading.Event()
        self.print_job_paused = threading.Event()
        self.print_job_resumed = threading.Event()
        self.print_job_cancelled = threading.Event()

        self.file_selected: list[dict] = []
        self.file_selected_event = threading.Event()

        self.sd_files: list[list] = []
        self.sd_files_event = threading.Event()
        self.sd_state: list[bool] = []
        self.sd_state_event = threading.Event()

        self.transfer_started: list[dict] = []
        self.transfer_started_event = threading.Event()
        self.transfer_done: list[dict] = []
        self.transfer_done_event = threading.Event()
        self.transfer_failed: list[dict] = []
        self.transfer_failed_event = threading.Event()

        self.firmware_info: list[tuple] = []
        self.firmware_event = threading.Event()

        self.force_disconnect = threading.Event()

    @staticmethod
    def _wait(predicate, event, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if predicate():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            event.wait(min(0.05, remaining))
            event.clear()

    def wait_for_state(self, state, timeout=5):
        return self._wait(lambda: state in self.states, self.state_event, timeout)

    def wait_for_temperature(self, timeout=5):
        return self._wait(
            lambda: bool(self.temperatures), self.temperature_event, timeout
        )

    def wait_for_error(self, timeout=5):
        return self._wait(lambda: bool(self.errors), self.error_event, timeout)

    # -- MachineComPrintCallback ------------------------------------------

    def on_comm_state_change(self, state):
        self.states.append(state)
        self.state_event.set()

    def on_comm_message(self, message):
        self.messages.append(message)
        self.message_event.set()

    def on_comm_temperature_update(self, temp, bedTemp, chamberTemp, customTemp):
        self.temperatures.append((temp, bedTemp, chamberTemp, customTemp))
        self.temperature_event.set()

    def on_comm_error(self, error, reason, consequence=None, faq=None, logs=None):
        self.errors.append(
            {
                "error": error,
                "reason": reason,
                "consequence": consequence,
                "faq": faq,
                "logs": logs,
            }
        )
        self.error_event.set()

    def on_comm_progress(self):
        self.progress += 1
        self.progress_event.set()

    def on_comm_print_job_started(self, suppress_script=False, user=None):
        self.print_job_started.set()

    def on_comm_print_job_done(self, suppress_script=False):
        self.print_job_done.set()

    def on_comm_print_job_paused(self, suppress_script=False, user=None):
        self.print_job_paused.set()

    def on_comm_print_job_resumed(self, suppress_script=False, user=None):
        self.print_job_resumed.set()

    def on_comm_print_job_cancelled(self, suppress_script=False, user=None):
        self.print_job_cancelled.set()

    def on_comm_file_selected(self, filename, filesize, sd, user=None, data=None):
        self.file_selected.append({"filename": filename, "filesize": filesize, "sd": sd})
        self.file_selected_event.set()

    def on_comm_sd_files(self, files):
        self.sd_files.append(list(files))
        self.sd_files_event.set()

    def on_comm_sd_state_change(self, sdReady):
        self.sd_state.append(sdReady)
        self.sd_state_event.set()

    def on_comm_file_transfer_started(
        self, local_filename, remote_filename, filesize, user=None
    ):
        self.transfer_started.append(
            {
                "local": local_filename,
                "remote": remote_filename,
                "filesize": filesize,
            }
        )
        self.transfer_started_event.set()

    def on_comm_file_transfer_done(self, local_filename, remote_filename, elapsed):
        self.transfer_done.append(
            {"local": local_filename, "remote": remote_filename, "elapsed": elapsed}
        )
        self.transfer_done_event.set()

    def on_comm_file_transfer_failed(self, local_filename, remote_filename, elapsed):
        self.transfer_failed.append(
            {"local": local_filename, "remote": remote_filename, "elapsed": elapsed}
        )
        self.transfer_failed_event.set()

    def on_comm_firmware_info(self, firmware_name, firmware_data):
        self.firmware_info.append((firmware_name, dict(firmware_data)))
        self.firmware_event.set()

    def on_comm_force_disconnect(self):
        self.force_disconnect.set()


# ---------------------------------------------------------------------------
# firmware emulation
# ---------------------------------------------------------------------------


def _decode(data: bytes) -> str:
    return data.decode("ascii", errors="replace").strip()


def _strip_protocol(command: str) -> str:
    command = re.sub(r"^N\d+\s*", "", command)
    return re.sub(r"\*\d+$", "", command).strip()


class FirmwareResponder:
    """Answers commands on the fake transport like a printer firmware would."""

    def __init__(
        self,
        serial: FakeSerial,
        firmware: str = DEFAULT_FIRMWARE,
        capabilities=None,
        sd_files=None,
        position: str = DEFAULT_POSITION,
    ):
        self.serial = serial
        self.firmware = firmware
        self.capabilities = list(capabilities or [])
        self.sd_files = list(sd_files or [])
        self.position = position

        self.auto_ok = True
        self.hold_prefixes: set[str] = set()
        self.commands: list[str] = []
        self.write_event = threading.Event()

        serial.on_write = self._on_write

    def hold(self, *prefixes):
        self.hold_prefixes.update(prefixes)

    def release(self):
        self.hold_prefixes.clear()

    def _on_write(self, serial, data):
        text = _decode(data)
        if not text:
            return

        self.commands.append(text)
        self.write_event.set()

        if not self.auto_ok:
            return

        body = _strip_protocol(text)
        if any(body.startswith(prefix) for prefix in self.hold_prefixes):
            return

        handler = self._handlers.get(body.split(" ", 1)[0])
        if handler is not None and handler(self, body):
            return

        serial.feed("ok\n")

    def _handle_m115(self, body):
        self.serial.feed_lines(self.firmware)
        for capability in self.capabilities:
            self.serial.feed_lines(capability)
        self.serial.feed_lines("ok")
        # A plain "ok" is consumed before the capability report handling, so a
        # trailing line is needed to close the report (and send firmware info).
        self.serial.feed_lines("echo:Last Updated: test")
        return True

    def _handle_m114(self, body):
        self.serial.feed_lines(self.position)
        self.serial.feed_lines("ok")
        return True

    def _handle_m20(self, body):
        self.serial.feed_lines("Begin file list")
        for entry in self.sd_files:
            self.serial.feed_lines(entry)
        self.serial.feed_lines("End file list")
        self.serial.feed_lines("ok")
        return True

    def _handle_m21(self, body):
        self.serial.feed_lines("SD card ok")
        self.serial.feed_lines("ok")
        return True

    def _handle_m23(self, body):
        name = body[4:].strip()
        size = 0
        for entry in self.sd_files:
            parts = entry.split()
            if parts and parts[0].lower() == name.lower():
                size = int(parts[1])
                break
        self.serial.feed_lines(f"File opened: {name} Size: {size}")
        self.serial.feed_lines("File selected")
        self.serial.feed_lines("ok")
        return True

    def _handle_m28(self, body):
        self.serial.feed_lines(f"Writing to file: {body[4:].strip()}")
        self.serial.feed_lines("ok")
        return True

    def _handle_m30(self, body):
        self.serial.feed_lines(f"File deleted: {body[4:].strip()}")
        self.serial.feed_lines("ok")
        return True

    _handlers = {
        "M115": _handle_m115,
        "M114": _handle_m114,
        "M20": _handle_m20,
        "M21": _handle_m21,
        "M23": _handle_m23,
        "M28": _handle_m28,
        "M30": _handle_m30,
    }


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------


def default_profile(extruders: int = 1, shared_nozzle: bool = False) -> dict:
    return {
        "extruder": {
            "count": extruders,
            "sharedNozzle": shared_nozzle,
            "offsets": [(0.0, 0.0)] * extruders,
        },
        "heatedBed": True,
        "heatedChamber": False,
        "volume": {
            "width": 200.0,
            "depth": 200.0,
            "height": 200.0,
            "formFactor": "rectangular",
            "origin": "lowerleft",
            "custom_box": False,
        },
    }


class MachineComHarness:
    def __init__(
        self,
        config: dict | None = None,
        globals_: dict | None = None,
        profile: dict | None = None,
        firmware: str = DEFAULT_FIRMWARE,
        capabilities=None,
        sd_files=None,
        position=None,
        serial=None,
    ):
        self.serial = serial if serial is not None else FakeSerial()
        self.callback = RecordingCallback()
        self.settings = FakeSerialSettings(config=config, globals_=globals_)
        self.plugin_manager = RecordingPluginManager()

        self.comm = comm.MachineCom(
            "_default",
            callback=self.callback,
            settings=self.settings,
            plugin_manager=self.plugin_manager,
        )
        self.comm._printer_profile = profile or default_profile()
        self.comm._port = "FAKE"
        self.comm._baudrate = 115200
        self.comm._open_serial = self._open_serial

        self.responder = (
            None
            if serial is not None
            else FirmwareResponder(
                self.serial,
                firmware=firmware,
                capabilities=capabilities
                if capabilities is not None
                else DEFAULT_CAPABILITIES,
                sd_files=sd_files,
                position=DEFAULT_POSITION if position is None else position,
            )
        )

    def _open_serial(self, port, baudrate, *args, **kwargs):
        self.serial.port = port
        self.serial.baudrate = baudrate
        self.serial.reset_input_buffer()
        self.comm._serial = self.serial
        return True

    def start(self):
        self.comm.start()
        return self

    def close(self):
        try:
            self.comm.close(wait=False)
        except Exception:
            pass
        for thread in (self.comm.monitoring_thread, self.comm.sending_thread):
            try:
                thread.join(2)
            except RuntimeError:
                # never started
                pass
        self.serial.on_write = None

    @property
    def written(self) -> list[str]:
        return [_decode(line) for line in self.serial.written]

    def wait_for_write(self, predicate, timeout=5):
        return self.callback._wait(
            lambda: any(predicate(line) for line in self.written),
            self.responder.write_event,
            timeout,
        )

    def wait_for_written(self, expected, timeout=5):
        return self.wait_for_write(lambda line: line == expected, timeout)

    def wait_for_firmware(self, timeout=5):
        return self.callback._wait(
            lambda: bool(self.callback.firmware_info),
            self.callback.firmware_event,
            timeout,
        )

    def wait_for_current_state(self, state, timeout=5):
        return self.callback._wait(
            lambda: self.comm.getState() == state,
            self.callback.state_event,
            timeout,
        )


@pytest.fixture
def machine_factory(monkeypatch):
    events = RecordingEventManager()
    monkeypatch.setattr(comm, "eventManager", lambda: events)

    # The real helper asks the process wide plugin manager for the extension
    # tree. These tests are about the protocol loop, so use a small stand-in
    # that knows the machinecode extensions.
    def valid_file_type(filename, type=None, **kwargs):
        if not filename:
            return False
        _, extension = os.path.splitext(filename)
        return extension.lower() in {".g", ".gco", ".gcode"}

    monkeypatch.setattr(comm, "valid_file_type", valid_file_type)

    created: list[MachineComHarness] = []

    def factory(**kwargs) -> MachineComHarness:
        harness = MachineComHarness(**kwargs)
        harness.events = events
        created.append(harness)
        return harness

    yield factory

    for harness in reversed(created):
        harness.close()


def write_gcode(tmp_path, lines, name="print.gcode"):
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def connect(harness: MachineComHarness):
    harness.start()
    assert harness.callback.wait_for_state(STATE.STATE_OPERATIONAL)
    assert harness.wait_for_firmware()
    return harness


# ---------------------------------------------------------------------------
# 1. connect handshake, M110/M115, state transitions, firmware detection
# ---------------------------------------------------------------------------


def test_connect_handshake_reaches_operational(machine_factory):
    machine = machine_factory()
    machine.start()

    assert machine.callback.wait_for_state(STATE.STATE_OPERATIONAL)
    assert machine.wait_for_firmware()

    # no autodetection was needed: open serial, connecting, operational
    assert machine.callback.states[:3] == [
        STATE.STATE_OPEN_SERIAL,
        STATE.STATE_CONNECTING,
        STATE.STATE_OPERATIONAL,
    ]

    written = machine.written
    # the hello command is sent with a checksum, M110 resets the line counter
    assert "N0 M110 N0*125" in written
    assert any(re.fullmatch(r"N\d+ M115\*\d+", line) for line in written)

    name, data = machine.callback.firmware_info[0]
    assert name.startswith("Marlin")
    assert data["FIRMWARE_NAME"].startswith("Marlin")
    assert data["Cap:AUTOREPORT_TEMP"] == "1"
    assert data["Cap:EMERGENCY_PARSER"] == "1"

    # AUTOREPORT_TEMP was reported, so the interval was configured
    assert machine.wait_for_written("M155 S2")
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_firmware_detection_marlin_sends_unchecksummed_when_idle(machine_factory):
    machine = machine_factory()
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_written("G1 X1")


def test_firmware_detection_repetier_enables_checksums(machine_factory):
    machine = machine_factory(firmware=REPETIER_FIRMWARE)
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(
        lambda line: re.fullmatch(r"N\d+ G1 X1\*\d+", line) is not None
    )


# ---------------------------------------------------------------------------
# 2. short print: streaming, acknowledgements, progress, finish
# ---------------------------------------------------------------------------


def test_short_print_streams_and_finishes(machine_factory, tmp_path):
    machine = machine_factory()
    connect(machine)

    path = write_gcode(
        tmp_path,
        ["G1 X10 Y10", "G1 X20 Y20", "M104 S200", "G1 X0 Y0"],
    )
    machine.comm.selectFile(str(path), False)
    assert machine.callback.file_selected_event.wait(2)

    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.callback.print_job_started.wait(2)

    assert machine.callback.print_job_done.wait(5)
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M400")
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)

    written = machine.written
    # line numbers and checksums while printing
    assert any(
        re.fullmatch(r"N\d+ G1 X10 Y10\*\d+", line) is not None for line in written
    )
    assert any(re.fullmatch(r"N\d+ M104 S200\*\d+", line) is not None for line in written)
    # the file ended with M400 and the job was reported complete
    assert any(_strip_protocol(line) == "M400" for line in written)
    assert machine.callback.progress >= 4
    assert machine.comm.getPrintProgress() == 1.0


def test_print_progress_source_tracks_m73(machine_factory, tmp_path):
    machine = machine_factory()
    path = write_gcode(tmp_path, ["G1 X10"])
    comm_instance = machine.comm

    assert comm_instance.getPrintProgressSource() is None

    # a current file without a source accessor does not claim one
    comm_instance._currentFile = object()
    assert comm_instance.getPrintProgressSource() is None

    comm_instance._currentFile = comm.PrintingGcodeFileInformation(str(path))
    assert comm_instance.getPrintProgressSource() == "file"

    comm_instance._currentFile.fromM73(progress=0.5, time_left=600)
    assert comm_instance.getPrintProgressSource() == "printer"
    assert comm_instance.getPrintProgress() == 0.5

    comm_instance._currentFile = comm.PrintingSdFileInformation("sd.gcode", 1000)
    assert comm_instance.getPrintProgressSource() == "file"


def test_print_applies_temperature_offsets(machine_factory, tmp_path):
    machine = machine_factory()
    connect(machine)
    machine.comm.setTemperatureOffset({"tool0": 10, "bed": 5})

    path = write_gcode(tmp_path, ["M104 S200", "M140 S60"])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()

    assert machine.callback.print_job_done.wait(5)
    written = machine.written
    assert any(_strip_protocol(line) == "M104 S210.000000" for line in written)
    assert any(_strip_protocol(line) == "M140 S65.000000" for line in written)


# ---------------------------------------------------------------------------
# 3. flow control and resends
# ---------------------------------------------------------------------------


CHECKSUM_CONFIG = {"sendChecksum": "always", "supportResendsWithoutOk": "always"}


def _line_number_for(machine, command):
    for line in machine.written:
        match = NUMBERED.match(line)
        if match and match.group("command") == command:
            return int(match.group("number"))
    raise AssertionError(f"{command!r} was never sent with a line number")


def _count_command(machine, number, command):
    pattern = re.compile(rf"^N{number} {re.escape(command)}\*\d+$")
    return sum(1 for line in machine.written if pattern.match(line))


def test_resend_request_resent_lines(machine_factory):
    machine = machine_factory(config=CHECKSUM_CONFIG)
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    machine.comm.sendCommand("G1 X2")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "G1 X2")

    number = _line_number_for(machine, "G1 X1")
    assert _count_command(machine, number, "G1 X1") == 1

    machine.serial.feed_lines(f"Resend: {number}")
    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )

    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_checksum_mismatch_then_resend(machine_factory):
    machine = machine_factory(config=CHECKSUM_CONFIG)
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    machine.serial.feed_lines("Error: checksum mismatch")
    machine.serial.feed_lines(f"Resend: {number}")

    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_line_number_mismatch_then_resend(machine_factory):
    machine = machine_factory(config=CHECKSUM_CONFIG)
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    machine.serial.feed_lines(
        "Error: Line Number is not Last Line Number+1, Last Line: 0"
    )
    machine.serial.feed_lines(f"Resend: {number}")

    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_missing_line_number_triggers_ok(machine_factory):
    machine = machine_factory(config={"sendChecksum": "always"})
    connect(machine)

    # hold file commands so the second one has to wait for a clear
    machine.responder.hold("G1")
    machine.comm.sendCommand("G1 X1")
    machine.comm.sendCommand("G1 X2")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    assert not any("G1 X2" in line for line in machine.written)

    machine.serial.feed_lines("Error: No Line Number with checksum, Last Line: 0")
    assert machine.wait_for_write(lambda line: "G1 X2" in line)
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_duplicate_ok_does_not_send_anything(machine_factory):
    machine = machine_factory()
    connect(machine)

    # let the handshake's queue drain (the capability report enqueues a few
    # configuration commands that are released one per ok)
    assert machine.wait_for_written("M154 S5")
    machine.responder.write_event.clear()
    machine.responder.write_event.wait(0.3)

    before = len(machine.serial.written)
    machine.serial.feed_lines("ok", "ok")
    machine.responder.write_event.clear()
    machine.responder.write_event.wait(0.3)

    assert len(machine.serial.written) == before
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_unknown_command_is_ignored(machine_factory):
    machine = machine_factory()
    connect(machine)

    machine.serial.feed_lines('Error: Unknown command: "M42"')
    assert machine.callback._wait(
        lambda: any(
            "Unknown command" in message for message in machine.callback.messages
        ),
        machine.callback.message_event,
        2,
    )

    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_resend_with_unparsable_line_is_ignored(machine_factory):
    machine = machine_factory(config=CHECKSUM_CONFIG)
    connect(machine)

    machine.serial.feed_lines("Resend: not-a-number")
    assert machine.callback._wait(
        lambda: machine.comm.received_resends == 1,
        machine.responder.write_event,
        2,
    )

    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_garbled_checksum_mismatch_then_resend(machine_factory):
    """The first captured sequence from upstream #5119 recovers instead of cancelling."""
    machine = machine_factory(config=CHECKSUM_CONFIG)
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    machine.serial.feed_lines(f"Error:c:ecksum mismatch, Last Line: {number - 1}")
    machine.serial.feed_lines(f"Resend: {number}")

    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []
    # the resend we acted on reset the malformed line budget
    assert machine.comm._malformed_lines == 0


def test_garbled_resend_number_is_ignored(machine_factory):
    """The second captured sequence: a lost digit must not cancel or resend a wrong line."""
    machine = machine_factory(config={"sendChecksum": "always", "lastLineBufferSize": 1})
    connect(machine)

    for index in range(6):
        machine.comm.sendCommand(f"M117 {index}")
    assert machine.wait_for_write(lambda line: "M117 5" in line)
    number = _line_number_for(machine, "M117 5")

    machine.serial.feed_lines(f"Error:checksum mismatch, Last Line: {number - 1}")
    machine.serial.feed_lines("Resend: 5 553")

    assert machine.callback._wait(
        lambda: machine.comm._malformed_lines == 1,
        machine.responder.write_event,
        2,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []
    # nothing was resent, in particular not one of the digits of the request
    assert _count_command(machine, number, "M117 5") == 1


def test_garbled_resend_requests_beyond_tolerance_error(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "lastLineBufferSize": 1,
            "maxMalformedLines": 1,
        }
    )
    connect(machine)

    for index in range(6):
        machine.comm.sendCommand(f"M117 {index}")
    assert machine.wait_for_write(lambda line: "M117 5" in line)

    # two unusable requests in a row, without an ok in between
    machine.serial.feed_lines("Resend: 5 553", "Resend: 5 553")

    assert machine.callback.error_event.wait(5)
    assert machine.comm.getState() == STATE.STATE_CLOSED_WITH_ERROR
    assert machine.callback.errors


def test_printing_survives_garbled_checksum_error(machine_factory, tmp_path):
    machine = machine_factory(config={"sendChecksum": "always"})
    connect(machine)

    path = write_gcode(tmp_path, [f"G1 X{index}" for index in range(1, 501)] + ["M400"])
    machine.comm.selectFile(str(path), False)
    assert machine.callback.file_selected_event.wait(2)

    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)

    progress_before = machine.callback.progress
    machine.serial.feed_lines("Error:c:ecksum mismatch, Last Line: 0")

    # the print keeps streaming instead of being cancelled
    assert machine.callback._wait(
        lambda: machine.callback.progress > progress_before + 10,
        machine.callback.progress_event,
        10,
    )
    assert not machine.callback.print_job_cancelled.is_set()
    assert machine.callback.errors == []
    assert machine.comm.getState() == STATE.STATE_PRINTING

    machine.comm.cancelPrint()
    assert machine.callback.print_job_cancelled.wait(5)


def test_unknown_error_still_stops_the_job(machine_factory):
    machine = machine_factory()
    connect(machine)

    machine.serial.feed_lines("Error: Printer on fire")

    assert machine.callback.error_event.wait(2)
    assert machine.comm.getState() == STATE.STATE_CLOSED_WITH_ERROR


# ---------------------------------------------------------------------------
# 4. timeouts
# ---------------------------------------------------------------------------


TIMEOUT_CONFIG = {
    "timeout": {
        "communication": 0.1,
        "temperature": 0.01,
        "temperatureTargetSet": 0.01,
        "temperatureAutoreport": 0.01,
    },
    "maxCommunicationTimeouts": {"idle": 1, "printing": 1, "long": 1},
    "externalHeatupDetection": False,
}


def test_idle_timeout_reports_error_and_closes(machine_factory):
    machine = machine_factory(config=TIMEOUT_CONFIG)
    connect(machine)

    machine.responder.auto_ok = False
    assert machine.wait_for_current_state(STATE.STATE_CLOSED_WITH_ERROR, timeout=6)
    assert "consecutive" in machine.comm.getErrorString().lower()
    assert any(
        payload and payload.get("reason") == "timeout"
        for name, payload in machine.events.fired
        if name == comm.Events.ERROR
    )


def test_printing_timeout_tickles_then_errors(machine_factory, tmp_path):
    machine = machine_factory(config=TIMEOUT_CONFIG)
    connect(machine)
    machine.responder.hold("G1")

    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(50)])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_write(lambda line: "G1 X0" in line)
    machine.responder.auto_ok = False

    # no more ok lines from here on, the printing timeout path has to act
    assert machine.wait_for_current_state(STATE.STATE_CLOSED_WITH_ERROR, timeout=6)
    assert "consecutive" in machine.comm.getErrorString().lower()
    assert any(
        payload and payload.get("reason") == "timeout"
        for name, payload in machine.events.fired
        if name == comm.Events.ERROR
    )
    # the first timeout tickles the printer with an M105 before giving up
    assert any(_strip_protocol(line) == "M105" for line in machine.written)


# ---------------------------------------------------------------------------
# 5. temperature reporting
# ---------------------------------------------------------------------------


def test_temperature_parsing_multi_extruder(machine_factory):
    machine = machine_factory(profile=default_profile(extruders=2, shared_nozzle=False))
    connect(machine)

    machine.serial.feed_lines("T0:200.0 /200.0 T1:210.0 /215.0 B:60.0 /60.0")
    assert machine.callback.wait_for_temperature()

    tools = machine.comm.getTemp()
    assert tools[0] == (200.0, 200.0)
    assert tools[1] == (210.0, 215.0)
    assert machine.comm.getBedTemp() == (60.0, 60.0)

    # switching tools makes a bare "T:" report belong to T1
    machine.comm.sendCommand("T1")
    assert machine.wait_for_written("T1")
    machine.callback._wait(
        lambda: machine.comm.getCurrentTool() == 1,
        machine.callback.state_event,
        2,
    )

    machine.serial.feed_lines("T:206.0 /210.0 B:61.0 /60.0")
    assert machine.callback._wait(
        lambda: machine.comm.getTemp().get(1, (None, None))[0] == 206.0,
        machine.callback.temperature_event,
        2,
    )
    assert machine.comm.getTemp()[0] == (200.0, 200.0)


def test_temperature_chamber_and_custom_entries(machine_factory):
    machine = machine_factory()
    connect(machine)

    machine.serial.feed_lines("T:200.0 C:31.0 /30.0 A:25.0 /0")
    assert machine.callback.wait_for_temperature()

    assert machine.comm.last_temperature.chamber == (31.0, 30.0)
    assert machine.comm.last_temperature.custom["A"] == (25.0, 0.0)


# ---------------------------------------------------------------------------
# 6. pause/resume action commands
# ---------------------------------------------------------------------------


def test_action_pause_and_resume(machine_factory, tmp_path):
    machine = machine_factory(config={"timeout": {"temperature": 60.0}})
    connect(machine)
    # hold the commands whose acknowledgements drive the pause sequence so the
    # test can release them in order instead of racing the monitor thread
    machine.responder.hold("G1", "M400", "M114")

    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(50)])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_write(lambda line: "G1 X0" in line)

    # the printer asks us to pause; the pending G1 still needs its ok before
    # the pause preparation commands can go out
    machine.serial.feed_lines("// action:pause")
    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    machine.serial.feed("ok")

    # M400 is sent, once acknowledged the connector asks for the position. The
    # monitor can consume the ack before the send loop ran its on_sent hook, so
    # retry until the follow-up command actually appears.
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M400")
    for _ in range(3):
        machine.serial.feed("ok")
        if machine.wait_for_write(
            lambda line: _strip_protocol(line) == "M114", timeout=0.5
        ):
            break
    else:
        pytest.fail("M114 was never requested after M400")

    machine.serial.feed_lines(DEFAULT_POSITION)
    machine.serial.feed("ok")
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)
    assert machine.comm.isPaused()

    machine.serial.feed_lines("// action:resume")
    assert machine.callback.print_job_resumed.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PRINTING)
    assert machine.comm.isPrinting()


def test_action_pause_without_e_axis_logs_the_position(machine_factory, tmp_path):
    machine = machine_factory(
        position=POSITION_WITHOUT_E,
        config={"timeout": {"temperature": 60.0}},
    )
    connect(machine)
    machine.responder.hold("G1", "M400", "M114")

    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(50)])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_write(lambda line: "G1 X0" in line)

    machine.serial.feed_lines("// action:pause")
    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    machine.serial.feed("ok")

    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M400")
    for _ in range(3):
        machine.serial.feed("ok")
        if machine.wait_for_write(
            lambda line: _strip_protocol(line) == "M114", timeout=0.5
        ):
            break
    else:
        pytest.fail("M114 was never requested after M400")

    machine.serial.feed_lines(POSITION_WITHOUT_E)
    machine.serial.feed("ok")
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)
    assert machine.comm.pause_position.valid
    assert machine.comm.pause_position.x == 10.0
    assert machine.comm.pause_position.z == 5.0
    assert machine.comm.pause_position.e is None
    assert not hasattr(machine.comm.pause_position, "e0")


# ---------------------------------------------------------------------------
# 7. SD card file handling
# ---------------------------------------------------------------------------


SD_GLOBALS = {"feature": {"sdSupport": True}}
SD_FILES = ["TEST.GCO 1024", "OTHER.GCO 2048 0x5F5E1000"]


def test_sd_file_listing_and_delete(machine_factory):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
        sd_files=SD_FILES,
    )
    connect(machine)
    assert machine.callback.sd_files_event.wait(5)

    files = {entry[0]: entry for entry in machine.comm.getSdFiles()}
    assert files["TEST.GCO"][1] == 1024
    assert files["OTHER.GCO"][1] == 2048
    assert files["OTHER.GCO"][2] == "OTHER.GCO"  # long name falls back to name
    assert files["OTHER.GCO"][3] is not None  # timestamp was parsed
    assert any(_strip_protocol(line).startswith("M20") for line in machine.written)

    machine.comm.selectFile("TEST.GCO", True)
    assert machine.callback.file_selected_event.wait(2)
    selected = machine.callback.file_selected[-1]
    assert selected["filename"] == "TEST.GCO"
    assert selected["sd"] is True
    assert machine.comm.isSdFileSelected()

    machine.comm.deleteSdFile("TEST.GCO")
    assert machine.wait_for_written("M30 test.gco")


def test_sd_file_list_skips_dot_files(machine_factory):
    """A plain M20 listing hides dot-files and dot-directories, nothing else."""
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
        sd_files=[".bootup.gco", ".git", "part.v2.gcode", "VISIBLE.GCO"],
    )
    connect(machine)
    assert machine.callback.sd_files_event.wait(5)

    names = [entry[0] for entry in machine.comm.getSdFiles()]
    # only the leading dot hides an entry: a dot inside the name stays visible
    assert names == ["part.v2.gcode", "VISIBLE.GCO"]


def test_sd_extended_file_list_skips_dot_entries(machine_factory):
    """The extended M20 form keeps its metadata and still filters dot entries.

    Firmwares list directories as ordinary lines, so the filter runs before the
    machinecode check and covers a directory whose name ends in such an
    extension as well.
    """
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
        sd_files=[
            ".bootup.gco 512 0x5F5E1000 .bootup",
            ".git 0 0x5F5E1000 .git",
            ".cache.gcode 0 0x5F5E1000 .cache.gcode",
            "part.v2.gcode 2048 0x5F5E1000 part.v2",
            "VISIBLE.GCO 1024 0x5F5E1000 Visible print",
        ],
    )
    connect(machine)
    assert machine.callback.sd_files_event.wait(5)

    files = {entry[0]: entry for entry in machine.comm.getSdFiles()}
    assert list(files) == ["part.v2.gcode", "VISIBLE.GCO"]
    assert files["part.v2.gcode"][1] == 2048
    assert files["part.v2.gcode"][2] == "part.v2"
    assert files["VISIBLE.GCO"][1] == 1024
    assert files["VISIBLE.GCO"][2] == "Visible print"
    assert files["VISIBLE.GCO"][3] is not None  # timestamp was parsed

    # the filter only trims the listing: selecting by path still reaches the printer
    machine.comm.selectFile(".bootup.gco", True)
    assert machine.callback.file_selected_event.wait(2)
    assert machine.callback.file_selected[-1]["filename"] == ".bootup.gco"
    assert ".bootup.gco" not in {entry[0] for entry in machine.comm.getSdFiles()}


def test_sd_file_upload(machine_factory, tmp_path):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
        sd_files=SD_FILES,
    )
    connect(machine)

    path = write_gcode(tmp_path, ["G1 X1", "G1 X2"], name="upload.gcode")
    remote = machine.comm.startFileTransfer(str(path), "upload.gcode")
    assert remote == "upload.gcode"
    assert machine.callback.transfer_started_event.wait(5)
    assert machine.callback.transfer_done_event.wait(5)

    written = machine.written
    assert any(_strip_protocol(line) == "M28 upload.gcode" for line in written)
    assert any(_strip_protocol(line) == "M29" for line in written)
    assert any(_strip_protocol(line) == "G1 X1" for line in written)
    assert any(_strip_protocol(line) == "G1 X2" for line in written)

    done = machine.callback.transfer_done[-1]
    assert done["remote"] == "upload.gcode"
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


# ---------------------------------------------------------------------------
# 8. emergency stop, disconnect, reconnect
# ---------------------------------------------------------------------------


def test_emergency_stop_sends_m112_and_shuts_heaters_off(machine_factory):
    machine = machine_factory()
    connect(machine)

    machine.comm.sendCommand("M112")

    written = machine.written
    assert "M112" in written
    assert any(re.fullmatch(r"N\d+ M112\*\d+", line) for line in written)
    assert any(_strip_protocol(line) == "M104 T0 S0" for line in written)
    assert any(_strip_protocol(line) == "M140 S0" for line in written)
    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR)
    assert "EStop" in machine.events.names() or "E_STOP" in machine.events.names()


def test_action_disconnect_invokes_callback(machine_factory):
    machine = machine_factory()
    connect(machine)

    machine.serial.feed_lines("// action:disconnect")
    assert machine.callback.force_disconnect.wait(2)

    # the action itself only asks the printer interface to disconnect
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL

    machine.comm.close(wait=False)
    assert machine.callback.wait_for_state(STATE.STATE_CLOSED)


def test_reconnect_after_close(machine_factory):
    first = machine_factory()
    connect(first)
    first.comm.close(wait=False)
    assert first.callback.wait_for_state(STATE.STATE_CLOSED)

    second = machine_factory()
    connect(second)

    assert second.comm.getState() == STATE.STATE_OPERATIONAL
    assert second.callback.states[0] == STATE.STATE_OPEN_SERIAL


# ---------------------------------------------------------------------------
# 9. streaming failure modes and recovery
# ---------------------------------------------------------------------------


def _start_long_print(machine, tmp_path, lines=50):
    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(lines)])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_write(lambda line: "G1 X0" in line)
    return path


def _feed_ok_until(machine, predicate, attempts=5, timeout=1.0):
    """Feed oks until the held command lets the next one out."""
    for _ in range(attempts):
        machine.serial.feed("ok")
        if machine.callback._wait(predicate, machine.responder.write_event, timeout):
            return True
    return False


def test_ok_burst_after_a_missing_ok_resumes_streaming(machine_factory, tmp_path):
    machine = machine_factory(config={"sendChecksum": "always"})
    connect(machine)
    machine.responder.hold("G1")

    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(10)])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_write(lambda line: "G1 X0" in line)
    assert not any("G1 X5" in line for line in machine.written)

    # the printer was late with its oks, not resending: a burst of late oks
    # has to release the queue without a resend request
    machine.responder.release()
    machine.serial.feed_lines(*["ok"] * 8)

    assert machine.wait_for_write(lambda line: "G1 X5" in line)
    assert machine.callback.print_job_done.wait(5)
    assert machine.comm.received_resends == 0
    assert machine.callback.errors == []
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)


def test_long_line_is_sent_intact(machine_factory):
    machine = machine_factory()
    connect(machine)
    message = "M117 " + "a" * 2000

    machine.comm.sendCommand(message)

    assert machine.wait_for_written(message)
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_resend_storm_reports_unreliable_communication(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "supportResendsWithoutOk": "always",
            "resendRatioStart": 2,
            "resendRatioThreshold": 1,
            "timeout": {"communication": 1.0},
            "maxCommunicationTimeouts": {"idle": 1, "printing": 1, "long": 1},
        }
    )
    connect(machine)

    for number in range(1, 5):
        machine.comm.sendCommand(f"G1 X{number}")
        assert machine.wait_for_write(lambda line, number=number: f"G1 X{number}" in line)
        machine.serial.feed_lines(f"Resend: {number}")
        # wait until the resend was processed before requesting the next one,
        # otherwise consecutive requests coalesce into one
        assert machine.callback._wait(
            lambda number=number: machine.comm.received_resends >= number,
            machine.responder.write_event,
            2,
        )
        machine.serial.feed("ok")

    assert machine.callback._wait(
        lambda: machine.comm._resend_ratio_reported,
        machine.callback.state_event,
        5,
    )
    assert machine.comm.received_resends == 4
    assert machine.comm.resend_ratio >= 0.01
    # a resend storm is a warning, not a disconnect
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_m0_waiting_event_and_progress(machine_factory, tmp_path):
    machine = machine_factory()
    connect(machine)
    path = write_gcode(tmp_path, ["G1 X1", "M0", "G1 X2"])

    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()

    # M0 is a pausing command and on the default blocklist (it would block the
    # serial line on most firmwares): the job pauses and the line is suppressed
    assert machine.wait_for_current_state(STATE.STATE_PAUSING)
    assert comm.Events.COMMAND_SUPPRESSED in machine.events.names()
    assert not any(_strip_protocol(line) == "M0" for line in machine.written)
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )
    machine.serial.feed_lines(DEFAULT_POSITION)
    machine.serial.feed("ok")
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)

    machine.comm.setPause(False)

    assert machine.callback.print_job_done.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    assert machine.comm.getPrintFilepos() == machine.comm._currentFile.getFilesize()


def test_firmware_error_during_print_cancels(machine_factory, tmp_path):
    machine = machine_factory(config={"errorHandling": "cancel"})
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.serial.feed_lines("!! Printer on fire")

    assert machine.callback.wait_for_error(5)
    assert machine.callback.errors[-1]["reason"] == "firmware"
    assert machine.callback.errors[-1]["consequence"] == "cancel"
    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_pause_script_timeout_still_pauses(machine_factory, tmp_path):
    machine = machine_factory(
        config={"timeout": {"positionLogWait": 0.2, "temperature": 60.0}},
        # an empty M114 reply keeps the pause preparation from ever seeing a
        # position, so the timeout path is deterministic instead of a race
        # between the timer and the firmware's answer
        position="",
    )
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.comm.setPause(True)

    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    # release the held G1 so the pause preparation commands can go out
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M400" for line in machine.written),
    )
    # no position report is ever sent, so the position log timer has to give up
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)
    assert machine.comm.isPaused()
    assert any("continuing without it" in line for line in machine.comm._terminal_log)


def test_cancel_with_position_logging_waits_for_m114(machine_factory, tmp_path):
    machine = machine_factory(config={"logPositionOnCancel": True})
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.comm.cancelPrint()

    assert machine.callback.wait_for_state(STATE.STATE_CANCELLING)
    # let the held G1 finish so the cancel preparation can go out
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M400" for line in machine.written),
    )
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )
    machine.serial.feed_lines(DEFAULT_POSITION)
    machine.serial.feed("ok")

    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    assert machine.comm.cancel_position is not None
    assert machine.comm.cancel_position.x == 10.0


def test_cancel_with_position_logging_without_e_axis(machine_factory, tmp_path):
    machine = machine_factory(
        config={"logPositionOnCancel": True},
        position=POSITION_WITHOUT_E,
    )
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.comm.cancelPrint()

    assert machine.callback.wait_for_state(STATE.STATE_CANCELLING)
    # let the held G1 finish so the cancel preparation can go out
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M400" for line in machine.written),
    )
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )
    machine.serial.feed_lines(POSITION_WITHOUT_E)
    machine.serial.feed("ok")

    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    assert machine.comm.cancel_position.valid
    assert machine.comm.cancel_position.x == 10.0
    assert machine.comm.cancel_position.e is None
    assert not hasattr(machine.comm.cancel_position, "e0")


def test_cancel_without_position_logging_is_immediate(machine_factory, tmp_path):
    machine = machine_factory(config={"logPositionOnCancel": False})
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.comm.cancelPrint()

    assert _feed_ok_until(
        machine, lambda: machine.comm.getState() == STATE.STATE_OPERATIONAL
    )
    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.callback.errors == []


# ---------------------------------------------------------------------------
# 10. SD printing
# ---------------------------------------------------------------------------


def _sd_machine(machine_factory, **kwargs):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
        sd_files=["TEST.GCO 1024"],
        **kwargs,
    )
    connect(machine)
    machine.comm.selectFile("TEST.GCO", True)
    assert machine.callback.file_selected_event.wait(2)
    return machine


def test_sd_print_start_progress_and_finish(machine_factory):
    machine = _sd_machine(machine_factory)
    assert machine.comm.isSdFileSelected()

    machine.comm.startPrint()

    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_written("M24")

    machine.serial.feed_lines("SD printing byte 512/1024")
    assert machine.callback._wait(
        lambda: machine.comm.getPrintFilepos() == 512,
        machine.callback.progress_event,
        2,
    )
    assert machine.callback.progress >= 1

    machine.serial.feed_lines("Done printing file")

    assert machine.callback.print_job_done.wait(5)
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M400")
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    # a finished SD print resets the position, progress is reported as 0 again
    assert machine.comm.getPrintFilepos() == 0
    assert machine.callback.progress >= 1


def test_sd_print_pause_and_resume(machine_factory):
    machine = _sd_machine(machine_factory)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)

    machine.comm.setPause(True)

    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )
    machine.serial.feed_lines(DEFAULT_POSITION)
    machine.serial.feed("ok")
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)
    assert machine.wait_for_written("M25")

    machine.comm.setPause(False)

    assert machine.callback.print_job_resumed.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PRINTING)
    assert machine.wait_for_written("M24")
    assert any(_strip_protocol(line) == "M27" for line in machine.written)


def test_sd_print_cancel_resets_the_file_position(machine_factory):
    machine = _sd_machine(machine_factory)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)

    machine.comm.cancelPrint()

    assert _feed_ok_until(
        machine,
        lambda: machine.comm.getState() == STATE.STATE_OPERATIONAL,
    )
    assert machine.callback.print_job_cancelled.wait(5)
    for expected in ("M27", "M26 S0"):
        assert any(_strip_protocol(line) == expected for line in machine.written), (
            expected
        )
    assert machine.callback.errors == []


def test_not_sd_printing_burst_cancels_an_external_print(machine_factory):
    machine = _sd_machine(machine_factory)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)

    for _ in range(5):
        machine.serial.feed_lines("Not SD printing")

    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)


def test_disconnect_during_sd_print_clears_the_list(machine_factory):
    machine = _sd_machine(machine_factory)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)

    machine.comm.close(wait=False)

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED)
    assert machine.callback.sd_files[-1] == []
    assert machine.comm.getState() == STATE.STATE_CLOSED


# ---------------------------------------------------------------------------
# 11. temperature polling and multi extruder targets
# ---------------------------------------------------------------------------


def test_temperature_poll_interleaved_with_a_resend(machine_factory):
    machine = machine_factory(config=CHECKSUM_CONFIG)
    connect(machine)
    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    machine.serial.feed_lines("ok T:200.0 /200.0 B:60.0 /60.0")
    assert machine.callback._wait(
        lambda: machine.comm.getTemp().get(0) == (200.0, 200.0),
        machine.callback.temperature_event,
        2,
    )

    machine.serial.feed_lines(f"Resend: {number}")
    machine.serial.feed_lines("T:210.0 /210.0 B:61.0 /61.0")

    assert machine.callback._wait(
        lambda: machine.comm.getTemp().get(0) == (210.0, 210.0),
        machine.callback.temperature_event,
        2,
    )
    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_multi_extruder_m104_and_m109_targets(machine_factory, tmp_path):
    machine = machine_factory(profile=default_profile(extruders=2))
    connect(machine)
    machine.serial.feed_lines("T0:190.0 /0.0 T1:190.0 /0.0 B:50.0 /0.0")
    assert machine.callback._wait(
        lambda: machine.comm.last_temperature.tools.get(1) is not None,
        machine.callback.temperature_event,
        2,
    )

    machine.comm.sendCommand("T1")
    assert machine.callback._wait(
        lambda: machine.comm.getCurrentTool() == 1,
        machine.callback.state_event,
        2,
    )

    machine.responder.hold("M109")
    path = write_gcode(tmp_path, ["M104 T1 S200", "M109 T1 S210", "G1 X1"])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()

    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M104 T1 S200")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M109 T1 S210")
    assert machine.callback._wait(
        lambda: machine.comm.last_temperature.tools.get(1) == (190.0, 210.0),
        machine.callback.temperature_event,
        2,
    )
    assert machine.comm._heating
    machine.responder.release()
    machine.serial.feed("ok")
    assert machine.callback.print_job_done.wait(5)
    assert machine.comm.getCurrentTool() == 1


def test_repetier_target_temperature_lines(machine_factory):
    machine = machine_factory(config={"repetierTargetTemp": True})
    connect(machine)

    machine.serial.feed_lines("TargetExtr0:205")
    assert machine.callback._wait(
        lambda: machine.comm.last_temperature.tools.get(0, (None, None))[1] == 205.0,
        machine.callback.temperature_event,
        2,
    )

    machine.serial.feed_lines("TargetBed:65")
    assert machine.callback._wait(
        lambda: machine.comm.last_temperature.bed[1] == 65.0,
        machine.callback.temperature_event,
        2,
    )

    machine.serial.feed_lines("TargetExtr0:not-a-number", "TargetBed:nope")
    assert machine.comm.last_temperature.tools[0][1] == 205.0
    assert machine.comm.last_temperature.bed[1] == 65.0


# ---------------------------------------------------------------------------
# 12. firmware variants, action commands and reset
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,attribute,value",
    [
        ("Repetier", "_send_checksum", "always"),
        ("RepRapFirmware", "_sdRelativePath", True),
        ("Malyan", "_send_checksum", "always"),
        ("Klipper", "_unknown_commands_need_ack", True),
        ("Ultimaker2", "_disable_sd_printing_detection", True),
        ("Prusa-Firmware", "_sdLowerCase", True),
    ],
)
def test_firmware_variants_enable_their_features(machine_factory, name, attribute, value):
    firmware = (
        f"FIRMWARE_NAME:{name} 1.0 SOURCE_CODE_URL:https://example.invalid "
        "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Test EXTRUDER_COUNT:1 "
        "UUID:00000000-0000-0000-0000-000000000000"
    )
    machine = machine_factory(firmware=firmware)
    connect(machine)

    assert getattr(machine.comm, attribute) == value
    assert machine.callback.firmware_info[0][0].startswith(name)


def test_invalid_extruder_reverts_to_the_previous_tool(machine_factory):
    machine = machine_factory(profile=default_profile(extruders=2))
    connect(machine)

    machine.comm.sendCommand("T1")
    assert machine.callback._wait(
        lambda: machine.comm.getCurrentTool() == 1,
        machine.callback.state_event,
        2,
    )
    machine.serial.feed_lines("Invalid extruder 1")

    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "T0"), (
        "the connector should revert to the previous tool"
    )
    assert comm.Events.INVALID_TOOL_REPORTED in machine.events.names()
    assert machine.callback._wait(
        lambda: machine.comm.getCurrentTool() == 0,
        machine.callback.state_event,
        2,
    )


def test_invalid_extruder_ignored_without_sanity_check(machine_factory):
    machine = machine_factory(
        profile=default_profile(extruders=2), config={"sanityCheckTools": False}
    )
    connect(machine)

    machine.comm.sendCommand("T1")
    assert machine.callback._wait(
        lambda: machine.comm.getCurrentTool() == 1,
        machine.callback.state_event,
        2,
    )
    machine.serial.feed_lines("Invalid extruder 1")

    assert machine.callback._wait(
        lambda: any(
            "disabled tool sanity checking" in message
            for message in machine.comm._terminal_log
        ),
        machine.callback.message_event,
        2,
    )
    assert comm.Events.INVALID_TOOL_REPORTED not in machine.events.names()
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_action_commands_drive_the_job_state(machine_factory, tmp_path):
    machine = machine_factory()
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.serial.feed_lines("// action:paused")
    assert machine.callback.print_job_paused.wait(5)
    assert _feed_ok_until(machine, lambda: machine.comm.getState() == STATE.STATE_PAUSED)

    machine.serial.feed_lines("// action:resumed")
    assert machine.callback.print_job_resumed.wait(5)
    assert _feed_ok_until(
        machine, lambda: machine.comm.getState() == STATE.STATE_PRINTING
    )

    machine.serial.feed_lines("// action:cancel")
    assert machine.callback.print_job_cancelled.wait(5)
    assert _feed_ok_until(
        machine, lambda: machine.comm.getState() == STATE.STATE_OPERATIONAL
    )


def test_action_shutdown_is_ignored_when_disabled(machine_factory):
    machine = machine_factory()
    connect(machine)
    machine.comm._enable_shutdown_action_command = False

    machine.serial.feed_lines("// action:shutdown")

    assert machine.callback._wait(
        lambda: any(
            "processing of this command is disabled" in message
            for message in machine.comm._terminal_log
        ),
        machine.callback.message_event,
        2,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_action_plugin_hook_errors_do_not_break_the_loop(machine_factory):
    machine = machine_factory()
    connect(machine)

    def broken_hook(comm, line, action, *args, **kwargs):
        raise RuntimeError("hook exploded")

    machine.comm._printer_action_hooks["broken"] = broken_hook
    machine.serial.feed_lines("// action:hello there")

    # the loop survives the hook, later commands still go out
    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "G1 X1")
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_external_reset_while_printing_cancels_the_job(machine_factory, tmp_path):
    machine = machine_factory()
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.serial.feed_lines("start")

    assert machine.callback._wait(
        lambda: comm.Events.PRINTER_RESET in machine.events.names(),
        machine.callback.state_event,
        5,
    )
    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    assert machine.events.payloads(comm.Events.PRINTER_RESET)[-1]["idle"] is False


def test_feedback_control_output_is_fired(machine_factory):
    controls = [
        {
            "key": "greeting",
            "regex": r"Hello (\w+)",
            "template": "hello {0}",
            "template_key": "greeting",
        }
    ]
    machine = machine_factory(globals_={"controls": controls})
    connect(machine)

    machine.serial.feed_lines("Hello world")

    assert machine.callback._wait(
        lambda: comm.Events.REGISTERED_MESSAGE_RECEIVED in machine.events.names(),
        machine.callback.message_event,
        2,
    )
    payload = machine.events.payloads(comm.Events.REGISTERED_MESSAGE_RECEIVED)[0]
    assert payload["key"] == "greeting"
    assert payload["outputs"] == {"greeting": "hello world"}


def test_pause_trigger_pauses_a_running_print(machine_factory, tmp_path):
    triggers = [{"type": "toggle", "regex": r"PAUSE!?"}]
    machine = machine_factory(globals_={"printerParameters": {"pauseTriggers": triggers}})
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.serial.feed_lines("PAUSE!")

    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )
    machine.serial.feed_lines(DEFAULT_POSITION)
    machine.serial.feed("ok")
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)


# ---------------------------------------------------------------------------
# 13. transport errors, connection setup and firmware hooks
# ---------------------------------------------------------------------------


def test_serial_factory_hook_can_open_the_port(machine_factory):
    machine = machine_factory()
    opened = FakeSerial()

    def factory(comm_instance, port, baudrate, read_timeout):
        opened.port = port
        opened.baudrate = baudrate
        opened.timeout = read_timeout
        return opened

    machine.comm._serial_factory_hooks = {"fake": factory}

    assert comm.MachineCom._open_serial(machine.comm, "HOOKED", 250000) is True
    assert machine.comm._serial is opened
    assert opened.port == "HOOKED"
    assert opened.baudrate == 250000


def test_serial_factory_hook_error_reports_a_connection_error(machine_factory):
    machine = machine_factory()
    machine.events.clear()

    def broken(comm_instance, port, baudrate, read_timeout):
        raise RuntimeError("boom")

    machine.comm._serial_factory_hooks = {"broken": broken}

    assert comm.MachineCom._open_serial(machine.comm, "BROKEN", 115200) is False
    assert machine.comm._serial is None
    assert machine.callback.errors[-1]["reason"] == "connection"
    assert machine.comm.getState() == STATE.STATE_CLOSED_WITH_ERROR


def test_open_serial_reports_a_missing_default_port(machine_factory):
    machine = machine_factory()

    assert (
        comm.MachineCom._open_serial(machine.comm, "definitely-not-a-port", 115200)
        is False
    )
    assert machine.comm._serial is None


def test_readline_error_closes_with_error(machine_factory):
    machine = machine_factory()
    connect(machine)

    class ExplodingSerial(FakeSerial):
        def readline(self):
            raise pyserial.SerialException("read failed")

    machine.comm._serial = ExplodingSerial()

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR, timeout=5)
    assert "read failed" in machine.comm.getErrorString()


def test_external_reset_while_idle_resets_line_numbers(machine_factory):
    machine = machine_factory()
    connect(machine)
    hellos = sum(1 for line in machine.written if "M110" in line)

    machine.serial.feed_lines("start")

    assert machine.callback._wait(
        lambda: comm.Events.PRINTER_RESET in machine.events.names(),
        machine.callback.state_event,
        5,
    )
    assert machine.events.payloads(comm.Events.PRINTER_RESET)[-1]["idle"] is True
    assert machine.callback._wait(
        lambda: sum(1 for line in machine.written if "M110" in line) > hellos,
        machine.responder.write_event,
        2,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_connection_timeout_retries_the_hello_and_gives_up(machine_factory):
    machine = machine_factory(
        config={"timeout": {"communication": 0.1, "connection": 0.1}}
    )
    machine.responder.auto_ok = False

    machine.start()

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED, timeout=15)
    # the queued hello commands cannot go out without any ok, but the monitor
    # attempts the hello three times before it gives up
    assert machine.comm._hello_sent == 3
    assert any(
        "timeout while trying to connect" in message.lower()
        for message in machine.comm._terminal_log
    )


def test_sd_longname_is_assigned_after_m33(machine_factory):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"sdAlwaysAvailable": True, "waitToLoadSdFileList": False},
        sd_files=["/TEST.GCO 1024"],
    )
    connect(machine)
    assert machine.callback._wait(
        lambda: bool(machine.callback.sd_files),
        machine.callback.sd_files_event,
        5,
    )

    machine.responder.hold("M33")
    machine.comm.sendCommand("M33 TEST.GCO")
    assert machine.callback._wait(
        lambda: machine.comm._sdFileLongName == "/TEST.GCO",
        machine.responder.write_event,
        2,
    )
    # the long name arrives before the firmware acknowledges the M33
    machine.serial.feed_lines("A really long name.gcode")
    machine.responder.release()
    machine.serial.feed("ok")

    assert machine.callback._wait(
        lambda: machine.comm.getSdFiles()
        and machine.comm.getSdFiles()[0][2] == "A really long name.gcode",
        machine.callback.sd_files_event,
        2,
    )
    files = {entry[0]: entry for entry in machine.comm.getSdFiles()}
    assert files["/TEST.GCO"][2] == "A really long name.gcode"


def test_sd_init_failure_clears_the_file_list(machine_factory):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"sdAlwaysAvailable": True, "waitToLoadSdFileList": False},
        sd_files=["TEST.GCO 1024"],
    )
    connect(machine)
    assert machine.callback._wait(
        lambda: bool(machine.callback.sd_files),
        machine.callback.sd_files_event,
        5,
    )

    machine.serial.feed_lines("SD init fail")

    assert machine.callback._wait(
        lambda: machine.callback.sd_state[-1] is False,
        machine.callback.sd_state_event,
        2,
    )
    assert machine.comm.getSdFiles() == []
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_firmware_hook_errors_do_not_stop_the_report(machine_factory):
    machine = machine_factory()

    def broken(*args, **kwargs):
        raise RuntimeError("hook exploded")

    machine.comm._firmware_info_hooks = {
        "info": {"broken": broken},
        "capability_report": {"broken": broken},
        "capabilities": {"broken": broken},
    }

    machine.start()

    assert machine.callback.wait_for_state(STATE.STATE_OPERATIONAL)
    assert machine.wait_for_firmware()
    name, data = machine.callback.firmware_info[0]
    assert data["Cap:AUTOREPORT_TEMP"] == "1"


def test_buggy_marlin_file_deleted_line_acknowledges(machine_factory):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"sdAlwaysAvailable": True, "waitToLoadSdFileList": False},
    )
    connect(machine)
    machine.comm._clear_to_send.clear()

    machine.serial.feed_lines("File deleted: TEST.GCO ok")

    assert machine.callback._wait(
        lambda: not machine.comm._clear_to_send.blocked(),
        machine.callback.state_event,
        2,
    )


def test_m33_longname_is_attached_to_a_relative_listing(machine_factory):
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config={"sdAlwaysAvailable": True, "waitToLoadSdFileList": False},
        sd_files=["TEST.GCO 1024"],
    )
    connect(machine)
    assert machine.callback._wait(
        lambda: bool(machine.callback.sd_files), machine.callback.sd_files_event, 5
    )

    machine.responder.hold("M33")
    machine.comm.sendCommand("M33 TEST.GCO")
    assert machine.callback._wait(
        lambda: machine.comm._sdFileLongName == "TEST.GCO",
        machine.responder.write_event,
        2,
    )
    machine.serial.feed_lines("A really long name.gcode")

    assert machine.callback._wait(
        lambda: machine.comm.getSdFiles()[0][2] == "A really long name.gcode",
        machine.callback.sd_files_event,
        2,
    )
