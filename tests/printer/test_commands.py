"""Delegation and validation of the printer's command interface.

``Printer`` is a thin layer between plugins/API and the connector: it validates
what it can validate itself and then forwards the call with a
``trigger:printer.*`` tag. These tests pin that contract down without a
connection and with a recording one.
"""

import pytest

from octoprint.printer import ConnectedPrinterCapabilities


def last(connection, name):
    calls = connection.calls_named(name)
    assert len(calls) == 1, f"expected exactly one {name} call, got {calls}"
    return calls[0]


def test_commands_forwards_commands_and_force(printer, connection):
    printer.commands("M114", "M105", tags={"source:test"}, force=True)

    call = last(connection, "commands")
    assert call.args == ("M114", "M105")
    assert call.kwargs == {
        "tags": {"source:test", "trigger:printer.commands"},
        "force": True,
    }


def test_commands_expands_a_single_sequence(printer, connection):
    printer.commands(["G28", "G29"])

    call = last(connection, "commands")
    assert call.args == ("G28", "G29")
    assert call.kwargs["force"] is False


def test_commands_defaults_to_not_forced(printer, connection):
    printer.commands("M114")

    call = last(connection, "commands")
    assert call.kwargs["tags"] == {"trigger:printer.commands"}
    assert call.kwargs["force"] is False


def test_jog_forwards_axes_and_speed(printer, connection):
    printer.jog({"x": 10, "y": -5}, relative=False, speed=3000, tags={"source:test"})

    call = last(connection, "jog")
    assert call.args == ({"x": 10, "y": -5},)
    assert call.kwargs == {
        "relative": False,
        "speed": 3000,
        "tags": {"source:test", "trigger:printer.jog"},
    }


def test_jog_supports_legacy_amount_argument(printer, connection):
    # the legacy amount has to travel through *args, see the xfail below
    printer.jog("z", True, None, None, 5)

    call = last(connection, "jog")
    assert call.args == ({"z": 5},)
    assert call.kwargs == {
        "relative": True,
        "speed": None,
        "tags": {"trigger:printer.jog"},
    }


@pytest.mark.xfail(
    reason="jog(axis, amount) binds amount to 'relative', so the amount never "
    "reaches *args and the call raises 'amount not set'",
    strict=True,
)
def test_jog_legacy_positional_amount(printer, connection):
    printer.jog("z", 5)

    call = last(connection, "jog")
    assert call.args == ({"z": 5},)


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(("x",), id="missing-amount"),
        pytest.param(("x", "five"), id="amount-not-a-number"),
    ],
)
def test_jog_rejects_invalid_legacy_amount(printer, connection, args):
    with pytest.raises(ValueError):
        printer.jog(*args)

    assert connection.calls_named("jog") == []


def test_jog_requires_at_least_one_axis(printer, connection):
    with pytest.raises(ValueError, match="At least one axis"):
        printer.jog({})

    assert connection.calls_named("jog") == []


def test_jog_rejects_unknown_axis(printer, connection):
    with pytest.raises(ValueError, match="Invalid axis"):
        printer.jog({"a": 10})

    assert connection.calls_named("jog") == []


def test_home_accepts_a_single_axis(printer, connection):
    printer.home("x", tags={"source:test"})

    call = last(connection, "home")
    assert call.args == (["x"],)
    assert call.kwargs == {"tags": {"source:test", "trigger:printer.home"}}


def test_home_forwards_all_axes(printer, connection):
    printer.home(["x", "y", "z"])

    call = last(connection, "home")
    assert call.args == (["x", "y", "z"],)


def test_home_rejects_invalid_axes(printer, connection):
    with pytest.raises(ValueError, match="invalid axes"):
        printer.home(["x", "a"])

    assert connection.calls_named("home") == []


def test_home_rejects_non_sequence(printer, connection):
    with pytest.raises(ValueError, match="neither a list nor a string"):
        printer.home(23)

    assert connection.calls_named("home") == []


def test_extrude_forwards_amount_and_speed(printer, connection):
    printer.extrude(10, speed=300, tags={"source:test"})

    call = last(connection, "extrude")
    assert call.args == (10,)
    assert call.kwargs == {
        "speed": 300,
        "tags": {"source:test", "trigger:printer.extrude"},
    }


def test_extrude_rejects_non_numbers(printer, connection):
    with pytest.raises(ValueError, match="valid number"):
        printer.extrude("ten")

    assert connection.calls_named("extrude") == []


def test_change_tool_forwards_tool(printer, connection):
    printer.change_tool("tool1", tags={"source:test"})

    call = last(connection, "change_tool")
    assert call.args == ("tool1",)
    assert call.kwargs == {"tags": {"source:test", "trigger:printer.change_tool"}}


def test_change_tool_rejects_invalid_name(printer, connection):
    with pytest.raises(ValueError, match="tool"):
        printer.change_tool("extruder1")

    assert connection.calls_named("change_tool") == []


@pytest.mark.parametrize("heater", ["bed", "chamber", "tool", "tool0"])
def test_set_temperature_forwards_heater_and_value(printer, connection, heater):
    printer.set_temperature(heater, 60, tags={"source:test"})

    call = last(connection, "set_temperature")
    assert call.args == (heater, 60)
    assert call.kwargs == {"tags": {"source:test", "trigger:printer.set_temperature"}}


