import time
from unittest import mock

import pytest

from octoprint.plugins.gcodeviewer import GcodeviewerPlugin
from octoprint.plugins.gcodeviewer.statistics import compute_layer_statistics

GCODE = """G21
G90
M83
G1 Z0.2 F600
G1 X10 Y10 E1 F1200
G1 X20 Y10 E1
G1 Z0.4
G1 X10 Y10 E1
"""


@pytest.fixture
def gcode_file(tmp_path):
    path = tmp_path / "test.gcode"
    path.write_text(GCODE)
    return path


@pytest.fixture
def plugin():
    instance = GcodeviewerPlugin()
    instance._logger = mock.MagicMock()

    instance._settings = mock.MagicMock()
    instance._settings.global_get_int.return_value = 10
    instance._settings.global_get_boolean.return_value = False
    instance._settings.global_get_float.return_value = 0.0

    instance._printer_profile_manager = mock.MagicMock()
    instance._printer_profile_manager.get_current.return_value = {
        "axes": {"x": {"speed": 6000}, "y": {"speed": 6000}},
        "extruder": {"offsets": [(0.0, 0.0)]},
    }

    yield instance


def _wait_for_result(plugin, key, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with plugin._statistics_cache_lock:
            entry = plugin._statistics_cache.get(key)
        if entry is not None and entry["status"] != "pending":
            return entry
        time.sleep(0.01)
    pytest.fail("statistics computation did not finish in time")


@pytest.fixture
def fake_threads(monkeypatch):
    """Collects started threads instead of running them, for deterministic tests."""
    started = []

    class FakeThread:
        def __init__(self, target=None, args=(), kwargs=None, name=None, daemon=None):
            self.target = target
            self.args = args
            self.kwargs = kwargs or {}
            self.name = name
            self.daemon = daemon

        def start(self):
            started.append(self)

        def run(self):
            self.target(*self.args, **self.kwargs)

    monkeypatch.setattr("octoprint.plugins.gcodeviewer.threading.Thread", FakeThread)
    return started


def test_compute_layer_statistics(gcode_file):
    result = compute_layer_statistics(str(gcode_file))

    assert result["layerCount"] == 2
    assert len(result["layers"]) == 2

    first, second = result["layers"]
    assert first["number"] == 1
    assert first["z"] == pytest.approx(0.2)
    assert second["number"] == 2
    assert second["z"] == pytest.approx(0.4)

    assert first["printTime"] > 0
    assert second["printTime"] > 0
    assert first["cumulativePrintTime"] == pytest.approx(first["printTime"])
    assert second["cumulativePrintTime"] == pytest.approx(
        first["printTime"] + second["printTime"]
    )

    size = gcode_file.stat().st_size
    assert 0 < first["filepos"] < second["filepos"] <= size

    assert result["totalPrintTime"] >= second["cumulativePrintTime"]


def test_compute_layer_statistics_without_extrusion(tmp_path):
    path = tmp_path / "empty.gcode"
    path.write_text("G21\nG90\nG1 X10 Y10 F1200\n")

    result = compute_layer_statistics(str(path))

    assert result["layerCount"] == 0
    assert result["layers"] == []


def test_statistics_are_computed_in_background(plugin, gcode_file):
    key = ("local", "test.gcode", 0, 0)

    entry = plugin._get_statistics_entry(key, str(gcode_file))
    assert entry["status"] == "pending"

    entry = _wait_for_result(plugin, key)
    assert entry["status"] == "ready"
    assert entry["data"]["layerCount"] == 2


def test_statistics_are_cached_per_file_version(plugin, gcode_file):
    key = ("local", "test.gcode", 0, 0)

    plugin._get_statistics_entry(key, str(gcode_file))
    _wait_for_result(plugin, key)

    cached = plugin._get_statistics_entry(key, str(gcode_file))
    assert cached["status"] == "ready"
    assert plugin._get_statistics_entry(key, str(gcode_file)) is cached

    # a different file version gets its own entry
    newer_key = ("local", "test.gcode", 1, 0)
    assert plugin._get_statistics_entry(newer_key, str(gcode_file))["status"] == "pending"


def test_statistics_computation_error_is_reported(plugin, gcode_file):
    key = ("local", "test.gcode", 0, 0)

    with mock.patch(
        "octoprint.plugins.gcodeviewer.compute_layer_statistics",
        side_effect=RuntimeError("boom"),
    ):
        plugin._get_statistics_entry(key, str(gcode_file))
        entry = _wait_for_result(plugin, key)

    assert entry["status"] == "error"
    assert "boom" in entry["error"]


def test_statistics_cache_is_pruned(plugin):
    plugin._statistics_cache_size = 2

    with plugin._statistics_cache_lock:
        for i in range(4):
            plugin._statistics_cache[(i,)] = {"status": "ready"}
        plugin._prune_statistics_cache()

        assert list(plugin._statistics_cache) == [(2,), (3,)]


def test_concurrent_computations_are_bounded(plugin, gcode_file, fake_threads):
    keys = [("local", "test.gcode", i, 0) for i in range(6)]

    for key in keys:
        entry = plugin._get_statistics_entry(key, str(gcode_file))
        assert entry["status"] == "pending"

    assert plugin._statistics_max_concurrent == 2
    assert len(fake_threads) == 2, "only the concurrency cap is started"
    with plugin._statistics_cache_lock:
        assert plugin._statistics_running == set(keys[:2])

    # finishing a computation frees a slot, but it is only used once a later
    # request asks for one of the still pending entries
    fake_threads[0].run()
    assert len(fake_threads) == 2

    plugin._get_statistics_entry(keys[2], str(gcode_file))
    assert len(fake_threads) == 3, "the freed slot is used by the next request"
    with plugin._statistics_cache_lock:
        assert plugin._statistics_running == {keys[1], keys[2]}


def test_pending_key_is_not_scheduled_twice(plugin, gcode_file, fake_threads):
    key = ("local", "test.gcode", 0, 0)

    for _ in range(3):
        assert plugin._get_statistics_entry(key, str(gcode_file))["status"] == "pending"

    assert len(fake_threads) == 1, "the key is only scheduled once while pending"
    with plugin._statistics_cache_lock:
        assert plugin._statistics_running == {key}


def test_thread_start_failure_releases_the_slot(plugin, gcode_file, monkeypatch):
    class BrokenThread:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("threads are unavailable")

    monkeypatch.setattr("octoprint.plugins.gcodeviewer.threading.Thread", BrokenThread)
    key = ("local", "test.gcode", 0, 0)

    entry = plugin._get_statistics_entry(key, str(gcode_file))

    assert entry["status"] == "pending"
    assert plugin._statistics_running == set()
    plugin._logger.exception.assert_called_once()

    # both slots are free again, so a later request can schedule a computation
    acquired = [
        plugin._statistics_semaphore.acquire(blocking=False)
        for _ in range(plugin._statistics_max_concurrent)
    ]
    assert acquired == [True, True]
    for _ in range(plugin._statistics_max_concurrent):
        plugin._statistics_semaphore.release()


def test_cache_stays_bounded_after_late_completions(plugin, gcode_file, fake_threads):
    plugin._statistics_cache_size = 2
    keys = [("local", "test.gcode", i, 0) for i in range(4)]

    for key in keys:
        plugin._get_statistics_entry(key, str(gcode_file))

    assert len(fake_threads) == 2
    with plugin._statistics_cache_lock:
        assert plugin._statistics_running == set(keys[:2])
        assert list(plugin._statistics_cache) == keys[2:]
        assert len(plugin._statistics_cache) == 2

    # keys[0] has been evicted while its computation was still running, the
    # late result must not grow the cache past its bound
    fake_threads[0].run()
    with plugin._statistics_cache_lock:
        assert len(plugin._statistics_cache) <= plugin._statistics_cache_size
        assert plugin._statistics_cache[keys[0]]["status"] == "ready"

    # same for keys[1], which was evicted as well
    fake_threads[1].run()
    with plugin._statistics_cache_lock:
        assert len(plugin._statistics_cache) <= plugin._statistics_cache_size
        assert plugin._statistics_running == set()

    # and the bound keeps holding for new requests afterwards
    plugin._get_statistics_entry(("local", "test.gcode", 4, 0), str(gcode_file))
    with plugin._statistics_cache_lock:
        assert len(plugin._statistics_cache) <= plugin._statistics_cache_size
