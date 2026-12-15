"""Additional failure-mode coverage for the serial connector.

The existing protocol suite covers the happy paths and the basic resend
recovery. These tests concentrate on the edges: resend storms and history
limits, queue de-duplication and write retry limits, timeout recovery while
paused or printing from SD, and temperature reports arriving while a resend is
pending.
"""

from __future__ import annotations

import copy
import os
import re

import pytest
from _fakes.events import RecordingEventManager
from _fakes.serial import FakeSerial
from test_serial_comm_protocol import (
    CHECKSUM_CONFIG,
    DEFAULT_POSITION,
    TIMEOUT_CONFIG,
    MachineComHarness,
    _line_number_for,
    _strip_protocol,
    connect,
    write_gcode,
)

import octoprint.plugins.serial_connector.serial_comm as comm

STATE = comm.MachineCom
EVENTS = comm.Events
SD_GLOBALS = {"feature": {"sdSupport": True}}


@pytest.fixture
def machine_factory(monkeypatch):
    events = RecordingEventManager()
    monkeypatch.setattr(comm, "eventManager", lambda: events)

    def valid_file_type(filename, type=None, **kwargs):
        if not filename:
            return False
        _, extension = os.path.splitext(filename)
        return extension.lower() in {".g", ".gco", ".gcode"}

    monkeypatch.setattr(comm, "valid_file_type", valid_file_type)

    created: list[MachineComHarness] = []

    def factory(**kwargs):
        harness = MachineComHarness(**kwargs)
        harness.events = events
        created.append(harness)
        return harness

    yield factory

    for harness in reversed(created):
        harness.close()


def _count_command(machine, number, command):
    pattern = re.compile(rf"^N{number} {re.escape(command)}\*\d+$")
    return sum(1 for line in machine.written if pattern.match(line))


def _start_long_print(machine, tmp_path, lines=50):
    path = write_gcode(tmp_path, [f"G1 X{i}" for i in range(lines)])
    machine.comm.selectFile(str(path), False)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_write(lambda line: "G1 X0" in line)
    return path


def _feed_ok_until(machine, predicate, attempts=5, timeout=1.0):
    for _ in range(attempts):
        machine.serial.feed("ok")
        if machine.callback._wait(predicate, machine.responder.write_event, timeout):
            return True
    return False


def _observe_no_write(machine, duration=0.1):
    machine.responder.write_event.clear()
    machine.callback._wait(lambda: False, machine.responder.write_event, duration)


def _sd_machine(machine_factory, **kwargs):
    config = {"waitToLoadSdFileList": False}
    config.update(kwargs.pop("config", {}))
    machine = machine_factory(
        globals_=SD_GLOBALS,
        config=config,
        sd_files=["TEST.GCO 1024"],
        **kwargs,
    )
    connect(machine)
    machine.comm.selectFile("TEST.GCO", True)
    assert machine.callback.file_selected_event.wait(2)
    return machine


# ---------------------------------------------------------------------------
# resend storms and resend history limits
# ---------------------------------------------------------------------------


def test_same_line_resend_loop_errors_and_emergency_stops(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "supportResendsWithoutOk": "always",
            "maxConsecutiveResends": 2,
            "timeout": {"communication": 0.5},
            "maxCommunicationTimeouts": {"idle": 1, "printing": 1, "long": 1},
        }
    )
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    # First request establishes the repeated number, each further request
    # counts towards maxConsecutiveResends (2).
    for attempt in range(3):
        machine.serial.feed_lines(f"Resend: {number}")
        assert machine.callback._wait(
            lambda attempt=attempt: machine.comm.received_resends >= attempt + 1,
            machine.responder.write_event,
            2,
        )

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR)
    error = machine.callback.errors[-1]
    assert error["reason"] == "resend_loop"
    assert error["consequence"] == "emergency"
    assert "keeps requesting line" in error["error"]
    assert any("keeps requesting line" in line for line in machine.comm._terminal_log)
    assert any(_strip_protocol(line) == "M112" for line in machine.written)


