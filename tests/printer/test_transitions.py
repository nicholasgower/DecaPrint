"""Job state transitions and the commands that are allowed in each state.

The printer guards its command entry points with the connection state. Users
reach most of these edges by acting at the wrong moment: starting a print while
one is running, cancelling while paused, or pressing pause twice. Each test
names the state pair it exercises.
"""

import pytest
from _fakes.printer import make_job

from octoprint.events import Events
from octoprint.printer import ErrorInformation
from octoprint.printer.connection import ConnectedPrinterState
from octoprint.printer.job import JobProgress


def last(connection, name):
    calls = connection.calls_named(name)
    assert len(calls) == 1, f"expected exactly one {name} call, got {calls}"
    return calls[0]


def select_job(printer, **kwargs):
    job = make_job(**kwargs)
    printer.set_job(job)
    return job


def transition(printer, connection, old, new):
    """Move the printer from ``old`` to ``new`` through the listener callback."""
    connection.force_state(old)
    printer._set_state(old)
    connection.force_state(new)
    return new


# -- command guards for every state ----------------------------------------


@pytest.mark.parametrize("state", list(ConnectedPrinterState))
def test_start_print_only_while_operational_and_not_printing(printer, connection, state):
    select_job(printer)
    connection.clear_calls()
    connection.force_state(state)

    printer.start_print()

    if state in {
        ConnectedPrinterState.OPERATIONAL,
        ConnectedPrinterState.PAUSED,
        ConnectedPrinterState.TRANSFERRING_FILE,
    }:
        assert len(connection.calls_named("start_print")) == 1
    else:
        assert connection.calls_named("start_print") == []


@pytest.mark.parametrize("state", list(ConnectedPrinterState))
def test_pause_print_skips_only_the_paused_state(printer, connection, state):
    connection.clear_calls()
    connection.force_state(state)

    printer.pause_print()

    if state is ConnectedPrinterState.PAUSED:
        assert connection.calls_named("pause_print") == []
    else:
        assert len(connection.calls_named("pause_print")) == 1


@pytest.mark.parametrize("state", list(ConnectedPrinterState))
def test_resume_print_only_from_paused(printer, connection, state):
    connection.clear_calls()
    connection.force_state(state)

    printer.resume_print()

    if state is ConnectedPrinterState.PAUSED:
        assert len(connection.calls_named("resume_print")) == 1
    else:
        assert connection.calls_named("resume_print") == []


@pytest.mark.parametrize("state", list(ConnectedPrinterState))
def test_cancel_print_is_forwarded_from_every_state(printer, connection, state):
    connection.clear_calls()
    connection.force_state(state)

    printer.cancel_print()

    assert len(connection.calls_named("cancel_print")) == 1


@pytest.mark.parametrize("state", list(ConnectedPrinterState))
def test_emergency_stop_is_forwarded_from_every_state(printer, connection, state):
    connection.clear_calls()
    connection.force_state(state)

    printer.emergency_stop(tags={"source:test"})

    call = last(connection, "emergency_stop")
    assert call.kwargs["tags"] == {
        "source:test",
        "trigger:printer.emergency_stop",
    }


def test_emergency_stop_without_a_connection_does_nothing(printer):
    printer._connection = None

    printer.emergency_stop()


def test_repair_communication_is_forwarded_when_connected(printer, connection):
    printer.repair_communication()

    last(connection, "repair_communication")


def test_repair_communication_without_a_connection_does_nothing(printer):
    printer._connection = None

    printer.repair_communication()


def test_job_on_hold_requires_a_connection(printer):
    printer._connection = None

    with pytest.raises(RuntimeError, match="No connection"):
        printer.job_on_hold(blocking=False)


def test_job_on_hold_is_forwarded(printer, connection):
    printer.job_on_hold(blocking=False)

    call = last(connection, "job_on_hold")
    assert call.kwargs == {"blocking": False}


def test_set_job_on_hold_requires_a_connection(printer):
    printer._connection = None

    with pytest.raises(RuntimeError, match="No connection"):
        printer.set_job_on_hold(True)


def test_set_job_on_hold_is_forwarded(printer, connection):
    printer.set_job_on_hold(True, blocking=False)

    call = last(connection, "set_job_on_hold")
    assert call.args == (True,)
    assert call.kwargs == {"blocking": False}


# -- state listener transitions --------------------------------------------


