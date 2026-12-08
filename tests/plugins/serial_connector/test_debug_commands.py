"""Failure-mode matrix for the virtual printer's ``!!DEBUG:`` commands.

Every row drives a real :class:`~octoprint.plugins.serial_connector.serial_comm.MachineCom`
against a real :class:`~octoprint.plugins.virtual_printer.virtual.VirtualPrinter`.
The two are connected through an in-memory transport that only forwards bytes, so
the monitor, the send loop, the line number and checksum handling and the virtual
printer's own command parser all run unmodified.

The debug command itself is injected directly into the virtual printer, the way an
operator's terminal would send it to the device. Its effect then travels back over
the transport and the row asserts what the host did with it: the commands it sent,
the events it fired and the state it ended up in.

No test sleeps. Waits are driven by the connector's own events; the only real time
is the connector's configured communication timeout (about a second in the timeout
rows). The printing rows use ``G4`` dwell lines so the simulated device holds the
print open; that is device timing, not a sleep in the test.
"""

from __future__ import annotations

import copy
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from _fakes.events import RecordingEventManager
from _fakes.plugins import RecordingPluginManager
from test_serial_comm_protocol import (
    FakeSerialSettings,
    RecordingCallback,
    _strip_protocol,
    default_profile,
)

import octoprint.plugins.serial_connector.serial_comm as comm
import octoprint.plugins.virtual_printer.virtual as virtual
from octoprint.plugins.virtual_printer import VirtualPrinterConfig

STATE = comm.MachineCom
EVENTS = comm.Events

DEFAULT_FIRMWARE_WAIT = 5
STATE_WAIT = 5

# Short on purpose: a timeout row must not spend seconds waiting for the connector's
# default 30 s communication timeout to expire.
SERIAL_CONFIG = {
    "sendChecksum": "always",
    "supportResendsWithoutOk": "always",
    "timeout": {
        "communication": 0.1,
        "temperature": 60.0,
        "temperatureTargetSet": 60.0,
        # The connector takes max(communication, temperature + 1); queue rows keep
        # that long on purpose, timeout rows shorten it through fast_timeout.
        "temperatureAutoreport": 0.0,
        # Pause completion falls back to this timer when the M114 response cannot be
        # parsed. Keep it short so the paused states are set up quickly.
        "positionLogWait": 0.1,
        "resendOk": 0.1,
    },
    "maxCommunicationTimeouts": {"idle": 1, "printing": 1, "long": 1},
    "externalHeatupDetection": False,
}

GLOBALS = {"feature": {"sdSupport": True}}

PRINT_LINE = "G4 P100"


class VirtualPrinterSettings:
    """The settings surface the virtual printer reads, backed by its schema."""

    def __init__(self, values: dict, virtual_sd: Path):
        self.values = values
        self.virtual_sd = virtual_sd

    def _lookup(self, path):
        value = self.values
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None, merged=False, asdict=False):
        try:
            return copy.deepcopy(self._lookup(path))
        except (KeyError, TypeError):
            return defaults

    def get_int(self, path, default=0):
        value = self.get(path, default)
        return int(value) if value is not None else default

    def get_float(self, path, default=0.0):
        value = self.get(path, default)
        return float(value) if value is not None else default

    def get_boolean(self, path, default=False):
        return bool(self.get(path, default))

    def global_get_basefolder(self, key):
        return str(self.virtual_sd)


class VirtualSerial:
    """The pyserial surface, forwarding to a live :class:`VirtualPrinter`."""

    def __init__(self, printer: virtual.VirtualPrinter):
        self.printer = printer
        self.port = "VIRTUAL"
        self.baudrate = 115200
        self.timeout = 0.05
        self.write_timeout = 0.05
        self.is_open = True
        self.written: list[bytes] = []
        self.write_event = threading.Event()

    def write(self, data):
        self.written.append(bytes(data))
        self.write_event.set()
        return self.printer.write(data)

    def readline(self):
        return self.printer.readline()

    def reset_input_buffer(self):
        pass

    def close(self):
        self.is_open = False


