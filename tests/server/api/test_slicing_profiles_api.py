"""Tests for the slicing profile API.

Slicers are plugins, and the fixture has no plugin manager, so the tests put a
slicer implementation straight into the slicing manager. The profile store is
the real one in the temporary basedir, so save, patch and delete operate on the
real files.
"""

from __future__ import annotations

import pytest

from octoprint.slicing import CouldNotDeleteProfile

SLICER = "demo"


class FakeSlicer:
    def __init__(self, configured=True):
        self._configured = configured
        self._profiles = {}

    def is_slicer_configured(self):
        return self._configured

    def get_slicer_properties(self):
        return {
            "type": "demo",
            "name": "Demo Slicer",
            "same_device": True,
            "source_file_types": ["model"],
            "destination_extensions": ["gco"],
        }

    def get_slicer_default_profile(self):
        from octoprint.slicing import SlicingProfile

        return SlicingProfile(SLICER, "default", {})

    def save_slicer_profile(self, path, profile, allow_overwrite=True, overrides=None):
        import copy
        import os

        if os.path.exists(path) and not allow_overwrite:
            raise OSError("already exists")
        stored = copy.copy(profile)
        stored.data = dict(profile.data)
        if overrides:
            stored.data.update(overrides)
        self._profiles[path] = stored
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{}\n")

    def get_slicer_profile(self, path):
        import os

        if path in self._profiles:
            return self._profiles[path]

        from octoprint.slicing import SlicingProfile

        name = os.path.basename(path)[: -len(".profile")]
        return SlicingProfile(SLICER, name, {})

    def get_slicer_profiles(self, profile_path):
        import os

        result = {}
        for entry in os.scandir(profile_path):
            if entry.name.endswith(".profile"):
                result[entry.name[: -len(".profile")]] = self.get_slicer_profile(
                    entry.path
                )
        return result

    def get_slicer_profiles_lastmodified(self, profile_path):
        import os

        paths = [profile_path] + [
            entry.path
            for entry in os.scandir(profile_path)
            if entry.name.endswith(".profile")
        ]
        return max(os.stat(path).st_mtime for path in paths if os.path.exists(path))


@pytest.fixture
def slicer(api_client):
    import shutil

    manager = api_client.application.slicing_manager
    settings = api_client.application.settings
    previous_defaults = settings.get(["slicing", "defaultProfiles"])
    instance = FakeSlicer()
    manager._slicers[SLICER] = instance
    path = manager.get_slicer_profile_path(SLICER)
    shutil.rmtree(path, ignore_errors=True)
    try:
        yield instance
    finally:
        manager._slicers.pop(SLICER, None)
        settings.set(["slicing", "defaultProfiles"], previous_defaults)


@pytest.fixture
def unconfigured_slicer(api_client):
    import shutil

    manager = api_client.application.slicing_manager
    instance = FakeSlicer(configured=False)
    manager._slicers[SLICER] = instance
    path = manager.get_slicer_profile_path(SLICER)
    shutil.rmtree(path, ignore_errors=True)
    try:
        yield instance
    finally:
        manager._slicers.pop(SLICER, None)


def _profiles(api_client, path=f"/api/slicing/{SLICER}/profiles", **kwargs):
    response = api_client.get(path, **kwargs)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def test_list_slicers(api_client, slicer, monkeypatch):
    monkeypatch.setattr("octoprint.filemanager.get_extensions", lambda source: {"stl"})
    response = api_client.get("/api/slicing")

    assert response.status_code == 200
    payload = response.get_json()
    assert set(payload) == {SLICER}
    entry = payload[SLICER]
    assert entry["key"] == SLICER
    assert entry["displayName"] == "Demo Slicer"
    assert entry["sameDevice"] is True
    assert entry["configured"] is True
    assert entry["extensions"]["destination"] == ["gco"]
    assert entry["extensions"]["source"] == ["stl"]
    assert entry["profiles"] == {}


