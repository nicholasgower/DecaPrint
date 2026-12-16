"""Tests for the serial connector's printer interface.

:class:`ConnectedSerialPrinter` is the half of the plugin the printer core
talks to. It owns a :class:`MachineCom` and translates between the comm
layer's state/progress callbacks and the printer core's listener. These tests
drive the real connector and the real ``MachineCom`` over the in-memory
transport, so the state machine, the delegated commands and the listener
notifications are asserted together instead of one mock at a time.
"""

from __future__ import annotations

import logging
import threading
import time
from unittest.mock import MagicMock

import pytest
import serial as pyserial
from _fakes.plugins import RecordingPluginManager
from _fakes.serial import FakeSerial
from test_serial_comm_protocol import (
    DEFAULT_POSITION,
    FakeSerialSettings,
    FirmwareResponder,
    default_profile,
    write_gcode,
)

import octoprint.plugins.serial_connector.connector as connector_module
import octoprint.plugins.serial_connector.serial_comm as comm
from octoprint.filemanager import FileDestinations
from octoprint.plugins.serial_connector.connector import ConnectedSerialPrinter
from octoprint.plugins.serial_connector.ports import SerialPortInfo
from octoprint.printer.connection import (
    ConnectedPrinterListenerMixin,
    ConnectedPrinterState,
)
from octoprint.printer.job import PrintJob

STATE = comm.MachineCom


# ---------------------------------------------------------------------------
# listener double
# ---------------------------------------------------------------------------


class RecordingListener(ConnectedPrinterListenerMixin):
    """Records every notification the connector pushes to the printer core."""

    def __init__(self):
        self.states: list[tuple] = []
        self.state_event = threading.Event()
        self.jobs: list = []
        self.job_event = threading.Event()
        self.positions: list[dict] = []
        self.position_event = threading.Event()
        self.temperatures: list[dict] = []
        self.temperature_event = threading.Event()
        self.fan_speeds: list = []
        self.fan_speed_event = threading.Event()
        self.errors: list = []
        self.error_event = threading.Event()
        self.firmware: list = []
        self.firmware_event = threading.Event()
        self.job_started = threading.Event()
        self.job_done = threading.Event()
        self.job_paused = threading.Event()
        self.job_resumed = threading.Event()
        self.job_cancelled = threading.Event()
        self.progress = 0
        self.progress_event = threading.Event()
        self.available: list[bool] = []
        self.available_event = threading.Event()
        self.refreshed: list = []
        self.refreshed_event = threading.Event()
        self.upload_started: list = []
        self.upload_started_event = threading.Event()
        self.upload_done: list = []
        self.upload_done_event = threading.Event()
        self.disconnect = threading.Event()
        self.recovery: list = []
        self.recovery_event = threading.Event()
        self.logs: list[str] = []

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
        return self._wait(
            lambda: any(entry[0] == state for entry in self.states),
            self.state_event,
            timeout,
        )

    # -- ConnectedPrinterListenerMixin -------------------------------------

    def on_printer_state_changed(self, state, error_str=None):
        self.states.append((state, error_str))
        self.state_event.set()

    def on_printer_job_changed(self, job, user=None, data=None):
        self.jobs.append(job)
        self.job_event.set()

    def on_printer_job_started(self, suppress_script=False, user=None):
        self.job_started.set()

    def on_printer_job_done(self, suppress_script=False):
        self.job_done.set()

    def on_printer_job_cancelled(self, suppress_script=False, user=None):
        self.job_cancelled.set()

    def on_printer_job_paused(self, suppress_script=False, user=None):
        self.job_paused.set()

    def on_printer_job_resumed(self, suppress_script=False, user=None):
        self.job_resumed.set()

    def on_printer_job_progress(self):
        self.progress += 1
        self.progress_event.set()

    def on_printer_position_changed(self, position, reason=None):
        self.positions.append(position)
        self.position_event.set()

    def on_printer_temperature_update(self, temperatures):
        self.temperatures.append(temperatures)
        self.temperature_event.set()

    def on_printer_fan_speed_update(self, fan_speed):
        self.fan_speeds.append(fan_speed)
        self.fan_speed_event.set()

    def on_printer_error(self, info):
        self.errors.append(info)
        self.error_event.set()

    def on_printer_firmware_info(self, info):
        self.firmware.append(info)
        self.firmware_event.set()

    def on_printer_files_available(self, available):
        self.available.append(available)
        self.available_event.set()

    def on_printer_files_refreshed(self, files):
        self.refreshed.append(files)
        self.refreshed_event.set()

    def on_printer_files_upload_start(self, job):
        self.upload_started.append(job)
        self.upload_started_event.set()

    def on_printer_files_upload_done(self, job, elapsed, failed=False):
        self.upload_done.append((job, elapsed, failed))
        self.upload_done_event.set()

    def on_printer_disconnect(self):
        self.disconnect.set()

    def on_printer_record_recovery_position(self, job, pos):
        self.recovery.append((job, pos))
        self.recovery_event.set()

    def on_printer_logs(self, *lines):
        self.logs.append(lines)


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------

