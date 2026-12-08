"""Tests for ``/api/slicing``.

No slicer plugin is loaded, so the app has no registered slicers. That makes the
"unknown slicer" branches reachable and keeps the profiles listing empty, which
is what these tests pin down.
"""

from __future__ import annotations


def test_list_slicers(api_client):
    response = api_client.get("/api/slicing")

    assert response.status_code == 200
    assert response.get_json() == {}


def test_list_configured_slicers(api_client):
    response = api_client.get("/api/slicing?configured=true")

    assert response.status_code == 200
    assert response.get_json() == {}


def test_unknown_slicer_profiles(api_client):
    response = api_client.get("/api/slicing/cura/profiles")

    assert response.status_code == 404


def test_unknown_slicer_profile(api_client):
    response = api_client.get("/api/slicing/cura/profiles/profile")

    assert response.status_code == 404


def test_save_unknown_slicer_profile(api_client):
    response = api_client.put("/api/slicing/cura/profiles/profile", json={"data": {}})

    assert response.status_code == 404


def test_patch_unknown_slicer_profile(api_client):
    response = api_client.patch("/api/slicing/cura/profiles/profile", json={"data": {}})

    assert response.status_code == 404


def test_delete_unknown_slicer_profile(api_client):
    response = api_client.delete("/api/slicing/cura/profiles/profile")

    assert response.status_code == 404


def test_slicing_requires_slice_permission(api_client):
    response = api_client.get("/api/slicing", user="limited")

    assert response.status_code == 403
