"""Job data, progress, temperature history and logs of the printer.

These are the values that end up in the push updates the web UI and plugins
consume, so the tests assert the shape of ``get_current_data`` and the callback
payloads rather than the internal containers.
"""

import datetime

import time_machine
from _fakes.printer import RecordingPrinterCallback, make_job

from octoprint.printer import CommunicationHealth, ConnectedPrinterCapabilities
from octoprint.printer.job import DurationEstimate, FilamentEstimate, JobProgress


def test_current_data_has_the_expected_shape(printer):
    data = printer.get_current_data()

    assert list(data) == [
        "state",
        "job",
        "progress",
        "offsets",
        "health",
        "sensors",
        "currentZ",
        "currentTool",
    ]
    assert data["state"]["text"] == "Operational"
    assert data["state"]["flags"]["operational"] is True
    assert data["progress"] == {
        "completion": None,
        "filepos": None,
        "printTime": None,
        "printTimeLeft": None,
        "printTimeLeftOrigin": None,
        "source": None,
    }
    assert data["offsets"] == {}
    assert data["health"] == {"count": 0, "transmitted": 0, "ratio": 0}
    assert data["currentZ"] is None
    assert data["currentTool"] is None


def test_current_job_without_a_selection(printer):
    printer.set_job(None)

    assert printer.get_current_job() == {
        "id": None,
        "file": {
            "name": None,
            "path": None,
            "display": None,
            "origin": None,
            "size": None,
            "date": None,
            "upload": None,
        },
        "estimatedPrintTime": None,
        "filament": None,
        "user": None,
        "plate": None,
        "validation": None,
    }


def test_job_data_for_a_selected_job(printer):
    date = datetime.datetime(2026, 12, 7, 12, 0, tzinfo=datetime.UTC)
    job = make_job(
        path="folder/benchy.gcode",
        display="Benchy",
        size=4321,
        owner="alice",
        date=date,
        duration_estimate=DurationEstimate(estimate=1800, source="analysis"),
        filament_estimate={
            "tool0": FilamentEstimate(length=1000.0, volume=2.5, weight=3.0)
        },
    )

    printer.set_job(job)

    assert printer.get_current_job() == {
        "id": job.id,
        "file": {
            "name": "benchy.gcode",
            "path": "folder/benchy.gcode",
            "display": "Benchy",
            "origin": "local",
            "size": 4321,
            "date": int(date.timestamp()),
            "upload": False,
        },
        "estimatedPrintTime": 1800,
        "filament": {"tool0": {"length": 1000.0, "volume": 2.5, "weight": 3.0}},
        "user": "alice",
        "plate": 1,
        "validation": {"state": "ok", "markers": ["M84"]},
    }


def test_update_progress_data_converts_units(printer):
    printer._update_progress_data(
        completion=0.333,
        filepos=1234,
        printTime=120.9,
        printTimeLeft=60.2,
        printTimeLeftOrigin="analysis",
        source="file",
    )

    assert printer.get_current_data()["progress"] == {
        "completion": 33,
        "filepos": 1234,
        "printTime": 120,
        "printTimeLeft": 60,
        "printTimeLeftOrigin": "analysis",
        "source": "file",
    }


def test_update_progress_data_can_reset(printer):
    printer._update_progress_data(completion=1.0, filepos=1, printTime=2)

    printer._update_progress_data()

    assert printer.get_current_data()["progress"] == {
        "completion": None,
        "filepos": None,
        "printTime": None,
        "printTimeLeft": None,
        "printTimeLeftOrigin": None,
        "source": None,
    }


def test_progress_comes_from_the_connection(printer, connection):
    job = make_job()
    printer.set_job(job)
    connection.job_progress = JobProgress(
        job=job,
        progress=0.375,
        pos=500,
        elapsed=42.4,
        cleaned_elapsed=40.0,
        left_estimate=123.4,
    )

    printer.on_printer_job_progress()

    assert printer.get_current_data()["progress"] == {
        "completion": 37.5,
        "filepos": 500,
        "printTime": 42,
        "printTimeLeft": 123,
        "printTimeLeftOrigin": "printer",
        "source": "file",
    }


def test_temperature_offsets_from_the_connection_are_applied(build_printer):
    printer = build_printer(
        capabilities=ConnectedPrinterCapabilities(temperature_offsets=True)
    )
    connection = printer.current_connection
    connection.temperature_offsets = {"tool0": 5}

    printer.on_printer_temperature_update({"tool0": (200.0, 200.0), "bed": (60.0, 60.0)})

    assert printer.get_current_temperatures() == {
        "tool0": {"actual": 200.0, "target": 200.0, "offset": 5},
        "bed": {"actual": 60.0, "target": 60.0, "offset": 0},
    }


