"""Listener callbacks the connector drives on the printer.

``ConnectedPrinterListenerMixin`` is the contract between a connector and the
printer: the connector reports jobs, temperatures and positions and the printer
turns those into events, state pushes and scripts. These tests call the callbacks
directly, exactly like the connector does.
"""

import pytest
from _fakes.printer import make_job

from octoprint.events import Events
from octoprint.printer import ErrorInformation
from octoprint.printer.connection import ConnectedPrinterState
from octoprint.printer.job import JobProgress


def select_job(printer, events, connection, **kwargs):
    job = make_job(**kwargs)
    printer.set_job(job)
    events.clear()
    connection.clear_calls()
    return job


def single(events, name):
    payloads = events.payloads(name)
    assert len(payloads) == 1, f"expected one {name} event, got {payloads}"
    return payloads[0]


def job_progress(job, progress=0.25, pos=1000, elapsed=60.0):
    return JobProgress(
        job=job,
        progress=progress,
        pos=pos,
        elapsed=elapsed,
        cleaned_elapsed=elapsed - 10,
        left_estimate=120.0,
    )


def test_job_started_fires_events_and_script(printer, connection, events):
    job = select_job(printer, events, connection, owner="alice")

    printer.on_printer_job_started(user="bob")

    assert events.names() == [Events.PRINT_STARTED, Events.CHART_MARKED]

    payload = single(events, Events.PRINT_STARTED)
    assert payload == {
        "connector": "fake",
        "name": "benchy.gcode",
        "path": "folder/benchy.gcode",
        "origin": "local",
        "size": 1234,
        "owner": "bob",
        "user": "bob",
    }
    assert job.owner == "bob"
    assert single(events, Events.CHART_MARKED) == {"type": "print", "label": "Start"}

    script = connection.last_call("script")
    assert script.args == ("beforePrintStarted",)
    assert script.kwargs == {
        "context": {"event": payload},
        "must_be_set": False,
        "part_of_job": True,
        "tags": {"trigger:printer.script"},
    }


@pytest.mark.xfail(
    reason="_update_job_user replaces the job data without the plate field, so "
    "the plate disappears from the push data when the job owner changes",
    strict=True,
)
def test_job_start_keeps_the_plate(printer, connection, events):
    select_job(printer, events, connection, owner="alice", plate=3)

    printer.on_printer_job_started(user="bob")

    assert printer.get_current_job()["plate"] == 3


def test_job_started_can_suppress_the_script(printer, connection, events):
    select_job(printer, events, connection)

    printer.on_printer_job_started(suppress_script=True)

    assert events.names() == [Events.PRINT_STARTED, Events.CHART_MARKED]
    assert connection.calls_named("script") == []


def test_job_started_without_a_job_does_nothing(printer, connection, events):
    printer.on_printer_job_started(user="alice")

    assert events.fired == []
    assert connection.calls_named("script") == []


def test_job_paused_reports_position_and_progress(printer, connection, events):
    job = select_job(printer, events, connection, owner="alice")
    connection.job_progress = job_progress(job)
    connection.pause_position = {"x": 1, "y": 2, "z": 3}

    printer.on_printer_job_paused(user="bob")

    assert events.names() == [Events.PRINT_PAUSED, Events.CHART_MARKED]

    payload = single(events, Events.PRINT_PAUSED)
    assert payload == {
        "connector": "fake",
        "name": "benchy.gcode",
        "path": "folder/benchy.gcode",
        "origin": "local",
        "size": 1234,
        "owner": "alice",
        "user": "bob",
        "position": {"x": 1, "y": 2, "z": 3},
        "fileposition": 1000,
        "progress": 25,
    }
    assert single(events, Events.CHART_MARKED) == {"type": "pause", "label": "Pause"}

    script = connection.last_call("script")
    assert script.args == ("afterPrintPaused",)
    assert script.kwargs["context"] == {"event": payload}


def test_job_paused_without_progress_omits_unknown_fields(printer, connection, events):
    select_job(printer, events, connection)

    printer.on_printer_job_paused()

    payload = single(events, Events.PRINT_PAUSED)
    assert "position" not in payload
    assert "fileposition" not in payload
    assert "progress" not in payload


def test_job_resumed_fires_events_and_script(printer, connection, events):
    select_job(printer, events, connection, owner="alice")

    printer.on_printer_job_resumed(user="bob")

    assert events.names() == [Events.PRINT_RESUMED, Events.CHART_MARKED]
    payload = single(events, Events.PRINT_RESUMED)
    assert payload["owner"] == "alice"
    assert payload["user"] == "bob"
    assert single(events, Events.CHART_MARKED) == {
        "type": "resume",
        "label": "Resume",
    }

    script = connection.last_call("script")
    assert script.args == ("beforePrintResumed",)
    assert script.kwargs["context"] == {"event": payload}


