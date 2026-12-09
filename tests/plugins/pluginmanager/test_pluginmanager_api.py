"""The SimpleApiPlugin command surface of the Plugin Manager.

The route and permission decorators are exercised elsewhere in the server API
suite; here the commands are called directly so the queuing, refusal and
dispatch logic is what gets asserted.
"""

import json

import flask
import pytest
import werkzeug.exceptions

import octoprint.plugins.pluginmanager as pluginmanager_module
from octoprint.access.permissions import Permissions


class FakePermission:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


class RecordedThread:
    instances = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon
        self.name = name
        self.started = False
        RecordedThread.instances.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def api_context(monkeypatch):
    app = flask.Flask(__name__)
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_PLUGINMANAGER_MANAGE", FakePermission()
    )
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_PLUGINMANAGER_INSTALL", FakePermission()
    )
    monkeypatch.setattr(
        pluginmanager_module, "ensure_credentials_checked_recently", lambda: None
    )
    RecordedThread.instances = []
    monkeypatch.setattr(pluginmanager_module.threading, "Thread", RecordedThread)
    with app.test_request_context("/"):
        yield app


def payload(response):
    return json.loads(response.get_data(as_text=True))


def set_manage_allowed(monkeypatch, allowed):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_PLUGINMANAGER_MANAGE",
        FakePermission(allowed),
    )


def test_install_starts_a_daemon_thread(plugin, api_context):
    response = plugin.on_api_command("install", {"url": "https://example.com/p.zip"})

    assert payload(response) == {"in_progress": True}
    thread = RecordedThread.instances[-1]
    assert thread.started is True
    assert thread.daemon is True
    assert thread.target == plugin.command_install
    assert thread.kwargs["url"] == "https://example.com/p.zip"
    assert thread.kwargs["force"] is False


def test_install_translates_boolean_flags(plugin, api_context):
    plugin.on_api_command(
        "install",
        {
            "url": "https://example.com/p.zip",
            "force": "true",
            "dependency_links": "true",
            "no_build_isolation": "false",
            "plugin": "myplugin",
        },
    )

    kwargs = RecordedThread.instances[-1].kwargs
    assert kwargs["force"] is True
    assert kwargs["dependency_links"] is True
    assert kwargs["no_build_isolation"] is False
    assert kwargs["reinstall"] == "myplugin"


def test_install_refuses_when_another_install_is_running(plugin, api_context):
    plugin._install_task = object()

    with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
        plugin.on_api_command("install", {"url": "https://example.com/p.zip"})

    assert exc.value.code == 409
    assert "already a plugin being installed" in exc.value.description


def test_install_is_queued_while_printing(plugin, api_context):
    plugin._printer.is_printing.return_value = True

    response = plugin.on_api_command(
        "install", {"url": "https://example.com/p.zip", "force": "true"}
    )

    body, status = response
    assert status == 202
    assert payload(body)["queued_installs"] == [
        {"url": "https://example.com/p.zip", "force": "true"}
    ]
    # the same request again does not duplicate the entry
    plugin.on_api_command(
        "install", {"url": "https://example.com/p.zip", "force": "true"}
    )
    assert len(plugin._queued_installs) == 1
    assert plugin._install_task is None


def test_install_while_printing_requires_install_permission(
    plugin, api_context, monkeypatch
):
    plugin._printer.is_paused.return_value = True
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_PLUGINMANAGER_INSTALL",
        FakePermission(False),
    )

    with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
        plugin.on_api_command("install", {"url": "https://example.com/p.zip"})

    assert exc.value.code == 403
    assert plugin._queued_installs == []


def test_other_commands_are_refused_while_printing(plugin, api_context):
    plugin._printer.is_printing.return_value = True

    with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
        plugin.on_api_command("enable", {"plugin": "foo"})

    assert exc.value.code == 409


def test_uninstall_unknown_plugin(plugin, api_context):
    plugin._plugin_manager.plugins = {}

    with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
        plugin.on_api_command("uninstall", {"plugin": "missing"})

    assert exc.value.code == 404


def test_uninstall_delegates_to_command(plugin, api_context, monkeypatch):
    info = object()
    plugin._plugin_manager.plugins = {"foo": info}
    calls = []
    monkeypatch.setattr(
        plugin, "command_uninstall", lambda p, cleanup=False: calls.append((p, cleanup))
    )

    plugin.on_api_command("uninstall", {"plugin": "foo", "cleanup": True})

    assert calls == [(info, True)]


def test_cleanup_accepts_an_orphan(plugin, api_context, monkeypatch):
    plugin._plugin_manager.plugins = {}
    calls = []
    monkeypatch.setattr(
        plugin,
        "command_cleanup",
        lambda p, include_disabled=False: calls.append((p, include_disabled)),
    )

    plugin.on_api_command("cleanup", {"plugin": "gone"})

    assert calls == [("gone", True)]


def test_cleanup_all(plugin, api_context, monkeypatch):
    calls = []
    monkeypatch.setattr(plugin, "command_cleanup_all", lambda: calls.append(True))

    plugin.on_api_command("cleanup_all", {})

    assert calls == [True]


@pytest.mark.parametrize("command", ["enable", "disable"])
def test_toggle_unknown_plugin(plugin, api_context, command):
    plugin._plugin_manager.plugins = {}

    with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
        plugin.on_api_command(command, {"plugin": "missing"})

    assert exc.value.code == 404


def test_toggle_dispatches_to_command_toggle(plugin, api_context, monkeypatch):
    info = object()
    plugin._plugin_manager.plugins = {"foo": info}
    calls = []
    monkeypatch.setattr(
        plugin, "command_toggle", lambda p, command: calls.append((p, command))
    )

    plugin.on_api_command("disable", {"plugin": "foo"})

    assert calls == [(info, "disable")]


def test_clear_queued_plugin_matches_partial_data(plugin, api_context):
    plugin._queued_installs = [
        {"url": "a", "force": True},
        {"url": "b"},
    ]

    response = plugin.on_api_command("clear_queued_plugin", {"plugin": {"url": "a"}})

    body, status = response
    assert status == 202
    assert payload(body)["queued_installs"] == [{"url": "b"}]


def test_clear_queued_installs(plugin, api_context):
    plugin._queued_installs = [{"url": "a"}, {"url": "b"}]

    response = plugin.on_api_command("clear_queued_installs", {})

    body, status = response
    assert status == 202
    assert payload(body)["queued_installs"] == []
    assert plugin._queued_installs == []


def test_commands_require_manage_permission(plugin, api_context, monkeypatch):
    set_manage_allowed(monkeypatch, False)

    with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
        plugin.on_api_command("cleanup_all", {})

    assert exc.value.code == 403
