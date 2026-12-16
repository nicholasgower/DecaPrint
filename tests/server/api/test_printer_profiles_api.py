"""Tests for ``/api/printerprofiles``."""

from __future__ import annotations

import pytest


@pytest.fixture
def temp_profile(api_client):
    created = []

    def make(identifier, **attributes):
        profile = {"id": identifier, "name": identifier.title()}
        profile.update(attributes)

        response = api_client.post_json("/api/printerprofiles", {"profile": profile})
        assert response.status_code == 200, response.get_json()
        created.append(identifier)
        return response.get_json()["profile"]

    yield make

    for identifier in created:
        api_client.delete(f"/api/printerprofiles/{identifier}")


def test_list_profiles(api_client):
    response = api_client.get("/api/printerprofiles")

    assert response.status_code == 200
    profiles = response.get_json()["profiles"]
    assert "_default" in profiles
    default = profiles["_default"]
    assert default["id"] == "_default"
    assert default["name"] == "Default"
    assert default["default"] is True
    assert default["current"] is True
    assert default["resource"].endswith("/api/printerprofiles/_default")


def test_get_profile(api_client):
    response = api_client.get("/api/printerprofiles/_default")

    assert response.status_code == 200
    profile = response.get_json()
    assert profile["id"] == "_default"
    assert profile["volume"]["width"] > 0
    assert profile["extruder"]["count"] == 1
    assert profile["scripts"] == {"gcode": {"afterPrinterConnected": None}}


def test_profile_script_override_roundtrips(api_client, temp_profile):
    script = "M117 {{ printer_profile.name }}\nG28\n"
    created = temp_profile(
        "scripted-profile",
        scripts={"gcode": {"afterPrinterConnected": script}},
    )
    assert created["scripts"]["gcode"]["afterPrinterConnected"] == script

    response = api_client.get("/api/printerprofiles/scripted-profile")
    assert response.status_code == 200
    assert response.get_json()["scripts"]["gcode"]["afterPrinterConnected"] == script

    updated_script = "M117 updated\n"
    response = api_client.patch(
        "/api/printerprofiles/scripted-profile",
        json={
            "profile": {"scripts": {"gcode": {"afterPrinterConnected": updated_script}}}
        },
    )
    assert response.status_code == 200
    assert (
        response.get_json()["profile"]["scripts"]["gcode"]["afterPrinterConnected"]
        == updated_script
    )

    response = api_client.patch(
        "/api/printerprofiles/scripted-profile",
        json={"profile": {"scripts": {"gcode": {"afterPrinterConnected": None}}}},
    )
    assert response.status_code == 200
    assert response.get_json()["profile"]["scripts"] == {
        "gcode": {"afterPrinterConnected": None}
    }


def test_profile_script_override_rejects_non_string(api_client, temp_profile):
    created = temp_profile(
        "bad-script-profile",
        scripts={"gcode": {"afterPrinterConnected": ["M117 nope"]}},
    )
    assert created["scripts"] == {"gcode": {"afterPrinterConnected": None}}


def test_get_unknown_profile(api_client):
    response = api_client.get("/api/printerprofiles/ghost")

    assert response.status_code == 404


def test_add_patch_and_delete_profile(api_client, temp_profile):
    created = temp_profile("test-profile")
    assert created["id"] == "test-profile"
    assert created["default"] is False
    assert created["current"] is False

    response = api_client.get("/api/printerprofiles/test-profile")
    assert response.status_code == 200
    assert response.get_json()["name"] == "Test-Profile"

    response = api_client.patch(
        "/api/printerprofiles/test-profile", json={"profile": {"name": "Renamed"}}
    )
    assert response.status_code == 200
    assert response.get_json()["profile"]["name"] == "Renamed"

    response = api_client.delete("/api/printerprofiles/test-profile")
    assert response.status_code == 204
    assert api_client.get("/api/printerprofiles/test-profile").status_code == 404


def test_add_profile_validation(api_client):
    response = api_client.post_json("/api/printerprofiles", {})
    assert response.status_code == 400
    assert response.get_json()["error"] == "profile is missing"

    response = api_client.post_json(
        "/api/printerprofiles", {"profile": {"name": "No id"}}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "profile.id is missing"

    response = api_client.post_json(
        "/api/printerprofiles", {"profile": {"id": "no-name"}}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "profile.name is missing"


def test_add_profile_rejects_malformed_extruder_offsets(api_client):
    response = api_client.post_json(
        "/api/printerprofiles",
        {
            "profile": {
                "id": "bad-offsets",
                "name": "Bad Offsets",
                "extruder": {"offsets": [5]},
            }
        },
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "profile is invalid"
    assert api_client.get("/api/printerprofiles/bad-offsets").status_code == 404


def test_add_duplicate_profile(api_client, temp_profile):
    temp_profile("duplicate")

    response = api_client.post_json(
        "/api/printerprofiles",
        {"profile": {"id": "duplicate", "name": "Duplicate"}},
    )

    assert response.status_code == 400
    assert "overwriting" in response.get_json()["error"]


def test_cannot_delete_default_profile(api_client):
    response = api_client.delete("/api/printerprofiles/_default")

    assert response.status_code == 409
    assert "profile" in response.get_json()["error"]


def test_patch_unknown_profile(api_client):
    response = api_client.patch(
        "/api/printerprofiles/ghost", json={"profile": {"name": "Ghost"}}
    )

    assert response.status_code == 404


def test_delete_unknown_profile(api_client):
    response = api_client.delete("/api/printerprofiles/ghost")

    assert response.status_code == 404


def test_profiles_support_revalidation(api_client):
    response = api_client.get("/api/printerprofiles")
    assert response.status_code == 200

    etag = response.headers["ETag"]
    response = api_client.get("/api/printerprofiles", headers={"If-None-Match": etag})

    assert response.status_code == 304


def test_profiles_require_connection_permission(api_client):
    response = api_client.get("/api/printerprofiles", user="limited")

    assert response.status_code == 403


def test_profile_writes_require_settings_permission(api_client):
    response = api_client.post_json(
        "/api/printerprofiles",
        {"profile": {"id": "test", "name": "Test"}},
        user="limited",
    )

    assert response.status_code == 403
