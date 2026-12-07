"""
Tests for the user session bookkeeping in ``octoprint.access.users``.

The user manager keeps track of active sessions itself; these tests cover the
lifecycle and the stale session cleanup.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2017 The OctoPrint Project - Released under terms of the AGPLv3 License"

import octoprint.access.users


def test_login_user_creates_session(user_manager):
    user_manager.add_user("alice", "secret", True)

    session_user = user_manager.login_user(user_manager.find_user("alice"))

    assert isinstance(session_user, octoprint.access.users.SessionUser)
    assert session_user.session
    assert session_user.get_name() == "alice"
    assert user_manager.validate_user_session("alice", session_user.session)
    assert user_manager.find_user(session=session_user.session) is session_user


def test_login_user_ignores_anonymous_and_non_users(user_manager):
    assert user_manager.login_user(None) is None
    assert user_manager.login_user(user_manager.anonymous_user_factory()) is None


def test_login_user_creates_one_session_per_login(user_manager):
    user_manager.add_user("alice", "secret", True)
    user = user_manager.find_user("alice")

    first = user_manager.login_user(user)
    second = user_manager.login_user(user)

    assert first.session != second.session
    assert user_manager.validate_user_session("alice", first.session)
    assert user_manager.validate_user_session("alice", second.session)


def test_validate_user_session(user_manager):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    assert user_manager.validate_user_session("alice", session_user.session)
    assert not user_manager.validate_user_session("bob", session_user.session)
    assert not user_manager.validate_user_session("alice", "unknown-session")


def test_logout_user(user_manager):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    user_manager.logout_user(session_user)

    assert not user_manager.validate_user_session("alice", session_user.session)
    assert user_manager.find_user(session=session_user.session) is None

    # logging out again must not raise
    user_manager.logout_user(session_user)


def test_remove_user_drops_its_sessions(user_manager):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    user_manager.remove_user("alice")

    assert not user_manager.validate_user_session("alice", session_user.session)
    assert user_manager._session_users_by_session == {}


def test_session_user_as_dict(user_manager):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    data = session_user.as_dict()

    assert data["name"] == "alice"
    assert data["session"] == session_user.session


def test_find_sessions_for(user_manager):
    user_manager.add_user("alice", "secret", True)
    user_manager.add_user("bob", "secret", True)
    alices_session = user_manager.login_user(user_manager.find_user("alice"))
    bobs_session = user_manager.login_user(user_manager.find_user("bob"))

    assert user_manager.find_sessions_for(lambda user: user.get_name() == "alice") == [
        alices_session
    ]
    assert set(
        session.session for session in user_manager.find_sessions_for(lambda user: True)
    ) == {alices_session.session, bobs_session.session}


def test_session_timeout(user_manager, clock):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    assert user_manager._session_timeout > 0
    clock.advance(user_manager._session_timeout + 1)

    assert not user_manager.validate_user_session("alice", session_user.session)
    assert user_manager.find_user(session=session_user.session) is None


def test_session_is_kept_alive_by_activity(user_manager, clock):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    clock.advance(user_manager._session_timeout - 100)
    # a lookup touches the session and pushes back the timeout
    assert user_manager.find_user(session=session_user.session) is session_user

    clock.advance(user_manager._session_timeout - 100)
    assert user_manager.validate_user_session("alice", session_user.session)

    clock.advance(200)
    assert not user_manager.validate_user_session("alice", session_user.session)
