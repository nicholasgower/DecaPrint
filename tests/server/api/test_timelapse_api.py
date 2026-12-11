"""Tests for ``/api/timelapse``."""

from __future__ import annotations


def _timelapse(api_client, params=None):
    response = api_client.get("/api/timelapse", query_string=params or {})
    assert response.status_code == 200
    return response.get_json()


def test_timelapse_state(api_client):
    payload = _timelapse(api_client)

    assert payload["config"] == {"type": "off", "stopOnLowDisk": True}
    assert payload["files"] == []
    assert isinstance(payload["enabled"], bool)
    assert "unrendered" not in payload


def test_timelapse_state_includes_unrendered_on_request(api_client):
    payload = _timelapse(api_client, {"unrendered": "true"})

    assert payload["unrendered"] == []


def test_timelapse_config_validation(api_client):
    for payload, message in (
        ({"type": "zchange", "fps": "many"}, "fps is invalid"),
        ({"type": "zchange", "fps": 0}, "fps is invalid"),
        ({"type": "zchange", "postRoll": -1}, "postRoll is invalid"),
        ({"type": "timed", "interval": 0}, "interval is invalid"),
        ({"type": "zchange", "retractionZHop": -1}, "retractionZHop is invalid"),
        ({"type": "zchange", "minDelay": 0}, "minDelay is invalid"),
        (
            {"type": "zchange", "renderAfterPrint": "sometimes"},
            "renderAfterPrint is invalid",
        ),
        ({"type": "zchange", "stopOnLowDisk": "maybe"}, "stopOnLowDisk is invalid"),
    ):
        response = api_client.post_json("/api/timelapse", payload)
        assert response.status_code == 400
        assert response.get_json()["error"] == message


def test_set_timelapse_config(api_client):
    response = api_client.post_json(
        "/api/timelapse",
        {
            "type": "zchange",
            "fps": 30,
            "postRoll": 5,
            "retractionZHop": 0.2,
            "minDelay": 1.5,
            "renderAfterPrint": "never",
            "stopOnLowDisk": False,
        },
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert set(payload) == {"config", "enabled", "files"}
    # the response config describes the active timelapse; without a snapshot
    # webcam/ffmpeg it stays "off", so only the off-state key is present
    assert payload["config"]["type"] == "off"
    assert "stopOnLowDisk" in payload["config"]

    # the string form (form-encoded posts) is accepted as well
    response = api_client.post_json(
        "/api/timelapse", {"type": "zchange", "stopOnLowDisk": "false"}
    )
    assert response.status_code == 200


def test_delete_missing_timelapse(api_client):
    response = api_client.delete("/api/timelapse/missing.mp4")

    assert response.status_code == 200
    assert response.get_json()["files"] == []


def test_download_timelapse_redirects(api_client):
    response = api_client.get("/api/timelapse/missing.mp4")

    assert response.status_code == 302
    assert "/downloads/timelapse/missing.mp4" in response.headers["Location"]


def test_unrendered_timelapse_commands(api_client):
    response = api_client.delete("/api/timelapse/unrendered/missing")
    assert response.status_code == 204

    response = api_client.post_json(
        "/api/timelapse/unrendered/missing", {"command": "render"}
    )
    assert response.status_code == 204

    response = api_client.post_json(
        "/api/timelapse/unrendered/missing", {"command": "explode"}
    )
    assert response.status_code == 400


def test_timelapse_requires_permission(api_client):
    response = api_client.get("/api/timelapse", user="limited")

    assert response.status_code == 403

    response = api_client.get("/api/timelapse", user=None)
    assert response.status_code == 403
