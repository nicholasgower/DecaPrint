"""Tests for the ``slice`` file command.

Slicing itself is a plugin; the route is what is under test, so the slicing
manager and the file manager's ``slice`` call are stubbed. That keeps the tests
to the command's validation, destination handling and response shape.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest

STL = b"solid model\nendsolid model\n"


class FakeSlicer:
    def is_slicer_configured(self):
        return True

    def get_slicer_properties(self):
        return {
            "type": "demo",
            "name": "Demo",
            "same_device": True,
            "source_file_types": ["model"],
            "destination_extensions": ["gco"],
        }


@pytest.fixture
def slice_env(api_client, monkeypatch):
    """A registered slicer, a model on disk and a recorded slice call."""
    manager = api_client.application.file_manager
    slicer = FakeSlicer()
    api_client.application.slicing_manager._slicers["demo"] = slicer

    uploads = Path(api_client.application.settings.getBaseFolder("uploads"))
    (uploads / "model.stl").write_bytes(STL)
    storage = manager._storage("local")
    storage._filelist_cache.clear()
    storage._metadata_cache.clear()

    def valid_file_type(name, type=None):
        if type is not None:
            return True
        return name.lower().endswith((".gcode", ".gco", ".stl"))

    monkeypatch.setattr("octoprint.filemanager.valid_file_type", valid_file_type)
    slice_call = mock.Mock()
    monkeypatch.setattr(manager, "slice", slice_call)
    try:
        yield slice_call
    finally:
        api_client.application.slicing_manager._slicers.pop("demo", None)


def _slice(api_client, payload, name="model.stl"):
    return api_client.post_json(f"/api/files/local/{name}", payload)


def test_slice_uses_the_default_destination(api_client, slice_env):
    response = _slice(api_client, {"command": "slice", "slicer": "demo"})

    assert response.status_code == 202
    payload = response.get_json()
    assert payload["name"] == "model.gco"
    assert payload["path"] == "model.gco"
    assert payload["origin"] == "local"
    assert payload["refs"]["resource"].endswith("/api/files/local/model.gco")
    assert payload["refs"]["download"].endswith("/downloads/files/local/model.gco")
    assert response.headers["Location"] == payload["refs"]["resource"]

    slice_env.assert_called_once()
    args = slice_env.call_args.args
    assert args[0] == "demo"
    assert args[1] == "local"
    assert args[2] == ""
    assert args[4] == "model.gco"


@pytest.mark.parametrize("key", ["destination", "gcode"])
def test_slice_accepts_both_destination_keys(api_client, slice_env, key):
    response = _slice(
        api_client, {"command": "slice", "slicer": "demo", key: "custom.gcode"}
    )

    assert response.status_code == 202
    assert response.get_json()["path"] == "custom.gcode"
    assert slice_env.call_args.args[4] == "custom.gcode"


def test_slice_into_an_explicit_folder(api_client, slice_env):
    folder = api_client.post("/api/files/local", data={"foldername": "sliced"})
    assert folder.status_code == 201

    response = _slice(
        api_client,
        {"command": "slice", "slicer": "demo", "path": "sliced"},
    )

    assert response.status_code == 202
    assert response.get_json()["path"] == "sliced/model.gco"


def test_slice_rejects_an_unknown_slicer(api_client, slice_env):
    response = _slice(api_client, {"command": "slice", "slicer": "ghost"})

    assert response.status_code == 404
    slice_env.assert_not_called()


def test_slice_without_a_configured_slicer(api_client, slice_env, monkeypatch):
    api_client.application.slicing_manager._slicers.pop("demo", None)

    response = _slice(api_client, {"command": "slice"})

    assert response.status_code == 415
    assert "no slicer available" in response.get_json()["error"]


def test_slice_a_missing_file(api_client, slice_env):
    response = _slice(api_client, {"command": "slice", "slicer": "demo"}, "ghost.stl")

    assert response.status_code == 404


def test_slice_refuses_a_wrong_source_type(api_client, slice_env, monkeypatch):
    monkeypatch.setattr(
        "octoprint.filemanager.valid_file_type", lambda name, type=None: False
    )

    response = _slice(api_client, {"command": "slice", "slicer": "demo"})

    assert response.status_code == 415
    assert "not a model file" in response.get_json()["error"]


def test_slice_while_printing_into_the_current_file(api_client, slice_env, connected):
    assert (
        api_client.upload("model.gcode", b"G28\nM84\n", print="true").status_code == 201
    )

    response = _slice(
        api_client,
        {"command": "slice", "slicer": "demo", "destination": "model.gcode"},
    )

    assert response.status_code == 409
    assert "currently being printed" in response.get_json()["error"]


def test_slice_with_print_while_disconnected(api_client, slice_env):
    response = _slice(api_client, {"command": "slice", "slicer": "demo", "print": True})

    assert response.status_code == 409
    assert "not operational" in response.get_json()["error"]


def test_slice_passes_profiles_position_and_overrides(api_client, slice_env):
    response = _slice(
        api_client,
        {
            "command": "slice",
            "slicer": "demo",
            "profile": "draft",
            "printerProfile": "_default",
            "position": {"x": 1, "y": 2},
            "profile.fill": 20,
        },
    )

    assert response.status_code == 202
    kwargs = slice_env.call_args.kwargs
    assert kwargs["profile"] == "draft"
    assert kwargs["printer_profile_id"] == "_default"
    assert kwargs["position"] == {"x": 1, "y": 2}
    assert kwargs["overrides"] == {"fill": 20}


def _slice_with_incomplete_result(api_client, slice_env, payload):
    def run(*args, **kwargs):
        uploads = Path(api_client.application.settings.getBaseFolder("uploads"))
        produced = uploads / kwargs.get("dest_path", "model.gco")
        produced.write_bytes(b"G28\nG1 X0 Y0\n")
        api_client.application.file_manager._storage("local")._filelist_cache.clear()
        callback = kwargs["callback"]
        callback(*kwargs["callback_args"])

    slice_env.side_effect = run
    return _slice(api_client, payload)


def test_slice_print_does_not_start_an_incomplete_result(
    api_client, slice_env, connected
):
    response = _slice_with_incomplete_result(
        api_client,
        slice_env,
        {"command": "slice", "slicer": "demo", "print": True},
    )

    assert response.status_code == 202
    assert connected.started == 0
    assert not api_client.application.printer.is_printing()
    job = api_client.application.printer.get_current_job()
    assert job["file"]["path"] == "model.gco"
    assert job["validation"] == {"state": "incomplete", "markers": []}


def test_slice_print_can_force_an_incomplete_result(api_client, slice_env, connected):
    response = _slice_with_incomplete_result(
        api_client,
        slice_env,
        {"command": "slice", "slicer": "demo", "print": True, "force": True},
    )

    assert response.status_code == 202
    assert connected.started == 1
    assert api_client.application.printer.is_printing()


def test_slice_after_a_slicing_callback_selects_the_result(api_client, slice_env):
    """The callback is what selects/prints the produced file."""

    def run(*args, **kwargs):
        uploads = Path(api_client.application.settings.getBaseFolder("uploads"))
        produced = uploads / args[4] if len(args) > 4 else None
        if produced is None:
            produced = uploads / kwargs.get("dest_path", "model.gco")
        produced.write_bytes(b"G28\n")
        api_client.application.file_manager._storage("local")._filelist_cache.clear()
        callback = kwargs["callback"]
        callback(*kwargs["callback_args"])

    slice_env.side_effect = run
    connected = api_client.application.printer
    connected.connect(connector="fake", parameters={})

    response = _slice(api_client, {"command": "slice", "slicer": "demo", "select": True})

    assert response.status_code == 202
    assert api_client.application.printer.get_current_job()["file"]["path"] == (
        "model.gco"
    )
