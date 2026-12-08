"""Progress, ETA and health wiring between the printer and the state monitor.

The monitor computes the progress payload lazily when it is marked dirty, so the
tests drive it with ``on_printer_job_progress`` and read the observable
``get_current_data`` result instead of the worker thread.
"""

from types import SimpleNamespace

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


@pytest.mark.xfail(
    strict=True,
    reason="invalid progress reaches an unbound progress_int: the warning is "
    "logged but the following comparison raises UnboundLocalError",
)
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