SD_GLOBALS = {"feature": {"sdSupport": True}}
SD_FILES = ["TEST.GCO 1024", "OTHER.GCO 2048 0x5F5E1000"]


def _storage_path(storage, path):
    """Turn a local file path into the storage style path the file manager uses."""
    return str(path).replace("\\", "/").lstrip("/")


def _machinecode_file_type(filename, type=None, **kwargs):
    if not filename:
        return False
    return str(filename).lower().endswith((".g", ".gco", ".gcode"))


def printer_profile(extruders: int = 1) -> dict:
    profile = default_profile(extruders=extruders)
    profile["axes"] = {
        axis: {"speed": 6000, "inverted": False} for axis in ("x", "y", "z", "e")
    }
    return profile


class SerialHarness:
    """A real connector plus a real ``MachineCom`` on a fake transport."""

    def __init__(
        self,
        monkeypatch,
        *,
        config=None,
        globals_=None,
        profile=None,
        sd_files=None,
        port="FAKE",
        baudrate=115200,
    ):
        self.serial = FakeSerial()
        self.settings = FakeSerialSettings(config=config, globals_=globals_)
        self.listener = RecordingListener()
        self.owner = MagicMock()
        self.open_attempts: list[tuple] = []
        self.refusing_ports: set[str] = set()

        self.file_manager = MagicMock()
        self.file_manager.path_in_storage.side_effect = _storage_path
        self.file_manager.create_job.side_effect = self._create_job

        self.plugin_manager = RecordingPluginManager()

        self.responder = FirmwareResponder(
            self.serial,
            sd_files=sd_files or SD_FILES,
        )

        monkeypatch.setattr(
            ConnectedSerialPrinter, "_plugin_settings", self.settings, raising=False
        )
        monkeypatch.setattr(
            ConnectedSerialPrinter,
            "_plugin_manager",
            self.plugin_manager,
            raising=False,
        )
        monkeypatch.setattr(
            ConnectedSerialPrinter,
            "_serial_logger",
            logging.getLogger("test.serial"),
            raising=False,
        )
        monkeypatch.setattr(
            ConnectedSerialPrinter, "_file_manager", self.file_manager, raising=False
        )

        harness = self

        class TransportMachineCom(comm.MachineCom):
            def __init__(inner, *args, **kwargs):
                super().__init__(*args, **kwargs)
                harness.machine = inner

            def _open_serial(inner, port, baudrate, *args, **kwargs):
                return harness._open_serial(inner, port, baudrate)

        monkeypatch.setattr(connector_module, "MachineCom", TransportMachineCom)

        self.printer = ConnectedSerialPrinter(
            self.owner,
            listener=self.listener,
            profile=profile or printer_profile(),
            port=port,
            baudrate=baudrate,
        )

    def _create_job(self, storage, path, owner=None):
        display = path.rsplit("/", 1)[-1]
        return PrintJob(storage=storage, path=path, display=display, owner=owner)

    def _open_serial(self, machine, port, baudrate):
        self.open_attempts.append((port, baudrate))
        if port in self.refusing_ports:
            raise pyserial.SerialException(f"cannot open {port}")

        self.serial.port = port
        self.serial.baudrate = baudrate
        self.serial.is_open = True
        self.serial.reset_input_buffer()
        machine._serial = self.serial
        return True

    # -- waits ------------------------------------------------------------

    @property
    def written(self):
        return [line.decode("ascii", "replace").strip() for line in self.serial.written]

    def wait_for_write(self, predicate, timeout=5):
        return self.listener._wait(
            lambda: any(predicate(line) for line in self.written),
            self.responder.write_event,
            timeout,
        )

    def wait_for_written(self, expected, timeout=5):
        return self.wait_for_write(lambda line: line == expected, timeout)

    def wait_for_current_state(self, state, timeout=5):
        return self.listener._wait(
            lambda: self.printer.state == state,
            self.listener.state_event,
            timeout,
        )

    def connect(self):
        self.printer.connect()
        assert self.listener.wait_for_state(ConnectedPrinterState.OPERATIONAL)
        assert self.listener.firmware_event.wait(5)
        return self

    def close(self):
        machine = self.printer._comm
        if machine is None:
            machine = getattr(self, "machine", None)
        try:
            if machine is not None:
                machine.close(wait=False)
        except Exception:
            pass
        for thread in (
            getattr(machine, "monitoring_thread", None),
            getattr(machine, "sending_thread", None),
        ):
            if thread is not None:
                thread.join(5)
        self.serial.on_write = None


