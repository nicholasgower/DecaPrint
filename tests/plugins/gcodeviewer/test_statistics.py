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
