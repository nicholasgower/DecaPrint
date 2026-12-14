"""Tests for multi-printer addressing on the REST API."""

from unittest.mock import MagicMock

import pytest

import octoprint.server as server_module
from octoprint.access.permissions import Permissions
from octoprint.printer.registry import PrinterRegistry

RESTRICTED_API_KEY = "test-restricted-api-key"
RESTRICTED_USER = "multiprinter-restricted"


@pytest.fixture
def second_printer(api_client, monkeypatch):
    second = MagicMock(name="second-printer")
    second.printer_name = "Prusa"
    second.printer_id = "prusa-1"
    second.printer_profile_id = "prusa-profile"
    second.webcam_assignment = {}
    second.is_operational.return_value = True
    second.is_printing.return_value = False
    second.is_paused.return_value = False
    second.get_current_data.return_value = {
        "state": {"text": "Operational", "flags": {}},
        "job": {
            "file": {},
            "estimatedPrintTime": None,
            "filament": {},
            "user": None,
        },
        "progress": {},
    }
    second.connection_state = {
        "state": "Operational",
        "connector": "fake",
        "profile": {"id": "prusa-profile"},
        "printer_capabilities": {},
        "port": "VIRTUAL2",
        "baudrate": 115200,
    }

    registry = PrinterRegistry()
    registry.register("default", api_client.application.printer)
    registry.register("prusa-1", second, metadata={"name": "Prusa", "connector": "fake"})
    monkeypatch.setattr(server_module, "printers", registry)
    return second


@pytest.fixture
def restricted_key(api_client):
    """A user with global permissions but no access to ``prusa-1``."""
    manager = api_client.application.user_manager
    permissions = [
        Permissions.find(key)
        for key in (
            "STATUS",
            "CONNECTION",
            "CONTROL",
            "PRINT",
            "FILES_LIST",
            "FILES_UPLOAD",
            "FILES_DELETE",
            "FILES_SELECT",
            "FILES_DOWNLOAD",
            "MONITOR_TERMINAL",
        )
    ]
    try:
        manager.remove_user(RESTRICTED_USER)
    except Exception:
        pass
    manager.add_user(
        RESTRICTED_USER,
        "restricted-password",
        True,
        permissions=permissions,
        groups=[],
        apikey=RESTRICTED_API_KEY,
        printer_permissions={"prusa-1": []},
    )
    try:
        yield RESTRICTED_API_KEY
    finally:
        try:
            manager.remove_user(RESTRICTED_USER)
        except Exception:
            pass


def _restricted(api_client, key, method, path, **kwargs):
    headers = dict(kwargs.pop("headers", None) or {})
    headers["X-Api-Key"] = key
    return api_client.request(method, path, user=None, headers=headers, **kwargs)


@pytest.fixture
def sd_storage(api_client, second_printer, tmp_path):
    """Registers a ``printer_prusa-1`` SD storage with one gcode file."""
    from octoprint.filemanager.storage.local import LocalFileStorage
    from octoprint.filemanager.util import DiskFileWrapper
    from octoprint.server.api import files as files_api

    name = "printer_prusa-1"
    storage = LocalFileStorage(str(tmp_path / "prusa-sd"), create=True)
    storage.storage = name
    storage.name = "Prusa SD"

    manager = api_client.application.file_manager
    manager.add_storage(name, storage)
    source = tmp_path / "cube.gcode"
    source.write_bytes(b"G28\n")
    manager.add_file(
        name,
        "cube.gcode",
        DiskFileWrapper("cube.gcode", str(source)),
        allow_overwrite=True,
    )
    files_api._file_cache.clear()
    try:
        yield name
    finally:
        manager.remove_storage(name)
        files_api._file_cache.clear()


def test_list_printers(api_client, second_printer):
    response = api_client.get("/api/printers")

    assert response.status_code == 200
    printers = response.get_json()["printers"]
    assert [entry["id"] for entry in printers] == ["default", "prusa-1"]
    assert printers[0]["default"] is True
    assert printers[1]["name"] == "Prusa"
    assert printers[1]["printerProfile"] == "prusa-profile"


def test_get_unknown_printer_is_404(api_client, second_printer):
    response = api_client.get("/api/printers/ghost")

    assert response.status_code == 404