def test_temperature_history_is_pruned_by_the_cutoff(printer):
    with time_machine.travel(
        datetime.datetime(2026, 12, 7, 12, 0, tzinfo=datetime.UTC),
        tick=False,
    ):
        printer.on_printer_temperature_update({"tool0": (200, 200)})
        printer.on_printer_temperature_update({"tool0": (201, 200)})

    assert len(printer.get_temperature_history()) == 2

    with time_machine.travel(
        datetime.datetime(2026, 12, 7, 13, 0, 1, tzinfo=datetime.UTC),
        tick=False,
    ):
        printer.on_printer_temperature_update({"tool0": (202, 200)})

    history = printer.get_temperature_history()
    assert [entry["tool0"]["actual"] for entry in history] == [202]
    assert history[0]["time"] == int(
        datetime.datetime(2026, 12, 7, 13, 0, 1, tzinfo=datetime.UTC).timestamp()
    )


def test_log_lines_are_pushed_to_callbacks(printer, printer_callback):
    printer.register_callback(printer_callback)

    printer.log_lines("Recv: ok", "Send: M105")

    assert printer_callback.logs == ["Recv: ok", "Send: M105"]


def test_initial_callback_contains_history(printer, printer_callback):
    printer.register_callback(printer_callback)
    printer.log_lines("Recv: ok")
    printer.on_printer_temperature_update({"tool0": (200, 200)})

    printer.send_initial_callback(printer_callback)

    initial = printer_callback.initial_data[-1]
    assert initial["logs"] == ["Recv: ok"]
    assert initial["temps"][0]["tool0"] == {"actual": 200, "target": 200}
    assert initial["messages"] == []
    assert initial["markings"] == []
    assert initial["state"]["text"] == "Operational"


def test_log_timestamps_are_stored_on_the_server_when_enabled(
    build_printer, printer_settings
):
    printer_settings.set(("terminal", "showTimestamps"), True)
    printer = build_printer()
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    with time_machine.travel(
        datetime.datetime(2026, 12, 7, 12, 34, 56, tzinfo=datetime.UTC),
        tick=False,
    ):
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        printer.log_lines("Recv: ok", "Send: M105")

    expected = [f"{stamp} Recv: ok", f"{stamp} Send: M105"]
    assert callback.logs == expected

    printer.send_initial_callback(callback)
    assert callback.initial_data[-1]["logs"] == expected


def test_log_timestamps_follow_setting_changes_and_stay_with_buffered_lines(
    build_printer, printer_settings
):
    printer = build_printer()
    callback = RecordingPrinterCallback()
    printer.register_callback(callback)

    with time_machine.travel(
        datetime.datetime(2026, 12, 7, 12, 0, 0, tzinfo=datetime.UTC),
        tick=False,
    ):
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        printer.log_lines("before")
        printer_settings.set(("terminal", "showTimestamps"), True)
        printer.log_lines("during")
        printer_settings.set(("terminal", "showTimestamps"), False)
        printer.log_lines("after")

    expected = ["before", f"{stamp} during", "after"]
    assert callback.logs == expected

    printer.send_initial_callback(callback)
    assert callback.initial_data[-1]["logs"] == expected


def test_log_timestamp_setting_unavailable_does_not_drop_log_line(
    printer, printer_callback, monkeypatch
):
    import octoprint.printer.standard as standard

    def unavailable_settings():
        raise ValueError("Settings not initialized yet")

    monkeypatch.setattr(standard, "settings", unavailable_settings)
    printer.register_callback(printer_callback)

    printer.log_lines("Recv: ok")

    assert printer_callback.logs == ["Recv: ok"]


def test_log_timestamps_stay_while_lines_are_buffered(build_printer, printer_settings):
    printer_settings.set(("terminal", "showTimestamps"), True)
    printer = build_printer()

    with time_machine.travel(
        datetime.datetime(2026, 12, 7, 12, 0, 0, tzinfo=datetime.UTC),
        tick=False,
    ):
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for index in range(305):
            printer.log_lines(f"line {index}")

    callback = RecordingPrinterCallback()
    printer.register_callback(callback)
    printer.send_initial_callback(callback)

    logs = callback.initial_data[-1]["logs"]
    assert len(logs) == 300
    assert logs[0] == f"{stamp} line 5"
    assert logs[-1] == f"{stamp} line 304"


def test_health_is_reported_when_known(printer, connection):
    connection.communication_health = CommunicationHealth(
        errors=2, total=10, critical=True
    )
    printer.log_lines("Recv: ok")

    assert printer.get_current_data()["health"] == {
        "count": 2,
        "transmitted": 10,
        "ratio": 20,
        "critical": True,
    }


def test_health_falls_back_to_zero_without_connection_data(printer):
    printer.log_lines("Recv: ok")

    assert printer.get_current_data()["health"] == {
        "count": 0,
        "transmitted": 0,
        "ratio": 0,
        "critical": False,
    }
