"""
Tests for session signatures, remember me cookies and credential rechecks.

These cover the helpers in ``octoprint.server.util.flask`` that every
authenticated request depends on.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2017 The OctoPrint Project - Released under terms of the AGPLv3 License"

from datetime import datetime, timedelta, timezone

import flask
import pytest
import time_machine
from flask_login.utils import encode_cookie
from werkzeug.exceptions import Forbidden

import octoprint.server
import octoprint.server.util.flask as flask_util
from octoprint.access.users import UnknownUser


def _login_session(user_manager, username):
    """Log a user in through the user manager and store its session in flask."""
    session_user = user_manager.login_user(user_manager.find_user(username))
    flask.session["usersession.id"] = session_user.session
    flask.session["usersession.signature"] = flask_util.session_signature(
        username, session_user.session
    )
    flask.session["login_mechanism"] = "password"
    return session_user


# ~~ session signatures


def test_session_signature_is_stable(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)
    user_manager.add_user("bob", "secret", True)

    with flask_app.app_context():
        signature = flask_util.session_signature("alice", "session")

        assert len(signature) == 128
        int(signature, 16)
        assert flask_util.session_signature("alice", "session") == signature
        assert flask_util.session_signature("alice", "other-session") != signature
        assert flask_util.session_signature("bob", "session") != signature


def test_session_signature_for_unknown_user(flask_app):
    with flask_app.app_context():
        with pytest.raises(UnknownUser):
            flask_util.session_signature("ghost", "session")


def test_validate_session_signature(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.app_context():
        signature = flask_util.session_signature("alice", "session")
        assert flask_util.validate_session_signature(signature, "alice", "session")

        assert not flask_util.validate_session_signature(
            signature, "alice", "other-session"
        )
        assert not flask_util.validate_session_signature(
            signature[:-1], "alice", "session"
        )
        assert not flask_util.validate_session_signature("", "alice", "session")

        tampered = ("0" if signature[0] != "0" else "1") + signature[1:]
        assert not flask_util.validate_session_signature(tampered, "alice", "session")


def test_session_signature_rotates_with_password(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.app_context():
        signature = flask_util.session_signature("alice", "session")
        assert flask_util.validate_session_signature(signature, "alice", "session")

        user_manager.change_user_password("alice", "new-secret")

        assert not flask_util.validate_session_signature(signature, "alice", "session")


# ~~ remember me cookies


def test_remember_me_cookie_roundtrip(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.app_context():
        cookie = flask_util.encode_remember_me_cookie("alice|some-hash")

        assert cookie
        name, created, _ = cookie.split("|")
        assert name == "alice"
        assert abs(float(created) - datetime.now(timezone.utc).timestamp()) < 60
        assert flask_util.decode_remember_me_cookie(cookie) == encode_cookie("alice")


def test_remember_me_cookie_for_unknown_user(flask_app):
    with flask_app.app_context():
        assert flask_util.encode_remember_me_cookie("ghost|some-hash") == ""

        with pytest.raises(ValueError):
            flask_util.decode_remember_me_cookie("")


@pytest.mark.parametrize(
    "cookie",
    [
        "",
        "alice",
        "alice|created|signature|extra",
        "alice|not-a-timestamp|signature",
    ],
)
def test_remember_me_cookie_invalid(flask_app, user_manager, cookie):
    user_manager.add_user("alice", "secret", True)

    with flask_app.app_context():
        with pytest.raises(ValueError):
            flask_util.decode_remember_me_cookie(cookie)


def test_remember_me_cookie_tampering(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.app_context():
        cookie = flask_util.encode_remember_me_cookie("alice|some-hash")
        body, signature = cookie.rsplit(".", 1)
        tampered = body[:-2] + ("AA" if body[-2:] != "AA" else "BB") + "." + signature

        with pytest.raises(ValueError):
            flask_util.decode_remember_me_cookie(tampered)


def test_remember_me_cookie_expiry(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    with flask_app.app_context(), time_machine.travel(start) as traveller:
        cookie = flask_util.encode_remember_me_cookie("alice|some-hash")

        traveller.shift(timedelta(seconds=3599))
        assert flask_util.decode_remember_me_cookie(cookie)

        traveller.shift(timedelta(seconds=2))
        with pytest.raises(ValueError):
            flask_util.decode_remember_me_cookie(cookie)


def test_remember_me_cookie_rotates_with_password(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.app_context():
        cookie = flask_util.encode_remember_me_cookie("alice|some-hash")

        user_manager.change_user_password("alice", "new-secret")

        with pytest.raises(ValueError):
            flask_util.decode_remember_me_cookie(cookie)


# ~~ loading a user from the flask session


def test_load_user_from_session(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        session_user = _login_session(user_manager, "alice")

        loaded = octoprint.server.load_user("alice")

        assert loaded is not None
        assert loaded.get_id() == "alice"
        assert loaded.session == session_user.session


def test_load_user_without_session(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        loaded = octoprint.server.load_user("alice")

    assert loaded is not None
    assert loaded.get_name() == "alice"


def test_load_user_rejects_tampered_signature(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        _login_session(user_manager, "alice")
        flask.session["usersession.signature"] = "0" * 128

        assert octoprint.server.load_user("alice") is None


def test_load_user_rejects_session_signed_for_another_session(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        _login_session(user_manager, "alice")
        flask.session["usersession.id"] = "a-different-session"

        assert octoprint.server.load_user("alice") is None


def test_load_user_rejects_disabled_user(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        _login_session(user_manager, "alice")

        user_manager.change_user_activation("alice", False)

        assert octoprint.server.load_user("alice") is None


def test_load_user_rejects_signature_after_password_change(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        _login_session(user_manager, "alice")

        user_manager.change_user_password("alice", "new-secret")

        assert octoprint.server.load_user("alice") is None


def test_load_user_rejects_unknown_fresh_session(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        flask.session["_fresh"] = True
        flask.session["usersession.id"] = "unknown-session"
        flask.session["usersession.signature"] = flask_util.session_signature(
            "alice", "unknown-session"
        )

        assert octoprint.server.load_user("alice") is None


def test_load_user_unknown_and_internal(flask_app, user_manager):
    with flask_app.test_request_context("/"):
        assert octoprint.server.load_user(None) is None
        assert octoprint.server.load_user("ghost") is None

        internal = octoprint.server.load_user("_internal")

    assert internal is not None
    assert internal.get_name() == "_internal"


# ~~ passive login


def test_passive_login_of_anonymous_user(flask_app, user_manager):
    with flask_app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        flask.g._login_user = user_manager.anonymous_user_factory()
        data = flask_util.passive_login().get_json()

    assert data["needs"]["group"] == ["guests"]
    assert data["_is_external_client"] is False
    assert data["_credentials_seen"] is False
    assert data["_credentials_recheck_supported"] is False
    assert "name" not in data


def test_passive_login_of_active_user(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        flask.g.identity = None
        flask.g._login_user = user_manager.find_user("alice")
        flask.session["login_mechanism"] = "password"
        data = flask_util.passive_login().get_json()

        session_id = flask.session["usersession.id"]
        signature = flask.session["usersession.signature"]

        assert flask_util.validate_session_signature(signature, "alice", session_id)
        assert user_manager.validate_user_session("alice", session_id)

    assert data["name"] == "alice"
    assert data["active"] is True
    assert data["_login_mechanism"] == "password"
    assert data["_credentials_recheck_supported"] is True


def test_passive_login_of_disabled_user(flask_app, user_manager):
    user_manager.add_user("alice", "secret", False)

    with flask_app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        flask.g.identity = None
        flask.g._login_user = user_manager.find_user("alice")
        data = flask_util.passive_login().get_json()

        assert "usersession.id" not in flask.session

    assert data["needs"]["group"] == ["guests"]
    assert "name" not in data


# ~~ credential rechecks


@pytest.mark.parametrize("login_mechanism", [None, "apikey", "authheader"])
def test_credentials_checked_recently_without_recheck_support(
    flask_app, user_manager, login_mechanism
):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        flask.g._login_user = user_manager.find_user("alice")
        if login_mechanism is not None:
            flask.session["login_mechanism"] = login_mechanism

        assert flask_util.credentials_checked_recently() is True


def test_credentials_checked_recently_with_disable_login(
    flask_app, user_manager, monkeypatch
):
    user_manager.add_user("alice", "secret", True)
    monkeypatch.setattr(octoprint.server, "disable_login", True)

    with flask_app.test_request_context("/"):
        flask.g._login_user = user_manager.find_user("alice")
        flask.session["login_mechanism"] = "password"

        assert flask_util.credentials_checked_recently() is True


def test_credentials_checked_recently_with_disabled_timeout(
    flask_app, user_manager, settings_manager
):
    user_manager.add_user("alice", "secret", True)
    settings_manager.set(["accessControl", "defaultReauthenticationTimeout"], 0)

    with flask_app.test_request_context("/"):
        flask.g._login_user = user_manager.find_user("alice")
        flask.session["login_mechanism"] = "password"

        assert flask_util.credentials_checked_recently() is True


def test_credentials_checked_recently_window(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    with flask_app.test_request_context("/"), time_machine.travel(start):
        flask.g._login_user = user_manager.find_user("alice")
        flask.session["login_mechanism"] = "password"

        flask.session["credentials_seen"] = (
            datetime.now() - timedelta(minutes=4)
        ).timestamp()
        assert flask_util.credentials_checked_recently() is True

        flask.session["credentials_seen"] = (
            datetime.now() - timedelta(minutes=6)
        ).timestamp()
        assert flask_util.credentials_checked_recently() is False

        flask.session.pop("credentials_seen")
        assert flask_util.credentials_checked_recently() is False

        flask.session["credentials_seen"] = "not a timestamp"
        assert flask_util.credentials_checked_recently() is False


def test_ensure_credentials_checked_recently_aborts(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)

    with flask_app.test_request_context("/"):
        flask.g._login_user = user_manager.find_user("alice")
        flask.session["login_mechanism"] = "password"

        with pytest.raises(Forbidden) as excinfo:
            flask_util.ensure_credentials_checked_recently()

    assert excinfo.value.code == 403


def test_require_credentials_checked_recently(flask_app, user_manager):
    user_manager.add_user("alice", "secret", True)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    @flask_util.require_credentials_checked_recently
    def view():
        return "ok"

    with flask_app.test_request_context("/"), time_machine.travel(start):
        flask.g._login_user = user_manager.find_user("alice")
        flask.session["login_mechanism"] = "password"
        flask.session["credentials_seen"] = datetime.now().timestamp()

        assert view() == "ok"

        flask.session["credentials_seen"] = (
            datetime.now() - timedelta(minutes=10)
        ).timestamp()
        with pytest.raises(Forbidden):
            view()