@pytest.mark.parametrize(
    "heater, value",
    [
        pytest.param("heater0", 60, id="unknown-heater"),
        pytest.param("bed", -1, id="negative-value"),
        pytest.param("bed", "60", id="value-not-a-number"),
    ],
)
def test_set_temperature_rejects_invalid_input(printer, connection, heater, value):
    with pytest.raises(ValueError):
        printer.set_temperature(heater, value)

    assert connection.calls_named("set_temperature") == []


def test_set_temperature_offset_needs_capability(printer, connection):
    assert connection.current_printer_capabilities.temperature_offsets is False

    printer.set_temperature_offset({"tool0": 5})

    assert connection.calls_named("set_temperature_offset") == []


def test_set_temperature_offset_forwards_and_publishes_offsets(build_printer):
    printer = build_printer(
        capabilities=ConnectedPrinterCapabilities(temperature_offsets=True)
    )
    connection = printer.current_connection
    connection.temperature_offsets = {"tool0": 5, "bed": -2}

    printer.set_temperature_offset({"tool0": 5, "bed": -2}, tags={"source:test"})

    call = last(connection, "set_temperature_offset")
    assert call.kwargs == {
        "offsets": {"tool0": 5, "bed": -2},
        "tags": {"source:test", "trigger:printer.set_temperature_offset"},
    }
    assert printer.get_current_data()["offsets"] == {"tool0": 5, "bed": -2}


def test_set_temperature_offset_defaults_to_empty(build_printer):
    printer = build_printer(
        capabilities=ConnectedPrinterCapabilities(temperature_offsets=True)
    )
    connection = printer.current_connection

    printer.set_temperature_offset()

    call = last(connection, "set_temperature_offset")
    assert call.kwargs["offsets"] == {}


@pytest.mark.parametrize(
    "offsets",
    [
        pytest.param({"tool": 5}, id="current-heater-is-not-allowed"),
        pytest.param({"tool0": "5"}, id="value-not-a-number"),
        pytest.param(["tool0", 5], id="not-a-dict"),
    ],
)
def test_set_temperature_offset_rejects_invalid_offsets(build_printer, offsets):
    printer = build_printer(
        capabilities=ConnectedPrinterCapabilities(temperature_offsets=True)
    )
    connection = printer.current_connection

    with pytest.raises(ValueError):
        printer.set_temperature_offset(offsets)

    assert connection.calls_named("set_temperature_offset") == []


@pytest.mark.parametrize("method", ["feed_rate", "flow_rate"])
@pytest.mark.parametrize(
    "factor, expected",
    [
        pytest.param(50, 50, id="int-percent"),
        pytest.param(0.5, 50, id="float-fraction"),
        pytest.param(1.5, 150, id="float-above-one"),
        pytest.param(1, 1, id="lowest-allowed"),
    ],
)
def test_rate_is_converted_to_percent(printer, connection, method, factor, expected):
    getattr(printer, method)(factor, tags={"source:test"})

    call = last(connection, method)
    assert call.args == (expected,)
    assert call.kwargs["tags"] == {
        "source:test",
        f"trigger:printer.{method}",
    }


@pytest.mark.parametrize("method", ["feed_rate", "flow_rate"])
@pytest.mark.parametrize(
    "factor",
    [
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(0.001, id="fraction-below-one-percent"),
        pytest.param("50", id="string"),
        pytest.param(None, id="none"),
    ],
)
def test_rate_rejects_invalid_factors(printer, connection, method, factor):
    with pytest.raises(ValueError):
        getattr(printer, method)(factor)

    assert connection.calls_named(method) == []


def test_convert_rate_value_truncates_floats(printer):
    assert printer._convert_rate_value(1.239) == 123


def test_convert_rate_value_honours_bounds(printer):
    assert printer._convert_rate_value(100, max_val=100) == 100
    with pytest.raises(ValueError, match="<="):
        printer._convert_rate_value(101, max_val=100)


COMMANDS = [
    pytest.param("commands", ("M114",), id="commands"),
    pytest.param("jog", ({},), id="jog"),
    pytest.param("home", (23,), id="home"),
    pytest.param("extrude", ("nope",), id="extrude"),
    pytest.param("change_tool", ("nope",), id="change-tool"),
    pytest.param("set_temperature", ("nope", -5), id="set-temperature"),
    pytest.param("set_temperature_offset", ("nope",), id="set-temperature-offset"),
    pytest.param("feed_rate", ("nope",), id="feed-rate"),
    pytest.param("flow_rate", (0,), id="flow-rate"),
    pytest.param("set_job", (None,), id="set-job"),
    pytest.param("start_print", (), id="start-print"),
    pytest.param("pause_print", (), id="pause-print"),
    pytest.param("resume_print", (), id="resume-print"),
    pytest.param("cancel_print", (), id="cancel-print"),
]


@pytest.mark.parametrize("method, args", COMMANDS)
def test_calls_without_a_connection_are_noops(printer, connection, method, args):
    printer._connection = None

    getattr(printer, method)(*args)

    assert connection.calls == []
