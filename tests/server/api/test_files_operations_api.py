"""File manager operations through the REST API.

These cover the commands the plain files tests do not: folder copy and move
with their metadata sidecars, conflicts and overwrite, the analyse and
thumbnail refresh commands, the upload metadata fields and what happens to a
selected job when its file moves or disappears underneath it.
"""

from __future__ import annotations

import json
from pathlib import Path

from octoprint.printer import INCOMPLETE_GCODE_FILE_MESSAGE

GCODE = b"G28\nM104 S200\nM84\n"
GCODE_2 = b"G28\nM104 S210\nM84\n"
INCOMPLETE_GCODE = b"G28\nM104 S200\nG1 X0 Y0\n"
BOX_STL = b"solid box\nendsolid box\n"


def _uploads(api_client):
    return Path(api_client.application.settings.getBaseFolder("uploads"))


def _names(api_client, path="/api/files"):
    response = api_client.get(path)
    assert response.status_code == 200
    return {entry["name"] for entry in response.get_json()["files"]}


def _create_folder(api_client, name, path=None):
    data = {"foldername": name}
    if path is not None:
        data["path"] = path
    response = api_client.post("/api/files/local", data=data)
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def _command(api_client, path, **payload):
    return api_client.post_json(f"/api/files/local/{path}", payload)


# ~~ analyse and thumbnails


