"""Fixtures shared by the access control tests.

The fixtures build real :class:`~octoprint.access.users.FilebasedUserManager` and
:class:`~octoprint.access.groups.FilebasedGroupManager` instances on top of a
throwaway basedir, so the tests exercise the YAML persistence layer instead of a
mock.
"""

import types

import flask
import flask_login
import pytest

import octoprint.access.groups
import octoprint.access.users
import octoprint.server
import octoprint.settings


@pytest.fixture
def groupfile(basedir):
    """Path of the ``groups.yaml`` used by the group manager fixture."""
    return basedir / "groups.yaml"


@pytest.fixture
def userfile(basedir):
    """Path of the ``users.yaml`` used by the user manager fixture."""
    return basedir / "users.yaml"


@pytest.fixture
def group_manager(groupfile):
    """A file based group manager backed by a fresh ``groups.yaml``."""
    return octoprint.access.groups.FilebasedGroupManager(path=str(groupfile))


@pytest.fixture
def user_manager(group_manager, userfile, settings_manager, monkeypatch):
    """A file based user manager backed by a fresh ``users.yaml``."""
    # production code called by the tests (passive_login, the login view, the
    # credential rechecks) goes through the global settings singleton
    monkeypatch.setattr(octoprint.settings, "_instance", settings_manager)

    return octoprint.access.users.FilebasedUserManager(
        group_manager, path=str(userfile), settings=settings_manager
    )


@pytest.fixture
def flask_app(user_manager, monkeypatch):
    """A minimal Flask app with the real user manager wired into flask-login."""
    app = flask.Flask("octoprint-access-tests")
    app.config["SECRET_KEY"] = "test-secret-key"
    # OctoPrint configures this as a number of seconds, see Server._setup_app
    app.config["REMEMBER_COOKIE_DURATION"] = 3600

    login_manager = flask_login.LoginManager(app)
    login_manager.user_loader(lambda userid: user_manager.find_user(userid))

    monkeypatch.setattr(octoprint.server, "userManager", user_manager)
    monkeypatch.setattr(octoprint.server, "disable_login", False)

    return app


class FakeClock:
    """A manually advanced clock for the session timeout code."""

    def __init__(self, start=1000.0):
        self.now = start

    def monotonic(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    """Replaces the clock used for session timeouts with a controllable one."""
    fake = FakeClock()
    # users.py only ever calls time.monotonic(), so a shim is enough
    monkeypatch.setattr(
        octoprint.access.users,
        "time",
        types.SimpleNamespace(monotonic=fake.monotonic),
    )
    return fake
