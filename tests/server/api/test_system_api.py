"""Tests for ``/api/system``."""

from __future__ import annotations


def test_system_info(api_client):
    response = api_client.get("/api/system/info")

    assert response.status_code == 200
    info = response.get_json()["systeminfo"]
    assert info["octoprint.version"]
    assert info["env.os.id"]
    assert info["env.python.version"]
    assert info["systeminfo.generator"] == "systemapi"
    assert "browser.user_agent" in info


def test_system_info_requires_system_permission(api_client):
    response = api_client.get("/api/system/info", user="limited")

    assert response.status_code == 403


def test_system_usage(api_client):
    response = api_client.get("/api/system/usage")

    assert response.status_code == 200
    usage = response.get_json()["usage"]
    assert {"uploads", "timelapse", "logs"} <= set(usage)
    assert usage["uploads"]["total"] > 0
    assert usage["uploads"]["free"] > 0


def test_system_startup_information(api_client):
    response = api_client.get("/api/system/startup")

    assert response.status_code == 200
    assert response.get_json() == {"startup": {"safe_mode": False}}


def test_system_commands(api_client):
    response = api_client.get("/api/system/commands")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["core"] == []
    assert payload["custom"] == []
    assert payload["plugin"] == []

    response = api_client.get("/api/system/commands/custom")
    assert response.status_code == 200
    assert response.get_json() == []

    response = api_client.get("/api/system/commands/unknown")
    assert response.status_code == 404


def test_system_commands_include_configured_custom_actions(api_client):
    settings = api_client.application.settings
    previous = settings.get(["system", "actions"])
    try:
        settings.set(
            ["system", "actions"],
            [{"action": "probe", "name": "Probe", "command": "true"}],
        )

        response = api_client.get("/api/system/commands")
        assert response.status_code == 200
        custom = response.get_json()["custom"]
        assert [entry["action"] for entry in custom] == ["probe"]
        assert custom[0]["resource"].endswith("/api/system/commands/custom/probe")
    finally:
        settings.set(["system", "actions"], previous)


def test_system_command_validation(api_client):
    response = api_client.post("/api/system/commands/core/divider")
    assert response.status_code == 400
    assert response.get_json()["error"] == "Dividers cannot be executed"

    # no shutdown command is configured in the test basedir
    response = api_client.post("/api/system/commands/core/shutdown")
    assert response.status_code == 404

    response = api_client.post("/api/system/commands/custom/ghost")
    assert response.status_code == 404


def test_deprecated_system_action_validation(api_client):
    response = api_client.post_json("/api/system", {})

    assert response.status_code == 400
    assert response.get_json()["error"] == "action is missing"

    response = api_client.post_json("/api/system", {"action": "ghost"})
    assert response.status_code == 404


def test_system_commands_require_system_permission(api_client):
    response = api_client.post("/api/system/commands/core/divider", user="limited")

    assert response.status_code == 403