def test_job_done_reports_time_and_completes_progress(
    printer, connection, events, file_manager
):
    job = select_job(printer, events, connection, owner="alice", size=4321)
    connection.job_progress = job_progress(job, elapsed=300.0)

    printer.on_printer_job_done()

    assert events.names() == [Events.CHART_MARKED, Events.PRINT_DONE]
    payload = single(events, Events.PRINT_DONE)
    assert payload["time"] == 300.0
    assert payload["size"] == 4321
    assert single(events, Events.CHART_MARKED) == {"type": "done", "label": "Done"}

    progress = printer.get_current_data()["progress"]
    assert progress == {
        "completion": 100,
        "filepos": 4321,
        "printTime": 300,
        "printTimeLeft": 0,
        "printTimeLeftOrigin": None,
    }
    file_manager.delete_recovery_data.assert_called_once()

    script = connection.last_call("script")
    assert script.args == ("afterPrintDone",)
    assert script.kwargs["context"] == {"event": payload}


def test_job_done_without_a_job_only_resets_progress(
    printer, connection, events, file_manager
):
    printer.on_printer_job_done()

    assert events.fired == []
    assert connection.calls_named("script") == []
    assert printer.get_current_data()["progress"]["completion"] is None
    file_manager.delete_recovery_data.assert_called_once()


def test_job_cancelled_reports_position_and_progress(printer, connection, events):
    job = select_job(printer, events, connection, owner="alice")
    connection.job_progress = job_progress(job, progress=0.5, pos=2000, elapsed=120.0)
    connection.cancel_position = {"x": 4, "y": 5, "z": 6}

    printer.on_printer_job_cancelled(user="bob")

    assert events.names() == [Events.PRINT_CANCELLED, Events.CHART_MARKED]
    payload = single(events, Events.PRINT_CANCELLED)
    assert payload["position"] == {"x": 4, "y": 5, "z": 6}
    assert payload["fileposition"] == 2000
    assert payload["progress"] == 50
    assert payload["time"] == 120.0
    assert payload["owner"] == "alice"
    assert payload["user"] == "bob"
    assert single(events, Events.CHART_MARKED) == {
        "type": "cancel",
        "label": "Cancel",
    }

    script = connection.last_call("script")
    assert script.args == ("afterPrintCancelled",)
    assert script.kwargs["context"] == {"event": payload}


def test_state_changed_to_printing_pauses_analysis_and_marks_chart(
    printer, connection, events, analysis_queue
):
    connection.force_state(ConnectedPrinterState.PRINTING)

    printer.on_printer_state_changed(ConnectedPrinterState.PRINTING)

    analysis_queue.pause.assert_called_once()
    assert events.names() == [Events.CHART_MARKED, Events.PRINTER_STATE_CHANGED]
    assert single(events, Events.CHART_MARKED) == {
        "type": "printing",
        "label": "Printing",
    }
    assert single(events, Events.PRINTER_STATE_CHANGED) == {
        "state_id": "PRINTING",
        "state_string": "Printing",
        "connector": "fake",
    }

    state = printer.get_current_data()["state"]
    assert state["text"] == "Printing"
    assert state["flags"]["operational"] is True
    assert state["flags"]["printing"] is True
    assert state["flags"]["ready"] is False


def test_analysis_is_not_paused_when_configured_otherwise(
    printer, connection, events, analysis_queue, printer_settings
):
    printer_settings.set(["gcodeAnalysis", "runAt"], "always")
    connection.force_state(ConnectedPrinterState.PRINTING)

    printer.on_printer_state_changed(ConnectedPrinterState.PRINTING)

    analysis_queue.pause.assert_not_called()


def test_leaving_printing_resumes_analysis(printer, connection, events, analysis_queue):
    connection.force_state(ConnectedPrinterState.PRINTING)
    printer._set_state(ConnectedPrinterState.PRINTING)
    events.clear()

    connection.force_state(ConnectedPrinterState.OPERATIONAL)
    printer.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)

    analysis_queue.resume.assert_called_once()
    assert events.names() == [Events.PRINTER_STATE_CHANGED]
    assert single(events, Events.PRINTER_STATE_CHANGED)["state_id"] == "OPERATIONAL"


def test_state_changed_to_closed_disconnects(
    printer, connection, events, profile_manager
):
    select_job(printer, events, connection)
    connection.force_state(ConnectedPrinterState.CLOSED)

    printer.on_printer_state_changed(ConnectedPrinterState.CLOSED)

    assert events.names() == [
        Events.FILE_DESELECTED,
        Events.DISCONNECTED,
        Events.PRINTER_STATE_CHANGED,
    ]
    assert single(events, Events.DISCONNECTED) == {"connector": "fake"}
    assert single(events, Events.PRINTER_STATE_CHANGED)["state_id"] == "CLOSED"
    assert printer.current_connection is None
    profile_manager.deselect.assert_called_once()

    state = printer.get_current_data()["state"]
    assert state["flags"]["closedOrError"] is True
    assert state["flags"]["operational"] is False


