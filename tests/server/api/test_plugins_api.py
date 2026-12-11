"""``GET /api/plugins/timings`` behind the Plugin Manager permission."""

import pytest

from octoprint.access.permissions import Permissions


class FakePermission:
    # the access layer unions ``needs`` of every permission in a group, so a
    # stand-in permission still needs the attributes of a real one
    needs = set()
    excludes = set()
    key = "PLUGIN_PLUGINMANAGER_MANAGE"

    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


@pytest.fixture
def timings_permission(monkeypatch):
    def set_allowed(allowed):
        monkeypatch.setitem(
            Permissions.permissions,
            "PLUGIN_PLUGINMANAGER_MANAGE",
            FakePermission(allowed),
        )

    set_allowed(True)
    return set_allowed


@pytest.fixture(autouse=True)
def clear_timings(api_client):
    api_client.application.plugin_manager.plugin_timings_recorder.clear()
    yield
    api_client.application.plugin_manager.plugin_timings_recorder.clear()


def test_timings_requires_plugin_manager_permission(api_client, timings_permission):
    timings_permission(False)

    response = api_client.get("/api/plugins/timings", user="admin")

    assert response.status_code == 403


def test_timings_empty_state(api_client, timings_permission):
    response = api_client.get("/api/plugins/timings")

    assert response.status_code == 200
    assert response.get_json() == {
        "window": {
            "max_calls_per_entry": 500,
            "window_seconds": 86400,
            "sample_every": 1,
        },
        "timings": [],
    }


def test_timings_payload_shape(api_client, timings_permission):
    recorder = api_client.application.plugin_manager.plugin_timings_recorder
    recorder.record("slow_plugin", "octoprint.core.startup", 120.0)
    recorder.record("slow_plugin", "octoprint.core.startup", 130.0)

    response = api_client.get("/api/plugins/timings")

    assert response.status_code == 200
    data = response.get_json()
    assert data["window"]["max_calls_per_entry"] == 500
    assert data["window"]["window_seconds"] == 86400
    assert data["timings"] == [
        {
            "plugin": "slow_plugin",
            "name": "octoprint.core.startup",
            "count": 2,
            "last_ms": 130.0,
            "p50_ms": 120.0,
            "p95_ms": 130.0,
            "max_ms": 130.0,
        }
    ]


def test_timings_supports_api_version_2(api_client, timings_permission, v2):
    recorder = api_client.application.plugin_manager.plugin_timings_recorder
    recorder.record("slow_plugin", "hook", 5.0)

    response = api_client.get("/api/plugins/timings", headers=v2)

    assert response.status_code == 200
    assert response.get_json()["timings"][0]["plugin"] == "slow_plugin"