def test_analyse_runs_and_reports_a_missing_file(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(api_client, "cube.gcode", command="analyse")
    assert response.status_code == 204

    response = _command(api_client, "missing.gcode", command="analyse")
    assert response.status_code == 404


def test_analyse_with_an_unknown_printer_profile(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(
        api_client,
        "cube.gcode",
        command="analyse",
        printerProfile="ghost",
    )

    assert response.status_code == 204


def test_refresh_thumbnails_on_file_and_folder(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201

    response = _command(
        api_client, "prints/cube.gcode", command="refresh_thumbnails", force=True
    )
    assert response.status_code == 204

    response = _command(
        api_client,
        "prints",
        command="refresh_thumbnails",
        recursive=True,
        force=True,
    )
    assert response.status_code == 204


def test_refresh_thumbnails_missing_path(api_client):
    response = _command(api_client, "ghost.gcode", command="refresh_thumbnails")

    assert response.status_code == 404


# ~~ folder copy and move


def test_copy_folder_copies_children_and_metadata(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201
    _create_folder(api_client, "backup")

    response = _command(api_client, "prints", command="copy", destination="backup/prints")

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["path"] == "backup/prints"
    assert payload["name"] == "prints"
    assert payload["origin"] == "local"
    assert payload["refs"]["resource"].endswith("/api/files/local/backup/prints")

    assert (_uploads(api_client) / "backup" / "prints" / "cube.gcode").read_bytes() == (
        GCODE
    )
    # the metadata sidecar of the file travels with the folder
    metadata = json.loads(
        (_uploads(api_client) / "backup" / "prints" / ".metadata.json").read_text()
    )
    assert metadata["cube.gcode"]["user"] == "admin"


def test_copy_folder_into_an_existing_folder_nests_it(api_client):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "backup")
    _create_folder(api_client, "backup", path="backup")
    _create_folder(api_client, "prints", path="backup")

    response = _command(api_client, "prints", command="copy", destination="backup/prints")

    # an existing destination folder is a container, see #5393
    assert response.status_code == 201
    assert response.get_json()["path"] == "backup/prints/prints"
    assert (_uploads(api_client) / "backup" / "prints" / "prints").is_dir()


def test_copy_folder_into_itself_nests_a_copy(api_client):
    _create_folder(api_client, "prints")

    response = _command(api_client, "prints", command="copy", destination="prints")

    assert response.status_code == 201
    assert response.get_json()["path"] == "prints/prints"
    assert (_uploads(api_client) / "prints" / "prints").is_dir()


def test_copy_folder_to_a_missing_parent_is_refused(api_client):
    _create_folder(api_client, "prints")

    response = _command(api_client, "prints", command="copy", destination="ghost/x")

    assert response.status_code == 400
    assert "Destination is invalid" in response.get_json()["error"]


def test_move_folder_moves_children(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201
    _create_folder(api_client, "archive")

    response = _command(
        api_client, "prints", command="move", destination="archive/prints"
    )

    assert response.status_code == 201
    assert response.get_json()["path"] == "archive/prints"
    listed = api_client.get("/api/files/local?recursive=true").get_json()["files"]
    archive = next(entry for entry in listed if entry["name"] == "archive")
    prints = next(entry for entry in archive["children"] if entry["name"] == "prints")
    assert [child["name"] for child in prints["children"]] == ["cube.gcode"]
    assert (_uploads(api_client) / "archive" / "prints" / "cube.gcode").exists()
    assert not (_uploads(api_client) / "prints").exists()


# ~~ move and delete under a selected job


def test_move_of_the_selected_file_deselects_it(api_client, connected):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    selected = _command(api_client, "cube.gcode", command="select")
    assert selected.status_code == 204
    assert api_client.application.printer.get_current_job()["file"]["path"] == (
        "cube.gcode"
    )

    response = _command(api_client, "cube.gcode", command="move", destination="new.gcode")

    assert response.status_code == 201
    assert api_client.application.printer.get_current_job()["file"]["path"] is None


def test_move_of_a_printing_file_is_refused(api_client, connected):
    upload = api_client.upload("cube.gcode", GCODE, print="true")
    assert upload.status_code == 201
    assert api_client.application.printer.is_printing()

    response = _command(api_client, "cube.gcode", command="move", destination="new.gcode")

    assert response.status_code == 409
    assert "currently in use" in response.get_json()["error"]
    assert _names(api_client) == {"cube.gcode"}


def test_delete_of_the_selected_file_deselects_it(api_client, connected):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    assert _command(api_client, "cube.gcode", command="select").status_code == 204

    response = api_client.delete("/api/files/local/cube.gcode")

    assert response.status_code == 204
    assert api_client.application.printer.get_current_job()["file"]["path"] is None


def test_delete_of_a_printing_file_is_refused(api_client, connected):
    assert api_client.upload("cube.gcode", GCODE, print="true").status_code == 201

    response = api_client.delete("/api/files/local/cube.gcode")

    assert response.status_code == 409
    assert "currently in use" in response.get_json()["error"]
    assert (_uploads(api_client) / "cube.gcode").exists()


# ~~ overwrite


def test_move_with_allow_overwrite_replaces_the_target(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    assert api_client.upload("other.gcode", GCODE_2).status_code == 201

    response = _command(
        api_client,
        "cube.gcode",
        command="move",
        destination="other.gcode",
        allow_overwrite=True,
    )

    assert response.status_code == 201
    assert (_uploads(api_client) / "other.gcode").read_bytes() == GCODE
    assert _names(api_client) == {"other.gcode"}


# ~~ select preconditions


def test_select_refuses_a_model_file(api_client, connected, tmp_path):
    # The fixture has no slicer plugin, so an .stl upload would be rejected as an
    # unknown type before it reaches the select command. Put the file on disk so
    # the command sees a known path that is not machinecode.
    target = _uploads(api_client) / "box.stl"
    target.write_bytes(BOX_STL)
    api_client.application.file_manager._storage("local")._filelist_cache.clear()
    api_client.application.file_manager._storage("local")._metadata_cache.clear()

    response = _command(api_client, "box.stl", command="select")

    assert response.status_code == 415
    assert "not a machinecode file" in response.get_json()["error"]


def test_select_and_print_refuses_an_incomplete_file(api_client, connected):
    assert api_client.upload("cut.gcode", INCOMPLETE_GCODE).status_code == 201

    response = _command(api_client, "cut.gcode", command="select", print=True)

    assert response.status_code == 409
    payload = response.get_json()
    assert payload["error"] == INCOMPLETE_GCODE_FILE_MESSAGE
    assert payload["validation"] == {"state": "incomplete", "markers": []}
    assert connected.started == 0
    assert not api_client.application.printer.is_printing()
    assert api_client.application.printer.get_current_job()["file"]["path"] is None


def test_select_and_print_can_force_an_incomplete_file(api_client, connected):
    assert api_client.upload("cut.gcode", INCOMPLETE_GCODE).status_code == 201

    response = _command(api_client, "cut.gcode", command="select", print=True, force=True)

    assert response.status_code == 204
    assert connected.started == 1
    assert api_client.application.printer.is_printing()


def test_select_and_print_force_must_be_a_boolean(api_client, connected):
    assert api_client.upload("cut.gcode", INCOMPLETE_GCODE).status_code == 201

    response = _command(
        api_client, "cut.gcode", command="select", print=True, force="true"
    )

    assert response.status_code == 409
    assert response.get_json()["error"] == INCOMPLETE_GCODE_FILE_MESSAGE
    assert connected.started == 0


def test_upload_with_print_does_not_start_an_incomplete_file(api_client, connected):
    response = api_client.upload("cut.gcode", INCOMPLETE_GCODE, print="true")

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["effectivePrint"] is False
    assert payload["validation"] == {"state": "incomplete", "markers": []}
    assert connected.started == 0
    assert not api_client.application.printer.is_printing()
    job = api_client.application.printer.get_current_job()
    assert job["file"]["path"] == "cut.gcode"
    assert job["validation"] == {"state": "incomplete", "markers": []}


def test_upload_with_print_can_force_an_incomplete_file(api_client, connected):
    response = api_client.upload(
        "cut.gcode", INCOMPLETE_GCODE, print="true", force="true"
    )

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["effectivePrint"] is True
    assert payload["validation"] == {"state": "incomplete", "markers": []}
    assert connected.started == 1
    assert api_client.application.printer.is_printing()


def test_select_while_printing_is_allowed(api_client, connected):
    """``is_ready`` only means operational, so selecting another file while a
    print runs is accepted; the job is replaced."""
    assert api_client.upload("cube.gcode", GCODE, print="true").status_code == 201
    assert api_client.upload("other.gcode", GCODE_2).status_code == 201

    response = _command(api_client, "other.gcode", command="select")

    assert response.status_code == 204
    assert api_client.application.printer.get_current_job()["file"]["path"] == (
        "other.gcode"
    )


def test_select_with_print_while_disconnected_is_refused(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(api_client, "cube.gcode", command="select", print=True)

    assert response.status_code == 409
    # the message says "already printing" although the printer is merely
    # disconnected; the refusal itself is the documented one
    assert "cannot select a new file" in response.get_json()["error"]


def test_unselect_a_different_file_is_refused(api_client, connected):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    assert api_client.upload("other.gcode", GCODE_2).status_code == 201
    assert _command(api_client, "cube.gcode", command="select").status_code == 204

    response = _command(api_client, "other.gcode", command="unselect")

    assert response.status_code == 400
    assert "currently selected file" in response.get_data(as_text=True)


# ~~ upload metadata and folder creation


def test_upload_with_userdata_stores_it(api_client):
    response = api_client.upload(
        "cube.gcode", GCODE, userdata=json.dumps({"note": "hello"})
    )

    assert response.status_code == 201
    # the response schema does not echo userdata; it is in the metadata
    metadata = api_client.get("/api/files/local/cube.gcode").get_json()
    assert metadata["userdata"] == {"note": "hello"}


def test_upload_with_invalid_userdata_is_rejected(api_client):
    response = api_client.upload("cube.gcode", GCODE, userdata="{not json")

    assert response.status_code == 400
    assert "invalid JSON" in response.get_json()["error"]


def test_upload_with_invalid_metadata_is_rejected(api_client):
    response = api_client.upload(
        "cube.gcode", GCODE, userdata=json.dumps({"bad": float("nan")})
    )

    assert response.status_code == 400
    assert "invalid additional metadata" in response.get_json()["error"]


def test_upload_over_a_printing_file_is_refused(api_client, connected):
    assert api_client.upload("cube.gcode", GCODE, print="true").status_code == 201

    response = api_client.upload("cube.gcode", GCODE_2)

    assert response.status_code == 409
    assert "currently being printed" in response.get_json()["error"]


def test_create_folder_with_explicit_path(api_client):
    _create_folder(api_client, "parent")
    payload = _create_folder(api_client, "child", path="parent")

    assert payload["folder"]["path"] == "parent/child"
    assert (_uploads(api_client) / "parent" / "child").is_dir()


def test_create_folder_on_an_unknown_storage(api_client):
    response = api_client.post("/api/files/ghost", data={"foldername": "prints"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "target is invalid"


def test_folder_creation_for_api_2(api_client, v2):
    response = api_client.post(
        "/api/files/local", data={"foldername": "prints"}, headers=v2
    )

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["folder"]["name"] == "prints"
    assert "files" not in payload
    assert payload["done"] is True


# ~~ API version negotiation on the mutation routes


def test_upload_with_an_unknown_api_version_uses_the_legacy_shape(api_client):
    response = api_client.upload(
        "cube.gcode", GCODE, headers={"X-OctoPrint-Api-Version": "1.0.0"}
    )

    assert response.status_code == 201
    assert set(response.get_json()) >= {"files", "done"}


def test_list_with_an_invalid_api_version_falls_back_to_legacy(api_client):
    response = api_client.get(
        "/api/files", headers={"X-OctoPrint-Api-Version": "not-a-version"}
    )

    # api_versioned catches the parse error and keeps the default handler
    assert response.status_code == 200
    assert "files" in response.get_json()


def test_upload_with_an_invalid_api_version(api_client):
    response = api_client.upload(
        "cube.gcode", GCODE, headers={"X-OctoPrint-Api-Version": "not-a-version"}
    )

    assert response.status_code == 400
    assert set(response.get_json()) == {"error"}
