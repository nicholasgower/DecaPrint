"""
Tests for the access decorators and session signing helpers in
``octoprint.server.util.flask``.

The OctoPrint globals (``settings``, ``userManager``, ``disable_login``) are
patched per test, so a stock Flask app with Flask-Login is enough.
"""

import hashlib
import hmac
from unittest import mock

import flask
import flask_login
import pytest

from octoprint.server.util import flask as flask_util


class _User(flask_login.UserMixin):
    def __init__(self, user_id="user"):
        self.id = user_id


@pytest.fixture
def app():
    app = flask.Flask("testapp")
    app.config["SECRET_KEY"] = "secret"

    login_manager = flask_login.LoginManager()
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        if user_id == "user":
            return _User()
        return None

    @app.route("/login")
    def login():
        flask_login.login_user(_User())
        return "logged in"

    return app


@pytest.fixture
def server_globals():
    with (
        mock.patch("octoprint.server.disable_login", False),
        mock.patch("octoprint.server.userManager") as user_manager,
        mock.patch("octoprint.server.util.flask.settings") as settings,
    ):
        user_manager.has_been_customized.return_value = True
        settings.return_value.getBoolean.return_value = False
        yield settings, user_manager


def test_restricted_access_requires_login(app, server_globals):
    @app.route("/restricted")
    @flask_util.restricted_access
    def restricted():
        return "restricted"

    client = app.test_client()

    assert client.get("/restricted").status_code == 401

    assert client.get("/login").status_code == 200
    response = client.get("/restricted")
    assert response.status_code == 200
    assert response.text == "restricted"


def test_restricted_access_checks_first_run_first(app, server_globals):
    settings, user_manager = server_globals
    settings.return_value.getBoolean.return_value = True
    user_manager.has_been_customized.return_value = False

    @app.route("/restricted")
    @flask_util.restricted_access
    def restricted():
        return "restricted"

    # the first run gate aborts before Flask-Login gets to answer
    response = app.test_client().get("/restricted")
    assert response.status_code == 403


@pytest.mark.parametrize(
    "disable_login, first_run, customized, expected",
    [
        pytest.param(False, False, False, 200, id="not first run"),
        pytest.param(False, True, True, 200, id="customized"),
        pytest.param(False, True, False, 403, id="first run, not customized"),
        pytest.param(True, True, False, 200, id="disable login"),
    ],
)
def test_no_firstrun_access(
    app, server_globals, disable_login, first_run, customized, expected
):
    settings, user_manager = server_globals
    settings.return_value.getBoolean.return_value = first_run
    user_manager.has_been_customized.return_value = customized

    @app.route("/view")
    @flask_util.no_firstrun_access
    def view():
        return "ok"

    with mock.patch("octoprint.server.disable_login", disable_login):
        response = app.test_client().get("/view")

    assert response.status_code == expected


def test_no_firstrun_access_without_user_manager(app, server_globals):
    settings, _ = server_globals
    settings.return_value.getBoolean.return_value = True

    @app.route("/view")
    @flask_util.no_firstrun_access
    def view():
        return "ok"

    with (
        mock.patch("octoprint.server.disable_login", False),
        mock.patch("octoprint.server.userManager", None),
    ):
        response = app.test_client().get("/view")

    assert response.status_code == 403


@pytest.mark.parametrize(
    "first_run, customized, expected",
    [
        pytest.param(True, False, 200, id="first run"),
        pytest.param(True, True, 403, id="customized"),
        pytest.param(False, False, 403, id="not first run"),
    ],
)
def test_firstrun_only_access(app, server_globals, first_run, customized, expected):
    settings, user_manager = server_globals
    settings.return_value.getBoolean.return_value = first_run
    user_manager.has_been_customized.return_value = customized

    @app.route("/view")
    @flask_util.firstrun_only_access
    def view():
        return "ok"

    assert app.test_client().get("/view").status_code == expected


def test_firstrun_only_access_without_user_manager(app, server_globals):
    settings, _ = server_globals
    settings.return_value.getBoolean.return_value = True

    @app.route("/view")
    @flask_util.firstrun_only_access
    def view():
        return "ok"

    with mock.patch("octoprint.server.userManager", None):
        response = app.test_client().get("/view")

    assert response.status_code == 200


def test_session_signature(app):
    with app.app_context(), mock.patch("octoprint.server.userManager") as user_manager:
        user_manager.signature_key_for_user.return_value = "key"

        signature = flask_util.session_signature("user", "session")

        expected = hmac.new(b"key", b"session", hashlib.sha512).hexdigest()
        assert signature == expected
        assert flask_util.validate_session_signature(signature, "user", "session")

        assert not flask_util.validate_session_signature(
            signature, "user", "other-session"
        )
        assert not flask_util.validate_session_signature(
            "not-the-signature", "user", "session"
        )
        assert not flask_util.validate_session_signature("short", "user", "session")


def test_session_signature_uses_user_specific_key(app):
    with app.app_context(), mock.patch("octoprint.server.userManager") as user_manager:
        user_manager.signature_key_for_user.side_effect = (
            lambda user, secret: f"{user}:{secret}"
        )

        first = flask_util.session_signature("user1", "session")
        second = flask_util.session_signature("user2", "session")

    assert first != second
    user_manager.signature_key_for_user.assert_any_call("user1", "secret")
    user_manager.signature_key_for_user.assert_any_call("user2", "secret")
