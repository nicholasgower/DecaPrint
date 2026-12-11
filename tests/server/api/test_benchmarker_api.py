"""Tests for the Printer Benchmarker plugin API.

The application fixture has an empty plugin manager, so these tests install
the real plugin implementation with a stubbed benchmark service (the same
pattern as ``test_plugin_routes_api``) and drive it through
``/api/plugin/benchmarker`` as the admin user.
"""

import logging
from types import SimpleNamespace
from unittest import mock

import pytest

from octoprint.plugins.benchmarker import BenchmarkerPlugin


@pytest.fixture
def benchmarker(api_client, monkeypatch):
    plugin = BenchmarkerPlugin()
    plugin._identifier = "benchmarker"
    plugin._plugin_name = "Printer Benchmarker"
    plugin._plugin_version = "0.1.0"
    plugin._logger = logging.getLogger("tests.benchmarker")

    calls = {"start": [], "stop": 0}
    status = {"running": False, "params": None, "result": None, "error": None}
    stub_service = SimpleNamespace(
        status=lambda: dict(status),
        start=lambda *args, **kwargs: (
            calls["start"].append((args, kwargs)) or dict(status)
        ),
        stop=lambda: calls.__setitem__("stop", calls["stop"] + 1)
        or {"running": False, "stopping": True},
    )
    plugin._service = stub_service
    monkeypatch.setattr(
        plugin,
        "_prepare_job_file",
        lambda lines: ("job.gcode", "/tmp/job.gcode", lines, 16),
    )

    def filtered(predicate, *types):
        return [plugin] if predicate(plugin) else []

    manager = mock.MagicMock()
    manager.get_filtered_implementations.side_effect = filtered
    monkeypatch.setattr("octoprint.plugin.plugin_manager", lambda: manager)

    return plugin, calls, status


def test_status_when_idle(api_client, benchmarker):
    response = api_client.get("/api/plugin/benchmarker")

    assert response.status_code == 200
    assert response.get_json()["running"] is False


def test_start_rejects_invalid_params(api_client, benchmarker):
    _plugin, calls, _status = benchmarker

    response = api_client.post_json(
        "/api/plugin/benchmarker",
        {"command": "start", "count": 0, "lines": 1000, "max_seconds": 30},
    )

    assert response.status_code == 400
    assert calls["start"] == []


def test_start_delegates_validated_params(api_client, benchmarker):
    _plugin, calls, _status = benchmarker

    response = api_client.post_json(
        "/api/plugin/benchmarker",
        {"command": "start", "count": 3, "lines": 5000, "max_seconds": 45},
    )

    assert response.status_code == 200
    assert len(calls["start"]) == 1
    args, kwargs = calls["start"][0]
    assert args[:3] == (3, 5000, 45.0)
    assert kwargs["line_length"] > 0


def test_stop_delegates(api_client, benchmarker):
    _plugin, calls, _status = benchmarker

    response = api_client.post_json("/api/plugin/benchmarker", {"command": "stop"})

    assert response.status_code == 200
    assert calls["stop"] == 1
