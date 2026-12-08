"""Tests for the ``/api/system`` command routes.

The command specs are built from three sources: the core actions, the custom
actions from ``settings.system.actions`` and the
``octoprint.system.additional_commands`` plugin hook. Executing one goes through
:class:`~octoprint.util.commandline.CommandlineCaller`; the tests stub the
caller so no process is started, and block on an event for the asynchronous
variant instead of sleeping.
"""

from __future__ import annotations

import threading
from unittest import mock

import pytest

DIVIDER = {"action": "divider", "name": "---"}


class _Caller:
    """Records the commands and answers with a configured return code."""

    calls = []
    return_code = 0
    stdout = ["ok"]
    stderr = []
    event = None

    def __init__(self, *args, **kwargs):
        pass

    def call(self, command, shell=False, **kwargs):
        type(self).calls.append((command, shell))
        if type(self).event is not None:
            type(self).event.set()
        return type(self).return_code, list(type(self).stdout), list(type(self).stderr)


@pytest.fixture
def caller():
    previous = (_Caller.calls, _Caller.return_code, _Caller.event)
    _Caller.calls = []
    _Caller.return_code = 0
    _Caller.event = None
    with mock.patch("octoprint.server.api.system.CommandlineCaller", _Caller):
        yield _Caller
    _Caller.calls, _Caller.return_code, _Caller.event = previous


@pytest.fixture
def custom_actions(api_client):
    """Install custom actions for one test and restore the previous list."""
    settings = api_client.application.settings
    previous = settings.get(["system", "actions"])

    def install(actions):
        settings.set(["system", "actions"], actions)

    yield install
    settings.set(["system", "actions"], previous)


def _command(api_client, action, **extra):
    response = api_client.post(f"/api/system/commands/custom/{action}")
    assert response.status_code == 204, response.get_data(as_text=True)
    return response


def test_custom_command_is_executed(api_client, caller, custom_actions):
    custom_actions([{"action": "probe", "name": "Probe", "command": "probe --now"}])

    _command(api_client, "probe")

    assert caller.calls == [("probe --now", True)]


def test_custom_command_failure_answers_500_with_output(
    api_client, caller, custom_actions
):
    caller.return_code = 3
    caller.stdout = ["some output"]
    caller.stderr = ["the reason"]
    custom_actions([{"action": "probe", "name": "Probe", "command": "probe"}])

    response = api_client.post("/api/system/commands/custom/probe")

    assert response.status_code == 500
    error = response.get_json()["error"]
    assert "return code 3" in error
    assert "some output" in error
    assert "the reason" in error


def test_custom_command_failure_can_be_ignored(api_client, caller, custom_actions):
    caller.return_code = 3
    custom_actions(
        [{"action": "probe", "name": "Probe", "command": "probe", "ignore": True}]
    )

    _command(api_client, "probe")


def test_custom_command_without_command_answers_500(api_client, custom_actions):
    custom_actions([{"action": "probe", "name": "Probe"}])

    response = api_client.post("/api/system/commands/custom/probe")

    assert response.status_code == 500
    assert "does not define a command" in response.get_json()["error"]


def test_custom_command_async_returns_before_the_command_runs(
    api_client, caller, custom_actions
):
    caller.event = threading.Event()
    custom_actions(
        [{"action": "probe", "name": "Probe", "command": "probe", "async": True}]
    )

    _command(api_client, "probe")

    assert caller.event.wait(5), "the asynchronous command never ran"
    assert caller.calls == [("probe", True)]


def test_custom_command_requires_recent_credentials_when_flagged(
    api_client, caller, custom_actions, monkeypatch
):
    from werkzeug.exceptions import Forbidden

    from octoprint.server.api import system as system_api

    monkeypatch.setattr(
        system_api,
        "ensure_credentials_checked_recently",
        mock.Mock(side_effect=Forbidden("Please reauthenticate")),
    )
    custom_actions(
        [
            {
                "action": "probe",
                "name": "Probe",
                "command": "probe",
                "fresh_credentials": True,
            }
        ]
    )

    response = api_client.post("/api/system/commands/custom/probe")

    assert response.status_code == 403
    assert caller.calls == []


