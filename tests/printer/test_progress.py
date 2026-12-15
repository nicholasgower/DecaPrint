"""Progress, ETA and health wiring between the printer and the state monitor.

The monitor computes the progress payload lazily when it is marked dirty, so the
tests drive it with ``on_printer_job_progress`` and read the observable
``get_current_data`` result instead of the worker thread.
"""

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from _fakes.printer import make_job

from octoprint.plugin import ProgressPlugin
from octoprint.printer import CommunicationHealth
from octoprint.printer.job import DurationEstimate, JobProgress


class FakeEstimator:
    def __init__(self, left=120.5, origin="linear", raises=None):
        self.left = left
        self.origin = origin
        self.raises = raises
        self.calls = []

    def estimate(self, progress, printTime, cleanedPrintTime, total, total_type):
        self.calls.append((progress, printTime, cleanedPrintTime, total, total_type))
        if self.raises:
            raise self.raises
        return self.left, self.origin


class RecordingProgressPlugin(ProgressPlugin):
    _identifier = "recording-progress"

    def __init__(self, raises=None):
        self.progress = []
        self.raises = raises

    def on_print_progress(self, storage, path, progress):
        self.progress.append((storage, path, progress))
        if self.raises:
            raise self.raises


def build_with_estimator(build_printer, plugin_manager, estimator):
    def factory(job_type, **kwargs):
        return estimator

    plugin_manager.hooks["octoprint.printer.estimation.factory"] = {
        "test": lambda: factory
    }
    return build_printer(plugin_manager=plugin_manager)


def with_progress(printer, connection, job, progress, left_estimate=None):
    connection.job_progress = JobProgress(
        job=job,
        progress=progress,
        pos=100,
        elapsed=50.0,
        cleaned_elapsed=45.0,
        left_estimate=left_estimate,
    )


def test_estimator_is_used_when_the_connection_has_no_eta(build_printer, plugin_manager):
    estimator = FakeEstimator(left=321.7, origin="linear")
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job(duration_estimate=DurationEstimate(estimate=600, source="analysis"))
    printer.set_job(job)
    with_progress(printer, connection, job, 0.4)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(40.0)
    assert progress["printTimeLeft"] == 321
    assert progress["printTimeLeftOrigin"] == "linear"
    assert estimator.calls == [(0.4, 50.0, 45.0, 600, "analysis")]


def test_zero_progress_has_no_eta(build_printer, plugin_manager):
    estimator = FakeEstimator(left=100)
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.0)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == 0
    assert progress["printTimeLeft"] is None
    assert estimator.calls == []


def test_complete_progress_reports_zero_time_left(build_printer, plugin_manager):
    estimator = FakeEstimator(left=100)
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 1.0)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == 100
    assert progress["printTimeLeft"] == 0
    assert progress["printTimeLeftOrigin"] is None
    assert estimator.calls == []


def test_eta_from_the_connection_wins_over_the_estimator(build_printer, plugin_manager):
    estimator = FakeEstimator(left=999)
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=75.4)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["printTimeLeft"] == 75
    assert progress["printTimeLeftOrigin"] == "printer"
    assert estimator.calls == []


def test_estimator_errors_leave_the_eta_unknown(build_printer, plugin_manager):
    estimator = FakeEstimator(raises=RuntimeError("estimator broke"))
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.5)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["printTimeLeft"] is None
    assert progress["printTimeLeftOrigin"] is None


def test_progress_without_a_connection_or_job_is_empty(printer):
    printer._connection = None

    printer.on_printer_job_progress()

    assert printer.get_current_data()["progress"] == {
        "completion": None,
        "filepos": None,
        "printTime": None,
        "printTimeLeft": None,
        "printTimeLeftOrigin": None,
        "source": None,
    }


def test_progress_plugin_is_reported_once_per_change(
    build_printer, plugin_manager, fake_threads
):
    plugin = RecordingProgressPlugin()
    plugin_manager.implementations[(ProgressPlugin,)] = [plugin]
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.5, left_estimate=10)

    printer.on_printer_job_progress()
    printer.get_current_data()
    fake_threads[-1].run()
    reported = list(fake_threads)

    printer.on_printer_job_progress()
    printer.get_current_data()

    assert plugin.progress == [("local", "folder/benchy.gcode", 50)]
    assert fake_threads == reported


def test_progress_plugin_errors_do_not_break_reporting(
    build_printer, plugin_manager, fake_threads
):
    plugin = RecordingProgressPlugin(raises=RuntimeError("plugin broke"))
    plugin_manager.implementations[(ProgressPlugin,)] = [plugin]
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.5, left_estimate=10)

    printer.on_printer_job_progress()
    printer.get_current_data()
    fake_threads[-1].run()

    assert plugin.progress == [("local", "folder/benchy.gcode", 50)]