class DebugHarness:
    """A connected host and device pair, plus the assertions the matrix uses."""

    def __init__(
        self,
        tmp_path: Path,
        events: RecordingEventManager,
        *,
        fast_timeout: bool = False,
    ):
        self.tmp_path = tmp_path
        self.callback = RecordingCallback()
        self.events = events
        self.plugin_manager = RecordingPluginManager()

        self.virtual_sd = tmp_path / "virtual_sd"
        self.virtual_sd.mkdir(exist_ok=True)

        values = VirtualPrinterConfig().model_dump()
        values.update(
            {
                "simulateReset": False,
                "sendWait": False,
                "enable_eeprom": False,
                # The default simulated errors fire at lines 100/105/110/115 and would
                # make a five line test nondeterministic.
                "simulated_errors": [],
                "resend_ratio": 0,
                "sendBusy": False,
            }
        )
        self.virtual = virtual.VirtualPrinter(
            VirtualPrinterSettings(values, self.virtual_sd),
            None,
            data_folder=str(tmp_path),
            read_timeout=0.01,
            write_timeout=2,
        )
        self.serial = VirtualSerial(self.virtual)
        self.sent: list[str] = []
        self._virtual_send = self.virtual._send

        def record(line):
            self.sent.append(str(line))
            return self._virtual_send(line)

        self.virtual._send = record

        config = copy.deepcopy(SERIAL_CONFIG)
        if fast_timeout:
            # The idle and printing communication timeouts are derived from the
            # temperature timeout, so a timeout row has to shorten that one too.
            for key in ("temperature", "temperatureTargetSet", "temperatureAutoreport"):
                config["timeout"][key] = 0.0

        self.comm = comm.MachineCom(
            "_default",
            callback=self.callback,
            settings=FakeSerialSettings(config=config, globals_=GLOBALS),
            plugin_manager=self.plugin_manager,
        )
        self.comm._printer_profile = default_profile()
        self.comm._port = "VIRTUAL"
        self.comm._baudrate = 115200
        self.comm._open_serial = self._open_serial

        self.debug_commands: list[str] = []
        self._closed = False
        self._tick = threading.Event()

    # -- lifecycle -----------------------------------------------------

    def _open_serial(self, port, baudrate, *args, **kwargs):
        self.serial.reset_input_buffer()
        self.comm._serial = self.serial
        return True

    def connect(self):
        self.comm.start()
        assert self.callback.wait_for_state(STATE.STATE_OPERATIONAL, timeout=STATE_WAIT)
        assert self.callback._wait(
            lambda: bool(self.callback.firmware_info),
            self.callback.firmware_event,
            DEFAULT_FIRMWARE_WAIT,
        )
        self.wait_quiet()
        return self

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.comm.close(wait=False)
        except Exception:
            pass
        for thread in (self.comm.monitoring_thread, self.comm.sending_thread):
            if thread.is_alive():
                thread.join(2)

        # Let the buffer worker drain before its queue is torn down; otherwise it can
        # race `close()` between get() and task_done() and log a thread exception.
        stop = time.monotonic() + 2.0
        while (
            self.virtual.buffered is not None
            and self.virtual.buffered.unfinished_tasks
            and time.monotonic() < stop
        ):
            self._tick.wait(0.01)
        self.virtual.close()

    # -- driving the device -------------------------------------------

    def debug(self, command: str):
        """Inject ``!!DEBUG:<command>`` into the virtual printer."""
        self.debug_commands.append(command)
        return self.virtual.write(f"!!DEBUG:{command}\n".encode())

    def send(self, command: str):
        return self.comm.sendCommand(command)

    # -- reading the result -------------------------------------------

    @property
    def trace(self) -> list[str]:
        return [_strip_protocol(line) for line in self._decoded_written() if line]

    def _decoded_written(self) -> list[str]:
        return [
            line.decode("ascii", errors="replace").strip() for line in self.serial.written
        ]

    def count(self, command: str) -> int:
        return sum(1 for line in self.trace if line == command)

    def state(self) -> int:
        return self.comm.getState()

    def event_names(self) -> list[str]:
        return self.events.names()

    def wait_state(self, state, timeout=STATE_WAIT):
        return self.callback.wait_for_state(state, timeout=timeout)

    def wait_command(self, command: str, count=1, timeout=STATE_WAIT):
        return self.callback._wait(
            lambda: self.count(command) >= count, self.serial.write_event, timeout
        )

    def wait_message(self, fragment: str, timeout=STATE_WAIT):
        return self.callback._wait(
            lambda: any(fragment in message for message in self.callback.messages),
            self.callback.message_event,
            timeout,
        )

    def wait_virtual(self, predicate, timeout=STATE_WAIT):
        """Wait until the simulator's internal state satisfies ``predicate``."""
        return self.callback._wait(predicate, self.callback.state_event, timeout)

    def wait_sent(self, fragment: str, timeout=STATE_WAIT):
        """Wait until the simulator emitted ``fragment`` and the host consumed it."""
        assert self.callback._wait(
            lambda: any(fragment in line for line in self.sent),
            self.callback.state_event,
            timeout,
        ), f"simulator never sent {fragment!r}"
        return self.callback._wait(
            lambda: self.virtual.outgoing.empty(),
            self.callback.state_event,
            timeout,
        )

    def wait_quiet(self, timeout=1.0):
        """Wait for both queues to drain and for the wire to go quiet."""

        def idle():
            return (
                not self.comm._send_queue.qsize()
                and self.comm._command_queue.empty()
                and self.comm._job_queue.empty()
            )

        self.callback._wait(idle, self.callback.state_event, timeout)
        # Observation window: no write for 10 ms. The predicate is false on purpose,
        # so _wait polls until its timeout instead of sleeping on the test thread.
        self.callback._wait(lambda: False, self.serial.write_event, 0.01)

    def assert_no_reaction(self):
        before_state = self.state()
        before_events = tuple(self.event_names())
        before_trace = len(self.trace)
        self.wait_quiet()
        assert self.state() == before_state
        assert tuple(self.event_names()) == before_events
        assert len(self.trace) == before_trace