def test_resend_ratio_not_reported_before_configured_start(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "supportResendsWithoutOk": "always",
            "resendRatioStart": 1000,
            "resendRatioThreshold": 1,
            "maxCommunicationTimeouts": {"idle": 5, "printing": 5, "long": 5},
        }
    )
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")
    machine.serial.feed_lines(f"Resend: {number}")
    assert machine.callback._wait(
        lambda: machine.comm.received_resends == 1,
        machine.responder.write_event,
        2,
    )

    # The ratio exceeds the threshold, but the configured start of 1000 has
    # not been reached, so the warning stays silent.
    assert machine.comm.transmitted_lines <= 1000
    assert machine.comm.resend_ratio > 0
    assert machine.comm._resend_ratio_reported is False
    assert not any("unreliable" in line.lower() for line in machine.comm._terminal_log)


def test_resend_ratio_warning_is_reported_only_once(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "supportResendsWithoutOk": "always",
            "resendRatioStart": 0,
            "resendRatioThreshold": 10,
            "maxConsecutiveResends": 100,
            "maxCommunicationTimeouts": {"idle": 5, "printing": 5, "long": 5},
        }
    )
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    for attempt in range(3):
        machine.serial.feed_lines(f"Resend: {number}")
        assert machine.callback._wait(
            lambda attempt=attempt: machine.comm.received_resends >= attempt + 1,
            machine.responder.write_event,
            2,
        )

    assert machine.comm._resend_ratio_reported is True
    messages = [
        line for line in machine.comm._terminal_log if "unreliable" in line.lower()
    ]
    assert len(messages) == 1
    assert "communication with the printer is unreliable" in messages[0]
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL


def test_resend_without_followup_ok_simulates_ok_after_timer(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "supportResendsWithoutOk": "detect",
            "timeout": {"communication": 1.0, "resendOk": 0.05},
            "maxCommunicationTimeouts": {"idle": 5, "printing": 5, "long": 5},
        }
    )
    connect(machine)

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    # The resend request intentionally has no trailing ok; the connector has to
    # synthesize one after the configured resendOk timeout to release the line.
    machine.serial.feed_lines(f"Resend: {number}")
    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )
    assert machine.comm.received_resends == 1
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_resend_request_for_evicted_line_is_tolerated_then_fails(machine_factory):
    machine = machine_factory(
        config={
            "sendChecksum": "always",
            "lastLineBufferSize": 1,
            "maxMalformedLines": 1,
        }
    )
    connect(machine)

    for index in range(3):
        machine.comm.sendCommand(f"G1 X{index}")
        assert machine.wait_for_write(lambda line, index=index: f"G1 X{index}" in line)
    first = _line_number_for(machine, "G1 X0")

    # The oldest line has fallen out of the one-entry history buffer, so the
    # request cannot be resolved and is only logged as a malformed line.
    before = list(machine.written)
    machine.serial.feed_lines(f"Resend: {first}")
    assert machine.callback._wait(
        lambda: machine.comm.received_resends >= 1,
        machine.responder.write_event,
        2,
    )
    assert machine.callback._wait(
        lambda: machine.comm._malformed_lines == 1,
        machine.responder.write_event,
        2,
    )
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []
    assert list(machine.written) == before

    # One more unusable request exceeds maxMalformedLines and runs the
    # configured error handling.
    machine.serial.feed_lines(f"Resend: {first}")
    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR)
    assert machine.callback.errors[-1]["reason"] == "firmware"
    assert "Could not determine which line" in machine.callback.errors[-1]["error"]
    assert any(_strip_protocol(line) == "M112" for line in machine.written)


# ---------------------------------------------------------------------------
# acknowledgement handling, queue limits and write retries
# ---------------------------------------------------------------------------


def test_ok_without_pending_command_is_inert(machine_factory):
    machine = machine_factory()
    connect(machine)

    # Let the configuration commands from the capability report drain first.
    assert machine.wait_for_written("M154 S5")
    _observe_no_write(machine)

    before = list(machine.written)
    machine.serial.feed_lines("ok", "ok N99 P4")
    _observe_no_write(machine)

    assert list(machine.written) == before
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []

    # A normal command still works after the stray acknowledgements.
    machine.comm.sendCommand("G1 X42")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "G1 X42")


