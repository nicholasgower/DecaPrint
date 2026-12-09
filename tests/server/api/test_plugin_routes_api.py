"""Tests for the plugin data routes and the first run wizard.

``/api/plugin/<name>`` forwards to a :class:`~octoprint.plugin.SimpleApiPlugin`
and ``/api/setup/wizard`` drives the :class:`~octoprint.plugin.WizardPlugin`
implementations. The application fixture has an empty plugin manager, so these
tests install a single fake plugin for the duration of one request.
"""

from __future__ import annotations

from unittest import mock

import pytest
from flask import Response


class FakeSimpleApi:
    _identifier = "demo"
    _plugin_name = "Demo"
    _plugin_version = "1.0.0"

    def __init__(self):
        self.commands = []
        self.get_result = {"value": 42}
        self.post_result = None
        self.valid_commands = {"do": ["what"]}
        self.admin_only = False
        self.protected = False
        self.raise_on_get = False
        self.raise_on_command = False

    def is_api_adminonly(self):
        return self.admin_only

    def is_api_protected(self):
        return self.protected

    def on_api_get(self, request):
        if self.raise_on_get:
            raise RuntimeError("broken get")
        return self.get_result

    def get_api_commands(self):
        return self.valid_commands

    def on_api_command(self, command, data):
        if self.raise_on_command:
            raise RuntimeError("broken command")
        self.commands.append((command, data))
        return self.post_result


@pytest.fixture
def plugin():
    instance = FakeSimpleApi()

    def filtered(predicate, *types):
        return [instance] if predicate(instance) else []

    manager = mock.MagicMock()
    manager.get_filtered_implementations.side_effect = filtered

    with mock.patch("octoprint.plugin.plugin_manager", return_value=manager):
        yield instance


def test_plugin_data_for_unknown_plugin_is_404(api_client):
    response = api_client.get("/api/plugin/ghost")

    assert response.status_code == 404


def test_plugin_data_returns_the_payload(api_client, plugin):
    response = api_client.get("/api/plugin/demo")

    assert response.status_code == 200
    assert response.get_json() == {"value": 42}


def test_plugin_data_without_payload_is_204(api_client, plugin):
    plugin.get_result = None

    response = api_client.get("/api/plugin/demo")

    assert response.status_code == 204


def test_plugin_data_failure_is_500(api_client, plugin):
    plugin.raise_on_get = True

    response = api_client.get("/api/plugin/demo")

    assert response.status_code == 500
    assert response.get_json()["error"]


def test_plugin_data_rewrites_an_abort_tuple(api_client, plugin):
    plugin.get_result = ("not here", 404)

    response = api_client.get("/api/plugin/demo")

    assert response.status_code == 404
    assert response.get_json()["error"] == "not here"


def test_plugin_data_rewrites_an_html_error_response(api_client, plugin):
    plugin.get_result = Response("gone", status=410, mimetype="text/html")

    response = api_client.get("/api/plugin/demo")

    assert response.status_code == 410


def test_plugin_data_respects_admin_only(api_client, plugin):
    plugin.admin_only = True

    assert api_client.get("/api/plugin/demo", user="limited").status_code == 403
    assert api_client.get("/api/plugin/demo", user="admin").status_code == 200


def test_plugin_data_respects_protection(api_client, plugin):
    plugin.protected = True

    assert api_client.get("/api/plugin/demo", user=None).status_code == 403
    assert api_client.get("/api/plugin/demo", user="limited").status_code == 200


def test_plugin_command_reaches_the_plugin(api_client, plugin):
    response = api_client.post_json("/api/plugin/demo", {"command": "do", "what": 1})

    assert response.status_code == 204
    assert plugin.commands == [("do", {"command": "do", "what": 1})]


def test_plugin_command_returns_the_plugin_payload(api_client, plugin):
    plugin.post_result = {"ok": True}

    response = api_client.post_json("/api/plugin/demo", {"command": "do", "what": 1})

    assert response.status_code == 200
    assert response.get_json() == {"ok": True}


def test_plugin_command_unknown_plugin_is_400(api_client):
    response = api_client.post_json("/api/plugin/ghost", {"command": "do"})

    assert response.status_code == 400