# ---------------------------------------------------------------------------
# state builders
# ---------------------------------------------------------------------------


def _print_file(harness: DebugHarness) -> Path:
    path = harness.tmp_path / "matrix.gcode"
    if not path.exists():
        # Each G4 blocks the simulator for 100 ms, so the host stays in PRINTING
        # for minutes while the debug command is delivered between lines.
        path.write_text(f"{PRINT_LINE}\n" * 2000, encoding="utf-8")
    return path


def _start_printing(harness: DebugHarness) -> DebugHarness:
    path = _print_file(harness)
    harness.comm.selectFile(str(path), False)
    assert harness.callback.file_selected_event.wait(2)
    harness.comm.startPrint()
    assert harness.wait_state(STATE.STATE_PRINTING)
    assert harness.wait_command(PRINT_LINE)
    return harness


def build_idle(harness: DebugHarness) -> DebugHarness:
    return harness.connect()


def build_printing(harness: DebugHarness) -> DebugHarness:
    harness.connect()
    return _start_printing(harness)


def build_paused(harness: DebugHarness) -> DebugHarness:
    harness.connect()
    _start_printing(harness)
    harness.debug("action_pause")
    assert harness.wait_state(STATE.STATE_PAUSED)
    assert harness.callback._wait(
        lambda: harness.callback.print_job_paused.is_set(),
        harness.callback.state_event,
        2,
    )
    return harness


def build_error(harness: DebugHarness) -> DebugHarness:
    harness.connect()
    harness.comm.close(is_error=True)
    assert harness.wait_state(STATE.STATE_CLOSED_WITH_ERROR)
    # Drop the disconnect/error events of the setup itself; a row only cares about
    # what its command does to an already dead host.
    harness.events.clear()
    return harness


BUILDERS = {
    "idle": build_idle,
    "printing": build_printing,
    "paused": build_paused,
    "error": build_error,
}


# ---------------------------------------------------------------------------
# assertions shared by rows
# ---------------------------------------------------------------------------


def expect_closed_with_error(harness: DebugHarness):
    assert harness.wait_state(STATE.STATE_CLOSED_WITH_ERROR)
    assert harness.comm.getErrorString()