@pytest.fixture
def serial_factory(monkeypatch, recording_events):
    monkeypatch.setattr(connector_module, "eventManager", lambda: recording_events)
    monkeypatch.setattr(comm, "eventManager", lambda: recording_events)
    monkeypatch.setattr(comm, "valid_file_type", _machinecode_file_type)
    monkeypatch.setattr(connector_module, "valid_file_type", _machinecode_file_type)

    created: list[SerialHarness] = []

    def factory(**kwargs):
        harness = SerialHarness(monkeypatch, **kwargs)
        harness.events = recording_events
        created.append(harness)
        return harness

    yield factory

    for harness in reversed(created):
        harness.close()


# ---------------------------------------------------------------------------
# connecting
# ---------------------------------------------------------------------------


def test_connect_opens_the_serial_port_and_reports_states(serial_factory):
    machine = serial_factory().connect()

    states = [entry[0] for entry in machine.listener.states]
    assert states[:3] == [
        ConnectedPrinterState.CONNECTING,
        ConnectedPrinterState.CONNECTING,
        ConnectedPrinterState.OPERATIONAL,
    ]
    assert machine.printer.get_state_string() == "Operational"
    assert machine.printer.connection_parameters["port"] == "FAKE"
    assert machine.printer.connection_parameters["baudrate"] == 115200
    assert machine.printer.is_ready()
    assert machine.printer.printer_files_mounted is False

    # connect() is idempotent while a comm exists
    machine.printer.connect()
    assert machine.open_attempts == [("FAKE", 115200)]


def test_connect_forwards_initial_tool_position(serial_factory):
    machine = serial_factory().connect()

    assert machine.listener.positions[0] == {"t": 0}

    machine.serial.feed_lines("T0:200.0 /200.0 B:60.0 /60.0")
    assert machine.listener._wait(
        lambda: bool(machine.listener.temperatures),
        machine.listener.temperature_event,
        2,
    )
    assert machine.listener.temperatures[-1]["tool0"] == (200.0, 200.0)
    assert machine.listener.temperatures[-1]["bed"] == (60.0, 60.0)


def test_baudrate_change_between_connections(serial_factory):
    machine = serial_factory().connect()
    machine.printer.disconnect()
    assert machine.wait_for_current_state(ConnectedPrinterState.CLOSED)
    assert machine.printer._comm is None

    machine.printer._baudrate = 250000
    machine.printer.connect()
    assert machine.listener.wait_for_state(ConnectedPrinterState.OPERATIONAL, timeout=10)
    assert machine.open_attempts[-1] == ("FAKE", 250000)
    assert machine.serial.baudrate == 250000


def test_autodetect_finds_a_port_that_appears(serial_factory, monkeypatch):
    monkeypatch.setattr(comm, "serialList", lambda: ["FAKE"])
    monkeypatch.setattr(comm, "baudrateList", lambda *args: [115200])
    machine = serial_factory(port="AUTO", baudrate=None)

    machine.printer.connect()

    assert machine.listener.wait_for_state(ConnectedPrinterState.DETECTING)
    assert machine.listener.wait_for_state(ConnectedPrinterState.OPERATIONAL, timeout=10)
    assert machine.open_attempts == [("FAKE", 115200)]
    assert machine.printer.connection_parameters["port"] == "FAKE"