def test_printing_to_pausing_keeps_the_analysis_queue_running(
    printer, connection, events, analysis_queue
):
    transition(
        printer, connection, ConnectedPrinterState.PRINTING, ConnectedPrinterState.PAUSING
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.PAUSING)

    analysis_queue.resume.assert_not_called()
    analysis_queue.pause.assert_not_called()
    assert events.names() == [Events.PRINTER_STATE_CHANGED]
    assert printer.get_state_id() == "PAUSING"


def test_printing_to_finishing_keeps_the_analysis_queue_running(
    printer, connection, events, analysis_queue
):
    transition(
        printer,
        connection,
        ConnectedPrinterState.PRINTING,
        ConnectedPrinterState.FINISHING,
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.FINISHING)

    analysis_queue.resume.assert_not_called()


def test_printing_to_closed_without_a_job_only_disconnects(
    printer, connection, events, analysis_queue
):
    printer._set_state(ConnectedPrinterState.PRINTING)
    printer._connection = connection
    connection.force_state(ConnectedPrinterState.CLOSED)
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.CLOSED)

    analysis_queue.resume.assert_called_once()
    assert events.names() == [Events.DISCONNECTED, Events.PRINTER_STATE_CHANGED]
    assert printer.current_connection is None


def test_error_while_printing_without_a_job_does_not_fail_a_print(
    printer, connection, events, analysis_queue
):
    transition(
        printer, connection, ConnectedPrinterState.PRINTING, ConnectedPrinterState.ERROR
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.ERROR, error_str="boom")

    assert Events.PRINT_FAILED not in events.names()
    assert printer.get_current_data()["state"]["error"] == "boom"


def test_error_while_printing_without_error_details_fails_with_unknown(
    printer, connection, events, fake_threads
):
    select_job(printer)
    transition(
        printer, connection, ConnectedPrinterState.PRINTING, ConnectedPrinterState.ERROR
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.ERROR)

    assert Events.PRINT_FAILED not in events.names()
    fake_threads[-1].run()

    payload = events.payloads(Events.PRINT_FAILED)[0]
    assert payload["error"] == "unknown"
    assert payload["time"] == 0
    assert payload["progress"] == 0


def test_error_while_printing_reports_progress_from_the_job(
    printer, connection, events, fake_threads
):
    job = select_job(printer)
    transition(
        printer, connection, ConnectedPrinterState.PRINTING, ConnectedPrinterState.ERROR
    )
    connection.job_progress = JobProgress(
        job=job,
        progress=0.25,
        pos=10,
        elapsed=30.0,
        cleaned_elapsed=30.0,
        left_estimate=90.0,
    )
    connection.error_info = ErrorInformation(error="mintemp", reason="cold")
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.ERROR)
    fake_threads[-1].run()

    payload = events.payloads(Events.PRINT_FAILED)[0]
    assert payload["progress"] == 0.25
    assert payload["time"] == 30.0
    assert payload["error"] == "mintemp"


def test_analysis_pause_errors_do_not_block_the_state_change(
    printer, connection, events, analysis_queue
):
    analysis_queue.pause.side_effect = RuntimeError("queue broken")
    transition(
        printer,
        connection,
        ConnectedPrinterState.OPERATIONAL,
        ConnectedPrinterState.PRINTING,
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.PRINTING)

    assert printer.get_state_id() == "PRINTING"


def test_analysis_resume_errors_do_not_block_the_state_change(
    printer, connection, events, analysis_queue
):
    analysis_queue.resume.side_effect = RuntimeError("queue broken")
    transition(
        printer,
        connection,
        ConnectedPrinterState.PRINTING,
        ConnectedPrinterState.OPERATIONAL,
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)

    assert printer.get_state_id() == "OPERATIONAL"


def test_closed_with_error_behaves_like_closed(printer, connection, events):
    transition(
        printer,
        connection,
        ConnectedPrinterState.OPERATIONAL,
        ConnectedPrinterState.CLOSED_WITH_ERROR,
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.CLOSED_WITH_ERROR)

    assert events.names() == [Events.DISCONNECTED, Events.PRINTER_STATE_CHANGED]
    assert printer.current_connection is None


def test_closed_after_the_connection_is_already_gone_uses_the_last_connector(
    printer, connection, events
):
    printer._set_state(ConnectedPrinterState.OPERATIONAL)
    printer._connection = None
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.CLOSED)

    assert events.payloads(Events.DISCONNECTED) == [{"connector": "fake"}]
