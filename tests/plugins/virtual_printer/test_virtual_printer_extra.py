"""Additional virtual printer coverage.

The base suite exercises the common commands. These tests fill in the
remaining stateful paths: periodic resend noise and its debug controls, the
sleep debug commands, position bookkeeping, passcode locking, SD readiness and
long-name lookups, and a few configuration switches that change command
responses.
"""

from __future__ import annotations

import copy
import re
import threading
import time as real_time
from pathlib import Path

import pytest
from serial import SerialTimeoutException

from octoprint.plugins.virtual_printer import VirtualPrinterConfig, virtual


class FakePluginManager:
    def get_hooks(self, hook, *args, **kwargs):
        return {}


class FakeProfileManager:
    def __init__(self, profile=None):
        self.profile = profile or {
            "volume": {
                "width": 200,
                "depth": 200,
                "height": 200,
                "origin": "lowerleft",
            }
        }

    def get_current_or_default(self):
        return self.profile


class FakeSettings:
    def __init__(self, values, virtual_sd):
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


@pytest.fixture(autouse=True)
def fake_plugin_manager(monkeypatch):
    monkeypatch.setattr(virtual, "plugin_manager", lambda: FakePluginManager())


@pytest.fixture
def make_printer(tmp_path):
    created = []

    def factory(**overrides):
        read_timeout = overrides.pop("_read_timeout", 0.05)
        write_timeout = overrides.pop("_write_timeout", 5)
        values = VirtualPrinterConfig().model_dump()
        values.update(
            {
                "simulateReset": False,
                "sendWait": False,
                "enable_eeprom": False,
                "simulated_errors": [],
            }
        )
        values.update(overrides)

        virtual_sd = tmp_path / "virtualSd"
        virtual_sd.mkdir(exist_ok=True)
        settings = FakeSettings(values, virtual_sd)
        printer = virtual.VirtualPrinter(
            settings,
            FakeProfileManager(),
            data_folder=str(tmp_path),
            read_timeout=read_timeout,
            write_timeout=write_timeout,
            faked_baudrate=115200,
        )
        created.append(printer)
        return printer

    yield factory

    for printer in created:
        printer.close()


def send(printer, line):
    if isinstance(line, str):
        line = line.encode()
    if not line.endswith(b"\n"):
        line += b"\n"
    return printer.write(line)


def read_count(printer, count, timeout=2.0):
    lines = []
    deadline = real_time.monotonic() + timeout
    while len(lines) < count and real_time.monotonic() < deadline:
        raw = printer.readline()
        if raw:
            lines.append(raw.decode("latin-1").rstrip("\n"))
    assert len(lines) == count, lines
    return lines


def read_until(printer, predicate, timeout=2.0):
    if isinstance(predicate, str):
        text = predicate
        predicate = lambda line, lines: text in line

    lines = []
    deadline = real_time.monotonic() + timeout
    while real_time.monotonic() < deadline:
        raw = printer.readline()
        if not raw:
            continue
        line = raw.decode("latin-1").rstrip("\n")
        lines.append(line)
        if predicate(line, lines):
            return lines
    raise AssertionError(f"did not receive expected output, got {lines!r}")


def ack(printer):
    lines = read_until(printer, lambda line, lines: line == "ok")
    return lines


def sync(printer, token="SYNC"):
    send(printer, f"!!DEBUG:send {token}")
    read_until(printer, lambda line, lines: line == token)


# ---------------------------------------------------------------------------
# resend noise and debug controls
# ---------------------------------------------------------------------------


def test_configured_resend_ratio_noises_every_nth_line(make_printer):
    printer = make_printer(resend_ratio=50)
    assert printer._resend_every_n == 2

    send(printer, "M105")
    first = read_until(printer, "ok")
    assert first[0].startswith("ok T:")
    assert not any("Checksum mismatch" in line for line in first)

    # Second received line is rejected with a resend request and an ok.
    send(printer, "M105")
    second = read_until(printer, lambda line, lines: line == "ok")
    assert any("Error: Checksum mismatch" in line for line in second)
    assert any(re.fullmatch(r"Resend:\d+", line) for line in second)

    send(printer, "M105")
    third = read_until(printer, "ok")
    assert third[0].startswith("ok T:")
    assert not any("Checksum mismatch" in line for line in third)