def test_autodetect_skips_a_port_that_disappears(serial_factory, monkeypatch):
    monkeypatch.setattr(comm, "serialList", lambda: ["GONE", "FAKE"])
    monkeypatch.setattr(comm, "baudrateList", lambda *args: [115200])
    machine = serial_factory(port="AUTO", baudrate=None)
    machine.refusing_ports.add("GONE")

    machine.printer.connect()

    assert machine.listener.wait_for_state(ConnectedPrinterState.OPERATIONAL, timeout=10)
    assert machine.open_attempts[0] == ("GONE", 115200)
    assert machine.open_attempts[-1] == ("FAKE", 115200)


def test_autodetect_no_working_port_reports_autodetect_error(serial_factory, monkeypatch):
    monkeypatch.setattr(comm, "serialList", lambda: ["GHOST"])
    monkeypatch.setattr(comm, "baudrateList", lambda *args: [115200])
    machine = serial_factory(
        port="AUTO",
        baudrate=None,
        config={
            "timeout": {"communication": 0.05, "connection": 0.05},
            "externalHeatupDetection": False,
        },
    )
    # the port opens but nothing ever answers, so every retry fails
    machine.responder.auto_ok = False

    machine.printer.connect()

    assert machine.wait_for_current_state(ConnectedPrinterState.CLOSED, timeout=15)
    assert machine.listener.errors[-1].reason == "autodetect"
    assert "No more candidates" in machine.listener.errors[-1].error
    assert machine.printer._comm is None


# ---------------------------------------------------------------------------
# disconnecting and the state machine
# ---------------------------------------------------------------------------


def test_disconnect_during_a_print_clears_the_job(serial_factory, tmp_path):
    machine = serial_factory().connect()
    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(100)])
    machine.printer._comm.selectFile(str(path), False)
    assert machine.listener._wait(
        lambda: bool(machine.listener.jobs), machine.listener.job_event, 2
    )

    machine.responder.hold("G1")
    machine.printer._comm.startPrint()
    assert machine.listener.wait_for_state(ConnectedPrinterState.PRINTING)
    assert machine.listener.job_started.wait(2)

    machine.printer.disconnect()

    assert machine.wait_for_current_state(ConnectedPrinterState.CLOSED, timeout=10)
    assert machine.printer._comm is None
    assert machine.printer.current_job is None
    assert machine.printer.is_closed_or_error()
    assert machine.printer.job_progress is None
    assert machine.printer.cancel_position is None
    assert machine.printer.pause_position is None

    # once the comm is gone the delegates become no-ops instead of raising
    machine.printer.commands("G28")
    machine.printer.pause_print()
    machine.printer.resume_print()
    machine.printer.cancel_print()
    machine.printer.jog({"x": 10})
    assert machine.printer.get_error() == ""


def test_closed_with_error_clears_firmware_and_error_info(serial_factory):
    machine = serial_factory().connect()
    assert machine.listener.firmware
    assert machine.printer.firmware_info is not None

    machine.printer._comm._changeState(comm.MachineCom.STATE_CLOSED_WITH_ERROR)

    assert machine.wait_for_current_state(ConnectedPrinterState.CLOSED_WITH_ERROR)
    assert machine.printer.firmware_info is None
    assert machine.printer.error_info is None
    assert machine.printer._comm is None


def test_firmware_error_reports_error_info(serial_factory):
    machine = serial_factory().connect()

    machine.serial.feed_lines("Error: Printer on fire")

    assert machine.listener.error_event.wait(5)
    info = machine.listener.errors[-1]
    assert info.error
    assert info.reason == "firmware"
    assert machine.wait_for_current_state(
        ConnectedPrinterState.CLOSED_WITH_ERROR, timeout=5
    )
    assert comm.Events.E_STOP in machine.events.names() or (
        comm.Events.ERROR in machine.events.names()
    )