def test_custom_divider_cannot_be_executed(api_client, custom_actions):
    custom_actions([DIVIDER])

    response = api_client.post("/api/system/commands/custom/divider")

    assert response.status_code == 400
    assert response.get_json()["error"] == "Dividers cannot be executed"


def test_deprecated_system_endpoint_executes_a_custom_action(
    api_client, caller, custom_actions
):
    custom_actions([{"action": "probe", "name": "Probe", "command": "probe"}])

    response = api_client.post_json("/api/system", {"action": "probe"})

    assert response.status_code == 204
    assert caller.calls == [("probe", True)]


def test_core_command_specs_come_from_the_command_manager(api_client, caller):
    manager = mock.MagicMock()
    manager.get_system_shutdown_command.return_value = "shutdown --now"
    manager.get_system_restart_command.return_value = None
    manager.get_server_restart_command.return_value = None

    with mock.patch(
        "octoprint.server.api.system.system_command_manager", return_value=manager
    ):
        payload = api_client.get("/api/system/commands/core").get_json()

    assert [entry["action"] for entry in payload] == ["shutdown"]
    assert payload[0]["source"] == "core"

    with mock.patch(
        "octoprint.server.api.system.system_command_manager", return_value=manager
    ):
        response = api_client.post("/api/system/commands/core/shutdown")

    assert response.status_code == 204
    assert caller.calls == [("shutdown --now", True)]


def test_core_command_before_hook_failure_is_reported(api_client, monkeypatch):
    from octoprint.server.api import system as system_api

    def failing_before():
        raise RuntimeError("not now")

    spec = {
        "command": "true",
        "action": "restart",
        "source": "core",
        "async": False,
        "before": failing_before,
    }
    monkeypatch.setattr(system_api, "_get_command_spec", lambda source, action: spec)

    response = api_client.post("/api/system/commands/core/restart")

    assert response.status_code == 500
    assert "not now" in response.get_json()["error"]


def test_core_command_before_hook_failure_can_be_ignored(api_client, monkeypatch):
    from octoprint.server.api import system as system_api

    def failing_before():
        raise RuntimeError("not now")

    spec = {
        "command": "true",
        "action": "restart",
        "source": "core",
        "async": False,
        "ignore": True,
        "before": failing_before,
    }
    monkeypatch.setattr(system_api, "_get_command_spec", lambda source, action: spec)

    response = api_client.post("/api/system/commands/core/restart")

    assert response.status_code == 204


def test_plugin_commands_come_from_the_hook(api_client, monkeypatch):
    from octoprint.server.api import system as system_api

    hooks = {
        "demo": lambda: [
            {"action": "probe", "name": "Probe", "command": "probe"},
            {"action": "divider"},
            {"action": "!bad"},
        ]
    }
    manager = mock.MagicMock()
    manager.get_hooks.return_value = hooks
    monkeypatch.setattr(system_api, "plugin_manager", lambda: manager)

    payload = api_client.get("/api/system/commands/plugin").get_json()

    assert [entry["action"] for entry in payload] == ["demo:probe"]
    assert payload[0]["source"] == "plugin"


def test_plugin_command_hook_failure_is_skipped(api_client, monkeypatch):
    from octoprint.server.api import system as system_api

    def failing():
        raise RuntimeError("broken plugin")

    manager = mock.MagicMock()
    manager.get_hooks.return_value = {"broken": failing}
    monkeypatch.setattr(system_api, "plugin_manager", lambda: manager)

    payload = api_client.get("/api/system/commands/plugin").get_json()

    assert payload == []


def test_plugin_command_is_executed(api_client, caller, monkeypatch):
    from octoprint.server.api import system as system_api

    hooks = {"demo": lambda: [{"action": "probe", "name": "Probe", "command": "probe"}]}
    manager = mock.MagicMock()
    manager.get_hooks.return_value = hooks
    monkeypatch.setattr(system_api, "plugin_manager", lambda: manager)

    response = api_client.post("/api/system/commands/plugin/demo:probe")

    assert response.status_code == 204
    assert caller.calls == [("probe", True)]
