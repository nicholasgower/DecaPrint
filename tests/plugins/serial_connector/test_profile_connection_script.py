"""Per-profile overrides for the after-connection G-code script."""

import logging
from unittest.mock import MagicMock

import pytest
from test_serial_comm_protocol import default_profile

import octoprint.plugins.serial_connector.serial_comm as serial_comm
from octoprint.settings import ScriptRenderError, Settings


@pytest.fixture
def script_settings(tmp_path):
    basedir = tmp_path / "basedir"
    basedir.mkdir()
    return Settings(basedir=str(basedir))


def make_comm(profile, script_settings):
    comm = object.__new__(serial_comm.MachineCom)
    comm._logger = logging.getLogger("test.serial_connector.profile_script")
    # `MachineCom.__del__` calls close(); these keep that a no-op for the double.
    comm._state = None
    comm._serial = None
    comm._connection_closing = True
    comm._settings = script_settings
    comm._printer_profile = profile
    comm._gcodescript_hooks = {}
    comm.last_position = serial_comm.PositionRecord()
    comm.last_temperature = serial_comm.TemperatureRecord()
    comm.last_fanspeed = None
    comm._relativeAxesRequested = False
    comm._relativeExtruderRequested = False
    return comm


def profile_with_script(script):
    profile = default_profile()
    profile["name"] = "Test Profile"
    profile["scripts"] = {"gcode": {"afterPrinterConnected": script}}
    return profile


def script_lines(comm, script_name="afterPrinterConnected", replacements=None):
    return [
        line
        for line, _tags in comm._getGcodeScript(script_name, replacements=replacements)
    ]


def test_profile_override_runs_instead_of_global(script_settings):
    script_settings.saveScript("gcode", "afterPrinterConnected", "M117 global\n")
    profile = profile_with_script("M117 profile\n")
    comm = make_comm(profile, script_settings)

    assert script_lines(comm) == ["M117 profile"]
    # The global script stays untouched for profiles without an override and
    # for plugins that read it through the settings API.
    assert script_settings.loadScript("gcode", "afterPrinterConnected") == "M117 global"


@pytest.mark.parametrize(
    "scripts",
    [
        None,
        {},
        {"gcode": {}},
        {"gcode": {"afterPrinterConnected": None}},
        {"gcode": {"afterPrinterConnected": ""}},
        {"gcode": {"afterPrinterConnected": "  \n\t"}},
    ],
)
def test_profile_without_override_falls_back_to_global(script_settings, scripts):
    script_settings.saveScript("gcode", "afterPrinterConnected", "M117 global\n")
    profile = default_profile()
    profile["scripts"] = scripts
    comm = make_comm(profile, script_settings)

    assert script_lines(comm) == ["M117 global"]


def test_profile_without_scripts_block_falls_back_to_global(script_settings):
    script_settings.saveScript("gcode", "afterPrinterConnected", "M117 global\n")
    profile = default_profile()
    comm = make_comm(profile, script_settings)

    assert script_lines(comm) == ["M117 global"]


def test_profile_override_keeps_context_snippets_and_plugin_hooks(script_settings):
    script_settings.saveScript("gcode", "afterPrinterConnected", "M117 global\n")
    profile = profile_with_script(
        "{% snippet 'disable_bed' %}"
        "M117 {{ event.connector }} {{ printer_profile.name }} "
        "{{ plugins.test.value }}"
    )
    comm = make_comm(profile, script_settings)
    comm._gcodescript_hooks = {
        "test": lambda instance, script_type, script_name: (
            ["M117 prefix"],
            ["M117 suffix"],
            {"value": 42},
        )
    }

    lines = script_lines(
        comm,
        replacements={"event": {"connector": "serial"}},
    )

    assert lines == [
        "M117 prefix",
        "M140 S0",
        "M117 serial Test Profile 42",
        "M117 suffix",
    ]
    assert "M117 global" not in lines


def test_broken_profile_override_reports_error_and_sends_nothing(
    script_settings, monkeypatch, recording_events
):
    script_settings.saveScript("gcode", "afterPrinterConnected", "M117 global\n")
    profile = profile_with_script("G28\n{{ missing.value }}")
    comm = make_comm(profile, script_settings)
    comm.sendCommand = MagicMock()
    monkeypatch.setattr(serial_comm, "eventManager", lambda: recording_events)

    with pytest.raises(ScriptRenderError) as exc_info:
        comm.sendGcodeScript("afterPrinterConnected")

    error = exc_info.value
    assert error.script_type == "gcode"
    assert error.name == "afterPrinterConnected"
    assert error.line == 2
    comm.sendCommand.assert_not_called()
    assert recording_events.names() == ["GcodeScriptError"]
    assert recording_events.payloads("GcodeScriptError")[0] == {
        "type": "gcode",
        "name": "afterPrinterConnected",
        "error": error.error,
        "line": 2,
    }


def test_profile_override_is_rendered_in_the_sandbox(script_settings):
    profile = profile_with_script("{{ ''.__class__.__mro__ }}")
    comm = make_comm(profile, script_settings)

    with pytest.raises(ScriptRenderError) as exc_info:
        comm._getGcodeScript("afterPrinterConnected")

    assert "unsafe" in exc_info.value.error.lower()
