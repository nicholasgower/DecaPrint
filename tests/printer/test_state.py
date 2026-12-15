"""State helpers of :class:`octoprint.printer.standard.Printer`.

The printer mirrors the connector state: the ``is_*`` predicates ask the
connection, ``_get_state_flags`` derives the state push from them, and
``_set_state`` updates the state push and fires ``PrinterStateChanged``.
"""

import pytest

from octoprint.events import Events
from octoprint.printer.connection import (
    CLOSED_STATES,
    ERROR_STATES,
    OPERATIONAL_STATES,
    PRINTING_STATES,
    ConnectedPrinterState,
)

ALL_STATES = list(ConnectedPrinterState)

OPERATIONAL_FLAGS = {
    "operational": True,
    "printing": False,
    "cancelling": False,
    "pausing": False,
    "resuming": False,
    "finishing": False,
    "closedOrError": False,
    "error": False,
    "paused": False,
    "ready": True,
    "sdReady": False,
}


def single(events, name):
    payloads = events.payloads(name)
    assert len(payloads) == 1, f"expected one {name} event, got {payloads}"
    return payloads[0]


def test_construction_subscribes_to_the_printer_events(printer, events):
    assert [name for name, _ in events.registrations] == [
        Events.METADATA_ANALYSIS_FINISHED,
        Events.METADATA_STATISTICS_UPDATED,
        Events.CONNECTED,
        Events.DISCONNECTED,
        Events.CHART_MARKED,
    ]


@pytest.mark.parametrize("state", ALL_STATES)
def test_state_string_and_id(printer, state):
    assert printer.get_state_string(state) == state.value
    assert printer.get_state_id(state) == state.name


@pytest.mark.parametrize("state", ALL_STATES)
def test_state_string_without_connection(printer, state):
    printer._connection = None

    assert printer.get_state_string(state) == state.value
    assert printer.get_state_id(state) == state.name


def test_state_helpers_default_to_the_printer_state(printer, connection):
    connection.force_state(ConnectedPrinterState.PAUSED)
    printer._set_state(ConnectedPrinterState.PAUSED)

    assert printer.get_state_string() == "Paused"
    assert printer.get_state_id() == "PAUSED"


@pytest.mark.parametrize(
    "state, expected",
    [
        pytest.param(
            ConnectedPrinterState.OPERATIONAL, OPERATIONAL_FLAGS, id="operational"
        ),
        pytest.param(
            ConnectedPrinterState.PRINTING,
            {
                **OPERATIONAL_FLAGS,
                "printing": True,
                "ready": False,
            },
            id="printing",
        ),
        pytest.param(
            ConnectedPrinterState.PAUSED,
            {
                **OPERATIONAL_FLAGS,
                "paused": True,
                "ready": False,
            },
            id="paused",
        ),
        pytest.param(
            ConnectedPrinterState.ERROR,
            {
                **OPERATIONAL_FLAGS,
                "operational": False,
                "closedOrError": True,
                "error": True,
                "ready": False,
            },
            id="error",
        ),
        pytest.param(
            ConnectedPrinterState.CLOSED,
            {
                **OPERATIONAL_FLAGS,
                "operational": False,
                "closedOrError": True,
                "ready": False,
            },
            id="closed",
        ),
    ],
)
def test_state_flags(printer, connection, state, expected):
    connection.force_state(state)

    assert printer._get_state_flags() == expected


def test_state_flags_without_connection(printer):
    printer._connection = None

    assert printer._get_state_flags() == {
        **OPERATIONAL_FLAGS,
        "operational": False,
        "closedOrError": True,
        "ready": False,
    }


@pytest.mark.parametrize("state", ALL_STATES)
def test_predicates_reflect_the_connection_state(printer, connection, state):
    connection.force_state(state)

    assert printer.is_operational() is (state in OPERATIONAL_STATES)
    assert printer.is_printing() is (state in PRINTING_STATES)
    assert printer.is_cancelling() is (state == ConnectedPrinterState.CANCELLING)
    assert printer.is_pausing() is (state == ConnectedPrinterState.PAUSING)
    assert printer.is_paused() is (state == ConnectedPrinterState.PAUSED)
    assert printer.is_resuming() is (state == ConnectedPrinterState.RESUMING)
    assert printer.is_finishing() is (state == ConnectedPrinterState.FINISHING)
    assert printer.is_error() is (state == ConnectedPrinterState.ERROR)
    assert printer.is_closed_or_error() is (
        state in CLOSED_STATES or state in ERROR_STATES
    )
    assert printer.is_ready() is (
        state in OPERATIONAL_STATES
        and state not in PRINTING_STATES
        and state
        not in {
            ConnectedPrinterState.PAUSED,
            ConnectedPrinterState.TRANSFERRING_FILE,
        }
    )


def test_predicates_without_connection(printer):
    printer._connection = None

    assert printer.is_operational() is False
    assert printer.is_printing() is False
    assert printer.is_cancelling() is False
    assert printer.is_pausing() is False
    assert printer.is_paused() is False
    assert printer.is_resuming() is False
    assert printer.is_finishing() is False
    assert printer.is_error() is False
    assert printer.is_ready() is False
    assert printer.is_closed_or_error() is True