def test_list_configured_slicers_skips_unconfigured(
    api_client, unconfigured_slicer, monkeypatch
):
    monkeypatch.setattr("octoprint.filemanager.get_extensions", lambda source: {"stl"})
    payload = api_client.get("/api/slicing?configured=true").get_json()

    assert payload == {}

    all_payload = api_client.get("/api/slicing").get_json()
    assert all_payload[SLICER]["configured"] is False


def test_list_profiles_of_an_unknown_slicer(api_client):
    response = api_client.get("/api/slicing/ghost/profiles")

    assert response.status_code == 404


def test_list_profiles_requires_configured_when_asked(api_client, unconfigured_slicer):
    response = api_client.get(
        f"/api/slicing/{SLICER}/profiles", query_string={"configured": "true"}
    )

    assert response.status_code == 404


def test_create_and_read_a_profile(api_client, slicer):
    response = api_client.request(
        "PUT",
        f"/api/slicing/{SLICER}/profiles/draft",
        json={
            "data": {"layerHeight": 0.2},
            "displayName": "Draft",
            "description": "fast",
        },
    )

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["key"] == "draft"
    assert payload["displayName"] == "Draft"
    assert payload["description"] == "fast"
    assert payload["default"] is True  # the first profile of a slicer is default
    assert response.headers["Location"] == payload["resource"]

    detail = api_client.get(f"/api/slicing/{SLICER}/profiles/draft").get_json()
    assert detail["data"] == {"layerHeight": 0.2}

    assert set(_profiles(api_client)) == {"draft"}


def test_read_a_missing_profile(api_client, slicer):
    response = api_client.get(f"/api/slicing/{SLICER}/profiles/ghost")

    assert response.status_code == 404


def test_read_a_profile_of_an_unknown_slicer(api_client):
    response = api_client.get("/api/slicing/ghost/profiles/draft")

    assert response.status_code == 404


def test_patch_merges_and_sets_default(api_client, slicer):
    assert (
        api_client.request(
            "PUT",
            f"/api/slicing/{SLICER}/profiles/draft",
            json={"data": {"layerHeight": 0.2, "fill": 20}},
        ).status_code
        == 201
    )

    response = api_client.request(
        "PATCH",
        f"/api/slicing/{SLICER}/profiles/draft",
        json={"data": {"fill": 50}, "default": True, "displayName": "Draft"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["default"] is True
    assert payload["displayName"] == "Draft"

    settings = api_client.application.settings
    assert settings.get(["slicing", "defaultProfiles"])[SLICER] == "draft"


def test_patch_a_missing_profile(api_client, slicer):
    response = api_client.request(
        "PATCH",
        f"/api/slicing/{SLICER}/profiles/ghost",
        json={"data": {"fill": 50}},
    )

    assert response.status_code == 404


def test_delete_a_profile(api_client, slicer):
    assert (
        api_client.request(
            "PUT", f"/api/slicing/{SLICER}/profiles/draft", json={"data": {}}
        ).status_code
        == 201
    )

    response = api_client.delete(f"/api/slicing/{SLICER}/profiles/draft")

    assert response.status_code == 204
    assert _profiles(api_client) == {}


def test_delete_an_unknown_slicer(api_client):
    response = api_client.delete("/api/slicing/ghost/profiles/draft")

    assert response.status_code == 404


def test_delete_failure_is_reported(api_client, slicer, monkeypatch):
    manager = api_client.application.slicing_manager

    def fail(*args, **kwargs):
        raise CouldNotDeleteProfile("demo", "draft", cause=OSError("locked"))

    monkeypatch.setattr(manager, "delete_profile", fail)

    response = api_client.delete(f"/api/slicing/{SLICER}/profiles/draft")

    assert response.status_code == 500
    assert "locked" in response.get_json()["error"]


def test_create_profile_for_an_unknown_slicer(api_client):
    response = api_client.request(
        "PUT", "/api/slicing/ghost/profiles/draft", json={"data": {}}
    )

    assert response.status_code == 404
    assert response.get_json()["error"] == "Unknown slicer"
