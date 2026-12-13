"""Runtime error reporting for broken G-code script templates."""

import logging
from unittest.mock import MagicMock

import pytest

from octoprint.plugins.serial_connector import serial_comm
from octoprint.settings import ScriptRenderError


def make_comm():
    comm = object.__new__(serial_comm.MachineCom)
    comm._logger = logging.getLogger("test.serial_connector.script_errors")
    # `MachineCom.__del__` calls close(); these keep that a no-op for the double.
    comm._state = None
    comm._serial = None
    comm._connection_closing = True
    return comm


def test_render_error_fires_core_event_with_name_and_line(monkeypatch, recording_events):
    monkeypatch.setattr(serial_comm, "eventManager", lambda: recording_events)
    comm = make_comm()
    error = ScriptRenderError(
        "gcode", "beforePrintStarted", "'gone' is undefined", line=3
    )

    comm._report_script_error(error)

    assert recording_events.names() == ["GcodeScriptError"]
    assert recording_events.payloads("GcodeScriptError") == [
        {
            "type": "gcode",
            "name": "beforePrintStarted",
            "error": "'gone' is undefined",
            "line": 3,
        }
    ]


def test_send_gcode_script_sends_nothing_on_render_error(monkeypatch, recording_events):
    monkeypatch.setattr(serial_comm, "eventManager", lambda: recording_events)
    comm = make_comm()
    comm._getGcodeScript = MagicMock(
        side_effect=ScriptRenderError(
            "gcode", "afterPrintDone", "'gone' is undefined", line=2
        )
    )
    comm.sendCommand = MagicMock()

    with pytest.raises(ScriptRenderError):
        comm.sendGcodeScript("afterPrintDone")

    comm.sendCommand.assert_not_called()
    assert recording_events.names() == ["GcodeScriptError"]
    assert recording_events.payloads("GcodeScriptError")[0]["name"] == "afterPrintDone"