def expect_error(harness: DebugHarness):
    assert harness.wait_state(STATE.STATE_CLOSED_WITH_ERROR)
    assert {EVENTS.ERROR, EVENTS.E_STOP} & set(harness.event_names())


def expect_resend(harness: DebugHarness, command: str):
    assert harness.wait_command(command, count=2)
    harness.wait_quiet()
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


# ---------------------------------------------------------------------------
# rows: idle
# ---------------------------------------------------------------------------


def idle_dont_answer(harness: DebugHarness):
    harness.debug("dont_answer")
    assert harness.wait_virtual(lambda: harness.virtual._dont_answer)
    harness.send("G1 X1")
    # One lost acknowledgement is not retried on the wire and does not raise an
    # error immediately; the host sits in its communication timeout.
    harness.wait_quiet()
    assert harness.count("G1 X1") == 1
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()
    assert harness.wait_virtual(lambda: harness.virtual._dont_answer is False)


def idle_go_awol(harness: DebugHarness):
    harness.debug("go_awol")
    assert harness.wait_virtual(lambda: harness.virtual._debug_awol)
    harness.send("G1 X2")
    expect_error(harness)
    assert harness.virtual._debug_awol is True
    assert harness.count("G1 X2") >= 1


def idle_drop_connection(harness: DebugHarness):
    harness.debug("drop_connection")
    assert harness.wait_virtual(lambda: harness.virtual._debug_drop_connection)
    harness.send("G1 X3")
    expect_closed_with_error(harness)


def idle_action_disconnect(harness: DebugHarness):
    harness.debug("action_disconnect")
    assert harness.callback.force_disconnect.wait(2)
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()
    assert harness.count("M400") == 0


def idle_action_pause(harness: DebugHarness):
    harness.debug("action_pause")
    assert harness.wait_sent("// action:pause")
    assert harness.state() == STATE.STATE_OPERATIONAL
    harness.assert_no_reaction()
    assert not harness.callback.print_job_paused.is_set()
    assert harness.count("M400") == 0


def idle_action_resume(harness: DebugHarness):
    harness.debug("action_resume")
    assert harness.wait_sent("// action:resume")
    harness.assert_no_reaction()
    assert not harness.callback.print_job_resumed.is_set()


def idle_trigger_resend_lineno(harness: DebugHarness):
    harness.send("G1 X1")
    assert harness.wait_command("G1 X1")
    harness.debug("trigger_resend_lineno")
    assert harness.wait_virtual(lambda: bool(harness.virtual._prepared_errors))
    harness.send("G1 X2")
    expect_resend(harness, "G1 X1")
    assert harness.count("G1 X2") >= 1


def idle_trigger_resend_checksum(harness: DebugHarness):
    harness.send("G1 X1")
    assert harness.wait_command("G1 X1")
    harness.debug("trigger_resend_checksum")
    assert harness.wait_virtual(lambda: bool(harness.virtual._prepared_errors))
    harness.send("G1 X2")
    expect_resend(harness, "G1 X1")


def idle_trigger_missing_checksum(harness: DebugHarness):
    harness.send("G1 X1")
    assert harness.wait_command("G1 X1")
    harness.debug("trigger_missing_checksum")
    assert harness.wait_virtual(lambda: bool(harness.virtual._prepared_errors))
    harness.send("G1 X2")
    expect_resend(harness, "G1 X1")


def idle_trigger_missing_lineno(harness: DebugHarness):
    harness.send("G1 X1")
    assert harness.wait_command("G1 X1")
    harness.debug("trigger_missing_lineno")
    assert harness.wait_virtual(lambda: bool(harness.virtual._prepared_errors))
    harness.send("G1 X2")
    harness.send("G1 X3")
    # The device never acknowledges X2; only the recoverable "no line number"
    # error, which the host turns into an ok, lets X3 out.
    assert harness.wait_command("G1 X3")
    harness.wait_quiet()
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


def idle_trigger_fatal_error_marlin(harness: DebugHarness):
    harness.debug("trigger_fatal_error_marlin")
    expect_error(harness)
    assert harness.count("M112") >= 1


