"""Tests for ``/api/job``."""

from __future__ import annotations

import uuid

GCODE = b"G28\nM104 S200\n"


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


def test_job_state_requires_status_permission(api_client):
    response = api_client.get("/api/job", user="nobody")

    assert response.status_code == 403
