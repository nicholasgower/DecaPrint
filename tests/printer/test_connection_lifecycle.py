"""Connecting, disconnecting and the connection state reported to clients."""

import pytest
from _fakes.printer import FakeConnection

from octoprint.events import Events
from octoprint.printer import FirmwareInformation


class ConnectableFake(FakeConnection):
    connector = "test-connectable"

    def __init__(self, owner=None, **kwargs):
        super().__init__(owner, **kwargs)
        self.connector = "test-connectable"


def test_connect_is_a_noop_when_already_connected(printer, events, profile_manager):
    events.clear()

    printer.connect()

    assert events.fired == []
    profile_manager.select.assert_not_called()


def test_connect_unknown_connector_reports_an_error_state(printer, events):
    printer._connection = None
    events.clear()

    with pytest.raises(TypeError):
        printer.connect(connector="does-not-exist")

    assert events.names() == [Events.CONNECTING, Events.PRINTER_STATE_CHANGED]
    assert printer.get_state_id() == "ERROR"
    assert printer.current_connection is None


def test_connect_uses_a_registered_connector(printer, events, profile_manager):
    printer._connection = None
    events.clear()

    printer.connect(
        connector="test-connectable", parameters={"port": "/dev/fake"}, profile="default"
    )

    assert events.payloads(Events.CONNECTING) == [{"connector": "test-connectable"}]
    profile_manager.select.assert_called_once_with("default")
    connection = printer.current_connection
    assert isinstance(connection, ConnectableFake)
    assert connection.connection_parameters["connector"] == "test-connectable"
    assert len(connection.calls_named("connect")) == 1
    assert printer.connection_state["state"] == "Offline"


def test_connect_can_be_handled_by_a_plugin(build_printer, plugin_manager, events):
    def handle(*args, **kwargs):
        return True

    plugin_manager.hooks["octoprint.printer.handle_connect"] = {"test": handle}
    printer = build_printer(plugin_manager=plugin_manager)
    printer._connection = None
    events.clear()

    printer.connect(connector="iriun")

    assert events.fired == []
    assert printer.current_connection is None


def test_a_failing_connect_hook_falls_through(build_printer, plugin_manager, events):
    def handle(*args, **kwargs):
        raise RuntimeError("hook broke")

    plugin_manager.hooks["octoprint.printer.handle_connect"] = {"test": handle}
    printer = build_printer(plugin_manager=plugin_manager)
    printer._connection = None
    events.clear()

    with pytest.raises(TypeError):
        printer.connect(connector="does-not-exist")

    assert events.payloads(Events.CONNECTING) == [{"connector": "does-not-exist"}]


def test_connection_state_offline(printer):
    printer._connection = None

    assert printer.connection_state == {"state": "Offline"}


def test_connection_state_includes_capabilities(printer):
    state = printer.connection_state

    assert state["connector"] == "fake"
    assert state["state"] == "Operational"
    assert state["printer_capabilities"] == {
        "job_on_hold": False,
        "temperature_offsets": False,
    }


def test_firmware_info_is_exposed_and_fires_an_event(printer, connection, events):
    assert printer.firmware_info is None

    info = FirmwareInformation(name="Fake", data={"version": "1.0"})
    connection.firmware_info = info

    assert printer.firmware_info == info.model_dump()
    assert events.payloads(Events.FIRMWARE_DATA) == [
        {"name": "Fake", "data": {"version": "1.0"}}
    ]


def test_firmware_info_is_none_without_a_connection(printer):
    printer._connection = None

    assert printer.firmware_info is None
