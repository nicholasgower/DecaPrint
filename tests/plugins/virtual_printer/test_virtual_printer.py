"""Tests for the Virtual Printer serial emulator.

The emulator owns a pair of background threads and a fake serial interface, so
the tests drive it through ``write``/``readline`` exactly like the serial
connector does.  No real port is opened.
"""

import copy
import re
import time
from pathlib import Path

import pytest
from serial import SerialTimeoutException

from octoprint.plugins.virtual_printer import (
    VirtualPrinterConfig,
    VirtualPrinterPlugin,
    virtual,
)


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
        values = VirtualPrinterConfig().model_dump()
        values.update(
            {
                "simulateReset": False,
                "sendWait": False,
                "enable_eeprom": False,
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
            read_timeout=0.05,
            write_timeout=5,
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


def read_until(printer, predicate, timeout=2.0):
    if isinstance(predicate, str):
        text = predicate
        predicate = lambda line, lines: text in line

    lines = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = printer.readline()
        if not raw:
            continue
        line = raw.decode("latin-1").rstrip("\n")
        lines.append(line)
        if predicate(line, lines):
            return lines
    raise AssertionError(f"did not receive expected output, got {lines!r}")


def read_count(printer, count, timeout=2.0):
    lines = []
    deadline = time.monotonic() + timeout
    while len(lines) < count and time.monotonic() < deadline:
        raw = printer.readline()
        if raw:
            lines.append(raw.decode("latin-1").rstrip("\n"))
    assert len(lines) == count, lines
    return lines


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not reached")


def checksum(line):
    value = 0
    for byte in bytearray(line):
        value ^= byte
    return value


def numbered(number, command):
    payload = f"N{number} {command}".encode()
    return payload + b"*" + str(checksum(payload)).encode() + b"\n"


# ~~ identity and reset behaviour


def test_properties(make_printer):
    printer = make_printer()

    assert printer.port == "VIRTUAL"
    assert printer.baudrate == 115200
    assert printer.timeout == 0.05
    assert "write_timeout=5" in str(printer)


def test_reset_lines_are_sent_on_connect(make_printer):
    printer = make_printer(simulateReset=True)

    lines = read_count(printer, 4)

    assert lines[:2] == ["start", "Marlin: Virtual Marlin!"]
    assert lines[2].endswith("\x80")
    assert lines[3] == "SD card ok"


# ~~ firmware and capability reporting


def test_m115_reports_firmware_and_capabilities(make_printer):
    printer = make_printer()

    send(printer, "M115")
    lines = read_until(printer, "ok")

    assert lines[0] == "FIRMWARE_NAME:Virtual Marlin 1.0 PROTOCOL_VERSION:1.0"
    assert "Cap:AUTOREPORT_TEMP:1" in lines
    assert "Cap:AUTOREPORT_POS:0" in lines
    assert lines[-1] == "ok"


def test_m115_without_capabilities(make_printer):
    printer = make_printer(m115ReportCapabilities=False)

    send(printer, "M115")
    lines = read_until(printer, "ok")

    assert lines == [
        "FIRMWARE_NAME:Virtual Marlin 1.0 PROTOCOL_VERSION:1.0",
        "ok",
    ]


def test_m115_area_report(make_printer):
    printer = make_printer(m115ReportArea=True)

    send(printer, "M115")
    lines = read_until(printer, "ok")

    area = next(line for line in lines if line.startswith("area:"))
    assert "full:{" in area
    assert "max:{x:200,y:200,z:200}" in area


def test_version_command(make_printer):
    printer = make_printer()

    send(printer, "version")
    lines = read_count(printer, 1)

    assert lines[0].startswith("OctoPrint VirtualPrinter v")


# ~~ temperatures


def test_m105_reports_default_temperatures(make_printer):
    printer = make_printer()

    send(printer, "M105")
    lines = read_until(printer, "ok")

    # the simulated temperature drifts towards ambient over time, so assert
    # the format rather than an exact value
    assert re.match(r"ok T:\d+\.\d+/ 0\.00 B:\d+\.\d+/ 0\.00", lines[0])
    assert lines[0].endswith("@:64")


def test_m105_repetier_style_and_targets(make_printer):
    printer = make_printer(repetierStyleTargetTemperature=True)

    send(printer, "M104 S200")
    lines = read_until(printer, "ok")
    assert "TargetExtr0:200" in lines

    send(printer, "M105")
    lines = read_until(printer, "ok")
    assert re.match(r"ok T:\d+\.\d+ B:\d+\.\d+", lines[0])
    assert "/" not in lines[0]


def test_m105_klipper_style_uses_t0(make_printer):
    printer = make_printer(klipperTemperatureReporting=True)

    send(printer, "M105")
    lines = read_until(printer, "ok")

    assert re.match(r"ok T0:\d+\.\d+", lines[0])


def test_m105_multiple_extruders_include_current_tool(make_printer):
    printer = make_printer(numExtruders=2, includeCurrentToolInTemps=True)

    send(printer, "M105")
    lines = read_until(printer, "ok")

    assert "T:" in lines[0]
    assert "T0:" in lines[0]
    assert "T1:" in lines[0]


def test_bed_and_chamber_reporting(make_printer):
    printer = make_printer(hasBed=True, hasChamber=True)

    send(printer, "M105")
    lines = read_until(printer, "ok")

    assert re.search(r"B:\d+\.\d+", lines[0])
    assert re.search(r"C:\d+\.\d+", lines[0])


# ~~ debug commands


def test_debug_help(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:help")
    lines = read_until(printer, "unbusy")

    assert any("Virtual Printer debug commands" in line for line in lines)
    assert any("action_disconnect" in line for line in lines)


def test_debug_action_disconnect(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:action_disconnect")

    assert read_count(printer, 1) == ["// action:disconnect"]


def test_debug_custom_action(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:action_custom pause layer change")

    assert read_count(printer, 1) == ["// action:pause layer change"]


def test_debug_prepare_ok_is_used_for_next_ok(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:prepare_ok ok N42 P0")
    send(printer, "M105")
    lines = read_until(printer, "ok")

    assert lines[0].startswith("ok N42 P0 T:")


def test_debug_trigger_resend_checksum(make_printer):
    printer = make_printer()

    send(printer, "N0 M110")
    read_until(printer, "ok")
    send(printer, "!!DEBUG:trigger_resend_checksum")
    send(printer, numbered(1, "M105"))
    lines = read_until(printer, "ok")

    assert "Error: Checksum mismatch" in lines
    assert any(line.startswith("Resend:") for line in lines)


def test_debug_trigger_missing_lineno(make_printer):
    printer = make_printer()

    send(printer, "N0 M110")
    read_until(printer, "ok")
    send(printer, "!!DEBUG:trigger_missing_lineno")
    send(printer, numbered(1, "M105"))
    lines = read_until(printer, "Error: No Line Number with checksum")

    assert lines[-1] == "Error: No Line Number with checksum, Last Line: 0"


def test_debug_resend_ratio(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:resend_ratio 50")
    wait_until(lambda: printer._resend_every_n == 2)
    printer._received_lines = 0

    send(printer, "M105")
    read_until(printer, "ok")
    send(printer, "M105")
    lines = read_until(printer, "ok")

    assert "Error: Checksum mismatch" in lines


def test_debug_sleep_after(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:sleep_after G4 2")
    lines = read_count(printer, 1)

    assert lines == ["// going to sleep 2 seconds after each G4"]
    assert printer._sleepAfter == {"G4": 2}


def test_debug_sleep_after_next(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:sleep_after_next G4 2")
    lines = read_count(printer, 1)

    assert lines == ["// going to sleep 2 seconds after next G4"]
    assert printer._sleepAfterNext == {"G4": 2}


def test_debug_set_ambient(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:set_ambient 30")
    lines = read_count(printer, 1)

    assert lines == ["// set ambient temperature to 30.0"]
    assert printer._ambient_temperature == 30.0


def test_debug_send_message(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:send hello from the virtual printer")

    assert read_count(printer, 1) == ["hello from the virtual printer"]


def test_debug_drop_connection(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:drop_connection")
    wait_until(lambda: printer._debug_drop_connection)

    with pytest.raises(SerialTimeoutException):
        send(printer, "M105")


def test_debug_go_awol(make_printer):
    printer = make_printer()

    send(printer, "!!DEBUG:go_awol")
    assert read_count(printer, 1) == ["// Going AWOL"]

    assert send(printer, "M105") == len(b"M105\n")
    assert printer.readline() == b""


def test_m112_kills_printer(make_printer):
    printer = make_printer()

    send(printer, "M112")

    assert read_count(printer, 1) == ["echo:EMERGENCY SHUTDOWN DETECTED. KILLED."]
    assert printer._killed is True


# ~~ ok and line number handling


def test_ok_format_string(make_printer):
    printer = make_printer(okFormatString="ok N{lastN} P{buffer}")

    send(printer, "M105")
    lines = read_until(printer, "ok")

    assert lines[0].startswith("ok N0 P4 T:")


def test_line_numbers_are_tracked(make_printer):
    printer = make_printer()

    send(printer, "N0 M110")
    line = read_count(printer, 1)
    assert line == ["ok"]
    assert printer.lastN == 0

    send(printer, numbered(1, "M105"))
    lines = read_until(printer, "ok")
    assert lines[0].startswith("ok T:")
    assert printer.lastN == 1


def test_wrong_line_number_triggers_resend(make_printer):
    printer = make_printer()

    send(printer, "N0 M110")
    read_count(printer, 1)
    send(printer, numbered(2, "M105"))
    lines = read_until(printer, "ok")

    assert "Error: expected line 1 got 2" in lines
    assert "Resend:1" in lines


def test_force_checksum_rejects_unnumbered_commands(make_printer):
    printer = make_printer(forceChecksum=True)

    send(printer, "M105")
    lines = read_count(printer, 1)

    assert lines == ["Error: Missing checksum"]


def test_bad_checksum_triggers_resend(make_printer):
    printer = make_printer()

    send(printer, "N0 M110")
    read_count(printer, 1)
    payload = b"N1 M105"
    send(printer, payload + b"*999\n")
    lines = read_until(printer, "ok")

    assert "Error: Checksum mismatch" in lines
    assert any(line.startswith("Resend:") for line in lines)


# ~~ SD card files


def _write_sd_file(printer, name, content=b"G28\n"):
    path = Path(printer._virtualSd) / name
    path.write_bytes(content)
    return path


def test_sd_file_listing(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode", b"G28\nG1 X1\n")

    send(printer, "M20")
    lines = read_until(printer, "ok")

    assert lines[0] == "Begin file list"
    assert "test.gco 10" in lines
    assert "End file list" in lines


def test_sd_file_listing_with_long_name(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode")

    send(printer, "M20 L")
    lines = read_until(printer, "ok")

    assert any("test.gcode" in line and '"test.gcode"' in line for line in lines)


def test_sd_file_listing_with_timestamp(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode")

    send(printer, "M20 T")
    lines = read_until(printer, "ok")

    entry = next(line for line in lines if line.startswith("test.gco"))
    parts = entry.split()
    assert len(parts) == 3
    assert parts[2].startswith("0x")


def test_sd_file_listing_uppercase(make_printer):
    printer = make_printer()
    printer._settings.values["sdFiles"]["upper_case"] = True
    _write_sd_file(printer, "test.gcode")

    send(printer, "M20")
    lines = read_until(printer, "ok")

    assert "TEST.GCO 4" in lines


def test_m20_without_sd_card_ready(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode")

    send(printer, "M22")
    read_count(printer, 1)
    send(printer, "M20")
    lines = read_count(printer, 1)

    assert lines == ["ok"]


def test_select_sd_file(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode", b"G28\nG1 X1\n")

    send(printer, "M23 test.gcode")
    lines = read_until(printer, "ok")

    assert lines[0] == "File opened: test.gcode  Size: 10"
    assert lines[1] == "File selected"
    assert printer._selectedSdFile == str(Path(printer._virtualSd) / "test.gcode")


def test_select_sd_file_without_filename(make_printer):
    printer = make_printer(includeFilenameInOpened=False, suppressFileSelected=True)
    _write_sd_file(printer, "test.gcode")

    send(printer, "M23 test.gcode")
    lines = read_until(printer, "ok")

    assert lines == ["File opened", "ok"]


def test_select_missing_sd_file(make_printer):
    printer = make_printer()

    send(printer, "M23 missing.gcode")
    lines = read_until(printer, "ok")

    assert lines == ["open failed, File: missing.gcode.", "ok"]


def test_short_sd_print_finishes_and_resets_state(make_printer):
    printer = make_printer()
    _write_sd_file(printer, "test.gcode", b"M105\n")

    send(printer, "M23 test.gcode")
    read_until(printer, "ok")
    send(printer, "M24")
    lines = read_until(printer, "Done printing file", timeout=5)

    assert "Done printing file" in lines
    assert printer._sdPrinting is False
    assert printer._sdPrinter is None
    assert printer._selectedSdFilePos == 0
    assert printer._sdPrintingSemaphore.is_set() is False

    send(printer, "M27")
    lines = read_until(printer, "ok")
    assert "Not SD printing" in lines


# ~~ plugin wrapper


class PluginSettings:
    def __init__(self, data=None, global_data=None):
        self.data = data or {}
        self.global_data = global_data or {}
        self.global_sets = []
        self.removed = []

    def global_get(self, path, defaults=None):
        value = self.global_data
        try:
            for key in path:
                value = value[key]
        except (KeyError, TypeError):
            return defaults
        return value

    def global_set(self, path, value, force=False):
        self.global_sets.append((path, value, force))

    def global_remove(self, path):
        self.removed.append(path)

    def get_boolean(self, path, default=False):
        value = self.data
        try:
            for key in path:
                value = value[key]
        except (KeyError, TypeError):
            return default
        return bool(value)


def test_plugin_settings_defaults():
    defaults = VirtualPrinterPlugin().get_settings_defaults()

    assert defaults["enabled"] is False
    assert defaults["firmwareName"] == "Virtual Marlin 1.0"
    assert defaults["sdFiles"]["longname_quoted"] is True
    assert defaults["simulated_errors"]


def test_plugin_migrates_legacy_virtual_printer_settings():
    plugin = VirtualPrinterPlugin()
    plugin._settings = PluginSettings(
        global_data={"devel": {"virtualPrinter": {"enabled": True, "firmwareName": "X"}}}
    )
    plugin._logger = __import__("logging").getLogger("tests.virtual_printer")

    plugin.on_settings_migrate(1, None)

    assert plugin._settings.global_sets == [
        (["plugins", "virtual_printer"], {"enabled": True, "firmwareName": "X"}, True)
    ]
    assert plugin._settings.removed == [["devel", "virtualPrinter"]]


def test_plugin_additional_port_name():
    plugin = VirtualPrinterPlugin()
    plugin._settings = PluginSettings({"enabled": True})
    assert plugin.get_additional_port_names() == ["VIRTUAL", "VIRTUAL2"]

    plugin._settings.data["enabled"] = False
    assert plugin.get_additional_port_names() == []


def test_plugin_factory_ignores_other_ports_and_disabled_plugin():
    plugin = VirtualPrinterPlugin()
    plugin._settings = PluginSettings({"enabled": True})

    assert plugin.virtual_printer_factory(None, "USB", 115200, 5) is None

    plugin._settings.data["enabled"] = False
    assert plugin.virtual_printer_factory(None, "VIRTUAL", 115200, 5) is None


def test_plugin_factory_creates_isolated_virtual2(tmp_path):
    plugin = VirtualPrinterPlugin()
    values = VirtualPrinterConfig().model_dump()
    values.update(
        {
            "enabled": True,
            "simulateReset": False,
            "sendWait": False,
            "enable_eeprom": False,
        }
    )
    (tmp_path / "data").mkdir(exist_ok=True)
    virtual_sd = tmp_path / "virtualSd"
    virtual_sd.mkdir(exist_ok=True)
    settings = FakeSettings(values, virtual_sd)
    settings.get_plugin_logfile_path = lambda postfix="serial": str(
        tmp_path / f"{postfix}.log"
    )
    plugin._settings = settings
    plugin._printer_profile_manager = FakeProfileManager()
    plugin.get_plugin_data_folder = lambda: str(tmp_path / "data")

    first = plugin.virtual_printer_factory(None, "VIRTUAL", 115200, 0.05)
    second = plugin.virtual_printer_factory(None, "VIRTUAL2", 115200, 0.05)
    try:
        assert first is not None and second is not None
        assert first.port == "VIRTUAL"
        assert second.port == "VIRTUAL2"
        assert first._virtualSd != second._virtualSd
        assert second._virtualSd.endswith("virtual2")

        # a file on the second printer's SD card is invisible to the first
        Path(second._virtualSd, "only2.gcode").write_bytes(b"G28\n")
        send(second, "M20")
        assert any("only2" in line for line in read_until(second, "ok"))
        send(first, "M20")
        assert not any("only2" in line for line in read_until(first, "ok"))
    finally:
        first.close()
        second.close()


def test_plugin_factory_rejects_virtual_suffix_garbage():
    plugin = VirtualPrinterPlugin()
    plugin._settings = PluginSettings({"enabled": True})

    assert plugin.virtual_printer_factory(None, "VIRTUALX", 115200, 5) is None
    assert plugin.virtual_printer_factory(None, "VIRTUAL2X", 115200, 5) is None
