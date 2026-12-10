"""Job event payloads, plugin fan-out and initial callback data.

The connector calls the listener methods; the printer turns them into events and
state pushes. These tests assert the observable event order, the payload and how
a broken plugin or callback is isolated.
"""

import pytest
from _fakes.printer import FakeFilesConnection, RecordingPrinterCallback, make_job

from octoprint.events import Events
from octoprint.filemanager import FileDestinations
from octoprint.printer import PrinterCallback
from octoprint.printer.connection import ConnectedPrinterState
from octoprint.printer.job import JobProgress, UploadJob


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


class RaisingCallback(PrinterCallback):
    def on_printer_add_log(self, data):
        raise RuntimeError("log callback broke")

    def on_printer_add_message(self, data):
        raise RuntimeError("message callback broke")

    def on_printer_add_temperature(self, data):
        raise RuntimeError("temperature callback broke")

    def on_printer_send_current_data(self, data):
        raise RuntimeError("current data callback broke")

    def on_printer_send_initial_data(self, data):
        raise RuntimeError("initial callback broke")


# -- job events at the edges ------------------------------------------------


def test_pause_without_a_job_fires_nothing(printer, connection, events):
    printer.on_printer_job_paused()

    assert events.fired == []
    assert connection.calls_named("script") == []


def test_pause_can_suppress_the_script(printer, connection, events):
    select_job(printer, events, connection)

    printer.on_printer_job_paused(suppress_script=True)

    assert events.names() == [Events.PRINT_PAUSED, Events.CHART_MARKED]
    assert connection.calls_named("script") == []


def test_resume_without_a_job_fires_nothing(printer, connection, events):
    printer.on_printer_job_resumed()

    assert events.fired == []
    assert connection.calls_named("script") == []


def test_resume_can_suppress_the_script(printer, connection, events):
    select_job(printer, events, connection)

    printer.on_printer_job_resumed(suppress_script=True)

    assert events.names() == [Events.PRINT_RESUMED, Events.CHART_MARKED]
    assert connection.calls_named("script") == []


def test_done_can_suppress_the_script_and_logs_the_print(
    printer, connection, events, file_manager, fake_threads
):
    select_job(printer, events, connection)

    printer.on_printer_job_done(suppress_script=True)

    assert events.names() == [Events.CHART_MARKED, Events.PRINT_DONE]
    assert connection.calls_named("script") == []

    file_manager.log_print.reset_mock()
    fake_threads[-1].run()
    file_manager.log_print.assert_called_once()
    assert file_manager.log_print.call_args.args[4] is True


def test_cancel_suppresses_script_and_reports_a_failure(
    printer, connection, events, file_manager, fake_threads
):
    select_job(printer, events, connection)

    printer.on_printer_job_cancelled(suppress_script=True)

    assert events.names() == [Events.PRINT_CANCELLED, Events.CHART_MARKED]
    assert connection.calls_named("script") == []
    assert "time" in single(events, Events.PRINT_CANCELLED)

    file_manager.log_print.reset_mock()
    fake_threads[-1].run()

    failed = single(events, Events.PRINT_FAILED)
    assert failed["reason"] == "cancelled"
    assert failed["time"] == 0
    assert file_manager.log_print.call_args.args[4] is False


def test_cancel_without_progress_omits_position_and_progress(printer, connection, events):
    select_job(printer, events, connection)

    printer.on_printer_job_cancelled()

    payload = single(events, Events.PRINT_CANCELLED)
    assert "fileposition" not in payload
    assert "progress" not in payload
    assert "position" not in payload


def test_trigger_printjob_event_uses_the_given_job_and_extra_payload(
    printer, connection, events
):
    job = make_job()
    printer.set_job(job)
    events.clear()

    result = printer.trigger_printjob_event(
        "CustomEvent",
        job=job,
        print_head_position={"x": 1},
        job_position=50,
        progress=0.5,
        user="alice",
        payload={"extra": True},
    )

    assert result["position"] == {"x": 1}
    assert result["fileposition"] == 50
    assert result["progress"] == 50
    assert result["user"] == "alice"
    assert result["extra"] is True
    assert events.payloads("CustomEvent") == [result]


def test_trigger_printjob_event_without_a_job_fires_nothing(printer, events):
    assert printer.current_job is None

    assert printer.trigger_printjob_event("CustomEvent") == {}
    assert events.fired == []


# -- connector listener fan-out --------------------------------------------


def test_controls_updated_reports_the_connector(printer, connection, events):
    printer.on_printer_controls_updated([])

    assert single(events, Events.PRINTER_CONTROLS_CHANGED) == {"connector": "fake"}


