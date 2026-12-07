"""API version negotiation and the error envelope.

Every API error is a JSON body with a single ``error`` member, produced by the
``HTTPException`` handler the server installs for ``/api``. Version specific
responses are selected with the ``X-OctoPrint-Api-Version`` header or the
``api_version`` query parameter.
"""

from __future__ import annotations

import pytest

V2 = {"X-OctoPrint-Api-Version": "2.0.0"}


def test_version_defaults_to_pre_2(api_client):
    response = api_client.get("/api/version")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["api"] == "0.1"
    assert payload["server"]
    assert payload["text"].startswith("OctoPrint")


def test_version_header_selects_2_api(api_client):
    response = api_client.get("/api/version", headers=V2)

    assert response.status_code == 200
    payload = response.get_json()
    assert "api" not in payload
    assert set(payload) == {"server", "text"}


def test_version_query_parameter_selects_2_api(api_client):
    response = api_client.get("/api/version?api_version=2.0.0")

    assert response.status_code == 200
    assert "api" not in response.get_json()


def test_unknown_version_falls_back_to_default(api_client):
    response = api_client.get(
        "/api/version", headers={"X-OctoPrint-Api-Version": "1.0.0"}
    )

    assert response.status_code == 200
    assert response.get_json()["api"] == "0.1"


def test_unknown_route_error_envelope(api_client):
    response = api_client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.content_type.startswith("application/json")
    assert set(response.get_json()) == {"error"}
    assert response.get_json()["error"]


def test_method_not_allowed_error_envelope(api_client):
    response = api_client.delete("/api/version")

    assert response.status_code == 405
    assert set(response.get_json()) == {"error"}


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/api/files/local/ghost.gcode", 404),
        ("POST", "/api/job", 409),
        ("GET", "/api/connection", 200),
    ],
)
def test_error_and_success_envelopes(api_client, method, path, status):
    response = api_client.request(method, path, user="admin")

    assert response.status_code == status
    payload = response.get_json()
    if status >= 400:
        assert set(payload) == {"error"}
        assert payload["error"]
    else:
        assert "error" not in payload


def test_permission_denied_error_envelope(api_client):
    response = api_client.get("/api/settings", user="limited")

    assert response.status_code == 403
    assert set(response.get_json()) == {"error"}
