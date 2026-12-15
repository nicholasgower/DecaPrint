"""Tests for ``/api/job``."""

from __future__ import annotations

import uuid

from octoprint.printer import INCOMPLETE_GCODE_FILE_MESSAGE
from octoprint.printer.job import JobProgress

GCODE = b"G28\nM104 S200\nM84\n"
INCOMPLETE_GCODE = b"G28\nM104 S200\n"


def _job(api_client, headers=None):
    response = api_client.get("/api/job", headers=headers)
    assert response.status_code == 200
    return response.get_json()


def test_job_state_while_offline(api_client):
    payload = _job(api_client)

    assert payload["state"] == "Offline"
    assert payload["job"]["file"]["name"] is None
    assert payload["progress"]["completion"] is None
    assert set(payload) == {"job", "progress", "state", "error"}


def test_job_state_pre_2_api_shape(api_client):
    payload = _job(api_client)

    assert set(payload["job"]) == {
        "id",
        "file",
        "estimatedPrintTime",
        "lastPrintTime",
        "filament",
        "user",
    }


def test_job_state_2_api_shape(api_client):
    payload = _job(api_client, headers={"X-OctoPrint-Api-Version": "2.0.0"})

    assert "lastPrintTime" not in payload["job"]
    assert "error" not in payload
    # the 2.0 variant omits None values
    assert "file" in payload["job"]
    assert set(payload["job"]) <= {
        "id",
        "file",
        "filament",
        "estimatedPrintTime",
        "user",
    }


def test_job_state_2_api_exposes_the_job_id(api_client, connected):
    api_client.upload("job.gcode", GCODE, select="true")

    payload = _job(api_client, headers={"X-OctoPrint-Api-Version": "2.0.0"})

    assert uuid.UUID(payload["job"]["id"]).version == 4


def test_job_id_survives_pause_resume_and_restart(api_client, connected):
    api_client.upload("job.gcode", GCODE, select="true")
    api_client.post_json("/api/job", {"command": "start"})
    job_id = _job(api_client)["job"]["id"]

    api_client.post_json("/api/job", {"command": "pause"})
    assert _job(api_client)["job"]["id"] == job_id

    api_client.post_json("/api/job", {"command": "pause", "action": "resume"})
    assert _job(api_client)["job"]["id"] == job_id

    api_client.post_json("/api/job", {"command": "pause"})
    api_client.post_json("/api/job", {"command": "restart"})
    assert _job(api_client)["job"]["id"] == job_id


def test_selecting_the_same_file_again_gets_a_new_id(api_client, connected):
    api_client.upload("job.gcode", GCODE, select="true")
    first = _job(api_client)["job"]["id"]

    response = api_client.post_json("/api/files/local/job.gcode", {"command": "select"})
    assert response.status_code == 204

    assert _job(api_client)["job"]["id"] != first


def test_job_commands_require_an_operational_printer(api_client):
    response = api_client.post_json("/api/job", {"command": "start"})

    assert response.status_code == 409
    assert response.get_json()["error"] == "Printer is not operational"