def test_get_state_strings_for_sd_and_streaming(serial_factory, tmp_path):
    machine = serial_factory(globals_=SD_GLOBALS).connect()
    assert machine.listener.wait_for_state(ConnectedPrinterState.OPERATIONAL)

    machine.printer._comm.selectFile("TEST.GCO", True)
    assert machine.listener._wait(
        lambda: machine.printer._comm is not None
        and machine.printer._comm.isSdFileSelected(),
        machine.listener.state_event,
        2,
    )

    assert (
        machine.printer.get_state_string(ConnectedPrinterState.PRINTING)
        == "Printing from SD"
    )
    assert (
        machine.printer.get_state_string(ConnectedPrinterState.STARTING)
        == "Starting print from SD"
    )

    machine.printer._comm.unselectFile()
    path = write_gcode(tmp_path, ["G1 X1"], name="stream.gcode")
    machine.responder.hold("M28")
    machine.printer._comm.startFileTransfer(str(path), "stream.gcode")
    assert machine.listener._wait(
        lambda: machine.printer._comm.isStreaming(),
        machine.listener.state_event,
        3,
    )
    assert (
        machine.printer.get_state_string(ConnectedPrinterState.PRINTING)
        == "Sending file to SD"
    )


# ---------------------------------------------------------------------------
# jobs and progress
# ---------------------------------------------------------------------------


def test_select_local_file_creates_a_job_and_reports_progress(serial_factory, tmp_path):
    machine = serial_factory().connect()
    path = write_gcode(tmp_path, ["G1 X1", "G1 X2", "G1 X3"])

    machine.printer._comm.selectFile(str(path), False)

    assert machine.listener.job_event.wait(2)
    job = machine.printer.current_job
    assert job is not None
    assert job.path.endswith("print.gcode")
    assert machine.listener.jobs[-1] is job

    machine.printer._comm.startPrint()
    assert machine.listener.job_done.wait(5)
    assert machine.listener.progress > 0
    assert machine.printer.job_progress is not None


def test_job_progress_reports_the_comm_progress_source(serial_factory, tmp_path):
    machine = serial_factory().connect()
    path = write_gcode(tmp_path, ["G1 X1", "G1 X2", "G1 X3"])
    machine.printer._comm.selectFile(str(path), False)
    assert machine.listener.job_event.wait(2)

    # file-position based progress by default
    assert machine.printer.job_progress.source == "file"

    machine.printer._comm.getPrintProgressSource = lambda: "printer"
    assert machine.printer.job_progress.source == "printer"

    # a comm reporting a non-string source must not break JobProgress validation
    machine.printer._comm.getPrintProgressSource = lambda: 123
    assert machine.printer.job_progress.source is None


def test_file_selected_falls_back_to_a_print_job_without_file_manager(
    serial_factory, tmp_path
):
    machine = serial_factory().connect()
    machine.file_manager.create_job.side_effect = ValueError("not found")

    path = write_gcode(tmp_path, ["G1 X1"])
    machine.printer._comm.selectFile(str(path), False)

    assert machine.listener.job_event.wait(2)
    job = machine.printer.current_job
    assert isinstance(job, PrintJob)
    assert job.display == path.name
    assert job.storage == FileDestinations.LOCAL


def test_set_job_and_unselect(serial_factory, tmp_path):
    machine = serial_factory().connect()
    path = write_gcode(tmp_path, ["G1 X1"], name="real.gcode")
    job = PrintJob(
        storage=FileDestinations.LOCAL,
        path="real.gcode",
        display="real.gcode",
        path_on_disk=str(path),
    )
    assert machine.printer.supports_job(job) is True

    machine.printer.set_job(job)
    assert machine.listener._wait(
        lambda: machine.printer.current_job is not None,
        machine.listener.job_event,
        2,
    )
    assert machine.printer.current_job.path.endswith("real.gcode")

    machine.printer.set_job(None)
    assert machine.printer.current_job is None

    missing = PrintJob(
        storage=FileDestinations.LOCAL,
        path="missing.gcode",
        display="missing.gcode",
        path_on_disk=str(tmp_path / "missing.gcode"),
    )
    assert machine.printer.supports_job(missing) is False
    unsupported = PrintJob(
        storage="other",
        path="a.gcode",
        display="a.gcode",
    )
    assert machine.printer.supports_job(unsupported) is False
    assert (
        machine.printer.supports_job(
            PrintJob(storage=FileDestinations.LOCAL, path="a.txt", display="a.txt")
        )
        is False
    )


