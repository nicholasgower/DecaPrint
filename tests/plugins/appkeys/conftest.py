"""Fixtures for the Application Keys plugin tests."""

import os
from unittest import mock

import pytest

import octoprint.plugins.appkeys
from octoprint.plugins.appkeys import AppKeysPlugin


class FakeUserManager:
    def __init__(self):
        self.users = {}

    def add(self, user_id):
        user = mock.Mock()
        user.get_id.return_value = user_id
        user.get_name.return_value = user_id
        self.users[user_id] = user
        return user

    def find_user(self, userid=None, **kwargs):
        return self.users.get(userid)


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    instance = AppKeysPlugin()
    instance._identifier = "appkeys"
    instance._basefolder = os.path.dirname(octoprint.plugins.appkeys.__file__)
    instance._plugin_manager = mock.MagicMock()
    instance._logger = mock.MagicMock()
    instance._user_manager = FakeUserManager()
    instance._key_path = str(tmp_path / "keys.yaml")

    yield instance

    for pending in list(instance._pending_decisions):
        if getattr(pending, "poll_timeout", None) is not None:
            pending.poll_timeout.cancel()


@pytest.fixture
def app(plugin):
    import flask

    blueprint = plugin.get_blueprint()
    application = flask.Flask(__name__)
    application.config["TESTING"] = True
    application.register_blueprint(
        blueprint, url_prefix="/plugin/appkeys", name_prefix="plugin"
    )
    return application


@pytest.fixture
def client(app, monkeypatch):
    import octoprint.server

    monkeypatch.setattr(octoprint.server, "disable_login", True)
    with app.test_client() as test_client:
        yield test_client