def idle_trigger_fatal_error_repetier(harness: DebugHarness):
    harness.debug("trigger_fatal_error_repetier")
    expect_error(harness)
    assert harness.count("M112") >= 1


def idle_mintemp_error(harness: DebugHarness):
    harness.debug("mintemp_error")
    expect_error(harness)
    assert harness.count("M112") >= 1


def idle_maxtemp_error(harness: DebugHarness):
    harness.debug("maxtemp_error")
    expect_error(harness)
    assert harness.count("M112") >= 1


def idle_toggle_klipper_connection(harness: DebugHarness):
    harness.debug("toggle_klipper_connection")
    assert harness.wait_virtual(lambda: harness.virtual._broken_klipper_connection)
    harness.send("G1 X4")
    expect_error(harness)
    assert harness.count("M112") >= 1
    assert harness.virtual._broken_klipper_connection is True
    assert harness.count("G1 X4") >= 1


def idle_resend_ratio(harness: DebugHarness):
    harness.debug("resend_ratio 50")
    assert harness.callback._wait(
        lambda: harness.virtual._resend_every_n == 2,
        harness.callback.state_event,
        2,
    )
    for index in range(6):
        harness.send(f"G1 X{10 + index}")
    assert harness.wait_command("G1 X15")
    assert harness.callback._wait(
        lambda: harness.comm.received_resends >= 1,
        harness.callback.state_event,
        2,
    )
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


def idle_prepare_ok(harness: DebugHarness):
    harness.debug("prepare_ok ok N42 P0")
    assert harness.wait_virtual(lambda: len(harness.virtual._prepared_oks) == 1)
    harness.send("G1 X5")
    assert harness.wait_command("G1 X5")
    harness.wait_quiet()
    assert harness.count("G1 X5") == 1
    assert harness.state() == STATE.STATE_OPERATIONAL
    # The prepared ok was consumed instead of a generated one.
    assert harness.virtual._prepared_oks == []


def idle_rerequest_last(harness: DebugHarness):
    harness.send("G1 X1")
    assert harness.wait_command("G1 X1")
    harness.debug("rerequest_last")
    assert harness.wait_virtual(lambda: harness.virtual._rerequest_last)
    harness.send("G1 X2")
    assert harness.wait_command("G1 X2", count=3)
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


def idle_reset(harness: DebugHarness):
    harness.send("G1 X1")
    assert harness.wait_command("G1 X1")
    harness.wait_quiet()
    harness.debug("reset")
    # `reset` clears the simulator's incoming queue, so wait until it has been
    # processed before sending the next command or the command is lost.
    assert harness.callback._wait(
        lambda: harness.virtual.lastN == 0,
        harness.callback.state_event,
        2,
    )
    # The device forgot its line counter; the host's next line is rejected and the
    # host resends the last acknowledged one.
    harness.send("G1 X2")
    assert harness.wait_command("G1 X1", count=2)
    harness.wait_quiet()
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


def idle_unbusy(harness: DebugHarness):
    # Pretend the busy loop is active so the command has something to clear.
    harness.virtual._busy = "processing"
    harness.debug("unbusy")
    assert harness.wait_virtual(lambda: harness.virtual._busy is None)
    harness.assert_no_reaction()


def _write_sd_file(harness: DebugHarness, name: str, content: str) -> None:
    (harness.virtual_sd / name).write_text(content, encoding="utf-8")


def idle_select_sd(harness: DebugHarness):
    _write_sd_file(harness, "test.gcode", "M105\n")
    harness.debug("select_sd test.gcode")
    assert harness.wait_message("File selected")
    harness.wait_quiet()
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()
    assert harness.virtual._selectedSdFile is not None


def idle_start_sd(harness: DebugHarness):
    _write_sd_file(harness, "test.gcode", "M105\n")
    harness.debug("start_sd test.gcode")
    assert harness.wait_message("Done printing file")
    harness.wait_quiet()
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


