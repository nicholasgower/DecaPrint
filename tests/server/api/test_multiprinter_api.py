"""Tests for multi-printer addressing on the REST API."""

from unittest.mock import MagicMock

import pytest

import octoprint.server as server_module
from octoprint.printer.registry import PrinterRegistry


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
