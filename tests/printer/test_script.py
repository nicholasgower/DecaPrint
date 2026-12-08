"""Tests for :meth:`octoprint.printer.standard.Printer.script`.

The script-event behaviour itself lives in the connection layer, see
``tests/plugins/serial_connector/test_connector_script.py``. This module pins
down the printer's side of the contract: validation and delegation.
"""

from unittest.mock import MagicMock

import pytest

import octoprint.printer.standard


@pytest.fixture
def printer(monkeypatch):
    settings = MagicMock()
    settings.getBoolean.return_value = False
    settings.getInt.return_value = 60
    settings.get.return_value = None

    monkeypatch.setattr(octoprint.printer.standard, "settings", lambda: settings)
    monkeypatch.setattr(octoprint.printer.standard, "plugin_manager", lambda: MagicMock())
    monkeypatch.setattr(octoprint.printer.standard, "eventManager", lambda: MagicMock())

    instance = octoprint.printer.standard.Printer(MagicMock(), MagicMock(), MagicMock())
    connection = MagicMock()
    instance._connection = connection
    return instance, connection


def test_script_delegates_to_connection(printer):
    instance, connection = printer

    instance.script("testEvent")

    connection.script.assert_called_once_with(
        "testEvent",
        context=None,
        must_be_set=True,
        part_of_job=False,
        tags={"trigger:printer.script"},
    )


def test_script_merges_tags(printer):
    instance, connection = printer

    instance.script("testEvent", tags={"source:plugin"})

    tags = connection.script.call_args.kwargs["tags"]
    assert tags == {"source:plugin", "trigger:printer.script"}


def test_script_forwards_context_and_flags(printer):
    instance, connection = printer
    context = {"event": {"payloadKey": "payloadValue"}}

    instance.script("testEvent", context=context, must_be_set=False, part_of_job=True)

    connection.script.assert_called_once_with(
        "testEvent",
        context=context,
        must_be_set=False,
        part_of_job=True,
        tags={"trigger:printer.script"},
    )


def test_script_requires_a_name(printer):
    instance, _ = printer

    with pytest.raises(ValueError, match="name must be set"):
        instance.script("")


def test_script_without_connection_is_a_noop(printer):
    instance, _ = printer
    instance._connection = None

    instance.script("testEvent")


def test_script_does_not_fire_events_itself(printer, monkeypatch):
    """Events are the connection's job; the printer must not fire them twice."""
    instance, _ = printer
    events = MagicMock()
    monkeypatch.setattr(octoprint.printer.standard, "eventManager", lambda: events)

    instance.script("testEvent", context={"event": {"a": 1}})

    events.fire.assert_not_called()