def idle_cancel_sd(harness: DebugHarness):
    _write_sd_file(harness, "slow.gcode", "G1 X1 F60\n" * 200)
    harness.debug("start_sd slow.gcode")
    assert harness.callback._wait(
        lambda: harness.virtual._sdPrinter is not None,
        harness.callback.state_event,
        2,
    )
    harness.debug("cancel_sd")
    assert harness.wait_message("Done printing file")
    harness.wait_quiet()
    assert harness.virtual._sdPrinter is None
    # Let queued G1 moves finish before teardown tears the buffer queue down.
    assert harness.callback._wait(
        lambda: harness.virtual.buffered.unfinished_tasks == 0,
        harness.callback.state_event,
        3,
    )
    assert harness.state() == STATE.STATE_OPERATIONAL
    assert EVENTS.ERROR not in harness.event_names()


# ---------------------------------------------------------------------------
# rows: printing
# ---------------------------------------------------------------------------


def printing_action_pause(harness: DebugHarness):
    harness.debug("action_pause")
    assert harness.wait_state(STATE.STATE_PAUSED)
    assert harness.callback._wait(
        lambda: harness.callback.print_job_paused.is_set(),
        harness.callback.state_event,
        2,
    )
    assert harness.count("M400") >= 1
    assert harness.count("M114") >= 1


def printing_action_resume(harness: DebugHarness):
    harness.debug("action_resume")
    assert harness.wait_sent("// action:resume")
    # Already running: the resume is a no-op and the job keeps streaming.
    assert harness.state() == STATE.STATE_PRINTING
    assert not harness.callback.print_job_paused.is_set()
    assert not harness.callback.print_job_resumed.is_set()


def printing_trigger_resend_checksum(harness: DebugHarness):
    harness.debug("trigger_resend_checksum")
    assert harness.wait_command(PRINT_LINE, count=2)
    harness.wait_quiet()
    assert harness.state() == STATE.STATE_PRINTING
    assert EVENTS.ERROR not in harness.event_names()


def printing_trigger_missing_lineno(harness: DebugHarness):
    before = harness.comm._transmitted_lines
    harness.debug("trigger_missing_lineno")
    assert harness.callback._wait(
        lambda: harness.comm._transmitted_lines >= before + 5,
        harness.serial.write_event,
        STATE_WAIT,
    )
    assert harness.state() == STATE.STATE_PRINTING
    assert EVENTS.ERROR not in harness.event_names()


def printing_trigger_fatal_error_marlin(harness: DebugHarness):
    harness.debug("trigger_fatal_error_marlin")
    expect_error(harness)
    assert harness.count("M112") >= 1


def printing_drop_connection(harness: DebugHarness):
    harness.debug("drop_connection")
    expect_closed_with_error(harness)


def printing_go_awol(harness: DebugHarness):
    harness.debug("go_awol")
    expect_error(harness)


def printing_toggle_klipper_connection(harness: DebugHarness):
    harness.debug("toggle_klipper_connection")
    expect_error(harness)


def printing_maxtemp_error(harness: DebugHarness):
    harness.debug("maxtemp_error")
    expect_error(harness)


def printing_resend_ratio(harness: DebugHarness):
    harness.debug("resend_ratio 50")
    assert harness.callback._wait(
        lambda: harness.virtual._resend_every_n == 2,
        harness.callback.state_event,
        2,
    )
    assert harness.wait_command(PRINT_LINE, count=3)
    assert harness.callback._wait(
        lambda: harness.comm.received_resends >= 1,
        harness.callback.state_event,
        2,
    )
    assert harness.state() == STATE.STATE_PRINTING
    assert EVENTS.ERROR not in harness.event_names()


def printing_rerequest_last(harness: DebugHarness):
    harness.debug("rerequest_last")
    assert harness.wait_command(PRINT_LINE, count=3)
    assert harness.state() == STATE.STATE_PRINTING
    assert EVENTS.ERROR not in harness.event_names()


# ---------------------------------------------------------------------------
# rows: paused
# ---------------------------------------------------------------------------