def test_invalid_progress_value_is_ignored_for_plugin_reporting(
    printer, connection, fake_threads
):
    job = make_job()
    printer.set_job(job)
    connection.job_progress = SimpleNamespace(
        job=job,
        progress="half",
        pos=1,
        elapsed=1.0,
        cleaned_elapsed=1.0,
        left_estimate=10,
    )

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == "half" * 100


def test_health_data_is_recomputed_when_logs_arrive(printer, connection):
    connection.communication_health = CommunicationHealth(
        errors=1, total=4, critical=False
    )
    printer.log_lines("Recv: ok")

    assert printer.get_current_data()["health"] == {
        "count": 1,
        "transmitted": 4,
        "ratio": 25,
        "critical": False,
    }


def test_health_is_unknown_without_a_connection(printer):
    printer._connection = None

    printer.log_lines("Recv: ok")

    assert printer.get_current_data()["health"] == {
        "count": 0,
        "transmitted": 0,
        "ratio": 0,
        "critical": False,
    }


# ~~ octoprint.printer.progress hook


def with_progress_hook(plugin_manager, hook, name="myplugin"):
    plugin_manager.hooks["octoprint.printer.progress"] = {name: hook}


def test_plugin_hook_overrides_completion_and_keeps_filepos(
    build_printer, plugin_manager
):
    calls = []

    def hook(job, filepos, progress, elapsed, left_estimate):
        calls.append((job, filepos, progress, elapsed, left_estimate))
        return 75.0

    with_progress_hook(plugin_manager, hook)
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(75.0)
    assert progress["source"] == "plugin:myplugin"
    assert progress["filepos"] == 100
    assert calls == [(job, 100, 0.25, 50.0, 10)]


@pytest.mark.parametrize(
    ("returned", "expected"),
    [(-10, 0), (0, 0), (42.5, 42.5), (100, 100), (150, 100)],
)
def test_plugin_hook_values_are_clamped(
    build_printer, plugin_manager, returned, expected
):
    with_progress_hook(plugin_manager, lambda *args: returned)
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(expected)
    assert progress["source"] == "plugin:myplugin"
    assert progress["filepos"] == 100


@pytest.mark.parametrize(
    "returned",
    [
        "50",
        True,
        False,
        float("nan"),
        float("inf"),
        float("-inf"),
        pytest.param(10**400, id="huge-int"),
        pytest.param(-(10**400), id="huge-negative-int"),
        object(),
    ],
)
def test_plugin_hook_invalid_values_are_logged_and_ignored(
    build_printer, plugin_manager, caplog, returned
):
    with_progress_hook(plugin_manager, lambda *args: returned)
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    with caplog.at_level(logging.WARNING, logger="octoprint.printer.standard"):
        printer.on_printer_job_progress()
        progress = printer.get_current_data()["progress"]

    assert progress["completion"] == pytest.approx(25.0)
    assert progress["source"] == "file"
    assert "invalid progress" in caplog.text
    assert "myplugin" in caplog.text


def test_plugin_hook_repeated_failures_log_once_per_plugin_and_job(
    build_printer, plugin_manager, caplog
):
    calls = {"invalid": 0, "exception": 0}

    def invalid(*args):
        calls["invalid"] += 1
        return "not a percentage"

    def broken(*args):
        calls["exception"] += 1
        raise RuntimeError("hook broke")

    plugin_manager.hooks["octoprint.printer.progress"] = {
        "invalidplugin": invalid,
        "brokenplugin": broken,
    }
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    with caplog.at_level(logging.WARNING, logger="octoprint.printer.standard"):
        for _ in range(5):
            printer.on_printer_job_progress()
            progress = printer.get_current_data()["progress"]
            assert progress["completion"] == pytest.approx(25.0)
            assert progress["source"] == "file"

    assert calls == {"invalid": 5, "exception": 5}
    invalid_logs = [
        record
        for record in caplog.records
        if "invalid progress" in record.getMessage() and record.levelname == "WARNING"
    ]
    exception_logs = [
        record
        for record in caplog.records
        if "Exception while calling octoprint.printer.progress hook"
        in record.getMessage()
    ]
    assert len(invalid_logs) == 1
    assert len(exception_logs) == 1


def test_plugin_hook_none_falls_back_and_estimator_still_runs(
    build_printer, plugin_manager
):
    estimator = FakeEstimator(left=321.7, origin="linear")
    with_progress_hook(plugin_manager, lambda *args: None)
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job(duration_estimate=DurationEstimate(estimate=600, source="analysis"))
    printer.set_job(job)
    with_progress(printer, connection, job, 0.4)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(40.0)
    assert progress["source"] == "file"
    assert progress["printTimeLeft"] == 321
    assert estimator.calls == [(0.4, 50.0, 45.0, 600, "analysis")]


