"""The development-only ``--disable-login`` switch.

The flag is a convenience for local test servers, not a production login mode. The
release guard has to hold at the ``Server`` boundary as well as in the CLI, and the
default path must keep installing the normal Flask-Login loaders.
"""

from __future__ import annotations

import flask
import pytest
from _fakes.app import api_app, api_client  # noqa: F401

import octoprint.server
from octoprint.access.permissions import Permissions
from octoprint.server import Server


def test_server_refuses_disable_login_on_a_release_build(monkeypatch):
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version",
        lambda: False,
    )

    with pytest.raises(ValueError, match="Login can only be disabled"):
        Server(settings=None, plugin_manager=None, disable_login=True)


def test_disable_login_is_off_by_default(api_client):  # noqa: F811
    assert octoprint.server.disable_login is False
    assert octoprint.server.login_bypass_user is None


def test_the_bypass_user_is_an_administrator(api_client, monkeypatch):  # noqa: F811
    flask_app = flask.Flask("disable-login-test")
    flask_app.secret_key = "test"

    monkeypatch.setattr(octoprint.server, "app", flask_app)
    monkeypatch.setattr(
        octoprint.server, "userManager", api_client.application.user_manager
    )
    monkeypatch.setattr(octoprint.server, "disable_login", True)
    # _setup_login_manager replaces both globals; keep them scoped to this test.
    monkeypatch.setattr(octoprint.server, "login_bypass_user", None)
    monkeypatch.setattr(octoprint.server, "principals", octoprint.server.principals)
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version",
        lambda: True,
    )

    server = Server(
        settings=api_client.application.settings,
        plugin_manager=api_client.application.plugin_manager,
        allow_root=True,
        disable_login=True,
    )
    try:
        server._setup_login_manager()

        bypass = octoprint.server.login_bypass_user
        assert bypass is not None
        assert bypass.has_permission(Permissions.ADMIN)
    finally:
        server._heartbeat_timer.cancel()