def test_state_changed_to_error_keeps_and_reports_the_error(printer, connection, events):
    connection.force_state(ConnectedPrinterState.ERROR)

    printer.on_printer_state_changed(
        ConnectedPrinterState.ERROR, error_str="Thermal runaway"
    )

    assert single(events, Events.PRINTER_STATE_CHANGED) == {
        "state_id": "ERROR",
        "state_string": "Error",
        "connector": "fake",
    }
    state = printer.get_current_data()["state"]
    assert state["error"] == "Thermal runaway"
    assert state["flags"]["error"] is True
    assert state["flags"]["closedOrError"] is True


def test_failing_print_fires_print_failed_from_the_finalize_thread(
    printer, connection, events, analysis_queue, profile_manager, fake_threads
):
    job = select_job(printer, events, connection)
    connection.force_state(ConnectedPrinterState.PRINTING)
    printer._set_state(ConnectedPrinterState.PRINTING)
    connection.job_progress = job_progress(job, progress=0.5, elapsed=120.0)
    connection.error_info = ErrorInformation(error="thermal-runaway", reason="heater")
    events.clear()

    connection.force_state(ConnectedPrinterState.ERROR)
    printer.on_printer_state_changed(ConnectedPrinterState.ERROR)

    analysis_queue.resume.assert_called_once()
    assert Events.PRINT_FAILED not in events.names()

    fake_threads[-1].run()

    payload = single(events, Events.PRINT_FAILED)
    assert payload["reason"] == "error"
    assert payload["error"] == "thermal-runaway"
    assert payload["time"] == 120.0
    assert payload["origin"] == "local"
    assert payload["path"] == "folder/benchy.gcode"


def test_temperature_update_updates_history_and_callbacks(printer, printer_callback):
    printer.register_callback(printer_callback)

    printer.on_printer_temperature_update(
        {"tool0": (200.5, 200.0), "bed": (60.0, 60.1), "broken": "nope"}
    )

    assert printer.get_current_temperatures() == {
        "tool0": {"actual": 200.5, "target": 200.0, "offset": 0},
        "bed": {"actual": 60.0, "target": 60.1, "offset": 0},
    }
    history = printer.get_temperature_history()
    assert len(history) == 1
    assert history[0]["tool0"] == {"actual": 200.5, "target": 200.0}
    assert "broken" not in history[0]

    assert len(printer_callback.temperatures) == 1
    assert printer_callback.temperatures[0]["tool0"]["actual"] == 200.5


def test_temperature_update_without_data_keeps_an_empty_snapshot(printer):
    printer.on_printer_temperature_update({})

    assert printer.get_current_temperatures() == {}
    history = printer.get_temperature_history()
    assert len(history) == 1
    assert set(history[0]) == {"time"}


def test_position_changes_are_tracked(printer, events):
    printer.on_printer_position_changed({"z": 10})
    printer.on_printer_position_changed({"t": 2})

    data = printer.get_current_data()
    assert data["currentZ"] == 10
    assert data["currentTool"] == 2
    assert events.fired == []


def test_full_position_update_fires_an_event(printer, events):
    position = {"x": 1, "y": 2, "z": 3, "e": 4, "t": 0, "f": 1500}

    printer.on_printer_position_changed(position, reason="test")

    assert single(events, Events.POSITION_UPDATE) == {"reason": "test", **position}


def test_partial_position_update_fires_no_event(printer, events):
    printer.on_printer_position_changed({"x": 1, "y": 2, "reason": "test"})

    assert Events.POSITION_UPDATE not in events.names()


def test_error_info_from_the_connection_fires_an_error_event(printer, connection, events):
    info = ErrorInformation(
        error="mintemp",
        reason="Temperature dropped below the minimum",
        consequence="Print aborted",
        faq="mintemp",
    )

    connection.error_info = info

    assert single(events, Events.ERROR) == {
        "error": "mintemp",
        "reason": "Temperature dropped below the minimum",
        "consequence": "Print aborted",
        "faq": "mintemp",
        "connector": "fake",
    }
    assert printer.error_info == info.model_dump()


def test_printer_does_not_duplicate_the_connector_error_event(
    printer, connection, events
):
    info = ErrorInformation(error="mintemp", reason="too cold")

    printer.on_printer_error(info)

    assert events.fired == []


def test_error_info_is_none_without_a_connection(printer):
    printer._connection = None

    assert printer.error_info is None
