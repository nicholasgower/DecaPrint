"""Bounded plugin timing recorder and its PluginManager hook-up."""

import logging
import time
import warnings

import octoprint.plugin
import octoprint.plugin.core
from octoprint.plugin.timings import PluginTimingsRecorder, wrap_timed


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_recorder_reports_count_last_p50_p95_and_max():
    clock = FakeClock()
    recorder = PluginTimingsRecorder(clock=clock)

    for duration in (10, 20, 30, 40, 100):
        clock.now += 1
        recorder.record("slow", "some.hook", duration)

    snapshot = recorder.snapshot()
    assert snapshot["window"] == {
        "max_calls_per_entry": 500,
        "window_seconds": 86400,
        "sample_every": 1,
    }
    assert snapshot["timings"] == [
        {
            "plugin": "slow",
            "name": "some.hook",
            "count": 5,
            "last_ms": 100.0,
            "p50_ms": 30.0,
            "p95_ms": 100.0,
            "max_ms": 100.0,
        }
    ]


def test_recorder_is_bounded_by_count():
    recorder = PluginTimingsRecorder(max_samples=500, clock=FakeClock())
    for _ in range(600):
        recorder.record("busy", "hook", 1.0)

    (row,) = recorder.snapshot()["timings"]
    assert row["count"] == 500


def test_recorder_is_bounded_by_window():
    clock = FakeClock()
    recorder = PluginTimingsRecorder(window_seconds=60, clock=clock)
    recorder.record("old", "hook", 5.0)

    clock.now += 61
    assert recorder.snapshot()["timings"] == []

    recorder.record("old", "hook", 7.0)
    (row,) = recorder.snapshot()["timings"]
    assert row["count"] == 1
    assert row["last_ms"] == 7.0


def test_recorder_sampling_fallback_records_every_nth_call():
    recorder = PluginTimingsRecorder(sample_every=3, clock=FakeClock())
    for _ in range(9):
        recorder.record("sampled", "hook", 2.0)

    (row,) = recorder.snapshot()["timings"]
    assert row["count"] == 3


def test_wrap_timed_records_even_when_debug_logging_is_off():
    recorder = PluginTimingsRecorder()

    def slow():
        time.sleep(0.02)
        return "done"

    wrapped = wrap_timed(slow, plugin="slow", name="hook", recorder=recorder)

    assert wrapped() == "done"

    (row,) = recorder.snapshot()["timings"]
    assert row["plugin"] == "slow"
    assert row["name"] == "hook"
    assert row["count"] == 1
    assert row["p95_ms"] >= 15


def test_wrap_timed_still_logs_plugin_timings_line_at_debug(caplog):
    recorder = PluginTimingsRecorder()

    def slow():
        time.sleep(0.01)

    wrapped = wrap_timed(slow, plugin="slow", name="hook", recorder=recorder)
    logger_name = "PLUGIN_TIMINGS." + slow.__module__ + "." + slow.__name__

    with caplog.at_level(logging.DEBUG, logger=logger_name):
        wrapped()

    assert "ms" in caplog.text


def test_wrap_timed_records_and_reraises_on_exception():
    recorder = PluginTimingsRecorder()

    def broken():
        raise ValueError("boom")

    wrapped = wrap_timed(broken, plugin="broken", name="hook", recorder=recorder)

    try:
        wrapped()
    except ValueError:
        pass
    else:  # pragma: no cover - failure path
        raise AssertionError("expected ValueError")

    (row,) = recorder.snapshot()["timings"]
    assert row["plugin"] == "broken"
    assert row["count"] == 1


SLOW_PLUGIN = """
import time

import octoprint.plugin


class SlowPlugin(octoprint.plugin.StartupPlugin):
    def on_startup(self, host, port):
        time.sleep(0.05)


def slow_hook():
    time.sleep(0.05)


__plugin_name__ = "Slow Timings Plugin"
__plugin_implementation__ = SlowPlugin()
__plugin_hooks__ = {"test.slow.timings": slow_hook}
__plugin_pythoncompat__ = ">=3.11,<4"
"""


def _load_slow_plugin(tmp_path):
    (tmp_path / "slow_timings_plugin.py").write_text(SLOW_PLUGIN, encoding="utf-8")
    manager = octoprint.plugin.core.PluginManager(
        [str(tmp_path)],
        [octoprint.plugin.OctoPrintPlugin],
        [],
        plugin_disabled_list=[],
        logging_prefix="tests.timings.",
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        manager.reload_plugins(startup=True, initialize_implementations=False)
        manager.initialize_implementations()
    return manager


def test_plugin_manager_records_slow_mixin_method(tmp_path):
    manager = _load_slow_plugin(tmp_path)
    implementation = manager.enabled_plugins["slow_timings_plugin"].implementation

    # the devel.pluginTimings logger is not at DEBUG here, recording must
    # happen anyway
    implementation.on_startup("127.0.0.1", 5000)

    rows = {
        (row["plugin"], row["name"]): row
        for row in manager.get_plugin_timings()["timings"]
    }
    row = rows[("slow_timings_plugin", "on_startup")]
    assert row["count"] >= 1
    assert row["p95_ms"] >= 40


def test_plugin_manager_records_slow_hook(tmp_path):
    manager = _load_slow_plugin(tmp_path)

    hooks = manager.get_hooks("test.slow.timings")
    hooks["slow_timings_plugin"]()
    hooks["slow_timings_plugin"]()

    rows = {
        (row["plugin"], row["name"]): row
        for row in manager.get_plugin_timings()["timings"]
    }
    row = rows[("slow_timings_plugin", "test.slow.timings")]
    assert row["count"] == 2
    assert row["p95_ms"] >= 40