def test_send_queue_rejects_duplicate_command_type(machine_factory):
    machine = machine_factory(config={"sendChecksum": "always"})
    connect(machine)
    machine.responder.hold("M117")

    assert machine.comm.sendCommand("M117 first", cmd_type="status") is True
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M117 first")
    assert machine.comm.sendCommand("M117 second", cmd_type="status") is True
    assert machine.comm.sendCommand("M117 third", cmd_type="status") is False

    machine.responder.release()
    machine.serial.feed("ok")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M117 second")
    machine.serial.feed_lines("ok", "ok")
    _observe_no_write(machine)

    assert sum(1 for line in machine.written if "M117 first" in line) == 1
    assert sum(1 for line in machine.written if "M117 second" in line) == 1
    assert not any("M117 third" in line for line in machine.written)
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


def test_command_queue_rejects_duplicate_type_while_printing(machine_factory, tmp_path):
    machine = machine_factory(config={"sendChecksum": "always"})
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    assert machine.comm.sendCommand("M117 one", cmd_type="status") is True
    assert machine.comm.sendCommand("M117 two", cmd_type="status") is False

    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M117 one" for line in machine.written),
    )
    machine.serial.feed_lines("ok", "ok")
    _observe_no_write(machine)

    assert sum(1 for line in machine.written if "M117 one" in line) == 1
    assert not any("M117 two" in line for line in machine.written)
    assert machine.comm.getState() == STATE.STATE_PRINTING
    assert machine.callback.errors == []

    machine.comm.cancelPrint()
    assert machine.callback.print_job_cancelled.wait(5)


class ChunkedSerial(FakeSerial):
    """Accepts at most ``chunk`` bytes per write, like a busy serial port."""

    def __init__(self, chunk=3):
        super().__init__()
        self.chunk = chunk
        self.write_calls = 0
        self._pending = bytearray()

    def write(self, data):
        self.write_calls += 1
        accepted = bytes(data[: self.chunk])
        self._pending.extend(accepted)
        while b"\n" in self._pending:
            index = self._pending.index(10) + 1
            line = bytes(self._pending[:index])
            del self._pending[:index]
            self.written.append(line)
            if self.on_write is not None:
                self.on_write(self, line)
        return len(accepted)


def test_partial_serial_writes_are_reassembled(machine_factory):
    machine = machine_factory()
    serial = ChunkedSerial(chunk=3)
    serial.on_write = machine.responder._on_write
    machine.serial = serial
    machine.responder.serial = serial
    connect(machine)

    serial.write_calls = 0
    machine.comm.sendCommand("G1 X1 Y2")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "G1 X1 Y2")

    assert serial.write_calls > 1
    matching = [line for line in machine.written if _strip_protocol(line) == "G1 X1 Y2"]
    assert matching == ["G1 X1 Y2"]
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []


class StuckSerial(FakeSerial):
    def __init__(self):
        super().__init__()
        self.stuck = False
        self.write_calls = 0

    def write(self, data):
        self.write_calls += 1
        if self.stuck:
            return 0
        return super().write(data)


def test_write_failure_after_max_passes_closes_with_error(machine_factory):
    machine = machine_factory(config={"maxWritePasses": 0})
    serial = StuckSerial()
    serial.on_write = machine.responder._on_write
    machine.serial = serial
    machine.responder.serial = serial
    connect(machine)

    written_before = list(machine.written)
    serial.stuck = True
    machine.comm.sendCommand("G1 X1")

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR)
    assert machine.comm.getErrorString() == "Could not write to serial port"
    assert any(
        "Could not write anything to the serial port" in line
        for line in machine.comm._terminal_log
    )
    assert machine.written == written_before


# ---------------------------------------------------------------------------
# timeouts and transport failures during pause and SD printing
# ---------------------------------------------------------------------------


def _timeout_config(position_log_wait=0.1):
    config = copy.deepcopy(TIMEOUT_CONFIG)
    config["timeout"]["positionLogWait"] = position_log_wait
    return config