def test_plugin_command_without_commands_is_405(api_client, plugin):
    plugin.valid_commands = None

    response = api_client.post_json("/api/plugin/demo", {"command": "do"})

    assert response.status_code == 405


def test_plugin_command_validation(api_client, plugin):
    response = api_client.post_json("/api/plugin/demo", {"command": "ghost"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"

    response = api_client.post_json("/api/plugin/demo", {"command": "do"})
    assert response.status_code == 400
    assert response.get_json()["error"] == "Mandatory parameters missing"


def test_plugin_command_respects_admin_only(api_client, plugin):
    plugin.admin_only = True

    response = api_client.post_json(
        "/api/plugin/demo", {"command": "do", "what": 1}, user="limited"
    )

    assert response.status_code == 403
    assert plugin.commands == []


def test_plugin_command_failure_is_500(api_client, plugin):
    plugin.raise_on_command = True

    response = api_client.post_json("/api/plugin/demo", {"command": "do", "what": 1})

    assert response.status_code == 500
    assert response.get_json()["error"]


class FakeWizard:
    _identifier = "wizard"
    _plugin_name = "Wizard"
    _plugin_version = "1.0.0"

    def __init__(self):
        self.finished = []
        self.required = True
        self.raise_required = False

    def is_wizard_required(self):
        if self.raise_required:
            raise RuntimeError("broken wizard")
        return self.required

    def get_wizard_details(self):
        return {"step": 1}

    def get_wizard_version(self):
        return 2

    def on_wizard_finish(self, handled):
        self.finished.append(handled)

    @classmethod
    def is_wizard_ignored(cls, seen, implementation):
        return seen.get(implementation._identifier) == implementation.get_wizard_version()


@pytest.fixture
def wizard(api_client, monkeypatch):
    instance = FakeWizard()
    manager = api_client.application.plugin_manager
    monkeypatch.setattr(manager, "get_implementations", lambda *types: [instance])
    return instance


def test_wizard_state_lists_the_plugins(api_client, wizard):
    response = api_client.get("/api/setup/wizard")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["wizard"] == {
        "required": True,
        "details": {"step": 1},
        "version": 2,
        "ignored": False,
    }


def test_wizard_state_skips_a_failing_plugin(api_client, wizard):
    wizard.raise_required = True

    response = api_client.get("/api/setup/wizard")

    assert response.status_code == 200
    assert response.get_json() == {}


def test_wizard_state_can_be_seen_again(api_client, wizard, monkeypatch):
    import octoprint.plugin

    class SeeingWizard(octoprint.plugin.WizardPlugin):
        @classmethod
        def is_wizard_ignored(cls, seen, implementation):
            return (
                seen.get(implementation._identifier)
                == implementation.get_wizard_version()
            )

    monkeypatch.setattr(
        octoprint.plugin.WizardPlugin, "is_wizard_ignored", SeeingWizard.is_wizard_ignored
    )
    settings = api_client.application.settings
    previous = settings.get(["server", "seenWizards"])
    try:
        settings.set(["server", "seenWizards"], {"wizard": 2})

        payload = api_client.get("/api/setup/wizard").get_json()
        assert payload["wizard"]["ignored"] is True
    finally:
        settings.set(["server", "seenWizards"], previous)


def test_wizard_finish_records_the_version(api_client, wizard):
    settings = api_client.application.settings
    previous = settings.get(["server", "seenWizards"])
    try:
        settings.set(["server", "seenWizards"], {})

        response = api_client.post_json("/api/setup/wizard", {"handled": ["wizard"]})

        assert response.status_code == 204
        assert wizard.finished == [True]
        assert settings.get(["server", "seenWizards"])["wizard"] == 2
    finally:
        settings.set(["server", "seenWizards"], previous)
        settings.save()


def test_wizard_finish_rejects_a_missing_body(api_client):
    response = api_client.post("/api/setup/wizard")

    assert response.status_code == 400


def test_wizard_finish_requires_handled(api_client):
    response = api_client.post_json("/api/setup/wizard", {})

    assert response.status_code == 400


def test_wizard_routes_need_admin(api_client):
    assert api_client.get("/api/setup/wizard", user="limited").status_code == 403
    assert (
        api_client.post_json(
            "/api/setup/wizard", {"handled": []}, user="limited"
        ).status_code
        == 403
    )
