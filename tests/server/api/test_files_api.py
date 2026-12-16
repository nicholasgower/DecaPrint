"""Tests for ``/api/files``.

Uploads are sent the way the Tornado upload handler delivers them: the bytes go
to a temporary file and the ``file.name`` / ``file.path`` form fields point at
it. That is exactly what ``request.values`` contains in production, see
``tests/_fakes/app.py``.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import octoprint.server.api.files as files_api
from octoprint.filemanager.storage import StorageCapabilities
from octoprint.filemanager.storage.printer import PrinterFileStorage
from octoprint.printer import PrinterFile, PrinterFilesMixin

GCODE = b"G28\nM104 S200\nM84\n"


def _listing(api_client, path="/api/files", **kwargs):
    return _listing_response(api_client, path, **kwargs).get_json()


def _listing_response(api_client, path="/api/files", **kwargs):
    response = api_client.get(path, **kwargs)
    assert response.status_code == 200
    return response


def _names(payload):
    return {entry["name"] for entry in payload["files"]}


def test_list_empty(api_client):
    payload = _listing(api_client)

    assert payload["files"] == []
    assert payload["free"] > 0
    assert payload["total"] > 0


def test_peak_feedrate_conversion_carries_the_values():
    peak = files_api._to_peak_feedrate(
        {
            "x": 12000.0,
            "y": 3000.0,
            "z": 600.0,
            "e": 1800.0,
            "reference": {"x": 6000.0, "y": 6000.0, "z": 200.0},
            "movesAboveReference": 1,
        }
    )

    assert peak.x == 12000.0
    assert peak.y == 3000.0
    assert peak.z == 600.0
    assert peak.e == 1800.0
    assert peak.movesAboveReference == 1
    assert peak.reference.x == 6000.0
    assert peak.reference.z == 200.0


def test_peak_feedrate_conversion_tolerates_missing_data():
    # The analysis is metadata of a user-supplied file: a corrupt sidecar costs
    # the advisory, never the file listing.
    assert files_api._to_peak_feedrate(None) is None
    assert files_api._to_peak_feedrate({}) is None
    assert files_api._to_peak_feedrate({"x": 1, "y": 2}) is None
    assert files_api._to_peak_feedrate({"x": "nope", "y": 0, "z": 0, "e": 0}) is None
    assert files_api._to_peak_feedrate({"x": 1, "y": 2, "z": 3, "e": 4}).reference is None


def test_upload_creates_file(api_client):
    response = api_client.upload("cube.gcode", GCODE)

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["done"] is True
    assert payload["effectiveSelect"] is False
    assert payload["effectivePrint"] is False

    entry = payload["files"]["local"]
    assert entry["name"] == "cube.gcode"
    assert entry["path"] == "cube.gcode"
    assert entry["origin"] == "local"
    assert entry["refs"]["resource"].endswith("/api/files/local/cube.gcode")
    assert response.headers["Location"] == entry["refs"]["resource"]

    on_disk = Path(api_client.application.settings.getBaseFolder("uploads"))
    assert (on_disk / "cube.gcode").read_bytes() == GCODE

    listed = _listing(api_client)
    assert _names(listed) == {"cube.gcode"}
    assert listed["files"][0]["size"] == len(GCODE)
    assert listed["files"][0]["type"] == "machinecode"


def test_upload_response_for_api_2(api_client, v2):
    response = api_client.upload("cube.gcode", GCODE, headers=v2)

    assert response.status_code == 201
    payload = response.get_json()
    assert "file" in payload
    assert "files" not in payload
    assert payload["file"]["name"] == "cube.gcode"
    assert payload["effectiveSelect"] is False


def test_list_for_api_2(api_client, v2):
    api_client.upload("cube.gcode", GCODE)

    response = api_client.get("/api/files", headers=v2)
    assert response.status_code == 200

    payload = response.get_json()
    assert set(payload) == {"local"}
    storage = payload["local"]
    assert storage["key"] == "local"
    assert storage["name"] == "Local"
    assert storage["capabilities"]["write_file"] is True
    assert storage["usage"]["total"] > 0
    assert [entry["name"] for entry in storage["files"]] == ["cube.gcode"]


def test_create_and_delete_folder(api_client):
    response = api_client.post("/api/files/local", data={"foldername": "prints"})

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["folder"]["name"] == "prints"
    assert payload["folder"]["path"] == "prints"

    listed = _listing(api_client)
    assert _names(listed) == {"prints"}
    assert listed["files"][0]["children"] == []

    response = api_client.delete("/api/files/local/prints")
    assert response.status_code == 204
    assert _names(_listing(api_client)) == set()

    response = api_client.get("/api/files/local/prints")
    assert response.status_code == 404


def test_folder_name_that_looks_like_a_file_is_rejected(api_client):
    response = api_client.post("/api/files/local", data={"foldername": "evil.gcode"})

    assert response.status_code == 409
    assert "folder" in response.get_json()["error"]


def test_upload_without_file_or_folder(api_client):
    response = api_client.post_json("/api/files/local", {})

    assert response.status_code == 400
    assert "No file to upload" in response.get_json()["error"]


def test_upload_path_traversal_name_is_rejected(api_client):
    response = api_client.upload("../../evil.gcode", GCODE)

    assert response.status_code == 400
    assert "invalid file name" in response.get_json()["error"]

    # nothing may be written outside the uploads folder
    basedir = api_client.application.basedir
    assert not (basedir.parent / "evil.gcode").exists()
    assert not (basedir / "evil.gcode").exists()


def test_upload_no_overwrite(api_client):
    api_client.upload("cube.gcode", GCODE)

    response = api_client.upload("cube.gcode", GCODE, noOverwrite="true")

    assert response.status_code == 409
    assert "noOverwrite" in response.get_json()["error"]


def test_file_metadata(api_client):
    api_client.upload("cube.gcode", GCODE)

    response = api_client.get("/api/files/local/cube.gcode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["name"] == "cube.gcode"
    assert payload["path"] == "cube.gcode"
    assert payload["origin"] == "local"
    assert payload["size"] == len(GCODE)
    assert payload["type"] == "machinecode"
    assert payload["user"] == "admin"
    assert payload["refs"]["download"].endswith("/downloads/files/local/cube.gcode")


def test_file_metadata_missing(api_client):
    response = api_client.get("/api/files/local/missing.gcode")

    assert response.status_code == 404


def test_file_metadata_for_a_nested_file(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("cube.gcode", GCODE, path="prints")

    response = api_client.get("/api/files/local/prints/cube.gcode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["name"] == "cube.gcode"
    assert payload["path"] == "prints/cube.gcode"
    assert payload["origin"] == "local"


def test_folder_metadata_lists_immediate_children(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("cube.gcode", GCODE, path="prints")

    response = api_client.get("/api/files/local/prints")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["name"] == "prints"
    assert payload["type"] == "folder"
    assert [child["name"] for child in payload["children"]] == ["cube.gcode"]


def test_path_parameter_lists_a_subfolder(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("cube.gcode", GCODE, path="prints")
    api_client.upload("top.gcode", GCODE)

    payload = _listing(api_client, "/api/files/local?path=prints")

    assert _names(payload) == {"cube.gcode"}


def test_files_etag_is_scoped_to_the_subpath(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("cube.gcode", GCODE, path="prints")

    first = _listing_response(api_client, "/api/files/local?path=prints")
    etag = first.headers["ETag"]

    cached = api_client.get(
        "/api/files/local?path=prints", headers={"If-None-Match": etag}
    )
    assert cached.status_code == 304
    assert cached.headers["ETag"] == etag

    api_client.upload("other.gcode", GCODE, path="prints")
    second = _listing_response(api_client, "/api/files/local?path=prints")
    assert second.headers["ETag"] != etag


def test_file_metadata_does_not_build_the_folder_listing(api_client, monkeypatch):
    api_client.upload("cube.gcode", GCODE)

    def fail(*args, **kwargs):
        raise AssertionError("file details must not build the whole folder listing")

    monkeypatch.setattr(files_api, "_getFileList", fail)

    response = api_client.get("/api/files/local/cube.gcode")

    assert response.status_code == 200
    assert response.get_json()["name"] == "cube.gcode"


def test_select_and_unselect(api_client, connected):
    api_client.upload("cube.gcode", GCODE)

    response = api_client.post_json("/api/files/local/cube.gcode", {"command": "select"})
    assert response.status_code == 204

    job = api_client.application.printer.get_current_job()
    assert job["file"]["path"] == "cube.gcode"
    assert job["file"]["origin"] == "local"

    response = api_client.post_json("/api/files/local/current", {"command": "unselect"})
    assert response.status_code == 204
    assert api_client.application.printer.get_current_job()["file"]["path"] is None

    response = api_client.post_json("/api/files/local/current", {"command": "unselect"})
    assert response.status_code == 409


def test_select_missing_file_is_404(api_client, connected):
    response = api_client.post_json(
        "/api/files/local/missing.gcode", {"command": "select"}
    )

    assert response.status_code == 404


def test_copy_move_and_delete(api_client):
    api_client.upload("cube.gcode", GCODE)

    response = api_client.post_json(
        "/api/files/local/cube.gcode",
        {"command": "copy", "destination": "copy.gcode"},
    )
    assert response.status_code == 201
    assert response.get_json()["path"] == "copy.gcode"
    assert _names(_listing(api_client)) == {"cube.gcode", "copy.gcode"}

    response = api_client.post_json(
        "/api/files/local/copy.gcode",
        {"command": "move", "destination": "moved.gcode"},
    )
    assert response.status_code == 201
    assert response.get_json()["path"] == "moved.gcode"
    assert _names(_listing(api_client)) == {"cube.gcode", "moved.gcode"}

    response = api_client.delete("/api/files/local/moved.gcode")
    assert response.status_code == 204
    assert _names(_listing(api_client)) == {"cube.gcode"}

    response = api_client.get("/api/files/local/moved.gcode")
    assert response.status_code == 404


def test_copy_onto_existing_file_conflicts(api_client):
    api_client.upload("cube.gcode", GCODE)
    api_client.upload("other.gcode", GCODE)

    response = api_client.post_json(
        "/api/files/local/cube.gcode",
        {"command": "copy", "destination": "other.gcode"},
    )

    assert response.status_code == 409
    assert "already exist" in response.get_json()["error"]


def test_delete_folder_with_contained_file(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    upload = api_client.upload("cube.gcode", GCODE, path="prints")
    assert upload.status_code == 201

    response = api_client.delete("/api/files/local/prints")

    assert response.status_code == 204
    assert _names(_listing(api_client)) == set()
    assert api_client.get("/api/files/local/prints").status_code == 404
    assert api_client.get("/api/files/local/prints/cube.gcode").status_code == 404


def test_delete_missing_file(api_client):
    response = api_client.delete("/api/files/local/missing.gcode")

    assert response.status_code == 404


def test_delete_file_named_statistics_in_a_folder_is_not_shadowed(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("cube.gcode", GCODE, path="prints")
    _log_print(api_client, "prints/cube.gcode")
    uploads = Path(api_client.application.settings.getBaseFolder("uploads"))
    (uploads / "prints" / "statistics").write_bytes(GCODE)
    storage = api_client.application.file_manager._storage("local")
    storage._filelist_cache.clear()
    storage._metadata_cache.clear()

    response = api_client.delete("/api/files/local/prints/statistics")

    assert response.status_code == 204
    assert not (uploads / "prints" / "statistics").exists()

    # the clear route works for a nested path as well
    response = api_client.delete("/api/files/statistics/local/prints/cube.gcode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["path"] == "prints/cube.gcode"
    assert "prints" not in payload
    assert (uploads / "prints" / "cube.gcode").exists()


def _log_print(
    api_client,
    path="cube.gcode",
    timestamp=1765000000,
    print_time=1234,
    success=True,
):
    api_client.application.file_manager.log_print(
        "local", path, timestamp, print_time, success, "_default"
    )


def test_last_printed_counts_only_successful_completions(api_client):
    api_client.upload("cube.gcode", GCODE)
    _log_print(api_client, timestamp=1765000000)
    _log_print(api_client, timestamp=1765000100)
    _log_print(api_client, timestamp=1765000200, success=False)
    _log_print(api_client, timestamp=1765000300, print_time=0, success=False)

    payload = api_client.get("/api/files/local/cube.gcode").get_json()

    assert payload["lastPrinted"] == 1765000100
    assert payload["prints"]["success"] == 2
    assert payload["prints"]["failure"] == 2
    assert payload["prints"]["last"]["success"] is False
    assert payload["prints"]["last"]["date"] == 1765000300
    assert payload["favourite"] is False


def test_never_printed_file_has_no_last_printed(api_client):
    api_client.upload("cube.gcode", GCODE)

    payload = api_client.get("/api/files/local/cube.gcode").get_json()

    assert "lastPrinted" not in payload
    assert payload["favourite"] is False


def test_folder_last_printed_aggregates_successful_children(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("a.gcode", GCODE, path="prints")
    api_client.upload("b.gcode", GCODE, path="prints")
    _log_print(api_client, "prints/a.gcode", timestamp=1765000000)
    _log_print(api_client, "prints/b.gcode", timestamp=1765000100)
    _log_print(api_client, "prints/b.gcode", timestamp=1765000200, success=False)

    payload = _listing(api_client, "/api/files?recursive=true")
    folder = next(entry for entry in payload["files"] if entry["name"] == "prints")

    assert folder["lastPrinted"] == 1765000100
    assert folder["favourite"] is False


def test_favourite_toggle_persists_and_filters_listing(api_client):
    api_client.upload("cube.gcode", GCODE)
    api_client.upload("other.gcode", GCODE)

    response = api_client.post_json(
        "/api/files/local/cube.gcode",
        {"command": "set_favourite", "favourite": True},
    )
    assert response.status_code == 204

    payload = api_client.get("/api/files/local/cube.gcode").get_json()
    assert payload["favourite"] is True

    # survives a refresh with force=true and a recursive listing
    listed = _listing(api_client, "/api/files?recursive=true&force=true")
    by_name = {entry["name"]: entry for entry in listed["files"]}
    assert by_name["cube.gcode"]["favourite"] is True
    assert by_name["other.gcode"]["favourite"] is False

    response = api_client.post_json(
        "/api/files/local/cube.gcode",
        {"command": "set_favourite", "favourite": False},
    )
    assert response.status_code == 204
    assert api_client.get("/api/files/local/cube.gcode").get_json()["favourite"] is False


def test_favourite_toggle_validates_input_and_permissions(api_client):
    api_client.upload("cube.gcode", GCODE)

    assert (
        api_client.post_json(
            "/api/files/local/cube.gcode",
            {"command": "set_favourite", "favourite": "yes"},
        ).status_code
        == 400
    )
    assert (
        api_client.post_json(
            "/api/files/local/cube.gcode", {"command": "set_favourite"}
        ).status_code
        == 400
    )
    assert (
        api_client.post_json(
            "/api/files/local/missing.gcode",
            {"command": "set_favourite", "favourite": True},
        ).status_code
        == 404
    )
    assert (
        api_client.post_json(
            "/api/files/local/cube.gcode",
            {"command": "set_favourite", "favourite": True},
            user="limited",
        ).status_code
        == 403
    )
    assert api_client.get("/api/files/local/cube.gcode").get_json()["favourite"] is False


def test_favourite_survives_clear_statistics_and_last_printed_is_cleared(api_client):
    api_client.upload("cube.gcode", GCODE)
    api_client.post_json(
        "/api/files/local/cube.gcode",
        {"command": "set_favourite", "favourite": True},
    )
    _log_print(api_client)

    response = api_client.delete("/api/files/statistics/local/cube.gcode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["favourite"] is True
    assert "lastPrinted" not in payload
    assert api_client.get("/api/files/local/cube.gcode").get_json()["favourite"] is True


def test_favourite_on_printer_storage(api_client):
    connection = mock.MagicMock(PrinterFilesMixin)
    connection.current_storage_capabilities = StorageCapabilities(
        read_file=True, write_file=True, metadata=True
    )
    connection.sanitize_file_name.side_effect = lambda name, *args, **kwargs: name
    connection.get_printer_files.return_value = [
        PrinterFile(path="cube.gcode", display="cube.gcode", size=len(GCODE), date=None)
    ]
    connection.get_printer_file_metadata.return_value = None

    file_manager = api_client.application.file_manager
    file_manager.add_storage("printer", PrinterFileStorage(connection))
    try:
        response = api_client.post_json(
            "/api/files/printer/cube.gcode",
            {"command": "set_favourite", "favourite": True},
        )
        assert response.status_code == 204
        saved = connection.set_printer_file_metadata.call_args.args[1]
        assert saved.favourite is True

        connection.current_storage_capabilities = StorageCapabilities(
            read_file=True, write_file=True, metadata=False
        )
        response = api_client.post_json(
            "/api/files/printer/cube.gcode",
            {"command": "set_favourite", "favourite": True},
        )
        assert response.status_code == 400
        assert "not supported" in response.get_json()["error"]
    finally:
        file_manager.remove_storage("printer")


def test_clear_print_statistics(api_client):
    api_client.upload("cube.gcode", GCODE)
    api_client.application.file_manager.set_additional_metadata(
        "local", "cube.gcode", "analysis", {"estimatedPrintTime": 60}, overwrite=True
    )
    _log_print(api_client)

    before = api_client.get("/api/files/local/cube.gcode").get_json()
    assert before["prints"]["success"] == 1
    assert before["prints"]["last"]["success"] is True
    assert before["statistics"]["averagePrintTime"] == {"_default": 1234.0}
    assert before["gcodeAnalysis"]["estimatedPrintTime"] == 60

    response = api_client.delete("/api/files/statistics/local/cube.gcode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["path"] == "cube.gcode"
    assert payload["type"] == "machinecode"
    assert "prints" not in payload
    assert payload["statistics"] == {"averagePrintTime": {}, "lastPrintTime": {}}
    assert payload["gcodeAnalysis"]["estimatedPrintTime"] == 60

    # the green marker is gone, the file itself and its analysis are kept
    after = api_client.get("/api/files/local/cube.gcode").get_json()
    assert "prints" not in after
    assert after["size"] == len(GCODE)
    assert after["gcodeAnalysis"]["estimatedPrintTime"] == 60

    on_disk = Path(api_client.application.settings.getBaseFolder("uploads"))
    assert (on_disk / "cube.gcode").read_bytes() == GCODE


def test_clear_print_statistics_without_history_returns_the_entry(api_client):
    api_client.upload("empty-history.gcode", GCODE)

    response = api_client.delete("/api/files/statistics/local/empty-history.gcode")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["name"] == "empty-history.gcode"
    assert "prints" not in payload


def test_clear_print_statistics_missing_file(api_client):
    response = api_client.delete("/api/files/statistics/local/missing.gcode")

    assert response.status_code == 404


def test_clear_print_statistics_path_traversal_is_rejected(api_client):
    response = api_client.delete("/api/files/statistics/local/..%2f..%2fsecret.txt")

    assert response.status_code in (400, 404)
    assert "secret" not in response.get_data(as_text=True)


def test_clear_print_statistics_requires_the_delete_permission(api_client):
    api_client.upload("cube.gcode", GCODE)
    _log_print(api_client)

    response = api_client.delete("/api/files/statistics/local/cube.gcode", user="limited")

    assert response.status_code == 403
    after = api_client.get("/api/files/local/cube.gcode").get_json()
    assert after["prints"]["success"] == 1


def test_clear_print_statistics_of_a_printing_file_is_refused(api_client, connected):
    assert api_client.upload("cube.gcode", GCODE, print="true").status_code == 201
    _log_print(api_client)
    assert api_client.application.printer.is_printing()

    response = api_client.delete("/api/files/statistics/local/cube.gcode")

    assert response.status_code == 409
    assert "currently in use" in response.get_json()["error"]
    after = api_client.get("/api/files/local/cube.gcode").get_json()
    assert after["prints"]["success"] == 1


def test_clear_print_statistics_on_storage_without_history_is_rejected(api_client):
    connection = mock.MagicMock(PrinterFilesMixin)
    connection.current_storage_capabilities = StorageCapabilities(
        read_file=True, write_file=True
    )
    connection.sanitize_file_name.side_effect = lambda name, *args, **kwargs: name
    connection.get_printer_files.return_value = [
        PrinterFile(path="cube.gcode", display="cube.gcode", size=len(GCODE), date=None)
    ]

    file_manager = api_client.application.file_manager
    file_manager.add_storage("printer", PrinterFileStorage(connection))
    try:
        response = api_client.delete("/api/files/statistics/printer/cube.gcode")
    finally:
        file_manager.remove_storage("printer")

    assert response.status_code == 400
    assert response.get_json()["error"] == "Print statistics on printer cannot be cleared"


def test_clear_print_statistics_unsupported_by_storage_uses_stable_description(
    api_client,
):
    connection = mock.MagicMock(PrinterFilesMixin)
    connection.current_storage_capabilities = StorageCapabilities(
        read_file=True, write_file=True, history=True
    )
    connection.sanitize_file_name.side_effect = lambda name, *args, **kwargs: name
    connection.get_printer_files.return_value = [
        PrinterFile(path="cube.gcode", display="cube.gcode", size=len(GCODE), date=None)
    ]

    file_manager = api_client.application.file_manager
    file_manager.add_storage("printer", PrinterFileStorage(connection))
    try:
        response = api_client.delete("/api/files/statistics/printer/cube.gcode")
    finally:
        file_manager.remove_storage("printer")

    assert response.status_code == 400
    assert response.get_json()["error"] == "Print statistics on printer cannot be cleared"


def test_unknown_origin(api_client):
    response = api_client.get("/api/files/printer")

    assert response.status_code == 404


def test_recursive_listing_and_filter(api_client):
    api_client.post("/api/files/local", data={"foldername": "prints"})
    api_client.upload("top.gcode", GCODE)
    api_client.upload("cube.gcode", GCODE, path="prints")

    flat = _listing(api_client)
    assert _names(flat) == {"prints", "top.gcode"}

    recursive = _listing(api_client, "/api/files?recursive=true&filter=gcode")
    names = _names(recursive)
    assert names == {"prints", "top.gcode"}
    assert len(recursive["files"]) == 2
    folder = next(entry for entry in recursive["files"] if entry["name"] == "prints")
    assert [child["name"] for child in folder["children"]] == ["cube.gcode"]


def test_pagination_parameters_are_ignored(api_client):
    """The files endpoint has no pagination; unknown query parameters do not cut
    the listing."""
    api_client.upload("a.gcode", GCODE)
    api_client.upload("b.gcode", GCODE)

    payload = _listing(api_client, "/api/files?limit=1&offset=1&page=2")

    assert _names(payload) == {"a.gcode", "b.gcode"}


def test_file_command_validation(api_client):
    response = api_client.post_json("/api/files/local/cube.gcode", {"command": "bogus"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"

    response = api_client.post_json("/api/files/local/cube.gcode", {"command": "copy"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "Mandatory parameters missing"


def test_files_test_endpoint_sanitizes(api_client):
    response = api_client.post_json(
        "/api/files/test",
        {
            "command": "sanitize",
            "storage": "local",
            "path": "",
            "filename": "my:file?.gcode",
        },
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["sanitized_name"] == "myfile.gcode"
    assert payload["sanitized"] == "myfile.gcode"


def test_get_path_traversal_is_rejected(api_client):
    response = api_client.get("/api/files/local/..%2f..%2fsecret.txt")

    assert response.status_code in (400, 404)
    assert "secret" not in response.get_data(as_text=True)


def test_files_test_rejects_filename_with_separator(api_client):
    response = api_client.post_json(
        "/api/files/test",
        {
            "command": "sanitize",
            "storage": "local",
            "path": "",
            "filename": "../escape.gcode",
        },
    )

    assert response.status_code == 400