def test_set_state_updates_the_state_push_and_fires_an_event(printer, connection, events):
    connection.force_state(ConnectedPrinterState.PAUSED)
    events.clear()

    printer._set_state(
        ConnectedPrinterState.PAUSED,
        state_string="Custom paused",
        error_string="oops",
    )

    assert printer.get_state_id() == "PAUSED"
    assert single(events, Events.PRINTER_STATE_CHANGED) == {
        "state_id": "PAUSED",
        "state_string": "Custom paused",
        "connector": "fake",
    }

    state = printer.get_current_data()["state"]
    assert state["text"] == "Custom paused"
    assert state["error"] == "oops"
    assert state["flags"]["paused"] is True
    assert state["flags"]["ready"] is False


def test_set_state_uses_the_connection_strings_by_default(printer, events):
    connection = printer.current_connection
    connection.force_state(ConnectedPrinterState.OPERATIONAL)
    events.clear()

    printer._set_state(ConnectedPrinterState.OPERATIONAL)

    assert single(events, Events.PRINTER_STATE_CHANGED) == {
        "state_id": "OPERATIONAL",
        "state_string": "Operational",
        "connector": "fake",
    }
    state = printer.get_current_data()["state"]
    assert state["text"] == "Operational"
    assert state["error"] == ""


def test_get_error_remembers_the_last_error_without_a_connection(printer):
    printer._set_state(ConnectedPrinterState.ERROR, error_string="boom")
    printer._connection = None

    assert printer.get_error() == "boom"


@pytest.fixture
def fan_speed_printer(printer_settings, build_printer):
    printer_settings.set(["feature", "fanSpeed"], True)
    return build_printer()


def test_fan_speed_is_disabled_by_default(printer):
    assert "fanSpeed" not in printer.get_current_data()["state"]

    printer.on_printer_fan_speed_update(80)
    assert "fanSpeed" not in printer.get_current_data()["state"]

    printer.on_printer_temperature_update({"tool0": (200.0, 200.0)})
    assert "fanSpeed" not in printer.get_temperature_history()[-1]


def test_fan_speed_is_none_before_the_first_fan_command(fan_speed_printer):
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] is None


def test_fan_speed_update_is_published_in_the_state(fan_speed_printer):
    fan_speed_printer.on_printer_fan_speed_update(80)
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 80

    # reporting the same speed again leaves the state untouched
    fan_speed_printer.on_printer_fan_speed_update(80)
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 80

    # M107 reports 0
    fan_speed_printer.on_printer_fan_speed_update(0)
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 0


def test_fan_speed_is_clamped_to_the_percent_range(fan_speed_printer):
    fan_speed_printer.on_printer_fan_speed_update(150)
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 100

    fan_speed_printer.on_printer_fan_speed_update(-5)
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 0

    fan_speed_printer.on_printer_fan_speed_update(None)
    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] is None


def test_invalid_fan_speed_values_are_ignored_and_logged(fan_speed_printer, caplog):
    fan_speed_printer.on_printer_fan_speed_update(40)

    for invalid in ("not-a-number", object(), float("inf")):
        fan_speed_printer.on_printer_fan_speed_update(invalid)
        assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 40

    assert "Invalid fan speed value" in caplog.text


def test_fan_speed_survives_state_updates(fan_speed_printer):
    fan_speed_printer.on_printer_fan_speed_update(50)

    fan_speed_printer.on_printer_job_changed(None)

    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] == 50


def test_fan_speed_is_reset_when_the_connection_closes(fan_speed_printer):
    fan_speed_printer.on_printer_fan_speed_update(50)

    fan_speed_printer.on_printer_state_changed(ConnectedPrinterState.CLOSED)

    assert fan_speed_printer.get_current_data()["state"]["fanSpeed"] is None


def test_temperature_update_includes_the_known_fan_speed(fan_speed_printer):
    printer = fan_speed_printer
    printer.on_printer_temperature_update({"tool0": (200.0, 200.0)})
    history_length = len(printer.get_temperature_history())
    assert "fanSpeed" not in printer.get_temperature_history()[-1]

    printer.on_printer_fan_speed_update(75)
    assert printer.get_current_data()["state"]["fanSpeed"] == 75
    # fan history points are only recorded with the next temperature sample
    assert len(printer.get_temperature_history()) == history_length

    printer.on_printer_temperature_update({"tool0": (201.0, 200.0)})

    assert len(printer.get_temperature_history()) == history_length + 1
    assert printer.get_temperature_history()[-1]["fanSpeed"] == 75

    # the fanSpeed scalar is not a heater entry
    assert printer.get_current_temperatures() == {
        "tool0": {"actual": 201.0, "target": 200.0, "offset": 0}
    }


def test_is_storage_mounted_requires_sd_support(printer, printer_settings):
    assert printer.is_storage_mounted() is False

    printer_settings.set(["feature", "sdSupport"], True)

    # the fake connection does not implement PrinterFilesMixin
    assert printer.is_storage_mounted() is False