def _pause_print(machine):
    machine.responder.hold("G1", "M400", "M114")
    assert machine.comm.isPrinting()
    machine.serial.feed_lines("// action:pause")
    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    machine.serial.feed("ok")
    assert machine.wait_for_write(lambda line: _strip_protocol(line) == "M400")
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )
    machine.serial.feed_lines(DEFAULT_POSITION)
    machine.serial.feed("ok")
    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)


def test_pause_preparation_timeout_when_m114_is_never_answered(machine_factory, tmp_path):
    machine = machine_factory(
        config=_timeout_config(position_log_wait=0.2),
    )
    connect(machine)
    machine.responder.hold("G1", "M400", "M114")
    _start_long_print(machine, tmp_path)

    machine.comm.setPause(True)
    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M400" for line in machine.written),
    )
    # Acknowledge M400 so M114 is sent, then never answer M114 at all.
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )

    assert machine.callback.print_job_paused.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_PAUSED)
    assert machine.comm.isPaused()
    assert not machine.comm.pause_position.valid
    assert any("continuing without it" in line for line in machine.comm._terminal_log)
    assert sum(1 for line in machine.written if _strip_protocol(line) == "M114") == 1


def test_pause_without_position_logging_skips_preparation_commands(
    machine_factory, tmp_path
):
    machine = machine_factory(config={"logPositionOnPause": False})
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.comm.setPause(True)
    assert machine.callback.wait_for_state(STATE.STATE_PAUSING)
    assert _feed_ok_until(machine, lambda: machine.comm.getState() == STATE.STATE_PAUSED)

    assert machine.callback.print_job_paused.wait(5)
    assert not any(_strip_protocol(line) == "M400" for line in machine.written)
    assert not any(_strip_protocol(line) == "M114" for line in machine.written)
    assert not machine.comm.pause_position.valid


def test_cancel_preparation_timeout_still_cancels(machine_factory, tmp_path):
    machine = machine_factory(
        config={
            **_timeout_config(position_log_wait=0.2),
            "logPositionOnCancel": True,
        }
    )
    connect(machine)
    machine.responder.hold("G1", "M400", "M114")
    _start_long_print(machine, tmp_path)

    machine.comm.cancelPrint()
    assert machine.callback.wait_for_state(STATE.STATE_CANCELLING)
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M400" for line in machine.written),
    )
    assert _feed_ok_until(
        machine,
        lambda: any(_strip_protocol(line) == "M114" for line in machine.written),
    )

    assert machine.callback.print_job_cancelled.wait(5)
    assert machine.wait_for_current_state(STATE.STATE_OPERATIONAL)
    assert not machine.comm.cancel_position.valid
    assert any("continuing without it" in line for line in machine.comm._terminal_log)


def test_go_awol_while_paused_times_out_and_tickles(machine_factory, tmp_path):
    machine = machine_factory(config=_timeout_config(position_log_wait=0.1))
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)
    _pause_print(machine)

    machine.responder.release()
    machine.responder.auto_ok = False

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR, timeout=10)
    assert "consecutive" in machine.comm.getErrorString().lower()
    assert any(_strip_protocol(line) == "M105" for line in machine.written)
    assert any(
        payload and payload.get("reason") == "timeout"
        for name, payload in machine.events.fired
        if name == EVENTS.ERROR
    )


def test_go_awol_while_sd_printing_times_out_and_tickles(machine_factory):
    machine = _sd_machine(
        machine_factory,
        config=_timeout_config(position_log_wait=0.1),
    )
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_written("M24")

    machine.responder.auto_ok = False

    assert machine.callback.wait_for_state(STATE.STATE_CLOSED_WITH_ERROR, timeout=10)
    assert "consecutive" in machine.comm.getErrorString().lower()
    assert any(_strip_protocol(line) == "M105" for line in machine.written)
    assert any(
        payload and payload.get("reason") == "timeout"
        for name, payload in machine.events.fired
        if name == EVENTS.ERROR
    )