def test_estimator_receives_the_plugin_progress(build_printer, plugin_manager):
    estimator = FakeEstimator(left=321.7, origin="linear")
    with_progress_hook(plugin_manager, lambda *args: 80.0)
    printer = build_with_estimator(build_printer, plugin_manager, estimator)
    connection = printer.current_connection
    job = make_job(duration_estimate=DurationEstimate(estimate=600, source="analysis"))
    printer.set_job(job)
    with_progress(printer, connection, job, 0.4)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(80.0)
    assert progress["source"] == "plugin:myplugin"
    assert estimator.calls == [(pytest.approx(0.8), 50.0, 45.0, 600, "analysis")]


def test_plugin_hook_exception_is_logged_and_next_hook_wins(
    build_printer, plugin_manager, caplog
):
    def broken(*args):
        raise RuntimeError("hook broke")

    plugin_manager.hooks["octoprint.printer.progress"] = {
        "brokenplugin": broken,
        "goodplugin": lambda *args: 66.0,
    }
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    with caplog.at_level(logging.WARNING, logger="octoprint.printer.standard"):
        printer.on_printer_job_progress()
        progress = printer.get_current_data()["progress"]

    assert progress["completion"] == pytest.approx(66.0)
    assert progress["source"] == "plugin:goodplugin"
    assert "brokenplugin" in caplog.text


def test_plugin_hook_invalid_value_does_not_block_later_hooks(
    build_printer, plugin_manager
):
    plugin_manager.hooks["octoprint.printer.progress"] = {
        "firstplugin": lambda *args: "nope",
        "secondplugin": lambda *args: 42.0,
    }
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(42.0)
    assert progress["source"] == "plugin:secondplugin"


def test_plugin_hook_first_valid_result_wins(build_printer, plugin_manager):
    second = Mock(return_value=20.0)
    plugin_manager.hooks["octoprint.printer.progress"] = {
        "firstplugin": lambda *args: 10.0,
        "secondplugin": second,
    }
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(10.0)
    assert progress["source"] == "plugin:firstplugin"
    second.assert_not_called()


def test_plugin_hook_lookup_failure_falls_back(build_printer, plugin_manager, caplog):
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)
    plugin_manager.get_hooks = Mock(side_effect=RuntimeError("manager broke"))

    with caplog.at_level(logging.WARNING, logger="octoprint.printer.standard"):
        printer.on_printer_job_progress()
        progress = printer.get_current_data()["progress"]

    assert progress["completion"] == pytest.approx(25.0)
    assert progress["source"] == "file"
    assert "retrieving octoprint.printer.progress hooks" in caplog.text


@pytest.mark.parametrize(
    ("job_progress_source", "left_estimate", "expected"),
    [
        ("printer", None, "printer"),
        ("printer", 10, "printer"),
        ("file", 10, "file"),
        ("file", None, "file"),
        ("bogus", 10, "file"),
        ("bogus", None, "file"),
        (None, 10, "file"),
        (None, None, "file"),
    ],
)
def test_connector_progress_source_resolution(
    printer, connection, job_progress_source, left_estimate, expected
):
    job = make_job()
    printer.set_job(job)
    connection.job_progress = JobProgress(
        job=job,
        progress=0.25,
        pos=100,
        elapsed=50.0,
        cleaned_elapsed=45.0,
        left_estimate=left_estimate,
        source=job_progress_source,
    )

    printer.on_printer_job_progress()

    progress = printer.get_current_data()["progress"]
    assert progress["completion"] == pytest.approx(25.0)
    assert progress["source"] == expected


def test_plugin_override_is_reported_to_progress_plugins_once_per_step(
    build_printer, plugin_manager, fake_threads
):
    override = {"value": 75.0}
    with_progress_hook(plugin_manager, lambda *args: override["value"])
    plugin = RecordingProgressPlugin()
    plugin_manager.implementations[(ProgressPlugin,)] = [plugin]
    printer = build_printer(plugin_manager=plugin_manager)
    connection = printer.current_connection
    job = make_job()
    printer.set_job(job)
    with_progress(printer, connection, job, 0.25, left_estimate=10)

    printer.on_printer_job_progress()
    printer.get_current_data()
    fake_threads[-1].run()
    reported_threads = list(fake_threads)

    # same override again: no new report
    printer.on_printer_job_progress()
    printer.get_current_data()
    assert fake_threads == reported_threads

    # next 1% step: reported exactly once more
    override["value"] = 76.0
    printer.on_printer_job_progress()
    printer.get_current_data()
    fake_threads[-1].run()

    printer.on_printer_job_progress()
    printer.get_current_data()

    assert plugin.progress == [
        ("local", "folder/benchy.gcode", 75),
        ("local", "folder/benchy.gcode", 76),
    ]