def test_communication_health_tracks_the_resend_ratio(serial_factory):
    machine = serial_factory(
        config={
            "sendChecksum": "always",
            "supportResendsWithoutOk": "always",
            "resendRatioStart": 1,
            "resendRatioThreshold": 10,
        }
    ).connect()

    machine.printer.commands("G1 X1", "G1 X2", "G1 X3")
    for number in range(1, 4):
        machine.serial.feed_lines(f"Resend: {number}")
        machine.serial.feed("ok")

    assert machine.listener._wait(
        lambda: machine.printer.communication_health.critical,
        machine.responder.write_event,
        5,
    )
    health = machine.printer.communication_health
    assert health.errors >= 1
    assert health.total >= health.errors
    assert machine.printer._comm.resend_ratio > 0


# ---------------------------------------------------------------------------
# delegated commands
# ---------------------------------------------------------------------------


def test_motion_and_rate_commands(serial_factory):
    machine = serial_factory().connect()

    machine.printer.jog({"x": 10, "y": 20}, speed=3000)
    machine.printer.home(["x", "y"])
    machine.printer.extrude(5, speed=9000)
    machine.printer.change_tool("tool0")
    machine.printer.feed_rate(120)
    machine.printer.flow_rate(95)

    for expected in (
        "G0 X10 Y20 F3000",
        "G91",
        "G90",
        "G28 X0 Y0",
        "M83",
        "G1 E5 F6000",
        "M82",
        "T0",
        "M220 S120",
        "M221 S95",
    ):
        assert machine.wait_for_written(expected), expected


def test_set_temperature_per_heater_and_extruder(serial_factory):
    profile = printer_profile(extruders=2)
    profile["heatedChamber"] = True
    machine = serial_factory(profile=profile).connect()

    machine.printer.set_temperature("tool", 200)
    machine.printer.set_temperature("tool1", 210)
    machine.printer.set_temperature("bed", 60)
    machine.printer.set_temperature("chamber", 40)

    for expected in ("M104 S200", "M104 T1 S210", "M140 S60", "M141 S40"):
        assert machine.wait_for_written(expected), expected


def test_shared_nozzle_profile_sets_temperature_without_tool(serial_factory):
    profile = printer_profile(extruders=2)
    profile["extruder"]["sharedNozzle"] = True
    machine = serial_factory(profile=profile).connect()

    machine.printer.set_temperature("tool1", 215)

    assert machine.wait_for_written("M104 S215")


def test_temperature_offsets_are_round_tripped(serial_factory):
    machine = serial_factory().connect()

    machine.printer.set_temperature_offset({"tool0": 5, "bed": -2})

    assert machine.printer.temperature_offsets == {"tool0": 5, "bed": -2}


def test_emergency_stop_and_repair(serial_factory):
    machine = serial_factory().connect()

    machine.printer.repair_communication()
    assert machine.printer._comm._clear_to_send.is_set()

    machine.printer.emergency_stop()

    assert machine.wait_for_written("M112")
    assert machine.wait_for_current_state(
        ConnectedPrinterState.CLOSED_WITH_ERROR, timeout=5
    )


def test_job_on_hold_requires_a_connection(serial_factory):
    machine = serial_factory().connect()

    with machine.printer.job_on_hold(blocking=False):
        assert machine.printer._comm.job_on_hold is True

    assert machine.printer.set_job_on_hold(True, blocking=False) is True
    assert machine.printer._comm.job_on_hold is True
    assert machine.printer.set_job_on_hold(False, blocking=False) is True
    assert machine.printer._comm.job_on_hold is False

    machine.printer.disconnect()
    assert machine.wait_for_current_state(ConnectedPrinterState.CLOSED)

    with pytest.raises(RuntimeError):
        machine.printer.job_on_hold()
    with pytest.raises(RuntimeError):
        machine.printer.set_job_on_hold(True)


# ---------------------------------------------------------------------------
# SD card files
# ---------------------------------------------------------------------------


def test_sd_file_listing_mount_and_unmount(serial_factory):
    machine = serial_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
    ).connect()
    # the fake firmware reports "SD card ok" for the initial M21
    assert machine.listener._wait(
        lambda: machine.printer.printer_files_mounted,
        machine.listener.available_event,
        5,
    )
    assert machine.listener.refreshed_event.wait(5)

    files = machine.printer.get_printer_files()
    by_path = {entry.path: entry for entry in files}
    assert by_path["TEST.GCO"].size == 1024
    assert by_path["OTHER.GCO"].display == "OTHER.GCO"

    # case-insensitive lookup by default
    assert machine.printer.get_printer_file("test.gco") is not None
    assert machine.printer.get_printer_file("nope.gco") is None

    machine.printer.unmount_printer_files()
    assert machine.wait_for_write(lambda line: line == "M22" or line.endswith("M22*"))
    assert machine.printer.printer_files_mounted is False

    machine.printer.mount_printer_files()
    assert machine.wait_for_written("M21")
    assert machine.listener._wait(
        lambda: machine.printer.printer_files_mounted,
        machine.listener.available_event,
        5,
    )