def test_action_disconnect_while_printing_keeps_streaming(machine_factory, tmp_path):
    machine = machine_factory()
    connect(machine)
    machine.responder.hold("G1")
    _start_long_print(machine, tmp_path)

    machine.serial.feed_lines("// action:disconnect")

    assert machine.callback.force_disconnect.wait(2)
    assert machine.comm.getState() == STATE.STATE_PRINTING
    assert not machine.callback.print_job_cancelled.is_set()
    assert machine.callback.errors == []
    assert not any(_strip_protocol(line) == "M400" for line in machine.written)

    machine.comm.cancelPrint()
    assert machine.callback.print_job_cancelled.wait(5)


def test_action_disconnect_while_sd_printing_keeps_sd_print_active(machine_factory):
    machine = _sd_machine(machine_factory)
    machine.comm.startPrint()
    assert machine.callback.wait_for_state(STATE.STATE_PRINTING)
    assert machine.wait_for_written("M24")

    machine.serial.feed_lines("// action:disconnect")

    assert machine.callback.force_disconnect.wait(2)
    assert machine.comm.getState() == STATE.STATE_PRINTING
    assert machine.comm.isSdPrinting()
    assert not machine.callback.print_job_cancelled.is_set()
    assert machine.callback.errors == []
    assert not any(_strip_protocol(line) == "M26 S0" for line in machine.written)

    machine.comm.cancelPrint()
    assert machine.callback.print_job_cancelled.wait(5)


# ---------------------------------------------------------------------------
# multi-extruder temperature reporting interleaved with resends
# ---------------------------------------------------------------------------


def test_multi_extruder_temperatures_interleaved_with_resend(machine_factory):
    machine = machine_factory(
        profile={
            "extruder": {
                "count": 2,
                "sharedNozzle": False,
                "offsets": [(0.0, 0.0), (0.0, 0.0)],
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
        },
        config=CHECKSUM_CONFIG,
    )
    connect(machine)

    machine.serial.feed_lines("T0:190.0 /200.0 T1:210.0 /220.0 B:60.0 /60.0")
    assert machine.callback._wait(
        lambda: machine.comm.getTemp().get(0) == (190.0, 200.0)
        and machine.comm.getTemp().get(1) == (210.0, 220.0)
        and machine.comm.getBedTemp() == (60.0, 60.0),
        machine.callback.temperature_event,
        2,
    )

    machine.comm.sendCommand("G1 X1")
    assert machine.wait_for_write(lambda line: "G1 X1" in line)
    number = _line_number_for(machine, "G1 X1")

    # Request a resend, then deliver multi-extruder reports before the ok that
    # completes the resend cycle, in both T0/T1 and single-tool formulations.
    machine.serial.feed_lines(f"Resend: {number}")
    machine.serial.feed_lines(
        "T0:195.0 /200.0 T1:215.0 /220.0 B:61.0 /60.0",
        "T0:196.0 /200.0 T1:216.0 /220.0 B:62.0 /60.0",
    )
    assert machine.callback._wait(
        lambda: machine.comm.getTemp().get(0) == (196.0, 200.0)
        and machine.comm.getTemp().get(1) == (216.0, 220.0)
        and machine.comm.getBedTemp() == (62.0, 60.0),
        machine.callback.temperature_event,
        2,
    )
    assert machine.callback._wait(
        lambda: _count_command(machine, number, "G1 X1") == 2,
        machine.responder.write_event,
        5,
    )
    machine.serial.feed("ok")

    # Switch to T1 and make sure a bare "T:" report lands on the active tool
    # without overwriting T0, while the resend statistics stay intact.
    machine.comm.sendCommand("T1")
    assert machine.callback._wait(
        lambda: machine.comm.getCurrentTool() == 1,
        machine.callback.state_event,
        2,
    )
    machine.serial.feed_lines("T:217.0 /220.0 B:62.0 /60.0")
    assert machine.callback._wait(
        lambda: machine.comm.getTemp().get(1) == (217.0, 220.0),
        machine.callback.temperature_event,
        2,
    )
    assert machine.comm.getTemp()[0] == (196.0, 200.0)
    assert machine.comm.last_temperature.bed == (62.0, 60.0)
    assert machine.comm.received_resends == 1
    assert machine.comm.getState() == STATE.STATE_OPERATIONAL
    assert machine.callback.errors == []
