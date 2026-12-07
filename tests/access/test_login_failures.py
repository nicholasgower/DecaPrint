"""
Tests for login failure modes and the API key gate for deactivated users.

``octoprint.server.api.login`` is called directly so that the real login view
logic (password check, activation check, rate limit decorator) is exercised.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2017 The OctoPrint Project - Released under terms of the AGPLv3 License"

import types

import flask
import pytest
from werkzeug.exceptions import Forbidden

import octoprint.server
from octoprint.server.api import login as login_view
from octoprint.server.util import requireLoginRequestHandler


def _login(app, user_manager, username, password):
    """Call the login view with the given credentials, like a JSON POST would."""
    with app.test_request_context(
        "/api/login",
        method="POST",
        json={"user": username, "pass": password},
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    ):
        flask.g._login_user = user_manager.anonymous_user_factory()
        return login_view()


def test_login_with_wrong_password_is_rejected(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with pytest.raises(Forbidden) as excinfo:
        _login(flask_app, user_manager, "alice", "wrong")

    assert excinfo.value.code == 403


def test_login_of_unknown_user_is_rejected(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with pytest.raises(Forbidden):
        _login(flask_app, user_manager, "ghost", "secret")


def test_login_of_disabled_user_is_rejected(flask_app, user_manager):
    user_manager.add_user("alice", "secret", False)

    # the password is correct, the account is deactivated
    assert user_manager.check_password("alice", "secret")

    with pytest.raises(Forbidden) as excinfo:
        _login(flask_app, user_manager, "alice", "secret")

    assert excinfo.value.code == 403


def test_failed_login_does_not_create_a_session(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context(
        "/api/login",
        method="POST",
        json={"user": "alice", "pass": "wrong"},
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    ):
        flask.g._login_user = user_manager.anonymous_user_factory()

        with pytest.raises(Forbidden):
            login_view()

        assert "usersession.id" not in flask.session
        assert user_manager._session_users_by_session == {}


def test_login_with_correct_password_succeeds(flask_app, user_manager, monkeypatch):
    user_manager.add_user("alice", "secret", True)
    # no MFA plugin takes part in this test
    monkeypatch.setattr(
        octoprint.server,
        "pluginManager",
        types.SimpleNamespace(get_implementations=lambda mixin: []),
        raising=False,
    )

    response = _login(flask_app, user_manager, "alice", "secret")

    assert response.status_code == 200
    data = response.get_json()
    assert data["name"] == "alice"
    assert data["_login_mechanism"] == "password"
    assert data["_credentials_recheck_supported"] is True
    assert data["_credentials_seen"]


@pytest.fixture
def api_app(flask_app):
    """The test app wired like the real one for API key authentication.

    ``load_user_from_request`` resolves the ``X-Api-Key`` header (including
    plugin key validators), ``requireLoginRequestHandler`` is the ``is_active``
    gate the server installs for protected blueprints.
    """

    @flask_app.route("/api/test")
    def api_test():
        return "ok"

    flask_app.login_manager.request_loader(octoprint.server.load_user_from_request)
    flask_app.before_request(requireLoginRequestHandler)
    return flask_app


def test_api_key_of_active_user_is_accepted(api_app, user_manager):
    user_manager.add_user("alice", "secret", True)
    apikey = user_manager.generate_api_key("alice")

    response = api_app.test_client().get("/api/test", headers={"X-Api-Key": apikey})

    assert response.status_code == 200


def test_api_key_of_disabled_user_is_rejected(api_app, user_manager):
    user_manager.add_user("alice", "secret", False)
    apikey = user_manager.generate_api_key("alice")

    # the key still resolves to the account ...
    assert user_manager.find_user(apikey=apikey).get_name() == "alice"
    assert user_manager.find_user(apikey=apikey).is_active is False

    # ... but an authenticated request is refused because the account is inactive
    client = api_app.test_client()
    assert client.get("/api/test", headers={"X-Api-Key": apikey}).status_code == 403

    user_manager.change_user_activation("alice", True)
    assert client.get("/api/test", headers={"X-Api-Key": apikey}).status_code == 200


def test_request_without_api_key_is_rejected(api_app, user_manager):
    # without a customized user manager the first run setup is open, so a user
    # has to exist for the login gate to apply
    user_manager.add_user("alice", "secret", True)

    response = api_app.test_client().get("/api/test")

    assert response.status_code == 403