def test_controls_updated_without_a_connection_uses_the_last_connector(printer, events):
    printer._connection = None

    printer.on_printer_controls_updated([])

    assert single(events, Events.PRINTER_CONTROLS_CHANGED) == {"connector": "fake"}


def test_logs_are_forwarded_to_the_callbacks(printer, printer_callback):
    printer.register_callback(printer_callback)

    printer.on_printer_logs("Recv: ok", "Send: M105")

    assert printer_callback.logs == ["Recv: ok", "Send: M105"]


def test_printer_disconnect_closes_the_connection(printer, connection, events):
    printer.on_printer_disconnect()

    assert events.names() == [Events.DISCONNECTING]
    assert len(connection.calls_named("disconnect")) == 1
    assert printer.current_connection is None


def test_disconnect_without_a_connection_fires_disconnected(
    printer, events, file_manager
):
    printer._connection = None

    printer.disconnect()

    assert events.names() == [Events.DISCONNECTING, Events.DISCONNECTED]
    file_manager.remove_storage.assert_called_once_with(FileDestinations.PRINTER)


# -- files interface listener ----------------------------------------------


def test_files_available_adds_and_removes_the_printer_storage(
    build_printer, printer_settings, events, file_manager
):
    printer_settings.set(["feature", "sdSupport"], True)
    printer = build_printer(connection_class=FakeFilesConnection)

    printer.on_printer_files_available(True)

    storage = file_manager.add_storage.call_args.args[1]
    assert file_manager.add_storage.call_args.args[0] == FileDestinations.PRINTER
    assert storage is not None
    assert printer.get_current_data()["state"]["flags"]["sdReady"] is True
    assert events.names() == [Events.UPDATED_FILES]
    assert single(events, Events.UPDATED_FILES) == {"type": "printables"}

    file_manager.remove_storage.reset_mock()
    events.clear()
    printer.on_printer_files_available(False)

    file_manager.remove_storage.assert_called_once_with(FileDestinations.PRINTER)
    assert events.names() == [Events.UPDATED_FILES]


def test_files_refreshed_fires_updated_files(printer, events):
    printer.on_printer_files_refreshed([])

    assert single(events, Events.UPDATED_FILES) == {"type": "printables"}


def test_upload_start_marks_the_job_as_uploading(printer, events):
    job = UploadJob(
        storage=FileDestinations.PRINTER,
        path="folder/benchy.gcode",
        display="Benchy",
        size=100,
    )

    printer.on_printer_files_upload_start(job)

    assert single(events, Events.TRANSFER_STARTED) == {
        "local": "folder/benchy.gcode",
        "remote": "folder/benchy.gcode",
    }
    current = printer.get_current_job()
    assert current["file"]["upload"] is True
    assert printer.get_current_data()["progress"] == {
        "completion": 0,
        "filepos": 0,
        "printTime": 0,
        "printTimeLeft": None,
        "printTimeLeftOrigin": None,
        "source": None,
    }


def test_upload_done_reports_success_and_resets_the_job(printer, events):
    job = UploadJob(
        storage=FileDestinations.PRINTER,
        path="folder/benchy.gcode",
        display="Benchy",
        size=100,
    )
    printer.on_printer_files_upload_start(job)
    events.clear()

    printer.on_printer_files_upload_done(job, 1.25)

    assert single(events, Events.TRANSFER_DONE) == {
        "local": "folder/benchy.gcode",
        "remote": "folder/benchy.gcode",
        "time": 1.25,
    }
    assert printer.current_job is None
    assert printer.get_current_data()["progress"]["completion"] is None


def test_upload_done_reports_a_failure(printer, events, file_manager):
    job = UploadJob(
        storage=FileDestinations.PRINTER,
        path="folder/benchy.gcode",
        display="Benchy",
        size=100,
    )
    printer.on_printer_files_upload_start(job)
    events.clear()

    printer.on_printer_files_upload_done(job, 2.0, failed=True)

    assert single(events, Events.TRANSFER_FAILED) == {
        "local": "folder/benchy.gcode",
        "remote": "folder/benchy.gcode",
        "time": 2.0,
    }
    assert printer.current_job is None


# -- additional plugin data and callback isolation -------------------------