def paused_action_resume(harness: DebugHarness):
    harness.debug("action_resume")
    assert harness.wait_state(STATE.STATE_PRINTING)
    assert harness.callback._wait(
        lambda: harness.callback.print_job_resumed.is_set(),
        harness.callback.state_event,
        2,
    )


def paused_action_pause(harness: DebugHarness):
    harness.debug("action_pause")
    assert harness.wait_sent("// action:pause")
    harness.assert_no_reaction()
    assert harness.state() == STATE.STATE_PAUSED


def paused_trigger_fatal_error_marlin(harness: DebugHarness):
    harness.debug("trigger_fatal_error_marlin")
    expect_error(harness)
    assert harness.count("M112") >= 1


def paused_drop_connection(harness: DebugHarness):
    harness.debug("drop_connection")
    expect_closed_with_error(harness)


def paused_action_disconnect(harness: DebugHarness):
    harness.debug("action_disconnect")
    assert harness.callback.force_disconnect.wait(2)
    assert harness.state() == STATE.STATE_PAUSED
    assert EVENTS.ERROR not in harness.event_names()


def paused_mintemp_error(harness: DebugHarness):
    harness.debug("mintemp_error")
    expect_error(harness)
    assert harness.count("M112") >= 1


# ---------------------------------------------------------------------------
# rows: host already closed with an error
# ---------------------------------------------------------------------------


def error_action_resume(harness: DebugHarness):
    harness.debug("action_resume")
    harness.assert_no_reaction()
    assert harness.state() == STATE.STATE_CLOSED_WITH_ERROR


def error_reset(harness: DebugHarness):
    harness.debug("reset")
    harness.assert_no_reaction()
    assert harness.state() == STATE.STATE_CLOSED_WITH_ERROR


def error_drop_connection(harness: DebugHarness):
    harness.debug("drop_connection")
    harness.assert_no_reaction()
    assert harness.state() == STATE.STATE_CLOSED_WITH_ERROR


@dataclass(frozen=True)
class Row:
    command: str
    state: str
    check: object
    fast_timeout: bool = False


ROWS = [
    # idle
    Row("dont_answer", "idle", idle_dont_answer, fast_timeout=True),
    Row("go_awol", "idle", idle_go_awol, fast_timeout=True),
    Row("drop_connection", "idle", idle_drop_connection),
    Row("action_disconnect", "idle", idle_action_disconnect),
    Row("action_pause", "idle", idle_action_pause),
    Row("action_resume", "idle", idle_action_resume),
    Row("trigger_resend_lineno", "idle", idle_trigger_resend_lineno),
    Row("trigger_resend_checksum", "idle", idle_trigger_resend_checksum),
    Row("trigger_missing_checksum", "idle", idle_trigger_missing_checksum),
    Row("trigger_missing_lineno", "idle", idle_trigger_missing_lineno),
    Row("trigger_fatal_error_marlin", "idle", idle_trigger_fatal_error_marlin),
    Row("trigger_fatal_error_repetier", "idle", idle_trigger_fatal_error_repetier),
    Row("mintemp_error", "idle", idle_mintemp_error),
    Row("maxtemp_error", "idle", idle_maxtemp_error),
    Row("toggle_klipper_connection", "idle", idle_toggle_klipper_connection),
    Row("resend_ratio", "idle", idle_resend_ratio),
    Row("prepare_ok", "idle", idle_prepare_ok),
    Row("rerequest_last", "idle", idle_rerequest_last),
    Row("reset", "idle", idle_reset),
    Row("unbusy", "idle", idle_unbusy),
    Row("select_sd", "idle", idle_select_sd),
    Row("start_sd", "idle", idle_start_sd),
    Row("cancel_sd", "idle", idle_cancel_sd),
    # printing
    Row("action_pause", "printing", printing_action_pause),
    Row("action_resume", "printing", printing_action_resume),
    Row(
        "trigger_resend_checksum",
        "printing",
        printing_trigger_resend_checksum,
    ),
    Row("trigger_missing_lineno", "printing", printing_trigger_missing_lineno),
    Row(
        "trigger_fatal_error_marlin",
        "printing",
        printing_trigger_fatal_error_marlin,
    ),
    Row("drop_connection", "printing", printing_drop_connection),
    Row("go_awol", "printing", printing_go_awol, fast_timeout=True),
    Row(
        "toggle_klipper_connection",
        "printing",
        printing_toggle_klipper_connection,
    ),
    Row("maxtemp_error", "printing", printing_maxtemp_error),
    Row("resend_ratio", "printing", printing_resend_ratio),
    Row("rerequest_last", "printing", printing_rerequest_last),
    # paused
    Row("action_resume", "paused", paused_action_resume),
    Row("action_pause", "paused", paused_action_pause),
    Row(
        "trigger_fatal_error_marlin",
        "paused",
        paused_trigger_fatal_error_marlin,
    ),
    Row("drop_connection", "paused", paused_drop_connection),
    Row("action_disconnect", "paused", paused_action_disconnect),
    Row("mintemp_error", "paused", paused_mintemp_error),
    # host already closed with an error
    Row("action_resume", "error", error_action_resume),
    Row("reset", "error", error_reset),
    Row("drop_connection", "error", error_drop_connection),
]