def test_unknown_command_is_rejected(api_client, connected):
    response = api_client.post_json("/api/job", {"command": "explode"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"


def test_missing_command_is_rejected(api_client, connected):
    response = api_client.post_json("/api/job", {})

    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"


def test_start_without_selected_file_is_a_noop(api_client, connected):
    response = api_client.post_json("/api/job", {"command": "start"})

    assert response.status_code == 204
    assert connected.started == 0
    assert connected.state.name == "OPERATIONAL"


def test_print_job_control_flow(api_client, connected):
    upload = api_client.upload("job.gcode", GCODE, select="true")
    assert upload.status_code == 201
    assert upload.get_json()["effectiveSelect"] is True

    response = api_client.post_json("/api/job", {"command": "start"})
    assert response.status_code == 204
    assert connected.started == 1
    assert connected.state.name == "PRINTING"
    assert _job(api_client)["state"] == "Printing"

    # a second start must not restart an active job
    response = api_client.post_json("/api/job", {"command": "start"})
    assert response.status_code == 409
    assert "already has an active print job" in response.get_json()["error"]

    response = api_client.post_json("/api/job", {"command": "pause"})
    assert response.status_code == 204
    assert connected.paused == 1
    assert connected.state.name == "PAUSED"
    assert _job(api_client)["state"] == "Paused"

    response = api_client.post_json("/api/job", {"command": "pause", "action": "resume"})
    assert response.status_code == 204
    assert connected.resumed == 1
    assert connected.state.name == "PRINTING"

    response = api_client.post_json("/api/job", {"command": "cancel"})
    assert response.status_code == 204
    assert connected.cancelled == 1
    assert connected.state.name == "OPERATIONAL"


def test_restart_while_paused(api_client, connected):
    api_client.upload("job.gcode", GCODE, select="true")
    api_client.post_json("/api/job", {"command": "start"})
    api_client.post_json("/api/job", {"command": "pause"})

    response = api_client.post_json("/api/job", {"command": "restart"})

    assert response.status_code == 204
    assert connected.started == 2


def test_pause_without_active_job_is_rejected(api_client, connected):
    response = api_client.post_json("/api/job", {"command": "pause"})

    assert response.status_code == 409
    assert "neither printing nor paused" in response.get_json()["error"]


def test_pause_with_unknown_action_is_rejected(api_client, connected):
    api_client.upload("job.gcode", GCODE, select="true")
    api_client.post_json("/api/job", {"command": "start"})

    response = api_client.post_json("/api/job", {"command": "pause", "action": "explode"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "Unknown action"


def test_restart_without_paused_job_is_rejected(api_client, connected):
    response = api_client.post_json("/api/job", {"command": "restart"})

    assert response.status_code == 409
    assert "not paused" in response.get_json()["error"]


def test_cancel_without_active_job_is_rejected(api_client, connected):
    response = api_client.post_json("/api/job", {"command": "cancel"})

    assert response.status_code == 409
    assert "neither printing nor paused" in response.get_json()["error"]


def test_job_control_requires_print_permission(api_client, connected):
    response = api_client.post_json("/api/job", {"command": "start"}, user="limited")

    assert response.status_code == 403


def test_job_progress_source_names_file_printer_and_plugin(api_client, connected):
    upload = api_client.upload("job.gcode", GCODE, select="true")
    assert upload.status_code == 201
    response = api_client.post_json("/api/job", {"command": "start"})
    assert response.status_code == 204

    printer = api_client.application.printer
    plugin_manager = api_client.application.plugin_manager
    job = printer._selected_job
    assert job is not None

    def report(progress, source=None, position=100):
        connected.job_progress = JobProgress(
            job=job,
            progress=progress,
            pos=position,
            elapsed=10.0,
            cleaned_elapsed=9.0,
            source=source,
        )
        printer.on_printer_job_progress()
        return _job(api_client)["progress"]

    try:
        progress = report(0.25, source="file")
        assert progress["completion"] == 25.0
        assert progress["source"] == "file"
        assert progress["filepos"] == 100

        progress = report(0.5, source="printer", position=200)
        assert progress["completion"] == 50.0
        assert progress["source"] == "printer"
        assert progress["filepos"] == 200

        # register as _activate_plugin would: (order, name, callback) tuples
        plugin_manager._plugin_hooks["octoprint.printer.progress"] = [
            (0, "sourceplugin", lambda job_, filepos, progress_, elapsed, left: 66.0)
        ]
        progress = report(0.9, source="file", position=300)
        assert progress["completion"] == 66.0
        assert progress["source"] == "plugin:sourceplugin"
        assert progress["filepos"] == 300
    finally:
        plugin_manager._plugin_hooks.pop("octoprint.printer.progress", None)
        connected.job_progress = None
        api_client.post_json("/api/job", {"command": "cancel"})


def test_job_state_requires_status_permission(api_client):
    response = api_client.get("/api/job", user="nobody")

    assert response.status_code == 403


def test_job_state_reports_a_complete_file(api_client, connected):
    api_client.upload("complete.gcode", GCODE, select="true")

    payload = _job(api_client, headers={"X-OctoPrint-Api-Version": "2.0.0"})

    assert payload["job"]["validation"] == {"state": "ok", "markers": ["M84"]}


def test_job_state_reports_an_incomplete_file(api_client, connected):
    api_client.upload("incomplete.gcode", INCOMPLETE_GCODE, select="true")

    payload = _job(api_client, headers={"X-OctoPrint-Api-Version": "2.0.0"})

    assert payload["job"]["validation"] == {"state": "incomplete", "markers": []}


def test_job_state_pre_2_does_not_include_validation(api_client, connected):
    api_client.upload("complete.gcode", GCODE, select="true")

    payload = _job(api_client)

    assert "validation" not in payload["job"]


def test_start_refuses_an_incomplete_file(api_client, connected):
    api_client.upload("incomplete.gcode", INCOMPLETE_GCODE, select="true")

    response = api_client.post_json("/api/job", {"command": "start"})

    assert response.status_code == 409
    assert response.get_json()["error"] == INCOMPLETE_GCODE_FILE_MESSAGE
    assert connected.started == 0


def test_start_can_force_an_incomplete_file(api_client, connected):
    api_client.upload("incomplete.gcode", INCOMPLETE_GCODE, select="true")

    response = api_client.post_json("/api/job", {"command": "start", "force": True})

    assert response.status_code == 204
    assert connected.started == 1


def test_force_must_be_a_boolean(api_client, connected):
    api_client.upload("incomplete.gcode", INCOMPLETE_GCODE, select="true")

    response = api_client.post_json("/api/job", {"command": "start", "force": "true"})

    assert response.status_code == 409
    assert response.get_json()["error"] == INCOMPLETE_GCODE_FILE_MESSAGE
    assert connected.started == 0


def test_restart_is_not_gated_by_the_completeness_check(api_client, connected):
    api_client.upload("incomplete.gcode", INCOMPLETE_GCODE, select="true")
    api_client.post_json("/api/job", {"command": "start", "force": True})
    api_client.post_json("/api/job", {"command": "pause"})

    response = api_client.post_json("/api/job", {"command": "restart"})

    assert response.status_code == 204
    assert connected.started == 2
