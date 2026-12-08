"""Tests for the bundled Action Command Notification plugin."""

import logging
import re

import flask
import pytest
from werkzeug.exceptions import Forbidden

from octoprint.access.permissions import Permissions
from octoprint.plugins.action_command_notification import (
    ActionCommandNotificationPlugin,
)


class FakeSettings:
    def __init__(self, data=None):
        self.data = {"enable": True, "enable_popups": False, "filter": ""}
        self.data.update(data or {})

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def get_boolean(self, path, default=False):
        return bool(self.get(path, default))


class FakePluginManager:
    def __init__(self):
        self.messages = []

    def send_plugin_message(self, plugin, data):
        self.messages.append((plugin, data))


class FakePermission:
    def __init__(self, allowed):
        self.allowed = allowed

    def can(self):
        return self.allowed


@pytest.fixture
def plugin():
    instance = ActionCommandNotificationPlugin()
    instance._settings = FakeSettings()
    instance._plugin_manager = FakePluginManager()
    instance._logger = logging.getLogger("tests.action_command_notification")
    instance._identifier = "action_command_notification"
    return instance


@pytest.fixture
def allow_show(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ACTION_COMMAND_NOTIFICATION_SHOW",
        FakePermission(True),
    )


@pytest.fixture
def deny_show(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ACTION_COMMAND_NOTIFICATION_SHOW",
        FakePermission(False),
    )


@pytest.fixture
def allow_clear(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ACTION_COMMAND_NOTIFICATION_CLEAR",
        FakePermission(True),
    )


@pytest.fixture
def deny_clear(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ACTION_COMMAND_NOTIFICATION_CLEAR",
        FakePermission(False),
    )


def test_settings_defaults(plugin):
    assert plugin.get_settings_defaults() == {
        "enable": True,
        "enable_popups": False,
        "filter": "",
    }


def test_permission_definitions(plugin):
    definitions = plugin.get_additional_permissions()

    assert {d["key"] for d in definitions} == {"SHOW", "CLEAR"}
    for definition in definitions:
        assert definition["roles"]
        assert definition["default_groups"]


def test_assets_and_templates(plugin):
    assets = plugin.get_assets()
    assert "js/action_command_notification.js" in assets["js"]
    assert "clientjs/action_command_notification.js" in assets["clientjs"]

    templates = plugin.get_template_configs()
    assert {config["type"] for config in templates} == {"settings", "sidebar"}


def test_notification_is_stored_and_broadcast(plugin, monkeypatch):
    monkeypatch.setattr(
        "octoprint.plugins.action_command_notification.time.time", lambda: 42.0
    )

    plugin.action_command_handler(None, None, "notification Hello printer")

    assert plugin._notifications == [(42.0, "Hello printer")]
    assert plugin._plugin_manager.messages == [
        ("action_command_notification", {"message": "Hello printer"})
    ]


def test_notification_without_parameter_is_empty_message(plugin):
    plugin.action_command_handler(None, None, "notification")

    assert plugin._notifications[0][1] == ""


def test_unrelated_action_is_ignored(plugin):
    plugin.action_command_handler(None, None, "something else")

    assert plugin._notifications == []
    assert plugin._plugin_manager.messages == []


def test_disabled_plugin_ignores_notifications(plugin):
    plugin._settings.data["enable"] = False

    plugin.action_command_handler(None, None, "notification ignored")

    assert plugin._notifications == []
    assert plugin._plugin_manager.messages == []


def test_filter_regex_suppresses_matching_notifications(plugin):
    plugin._filter = re.compile("spam")
    plugin.action_command_handler(None, None, "notification spam spam spam")
    assert plugin._notifications == []

    plugin.action_command_handler(None, None, "notification useful")
    assert [message for _, message in plugin._notifications] == ["useful"]


def test_filter_is_compiled_from_settings(plugin):
    plugin._settings.data["filter"] = "ignore"

    plugin._set_filter_pattern()

    assert plugin._filter is not None
    assert plugin._filter.search("please ignore this")
    assert not plugin._filter.search("keep this")


def test_invalid_filter_regex_is_ignored(plugin, caplog):
    plugin._settings.data["filter"] = "["

    with caplog.at_level(logging.ERROR):
        plugin._set_filter_pattern()

    assert plugin._filter is None
    assert "Invalid regular expression" in caplog.text


def test_disconnect_clears_notifications(plugin):
    plugin._notifications.append((1.0, "old"))
    plugin._plugin_manager.messages.clear()

    plugin.on_event("Disconnected", {})

    assert plugin._notifications == []
    assert plugin._plugin_manager.messages == [("action_command_notification", {})]


def test_other_events_do_not_clear_notifications(plugin):
    plugin._notifications.append((1.0, "old"))

    plugin.on_event("PrintStarted", {})

    assert plugin._notifications == [(1.0, "old")]


def test_api_lists_notifications(plugin, allow_show):
    plugin._notifications = [(1.0, "first"), (2.0, "second")]
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/action_command_notification"):
        data = plugin.on_api_get(flask.request).get_json()

    assert data["notifications"] == [
        {"timestamp": 1.0, "message": "first"},
        {"timestamp": 2.0, "message": "second"},
    ]


def test_api_list_requires_permission(plugin, deny_show):
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/action_command_notification"):
        with pytest.raises(Forbidden):
            plugin.on_api_get(flask.request)


def test_api_commands(plugin):
    assert plugin.get_api_commands() == {"clear": []}
    assert plugin.is_api_protected() is True


def test_clear_command_empties_list(plugin, allow_clear):
    plugin._notifications = [(1.0, "old")]
    plugin._plugin_manager.messages.clear()

    plugin.on_api_command("clear", {})

    assert plugin._notifications == []
    assert plugin._plugin_manager.messages == [("action_command_notification", {})]


def test_clear_command_requires_permission(plugin, deny_clear):
    plugin._notifications = [(1.0, "old")]

    with pytest.raises(Forbidden):
        plugin.on_api_command("clear", {})

    assert plugin._notifications == [(1.0, "old")]


def test_unknown_api_command_is_ignored(plugin):
    plugin._notifications = [(1.0, "old")]

    plugin.on_api_command("unknown", {})

    assert plugin._notifications == [(1.0, "old")]