# ---------------------------------------------------------------------------
# the matrix itself
# ---------------------------------------------------------------------------


@pytest.fixture
def debug_harness(tmp_path, monkeypatch):
    """A real host/device pair, with the module singletons patched per test."""

    events = RecordingEventManager()
    monkeypatch.setattr(comm, "eventManager", lambda: events)
    monkeypatch.setattr(virtual, "plugin_manager", lambda: RecordingPluginManager())

    def valid_file_type(filename, type=None, **kwargs):
        if not filename:
            return False
        return os.path.splitext(filename)[1].lower() in {".g", ".gco", ".gcode"}

    monkeypatch.setattr(comm, "valid_file_type", valid_file_type)

    created: list[DebugHarness] = []

    def factory(*, fast_timeout=False):
        harness = DebugHarness(tmp_path, events, fast_timeout=fast_timeout)
        created.append(harness)
        return harness

    try:
        yield factory
    finally:
        for harness in reversed(created):
            harness.close()


@pytest.mark.parametrize("row", ROWS, ids=[f"{r.state}-{r.command}" for r in ROWS])
def test_debug_command_matrix(debug_harness, row: Row):
    harness = debug_harness(fast_timeout=row.fast_timeout)
    BUILDERS[row.state](harness)

    row.check(harness)

    # A row that never sent its command would still pass its assertions on the
    # setup alone, so make the table honest.
    sent = {command.split()[0] for command in harness.debug_commands}
    assert row.command in sent


# ---------------------------------------------------------------------------
# parity guard against DEBUG_USAGE
# ---------------------------------------------------------------------------

# Commands that only echo text or change simulator internals with no host-visible
# effect, so a matrix row would assert nothing about the connector. The sleep forms
# are excluded on purpose as well: exercising them would mean real seconds.
ECHO_ONLY = {
    "help",
    "?",
    "send",
    "sleep",
    "sleep_after",
    "sleep_after_next",
    # Only changes the simulator's ambient temperature model; a host observes that
    # later, through an ordinary M105, not through this command.
    "set_ambient",
    # Forwards an arbitrary action to plugin hooks; the simulator itself keeps no
    # state and the plugin action is outside this matrix.
    "action_custom",
}


def _debug_usage_commands() -> set[str]:
    # DEBUG_USAGE is the list the simulator echoes for "help"/"?" and the same
    # module-level constant the source file defines.
    pattern = re.compile(r"^[a-z_?]+$")
    commands = set()
    for line in virtual.DEBUG_USAGE.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("|"):
            continue
        token = line.split()[0]
        if pattern.fullmatch(token):
            commands.add(token)
    return commands


def test_every_state_changing_debug_command_has_a_row():
    covered = {row.command for row in ROWS}
    known = _debug_usage_commands()
    missing = known - ECHO_ONLY - covered
    assert not missing, (
        f"DEBUG_USAGE lists state-changing commands with no matrix row: {sorted(missing)}"
    )
    assert not covered - known, (
        f"the matrix covers commands DEBUG_USAGE does not list: {sorted(covered - known)}"
    )
