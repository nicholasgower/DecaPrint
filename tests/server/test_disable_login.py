"""The development-only ``--disable-login`` switch.

The flag is a convenience for local test servers, not a production login mode. The
release guard has to hold at the ``Server`` boundary as well as in the CLI, and the
default path must keep installing the normal Flask-Login loaders.
"""

from __future__ import annotations

import flask
import flask_login
import pytest

import octoprint.plugin
import octoprint.server
import octoprint.settings
from octoprint.access.groups import FilebasedGroupManager
from octoprint.access.permissions import Permissions
from octoprint.access.users import FilebasedUserManager
from octoprint.plugin import PluginManager
from octoprint.server import Server


def _user_manager(basedir, settings_manager):
    groups = FilebasedGroupManager(path=str(basedir / "groups.yaml"))
    return FilebasedUserManager(
        groups, path=str(basedir / "users.yaml"), settings=settings_manager
    )


def _build_server(settings, user_manager, monkeypatch, *, disable_login):
    flask_app = flask.Flask("disable-login-test")
    flask_app.secret_key = "test"

    manager = PluginManager(
        plugin_folders=[],
        plugin_bases=[],
        plugin_entry_points=[],
        plugin_disabled_list=[],
    )
    monkeypatch.setattr(octoprint.settings, "_instance", settings)
    monkeypatch.setattr(octoprint.plugin, "_instance", manager)
    monkeypatch.setattr(octoprint.server, "app", flask_app)
    monkeypatch.setattr(octoprint.server, "userManager", user_manager)
    monkeypatch.setattr(octoprint.server, "disable_login", disable_login)
    # _setup_login_manager replaces these globals; keep them scoped to the test.
    monkeypatch.setattr(octoprint.server, "login_bypass_user", None)
    monkeypatch.setattr(
        octoprint.server,
        "principals",
        getattr(octoprint.server, "principals", None),
        raising=False,
    )
    monkeypatch.setattr(
        octoprint.server,
        "loginManager",
        getattr(octoprint.server, "loginManager", None),
        raising=False,
    )

    server = Server(
        settings=settings,
        plugin_manager=manager,
        allow_root=True,
        disable_login=disable_login,
    )
    return server, flask_app


def test_server_refuses_disable_login_on_a_release_build(monkeypatch):
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version",
        lambda: False,
    )

    with pytest.raises(ValueError, match="Login can only be disabled"):
        Server(settings=None, plugin_manager=None, disable_login=True)


def test_disable_login_is_off_by_default(basedir, settings_manager, monkeypatch):
    server, flask_app = _build_server(
        settings_manager,
        _user_manager(basedir, settings_manager),
        monkeypatch,
        disable_login=False,
    )
    try:
        server._setup_login_manager()

        assert octoprint.server.login_bypass_user is None
        with flask_app.test_request_context("/"):
            assert flask_login.current_user.is_anonymous
    finally:
        server._heartbeat_timer.cancel()


def test_the_bypass_user_is_an_administrator(basedir, settings_manager, monkeypatch):
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version",
        lambda: True,
    )
    server, flask_app = _build_server(
        settings_manager,
        _user_manager(basedir, settings_manager),
        monkeypatch,
        disable_login=True,
    )
    try:
        server._setup_login_manager()

        bypass = octoprint.server.login_bypass_user
        assert bypass is not None
        assert bypass.has_permission(Permissions.ADMIN)

        with flask_app.test_request_context("/"):
            assert flask_login.current_user.get_id() == bypass.get_id()
            assert flask_login.current_user.has_permission(Permissions.ADMIN)
    finally:
        server._heartbeat_timer.cancel()