def test_sd_file_operations_require_a_ready_card(serial_factory):
    machine = serial_factory(globals_=SD_GLOBALS).connect()
    machine.printer._comm._sdAvailable = False

    with pytest.raises(connector_module.PrinterFilesUnavailableError):
        machine.printer.delete_printer_file("TEST.GCO")
    with pytest.raises(connector_module.PrinterFilesUnavailableError):
        machine.printer.unmount_printer_files()

    machine.printer.refresh_sd_files()  # no-op without a ready card
    assert machine.printer.get_printer_files() == []

    # mounting is allowed while the card is not ready yet
    machine.printer.mount_printer_files()
    assert machine.wait_for_written("M21")


def test_sd_file_delete_and_upload(serial_factory, tmp_path):
    machine = serial_factory(
        globals_=SD_GLOBALS,
        config={"waitToLoadSdFileList": False},
        sd_files=["UPLOAD.GCO 0"],
    ).connect()
    assert machine.listener._wait(
        lambda: bool(machine.printer.get_printer_files()),
        machine.listener.refreshed_event,
        5,
    )

    machine.printer.delete_printer_file("UPLOAD.GCO")
    assert machine.wait_for_write(lambda line: line.lower().strip() == "m30 upload.gco")

    path = write_gcode(tmp_path, ["G1 X1"], name="fresh.gcode")
    remote = machine.printer.upload_printer_file(str(path), "fresh.gcode")
    assert remote.startswith("fresh.")
    assert machine.listener.upload_started_event.wait(5)
    assert machine.listener.upload_done_event.wait(5)

    machine.printer.sanitize_file_name("My File.gcode")
    available = machine.printer.available_file_name(None, "fresh.gcode")
    assert isinstance(available, str)


def test_upload_rejects_unavailable_printer_and_reports_failure(serial_factory, tmp_path):
    machine = serial_factory(globals_=SD_GLOBALS).connect()
    path = write_gcode(tmp_path, ["G1 X1"])
    failures = MagicMock()

    # the fake firmware has not initialised an SD card
    machine.printer._comm._sdAvailable = False
    with pytest.raises(connector_module.PrinterFilesUnavailableError):
        machine.printer.upload_printer_file(
            str(path), "x.gcode", progress_callback=failures
        )
    failures.assert_called_once_with(failed=True)

    # no comm at all
    machine.printer._comm = None
    with pytest.raises(connector_module.PrinterFilesUnavailableError):
        machine.printer.upload_printer_file(str(path), "x.gcode")


def test_sanitize_and_available_name_need_a_connection(serial_factory):
    machine = serial_factory()
    with pytest.raises(connector_module.PrinterFilesUnavailableError):
        machine.printer.sanitize_file_name("x.gcode")
    with pytest.raises(connector_module.PrinterFilesUnavailableError):
        machine.printer.available_file_name(None, "x.gcode")


# ---------------------------------------------------------------------------
# connection metadata
# ---------------------------------------------------------------------------


