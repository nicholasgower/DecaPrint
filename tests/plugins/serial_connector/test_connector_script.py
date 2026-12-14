"""Tests for :meth:`ConnectedSerialPrinter.script` and its events.

The printer delegates script execution here, so this is where the
``GcodeScript<Name>Running`` / ``...Finished`` events and the ``UnknownScript``
handling live.
"""

from unittest.mock import MagicMock

import pytest

import octoprint.plugins.serial_connector.connector as connector_module
from octoprint.plugins.serial_connector.connector import ConnectedSerialPrinter
from octoprint.printer import UnknownScript
from octoprint.settings import ScriptRenderError


@pytest.fixture
def connector(monkeypatch, recording_events):
    monkeypatch.setattr(connector_module, "eventManager", lambda: recording_events)
    instance = object.__new__(ConnectedSerialPrinter)
    instance._comm = MagicMock()
    instance._comm.sendGcodeScript.return_value = "G28\n"
    return instance


def test_event_order(connector, recording_events):
    connector.script("eventOrder")

    assert recording_events.names() == [
        "GcodeScriptEventOrderRunning",
        "GcodeScriptEventOrderFinished",
    ]


def test_event_name_preserves_camel_case(connector, recording_events):
    connector.script("myEvent")

    assert recording_events.names() == [
        "GcodeScriptMyEventRunning",
        "GcodeScriptMyEventFinished",
    ]


def test_payload_is_taken_from_the_event_context(connector, recording_events):
    connector.script("payload", context={"event": {"payloadKey": "payloadValue"}})

    assert recording_events.payloads("GcodeScriptPayloadRunning") == [
        {"payloadKey": "payloadValue"}
    ]


def test_non_default_printer_script_events_are_stamped(connector, recording_events):
    from types import SimpleNamespace

    connector._owner = SimpleNamespace(printer_id="prusa-1")

    connector.script("payload", context={"event": {"payloadKey": "value"}})

    expected = [{"payloadKey": "value", "printer_id": "prusa-1"}]
    assert recording_events.payloads("GcodeScriptPayloadRunning") == expected
    assert recording_events.payloads("GcodeScriptPayloadFinished") == expected


@pytest.mark.parametrize(
    "context",
    [None, [], {"noEvent": {}}, "not-a-dict"],
)
def test_invalid_context_results_in_no_payload(connector, recording_events, context):
    connector.script("payload", context=context)

    assert recording_events.payloads("GcodeScriptPayloadRunning") == [None]


def test_script_is_forwarded_with_replacements_and_flags(connector):
    context = {"event": {"x": 1}}

    connector.script("test", context=context, must_be_set=False, part_of_job=True)

    connector._comm.sendGcodeScript.assert_called_once_with(
        "test", part_of_job=True, replacements=context, tags=None
    )


def test_unknown_script_raises(connector):
    connector._comm.sendGcodeScript.return_value = None

    with pytest.raises(UnknownScript):
        connector.script("doesNotExist")

    assert connector._comm.sendGcodeScript.call_count == 1


def test_unknown_script_can_be_ignored(connector, recording_events):
    connector._comm.sendGcodeScript.return_value = None

    connector.script("doesNotExist", must_be_set=False)

    assert recording_events.names() == [
        "GcodeScriptDoesNotExistRunning",
        "GcodeScriptDoesNotExistFinished",
    ]


def test_render_error_is_not_reported_as_unknown_script(connector):
    connector._comm.sendGcodeScript.side_effect = ScriptRenderError(
        "gcode", "test", "'gone' is undefined", line=2
    )

    with pytest.raises(ScriptRenderError):
        connector.script("test")

    assert connector._comm.sendGcodeScript.call_count == 1


def test_optional_render_error_is_swallowed_without_a_finished_event(
    connector, recording_events
):
    connector._comm.sendGcodeScript.side_effect = ScriptRenderError(
        "gcode", "beforePrintStarted", "'gone' is undefined", line=2
    )

    connector.script("beforePrintStarted", must_be_set=False)

    assert recording_events.names() == ["GcodeScriptBeforePrintStartedRunning"]


def test_name_is_required(connector):
    with pytest.raises(ValueError, match="name must be set"):
        connector.script("")


def test_without_connection_nothing_happens(recording_events, monkeypatch):
    monkeypatch.setattr(connector_module, "eventManager", lambda: recording_events)
    instance = object.__new__(ConnectedSerialPrinter)
    instance._comm = None

    instance.script("test")

    assert recording_events.fired == []