def test_restricted_user_cannot_read_restricted_printer_state_routes(
    api_client, second_printer, restricted_key
):
    for path, headers in (
        ("/api/printer?printer_id=prusa-1", None),
        ("/api/connection?printer_id=prusa-1", None),
        ("/api/connection?printer_id=prusa-1", {"X-OctoPrint-Api-Version": "2.0.0"}),
        ("/api/job?printer_id=prusa-1", None),
        ("/api/job?printer_id=prusa-1", {"X-OctoPrint-Api-Version": "2.0.0"}),
        ("/api/job/resume?printer_id=prusa-1", None),
        ("/api/printer/tool?printer_id=prusa-1", None),
        ("/api/printer/bed?printer_id=prusa-1", None),
        ("/api/printer/chamber?printer_id=prusa-1", None),
        ("/api/printer/storage?printer_id=prusa-1", None),
        ("/api/printer/sd?printer_id=prusa-1", None),
        ("/api/printer/error?printer_id=prusa-1", None),
    ):
        response = _restricted(api_client, restricted_key, "GET", path, headers=headers)
        assert response.status_code == 403, (path, headers)

    response = _restricted(
        api_client,
        restricted_key,
        "POST",
        "/api/job/resume",
        json={"printer_id": "prusa-1", "line": 1, "preamble": ""},
    )
    assert response.status_code == 403


def test_restricted_user_cannot_access_other_printers_sd_files(
    api_client, second_printer, restricted_key, sd_storage
):
    second_printer.is_ready.return_value = False

    # listing filters the restricted SD storage for the restricted user
    admin_v2 = api_client.get("/api/files", headers={"X-OctoPrint-Api-Version": "2.0.0"})
    assert sd_storage in admin_v2.get_json()
    restricted_v2 = _restricted(
        api_client,
        restricted_key,
        "GET",
        "/api/files",
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )
    assert restricted_v2.status_code == 200
    assert sd_storage not in restricted_v2.get_json()

    restricted_legacy = _restricted(api_client, restricted_key, "GET", "/api/files")
    assert restricted_legacy.status_code == 200
    assert all(
        entry["origin"] != sd_storage for entry in restricted_legacy.get_json()["files"]
    )

    # direct read/list/test/delete of the restricted storage are refused
    assert (
        _restricted(
            api_client, restricted_key, "GET", f"/api/files/{sd_storage}"
        ).status_code
        == 403
    )
    assert (
        _restricted(
            api_client,
            restricted_key,
            "GET",
            f"/api/files/{sd_storage}/cube.gcode",
        ).status_code
        == 403
    )
    assert (
        _restricted(
            api_client,
            restricted_key,
            "POST",
            "/api/files/test",
            json={
                "command": "exists",
                "storage": sd_storage,
                "path": "",
                "filename": "cube.gcode",
            },
        ).status_code
        == 403
    )
    assert (
        _restricted(
            api_client,
            restricted_key,
            "DELETE",
            f"/api/files/{sd_storage}/cube.gcode",
        ).status_code
        == 403
    )
    assert api_client.application.file_manager.file_exists(sd_storage, "cube.gcode")

    # copy out of and into the restricted storage, and uploadSd, are refused
    api_client.upload("local.gcode", b"G28\n")
    assert (
        _restricted(
            api_client,
            restricted_key,
            "POST",
            "/api/files/local/local.gcode",
            json={
                "command": "copy",
                "destination": "copied.gcode",
                "storage": sd_storage,
            },
        ).status_code
        == 403
    )
    assert (
        _restricted(
            api_client,
            restricted_key,
            "POST",
            f"/api/files/{sd_storage}/cube.gcode",
            json={
                "command": "copy",
                "destination": "fromsd.gcode",
                "storage": "local",
            },
        ).status_code
        == 403
    )
    assert (
        _restricted(
            api_client,
            restricted_key,
            "POST",
            "/api/files/local/local.gcode",
            json={"command": "uploadSd", "printer_id": "prusa-1"},
        ).status_code
        == 403
    )

    # the admin can still read it
    assert api_client.get(f"/api/files/{sd_storage}/cube.gcode").status_code == 200


def test_restricted_user_cannot_deselect_other_printers_job(
    api_client, second_printer, restricted_key
):
    job = {
        "file": {
            "origin": "local",
            "path": "selected.gcode",
            "name": "selected.gcode",
        }
    }
    second_printer.get_current_job.return_value = job
    assert api_client.upload("selected.gcode", b"G28\n").status_code == 201

    response = _restricted(
        api_client,
        restricted_key,
        "DELETE",
        "/api/files/local/selected.gcode",
    )
    assert response.status_code == 204
    second_printer.set_job.assert_not_called()

    # an authorized user still deselects the job when deleting the file
    assert api_client.upload("admin.gcode", b"G28\n").status_code == 201
    second_printer.get_current_job.return_value = {
        "file": {"origin": "local", "path": "admin.gcode", "name": "admin.gcode"}
    }
    response = api_client.delete("/api/files/local/admin.gcode")
    assert response.status_code == 204
    second_printer.set_job.assert_called_once_with(None)