def test_connection_preconditions_and_options(monkeypatch):
    descriptors = [
        {
            "port": "A",
            "id": "usb:0403:6001:ABC",
            "label": "FTDI adapter (A)",
            "vid": "0403",
            "pid": "6001",
            "serial": "ABC",
            "manufacturer": "FTDI",
            "product": "FT232R",
        },
        {
            "port": "B",
            "id": None,
            "label": "B",
            "vid": None,
            "pid": None,
            "serial": None,
            "manufacturer": None,
            "product": None,
        },
    ]
    monkeypatch.setattr(connector_module, "serialList", lambda: ["A", "B"])
    monkeypatch.setattr(connector_module, "baudrateList", lambda *a: [115200])
    monkeypatch.setattr(connector_module, "serialPortDescriptors", lambda: descriptors)
    monkeypatch.setattr(
        connector_module,
        "serialPortInfos",
        lambda: [
            SerialPortInfo(
                port="A",
                vid=0x0403,
                pid=0x6001,
                serial_number="ABC",
                manufacturer="FTDI",
                product="FT232R",
            ),
            SerialPortInfo(port="B"),
        ],
    )

    assert ConnectedSerialPrinter.connection_options() == {
        "port": ["A", "B"],
        "baudrate": [115200],
        "portDescriptors": descriptors,
    }
    assert ConnectedSerialPrinter.connection_preconditions_met({}) is True
    assert ConnectedSerialPrinter.connection_preconditions_met({"port": "AUTO"}) is True
    assert ConnectedSerialPrinter.connection_preconditions_met({"port": "A"}) is True
    assert ConnectedSerialPrinter.connection_preconditions_met({"port": "Z"}) is False
    # a stable identifier is only usable while its device is present
    assert (
        ConnectedSerialPrinter.connection_preconditions_met({"port": "usb:0403:6001:ABC"})
        is True
    )
    assert (
        ConnectedSerialPrinter.connection_preconditions_met({"port": "usb:0403:6001:XYZ"})
        is False
    )


def test_serial_printer_identifier_from_parameters_and_instance(
    serial_factory, monkeypatch
):
    infos = [
        SerialPortInfo(
            port="FAKE",
            vid=0x1A86,
            pid=0x7523,
            serial_number="1420",
        )
    ]
    monkeypatch.setattr(connector_module, "serialPortInfos", lambda: infos)

    assert (
        ConnectedSerialPrinter.printer_identifier_from_parameters(
            {"port": "usb:1a86:7523:1420"}
        )
        == "usb:1A86:7523:1420"
    )
    assert (
        ConnectedSerialPrinter.printer_identifier_from_parameters(
            {"port": "/dev/ttyUSB0"}
        )
        is None
    )
    assert (
        ConnectedSerialPrinter.printer_identifier_from_parameters({"port": "AUTO"})
        is None
    )
    assert ConnectedSerialPrinter.printer_identifier_from_parameters({}) is None

    machine = serial_factory(port="FAKE")
    assert machine.printer.printer_identifier == "usb:1A86:7523:1420"

    autodetect = serial_factory(port="AUTO")
    assert autodetect.printer.printer_identifier is None


def test_serial_set_printer_profile_updates_comm_profile(serial_factory):
    machine = serial_factory().connect()
    original = machine.printer._profile
    updated = dict(original, id="updated")

    machine.printer.set_printer_profile(updated)

    assert machine.printer._profile is updated
    assert machine.printer._comm._printer_profile is updated


def test_fan_speed_commands_are_not_forwarded_by_default(serial_factory):
    machine = serial_factory().connect()

    machine.printer.commands("M106 S128")
    assert machine.wait_for_written("M106 S128")
    machine.printer.commands("M107")
    assert machine.wait_for_written("M107")

    assert machine.printer._comm.last_fanspeed == 0
    assert machine.listener.fan_speeds == []


def test_fan_speed_commands_are_forwarded(serial_factory):
    machine = serial_factory(globals_={"feature": {"fanSpeed": True}}).connect()

    machine.printer.commands("M106 S128")
    assert machine.wait_for_written("M106 S128")
    assert machine.listener._wait(
        lambda: machine.listener.fan_speeds == [50],
        machine.listener.fan_speed_event,
        5,
    )
    assert machine.printer._comm.last_fanspeed == 128

    machine.printer.commands("M107")
    assert machine.wait_for_written("M107")
    assert machine.listener._wait(
        lambda: machine.listener.fan_speeds == [50, 0],
        machine.listener.fan_speed_event,
        5,
    )
    assert machine.printer._comm.last_fanspeed == 0


def test_position_and_recovery_updates_are_forwarded(serial_factory):
    machine = serial_factory().connect()

    machine.serial.feed_lines(DEFAULT_POSITION)

    assert machine.listener._wait(
        lambda: any("x" in position for position in machine.listener.positions),
        machine.listener.position_event,
        2,
    )
    assert machine.listener.positions[-1]["x"] == 10.0

    machine.printer.on_comm_record_fileposition(FileDestinations.LOCAL, "a.gcode", 42)
    assert machine.listener.recovery == [(machine.printer.current_job, 42)]