def test_debug_resend_ratio_updates_and_bounds(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:resend_ratio 33")
    sync(printer)
    assert printer._resend_every_n == 3

    send(printer, "!!DEBUG:resend_ratio 100")
    sync(printer, "SYNC2")
    assert printer._resend_every_n == 1

    # Out-of-range or non-numeric values are ignored, leaving the old ratio.
    send(printer, "!!DEBUG:resend_ratio 101")
    sync(printer, "SYNC3")
    assert printer._resend_every_n == 1

    send(printer, "!!DEBUG:resend_ratio -5")
    sync(printer, "SYNC4")
    assert printer._resend_every_n == 1

    send(printer, "!!DEBUG:resend_ratio 0")
    sync(printer, "SYNC5")
    assert printer._resend_every_n == 0


def test_debug_toggle_klipper_connection_is_reversible(make_printer):
    printer = make_printer()

    send(printer, "M105")
    assert read_until(printer, "ok")[0].startswith("ok T:")

    send(printer, "!!DEBUG:toggle_klipper_connection")
    sync(printer)

    send(printer, "M105")
    broken = read_until(printer, lambda line, lines: line == "ok")
    assert broken[0] == "!! Lost communication with MCU 'mcu'"
    assert broken[-1] == "ok"

    send(printer, "!!DEBUG:toggle_klipper_connection")
    sync(printer, "SYNC2")

    send(printer, "M105")
    restored = read_until(printer, "ok")
    assert restored[0].startswith("ok T:")
    assert not any("Lost communication" in line for line in restored)


def test_debug_toggle_klipper_connection_from_initial_state(make_printer):
    printer = make_printer()
    printer._broken_klipper_connection = True

    send(printer, "!!DEBUG:toggle_klipper_connection")
    sync(printer)

    assert printer._broken_klipper_connection is False
    send(printer, "M105")
    assert read_until(printer, "ok")[0].startswith("ok T:")


# ---------------------------------------------------------------------------
# simulated sleeping
# ---------------------------------------------------------------------------


class SimulatedTime:
    def __init__(self):
        self.sleeps = []
        self._real = real_time

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def monotonic(self):
        return self._real.monotonic()


def test_debug_sleep_after_is_applied_to_every_matching_command(
    make_printer, monkeypatch
):
    simulated = SimulatedTime()
    monkeypatch.setattr(virtual, "time", simulated)
    printer = make_printer()

    send(printer, "!!DEBUG:sleep_after G4 2")
    assert read_count(printer, 1) == ["// going to sleep 2 seconds after each G4"]
    assert printer._sleepAfter == {"G4": 2}

    send(printer, "G4")
    lines = read_until(printer, "ok")
    assert "// sleeping for 2 seconds" in lines
    assert simulated.sleeps.count(2) == 1

    send(printer, "G4")
    lines = read_until(printer, "ok")
    assert "// sleeping for 2 seconds" in lines
    assert simulated.sleeps.count(2) == 2


def test_debug_sleep_after_next_is_applied_once(make_printer, monkeypatch):
    simulated = SimulatedTime()
    monkeypatch.setattr(virtual, "time", simulated)
    printer = make_printer()

    send(printer, "!!DEBUG:sleep_after_next G4 3")
    assert read_count(printer, 1) == ["// going to sleep 3 seconds after next G4"]
    assert printer._sleepAfterNext == {"G4": 3}

    send(printer, "G4")
    lines = read_until(printer, "ok")
    assert "// sleeping for 3 seconds" in lines
    assert simulated.sleeps.count(3) == 1
    assert printer._sleepAfterNext == {}

    send(printer, "G4")
    lines = read_until(printer, "ok")
    assert "// sleeping for 3 seconds" not in lines
    assert simulated.sleeps.count(3) == 1


def test_debug_sleep_after_next_overrides_sleep_after_once(make_printer, monkeypatch):
    simulated = SimulatedTime()
    monkeypatch.setattr(virtual, "time", simulated)
    printer = make_printer()

    send(printer, "!!DEBUG:sleep_after G4 2")
    assert read_count(printer, 1) == ["// going to sleep 2 seconds after each G4"]
    send(printer, "!!DEBUG:sleep_after_next G4 3")
    assert read_count(printer, 1) == ["// going to sleep 3 seconds after next G4"]

    send(printer, "G4")
    lines = read_until(printer, "ok")
    assert "// sleeping for 3 seconds" in lines
    assert simulated.sleeps.count(3) == 1
    assert simulated.sleeps.count(2) == 0
    assert printer._sleepAfterNext == {}
    assert printer._sleepAfter == {"G4": 2}

    send(printer, "G4")
    lines = read_until(printer, "ok")
    assert "// sleeping for 2 seconds" in lines
    assert simulated.sleeps.count(3) == 1
    assert simulated.sleeps.count(2) == 1
    assert printer._sleepAfterNext == {}


def test_debug_sleep_is_consumed_across_read_timeouts(make_printer, monkeypatch):
    simulated = SimulatedTime()
    monkeypatch.setattr(virtual, "time", simulated)
    printer = make_printer()

    send(printer, "!!DEBUG:sleep 1")
    assert read_count(printer, 1) == ["// sleeping for 1 seconds"]
    assert printer._debug_sleep == 1

    raw = printer.readline()

    assert raw == b""
    assert simulated.sleeps[-1] == pytest.approx(printer.timeout)
    assert printer._debug_sleep == pytest.approx(1 - printer.timeout)


# ---------------------------------------------------------------------------
# position bookkeeping
# ---------------------------------------------------------------------------


def _position(printer):
    send(printer, "M114")
    line = read_count(printer, 1)[0]
    assert line.startswith("ok X:")
    return line


def test_position_tracking_across_modes_and_units(make_printer):
    printer = make_printer()

    send(printer, "G90")
    assert ack(printer) == ["ok"]
    send(printer, "G1 X10 Y20 Z5 E1 F600000")
    assert ack(printer) == ["ok"]
    send(printer, "M400")
    assert ack(printer) == ["ok"]
    position = _position(printer)
    assert "X:10.0 Y:20.0 Z:5.0 E:1.0" in position

    send(printer, "G91")
    assert ack(printer) == ["ok"]
    send(printer, "G1 X5 Y-2 F600000")
    assert ack(printer) == ["ok"]
    send(printer, "M400")
    assert ack(printer) == ["ok"]
    assert "X:15.0 Y:18.0 Z:5.0" in _position(printer)

    send(printer, "G92 X0 Y0 Z0")
    assert ack(printer) == ["ok"]
    assert "X:0.0 Y:0.0 Z:0.0" in _position(printer)

    send(printer, "G28 Z")
    assert ack(printer) == ["ok"]
    assert re.search(r"Z:0(?:\.0)?\b", _position(printer))

    send(printer, "G20")
    assert ack(printer) == ["ok"]
    assert printer._unitModifier == pytest.approx(1 / 2.54)
    send(printer, "G21")
    assert ack(printer) == ["ok"]
    assert printer._unitModifier == pytest.approx(1.0)


def test_temperature_targets_are_reported_for_hotend_bed_and_chamber(make_printer):
    printer = make_printer(hasBed=True, hasChamber=True)

    send(printer, "M104 S200")
    assert ack(printer) == ["ok"]
    send(printer, "M140 S60")
    assert ack(printer) == ["ok"]
    send(printer, "M141 S40")
    assert ack(printer) == ["ok"]

    send(printer, "M105")
    line = read_until(printer, "ok")[0]
    assert line.startswith("ok T:")
    assert "/ 200.00" in line
    assert re.search(r"B:\S+/ 60\.00", line)
    assert re.search(r"C:\S+/ 40\.00", line)


# ---------------------------------------------------------------------------
# passcode lock
# ---------------------------------------------------------------------------


def test_passcode_lock_blocks_until_unlocked(make_printer):
    printer = make_printer(locked=True)

    send(printer, "M105")
    blocked = read_until(printer, lambda line, lines: line == "ok")
    assert blocked[0] == "echo:Printer locked! (Unlock with M511 or LCD)"
    assert not any("T:" in line for line in blocked)

    send(printer, "M511 P0000")
    rejected = read_until(printer, lambda line, lines: line == "ok")
    assert rejected == ["Incorrect passcode", "ok"]
    assert printer._locked is True

    send(printer, "M511 P1234")
    assert ack(printer) == ["ok"]
    assert printer._locked is False

    send(printer, "M105")
    unlocked = read_until(printer, "ok")
    assert unlocked[0].startswith("ok T:")


# ---------------------------------------------------------------------------
# receive buffer limit
# ---------------------------------------------------------------------------


def test_rx_buffer_partial_writes_and_full_timeout(make_printer):
    printer = make_printer(rxBuffer=5, _write_timeout=0.05)

    # Stop the reader so the buffer stays full while the test drives writes.
    printer._killed = True
    for thread in threading.enumerate():
        if thread.name == "octoprint.plugins.virtual_printer.wait_thread":
            thread.join(2)

    assert printer.write(b"abc") == 3
    assert printer.incoming._size == 3

    # A write that only partly fits is truncated rather than blocking.
    assert printer.write(b"123456") == 2
    assert printer.incoming._size == 5
    assert list(printer.incoming.queue) == [b"abc", b"12"]

    # The buffer is full, so another write has nowhere to go and times out.
    with pytest.raises(SerialTimeoutException):
        printer.write(b"x")


def test_char_counting_queue_enforces_byte_limit():
    buf = virtual.CharCountingQueue(5, name="test")

    assert buf.put(b"abc", partial=True) == 3
    assert buf.put(b"defgh", partial=True) == 2
    assert buf._size == 5

    import queue

    with pytest.raises(queue.Full):
        buf.put(b"x", block=False)

    assert buf.get(block=False) == b"abc"
    buf.task_done()
    assert buf._size == 2
    assert buf.put(b"xyz", partial=True) == 3
    assert buf._size == 5


# ---------------------------------------------------------------------------
# SD card operations
# ---------------------------------------------------------------------------


def _write_sd_file(printer, name, content=b"G28\n"):
    path = Path(printer._virtualSd) / name
    path.write_bytes(content)
    return path


def test_sd_card_release_blocks_sd_commands_until_reinitialized(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode")

    send(printer, "M22")
    assert read_count(printer, 1) == ["ok"]
    assert printer._sdCardReady is False

    send(printer, "M23 test.gcode")
    assert read_count(printer, 1) == ["ok"]
    assert printer._selectedSdFile is None

    send(printer, "M24")
    assert read_count(printer, 1) == ["ok"]
    assert printer._sdPrinter is None

    send(printer, "M21")
    lines = read_until(printer, lambda line, lines: line == "ok")
    assert lines[:2] == ["SD card ok", "ok"]
    assert printer._sdCardReady is True

    send(printer, "M23 test.gcode")
    lines = read_until(printer, lambda line, lines: line == "ok")
    assert lines[0] == "File opened: test.gcode  Size: 4"
    assert lines[1] == "File selected"
    assert printer._selectedSdFile == str(Path(printer._virtualSd) / "test.gcode")


def test_m33_returns_long_name_for_dos_name(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "My Long Print.gcode", b"G28\n")
    entry = printer._getSdFiles()[0]

    send(printer, f"M33 {entry['dosname']}")
    lines = read_until(printer, lambda line, lines: line == "ok")
    assert lines == ["My Long Print.gcode", "ok"]

    send(printer, "M33 missing.gco")
    missing = read_until(printer, lambda line, lines: line == "ok")
    assert missing == ["ok"]


def test_m26_seek_skips_earlier_lines_before_sd_print(make_printer):
    printer = make_printer()
    content = b"G1 X1 F600000\nG1 X2 F600000\n"
    _write_sd_file(printer, "seek.gcode", content)
    seek_offset = content.index(b"G1 X2")

    send(printer, "G91")
    ack(printer)
    send(printer, "M23 seek.gcode")
    read_until(printer, "ok")
    send(printer, f"M26 S{seek_offset}")
    ack(printer)
    send(printer, "M24")
    read_until(printer, "Done printing file")

    send(printer, "M400")
    ack(printer)
    assert "X:2.0" in _position(printer)


# ---------------------------------------------------------------------------
# configuration switches
# ---------------------------------------------------------------------------


def test_m112_can_be_disabled(make_printer):
    printer = make_printer(supportM112=False)

    send(printer, "M112")
    assert read_count(printer, 1) == ["ok"]
    assert printer._killed is False

    send(printer, "M105")
    assert read_until(printer, "ok")[0].startswith("ok T:")


def test_f_command_depends_on_support_switch(make_printer):
    unsupported = make_printer(supportF=False)
    send(unsupported, "F1200")
    assert read_count(unsupported, 1) == ["Error: Unknown command F"]

    supported = make_printer(supportF=True)
    send(supported, "F1200")
    assert read_until(supported, lambda line, lines: line == "ok") == [
        "echo:changed F value",
        "ok",
    ]


def test_m117_echo_and_ok_before_output_switches(make_printer):
    silent = make_printer(echoOnM117=False)
    send(silent, "M117 hello")
    assert read_count(silent, 1) == ["ok"]

    echoing = make_printer(echoOnM117=True)
    send(echoing, "M117 hello")
    assert read_until(echoing, lambda line, lines: line == "ok") == [
        "echo:hello",
        "ok",
    ]

    early_ok = make_printer(okBeforeCommandOutput=True)
    send(early_ok, "M105")
    lines = read_count(early_ok, 2)
    assert lines[0] == "ok"
    assert lines[1].startswith("T:")


def test_m118_output_modes(make_printer):
    printer = make_printer()

    send(printer, "M118 A1 action message")
    assert read_until(printer, lambda line, lines: line == "ok") == [
        "//action message",
        "ok",
    ]

    send(printer, "M118 E1 echoed message")
    assert read_until(printer, lambda line, lines: line == "ok") == [
        "echo:echoed message",
        "ok",
    ]

    send(printer, "M118 plain message")
    assert read_until(printer, lambda line, lines: line == "ok") == [
        "plain message",
        "ok",
    ]