def test_additional_plugin_data_is_pushed_and_broken_hooks_are_blocklisted(
    build_printer, plugin_manager, events
):
    calls = {"raises": 0, "invalid": 0}

    def good(initial=False):
        return {"value": 1, "initial": initial}

    def raises(initial=False):
        calls["raises"] += 1
        raise RuntimeError("hook broke")

    def invalid(initial=False):
        calls["invalid"] += 1
        return ["not", "a", "dict"]

    plugin_manager.hooks["octoprint.printer.additional_state_data"] = {
        "good": good,
        "raises": raises,
        "invalid": invalid,
    }
    printer = build_printer(plugin_manager=plugin_manager)
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    printer.send_initial_callback(callback)
    printer.send_initial_callback(callback)

    assert callback.initial_data[0]["plugins"] == {"good": {"value": 1, "initial": False}}
    assert calls["raises"] == 1
    assert calls["invalid"] == 2


def test_additional_plugin_data_value_error_is_logged_not_blocklisted(
    build_printer, plugin_manager, caplog
):
    calls = []

    def unserializable(initial=False):
        calls.append(initial)
        raise ValueError("cannot serialize")

    plugin_manager.hooks["octoprint.printer.additional_state_data"] = {
        "test": unserializable
    }
    printer = build_printer(plugin_manager=plugin_manager)
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    printer.send_initial_callback(callback)
    printer.send_initial_callback(callback)

    assert calls == [False, False]
    assert "Invalid additional data from plugin test" in caplog.text


def test_failing_callbacks_do_not_stop_the_others(printer, printer_callback):
    printer.register_callback(RaisingCallback())
    printer.register_callback(printer_callback)

    printer.log_lines("Recv: ok")
    printer.on_printer_temperature_update({"tool0": (200, 200)})
    printer._send_current_data_callbacks(printer.get_current_data())

    assert printer_callback.logs == ["Recv: ok"]
    assert printer_callback.temperatures[0]["tool0"]["actual"] == 200
    assert printer_callback.current_data


def test_initial_callback_error_is_logged(printer, caplog):
    callback = RaisingCallback()
    printer.register_callback(callback)

    printer.send_initial_callback(callback)

    assert "Error while pushing initial state update" in caplog.text


def test_non_printer_callback_registration_warns(printer, caplog):
    printer.register_callback(object())

    assert "doesn't implement the PrinterCallback" in caplog.text


def test_initial_callback_is_only_sent_to_registered_callbacks(printer):
    callback = RecordingPrinterCallback()

    printer.send_initial_callback(callback)
    assert callback.initial_data == []

    printer.register_callback(callback)
    printer.unregister_callback(callback)
    printer.send_initial_callback(callback)
    assert callback.initial_data == []


@pytest.mark.parametrize(
    "state, text, flags",
    [
        pytest.param(
            "OPERATIONAL",
            "Operational",
            {"operational": True, "printing": False, "paused": False, "ready": True},
            id="operational",
        ),
        pytest.param(
            "PRINTING",
            "Printing",
            {"operational": True, "printing": True, "paused": False, "ready": False},
            id="printing",
        ),
        pytest.param(
            "PAUSED",
            "Paused",
            {"operational": True, "printing": False, "paused": True, "ready": False},
            id="paused",
        ),
        pytest.param(
            "CLOSED",
            "Offline",
            {"operational": False, "printing": False, "paused": False, "ready": False},
            id="offline",
        ),
    ],
)
def test_initial_callback_state_shape(build_printer, state, text, flags):
    printer = build_printer(state=ConnectedPrinterState[state])
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    printer.send_initial_callback(callback)

    data = callback.initial_data[-1]
    assert data["state"]["text"] == text
    for key, expected in flags.items():
        assert data["state"]["flags"][key] is expected
    assert data["progress"]["completion"] is None
    assert data["job"]["file"]["name"] is None


def test_initial_callback_contains_the_selected_job(printer):
    job = make_job(owner="alice", size=4321)
    printer.set_job(job)
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    printer.send_initial_callback(callback)

    data = callback.initial_data[-1]
    assert data["job"]["file"]["name"] == "benchy.gcode"
    assert data["job"]["file"]["size"] == 4321
    assert data["job"]["user"] == "alice"


def test_messages_are_kept_in_the_initial_callback(printer):
    printer._add_message("Firmware says hi")
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    printer.send_initial_callback(callback)

    assert callback.initial_data[-1]["messages"] == ["Firmware says hi"]


def test_job_progress_update_triggers_the_state_monitor(printer):
    job = make_job()
    printer.set_job(job)
    printer.current_connection.job_progress = JobProgress(
        job=job,
        progress=0.5,
        pos=10,
        elapsed=1.0,
        cleaned_elapsed=1.0,
        left_estimate=2.0,
    )

    printer.on_printer_job_progress()

    assert printer.get_current_data()["progress"]["completion"] == pytest.approx(50.0)