def test_job_start_targets_requested_printer(api_client, connected, second_printer):
    response = api_client.post_json(
        "/api/job", {"command": "start", "printer_id": "prusa-1"}
    )

    assert response.status_code == 204
    second_printer.start_print.assert_called_once()
    assert connected.started == 0


def test_job_start_unknown_printer_is_404(api_client, connected, second_printer):
    response = api_client.post_json(
        "/api/job", {"command": "start", "printer_id": "ghost"}
    )

    assert response.status_code == 404
    second_printer.start_print.assert_not_called()
    assert connected.started == 0


def test_job_state_for_targeted_printer(api_client, second_printer):
    response = api_client.get(
        "/api/job?printer_id=prusa-1",
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["printer_id"] == "prusa-1"
    assert payload["state"] == "Operational"


def test_job_bulk_start_reports_per_printer_results(
    api_client, connected, second_printer
):
    upload = api_client.upload("job.gcode", b"G28\n", select="true")
    assert upload.status_code == 201

    response = api_client.post_json(
        "/api/job",
        {"command": "start", "printer_ids": ["default", "prusa-1"]},
    )

    assert response.status_code == 200
    results = response.get_json()["results"]
    assert results["default"] == {"status": "ok"}
    assert results["prusa-1"] == {"status": "ok"}
    assert connected.started == 1
    second_printer.start_print.assert_called_once()


def test_job_empty_printer_ids_is_a_bad_request(api_client, connected, second_printer):
    response = api_client.post_json("/api/job", {"command": "start", "printer_ids": []})

    assert response.status_code == 400
    second_printer.start_print.assert_not_called()
    assert connected.started == 0


def test_job_duplicate_printer_ids_are_deduplicated(
    api_client, connected, second_printer
):
    response = api_client.post_json(
        "/api/job", {"command": "start", "printer_ids": ["prusa-1", "prusa-1"]}
    )

    assert response.status_code == 204
    second_printer.start_print.assert_called_once()
    assert connected.started == 0


def test_job_unknown_printer_in_list_is_404(api_client, connected, second_printer):
    response = api_client.post_json(
        "/api/job", {"command": "start", "printer_ids": ["default", "ghost"]}
    )

    assert response.status_code == 404
    second_printer.start_print.assert_not_called()
    assert connected.started == 0


def test_file_bulk_select_empty_printer_ids_is_a_bad_request(
    api_client, connected, second_printer
):
    second_printer.is_ready.return_value = True
    upload = api_client.upload("empty.gcode", b"G28\n")
    assert upload.status_code == 201

    response = api_client.post_json(
        "/api/files/local/empty.gcode",
        {"command": "select", "printer_ids": []},
    )

    assert response.status_code == 400
    second_printer.set_job.assert_not_called()


def test_file_bulk_select_duplicate_printer_ids_are_deduplicated(
    api_client, connected, second_printer
):
    second_printer.is_ready.return_value = True
    upload = api_client.upload("dupe.gcode", b"G28\n")
    assert upload.status_code == 201

    response = api_client.post_json(
        "/api/files/local/dupe.gcode",
        {"command": "select", "printer_ids": ["prusa-1", "prusa-1"]},
    )

    assert response.status_code == 200
    assert list(response.get_json()["results"]) == ["prusa-1"]
    second_printer.set_job.assert_called_once()


def test_job_print_on_all_is_gated_by_feature(api_client, connected, second_printer):
    response = api_client.post_json(
        "/api/job", {"command": "start", "printer_ids": "all"}
    )

    assert response.status_code == 403
    second_printer.start_print.assert_not_called()
    assert connected.started == 0


def test_connection_state_for_targeted_printer(api_client, second_printer):
    response = api_client.get(
        "/api/connection?printer_id=prusa-1",
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )

    assert response.status_code == 200
    current = response.get_json()["current"]
    assert current["printer_id"] == "prusa-1"
    assert current["profile"] == "prusa-profile"
    assert current["parameters"]["port"] == "VIRTUAL2"


def test_connection_options_include_per_printer_autoconnect(api_client, second_printer):
    response = api_client.get(
        "/api/connection?printer_id=prusa-1",
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )

    assert response.status_code == 200
    assert response.get_json()["options"]["autoconnect"] is False


def test_connection_unknown_printer_is_404(api_client, second_printer):
    response = api_client.get(
        "/api/connection?printer_id=ghost",
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )
    assert response.status_code == 404

    response = api_client.get("/api/connection?printer_id=ghost")
    assert response.status_code == 404


def test_connect_non_default_printer_saves_to_printers_section(
    api_client, second_printer
):
    response = api_client.post_json(
        "/api/connection",
        {
            "command": "connect",
            "connector": "fake",
            "printer_id": "prusa-1",
            "printerProfile": "_default",
            "autoconnect": True,
            "save": True,
        },
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )

    assert response.status_code == 204, response.get_json()
    second_printer.connect.assert_called_once()

    from octoprint.settings import settings as get_settings

    assert "prusa-1" in (get_settings().get(["printers"]) or {})
    settings = api_client.get("/api/settings").get_json()
    assert "prusa-1" in settings.get("printers", {}), settings.get("printers")
    saved = settings["printers"]["prusa-1"]
    assert saved["connection"]["preferred"]["connector"] == "fake"
    assert saved["autoconnect"] is True
    assert saved["printerProfile"] == "_default"

    # the settings singleton is shared per worker; do not leak the section
    get_settings().set(["printers"], {}, force=True)
    get_settings().save()


def test_file_select_targets_requested_printer(api_client, connected, second_printer):
    second_printer.is_ready.return_value = True
    upload = api_client.upload("selected.gcode", b"G28\n")
    assert upload.status_code == 201

    response = api_client.post_json(
        "/api/files/local/selected.gcode",
        {"command": "select", "printer_id": "prusa-1"},
    )

    assert response.status_code == 204
    second_printer.set_job.assert_called_once()
    job = second_printer.set_job.call_args.args[0]
    assert job.printer_id == "prusa-1"
    assert api_client.application.printer.get_current_job()["file"]["path"] is None


def test_file_bulk_select_reports_per_printer_results(
    api_client, connected, second_printer
):
    second_printer.is_ready.return_value = True
    upload = api_client.upload("bulk.gcode", b"G28\n")
    assert upload.status_code == 201

    response = api_client.post_json(
        "/api/files/local/bulk.gcode",
        {"command": "select", "printer_ids": ["default", "prusa-1"]},
    )

    assert response.status_code == 200
    results = response.get_json()["results"]
    assert results["default"]["status"] == "ok"
    assert results["prusa-1"]["status"] == "ok"
    second_printer.set_job.assert_called_once()
    assert (
        api_client.application.printer.get_current_job()["file"]["path"] == "bulk.gcode"
    )


def test_add_and_remove_printer_via_settings(api_client, second_printer):
    try:
        response = api_client.post_json(
            "/api/settings",
            {
                "printers": {
                    "e2e-1": {
                        "name": "E2E Printer",
                        "connection": {
                            "preferred": {
                                "connector": "serial",
                                "parameters": {
                                    "port": "VIRTUAL2",
                                    "baudrate": 115200,
                                },
                            }
                        },
                    }
                }
            },
        )
        assert response.status_code == 200, response.get_json()

        printers = api_client.get("/api/printers").get_json()["printers"]
        assert "e2e-1" in [entry["id"] for entry in printers]
    finally:
        api_client.post_json("/api/settings", {"printers": {}})

    printers = api_client.get("/api/printers").get_json()["printers"]
    assert "e2e-1" not in [entry["id"] for entry in printers]


def test_job_print_on_all_when_feature_enabled(api_client, connected, second_printer):
    upload = api_client.upload("all.gcode", b"G28\n", select="true")
    assert upload.status_code == 201

    settings_response = api_client.post_json(
        "/api/settings", {"feature": {"printOnAllPrinters": True}}
    )
    assert settings_response.status_code == 200

    response = api_client.post_json(
        "/api/job", {"command": "start", "printer_ids": "all"}
    )

    assert response.status_code == 200
    results = response.get_json()["results"]
    assert results["default"]["status"] == "ok"
    assert results["prusa-1"]["status"] == "ok"
    assert connected.started == 1
    second_printer.start_print.assert_called_once()

    # restore the feature default for later tests in the same worker
    api_client.post_json("/api/settings", {"feature": {"printOnAllPrinters": False}})
