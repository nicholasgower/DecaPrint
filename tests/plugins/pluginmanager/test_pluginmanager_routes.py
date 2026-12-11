"""Blueprint routes of the Plugin Manager.

The permission decorators are bypassed with ``inspect.unwrap`` because the
permission wiring itself is covered by the server API suite; these tests are
about the response bodies and the upload preconditions.
"""

import inspect
import json
import os

import flask
import pytest

import octoprint.plugins.pluginmanager as pluginmanager_module
import octoprint.server.util.flask as flask_util
from octoprint.access.permissions import Permissions


class FakePermission:
    def can(self):
        return True


class FakePipCaller:
    available = True
    version_string = "24.0"
    install_dir = "/tmp/site"
    use_user = False
    virtual_env = False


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


class DummyTempDir:
    """A TemporaryDirectory without a finalizer, so explicit cleanup is enough."""

    def __init__(self, path):
        self.name = str(path)
        os.makedirs(self.name, exist_ok=True)

    def __fspath__(self):
        return self.name

    def cleanup(self):
        pass


def call_route(plugin, name, **kwargs):
    return inspect.unwrap(getattr(plugin, name))(plugin, **kwargs)


@pytest.fixture
def routes(plugin, monkeypatch):
    for key in (
        "PLUGIN_PLUGINMANAGER_MANAGE",
        "PLUGIN_PLUGINMANAGER_LIST",
        "PLUGIN_PLUGINMANAGER_INSTALL",
    ):
        monkeypatch.setitem(Permissions.permissions, key, FakePermission())
    monkeypatch.setattr(flask_util, "ensure_credentials_checked_recently", lambda: None)
    plugin._pip_caller = FakePipCaller()
    RecordedThread.instances = []
    monkeypatch.setattr(pluginmanager_module.threading, "Thread", RecordedThread)
    app = flask.Flask(__name__)
    with app.test_request_context("/"):
        yield plugin


def body(response):
    return json.loads(response.get_data(as_text=True))


def test_plugin_list_only_contains_enabled_plugins(plugin, plugin_info_factory, routes):
    enabled = plugin_info_factory(key="foo", version="1.2.3")
    disabled = plugin_info_factory(key="bar", version="0.1", enabled=False)
    plugin._plugin_manager.plugins = {"foo": enabled, "bar": disabled}

    response = call_route(plugin, "retrieve_plugin_list")

    assert body(response) == {"foo": "1.2.3"}


def test_plugin_response_describes_environment(plugin, plugin_info_factory, routes):
    plugin._plugin_manager.plugins = {"foo": plugin_info_factory(key="foo")}

    data = plugin._plugin_response()

    assert data["plugins"][0]["key"] == "foo"
    assert data["pip"]["available"] is True
    assert data["pip"]["version"] == "24.0"
    assert data["online"] is True
    assert ".zip" in data["supported_extensions"]["archive"]


def test_get_plugins_hides_configured_and_hidden_bundled_plugins(
    plugin, plugin_info_factory, routes
):
    visible = plugin_info_factory(key="visible")
    hidden = plugin_info_factory(key="hidden", hidden=True, bundled=True)
    configured = plugin_info_factory(key="configured")
    plugin._plugin_manager.plugins = {
        "visible": visible,
        "hidden": hidden,
        "configured": configured,
    }
    plugin._settings.set(["hidden"], ["configured"])

    assert [entry["key"] for entry in plugin._get_plugins()] == ["visible"]


def test_retrieve_plugins_refreshes_stale_notices_in_the_background(
    plugin, routes, monkeypatch
):
    plugin._plugin_manager.plugins = {}
    refreshed = []
    monkeypatch.setattr(plugin, "_refresh_notices", lambda: refreshed.append(True))
    plugin._notices_mtime = None

    response = call_route(plugin, "retrieve_plugins")

    # the read does not wait for the network
    assert refreshed == []
    assert len(RecordedThread.instances) == 1
    thread = RecordedThread.instances[0]
    assert thread.started
    assert thread.daemon

    # ... but the refresh is queued and the next read sees its result
    thread.target()
    assert refreshed == [True]
    assert plugin._notices_refreshing is False

    data = body(response)
    assert data["plugins"] == []
    assert data["pip"]["available"] is True


def test_retrieve_plugins_recovers_when_a_background_refresh_fails(
    plugin, routes, monkeypatch
):
    plugin._plugin_manager.plugins = {}
    plugin._notices_mtime = None

    def boom():
        raise RuntimeError("offline")

    monkeypatch.setattr(plugin, "_refresh_notices", boom)

    call_route(plugin, "retrieve_plugins")
    assert len(RecordedThread.instances) == 1
    RecordedThread.instances[0].target()

    assert plugin._notices_refreshing is False

    call_route(plugin, "retrieve_plugins")
    assert len(RecordedThread.instances) == 2


def test_retrieve_plugins_starts_only_one_refresh(plugin, routes, monkeypatch):
    plugin._plugin_manager.plugins = {}
    monkeypatch.setattr(plugin, "_refresh_notices", lambda: None)
    plugin._notices_mtime = None
    plugin._notices_refreshing = True

    call_route(plugin, "retrieve_plugins")

    assert RecordedThread.instances == []


def test_retrieve_plugins_refreshes_notices_when_asked(plugin, routes, monkeypatch):
    plugin._plugin_manager.plugins = {}
    refreshed = []
    monkeypatch.setattr(plugin, "_refresh_notices", lambda: refreshed.append(True))

    app = flask.Flask(__name__)
    with app.test_request_context("/?refresh=true"):
        response = call_route(plugin, "retrieve_plugins")

    assert refreshed == [True]
    # an explicit refresh does not need a background thread
    assert RecordedThread.instances == []
    assert body(response)["plugins"] == []


def test_retrieve_specific_plugin(plugin, plugin_info_factory, routes):
    info = plugin_info_factory(key="foo")
    plugin._plugin_manager.get_plugin_info.return_value = info

    response = call_route(plugin, "retrieve_specific_plugin", key="foo")

    assert body(response)["plugin"]["key"] == "foo"


def test_retrieve_unknown_plugin_is_404(plugin, routes):
    plugin._plugin_manager.get_plugin_info.return_value = None

    with pytest.raises(Exception) as exc:
        call_route(plugin, "retrieve_specific_plugin", key="missing")

    assert getattr(exc.value, "code", None) == 404


def test_retrieve_orphans(plugin, routes, monkeypatch):
    monkeypatch.setattr(plugin, "_get_orphans", lambda refresh=False: {"gone": []})

    response = call_route(plugin, "retrieve_plugin_orphans")

    assert body(response) == {"orphan_data": {"gone": []}}


def test_retrieve_repository(plugin, routes, monkeypatch):
    monkeypatch.setattr(plugin, "_is_repository_cache_valid", lambda mtime=None: True)
    plugin._repository_available = True
    plugin._repository_plugins = [{"id": "foo"}]

    response = call_route(plugin, "retrieve_plugin_repository")

    assert body(response) == {
        "repository": {"available": True, "plugins": [{"id": "foo"}]}
    }


def test_export_plugin_list_is_an_attachment(plugin, routes, monkeypatch):
    monkeypatch.setattr(
        plugin, "generate_plugins_json", lambda *args, **kwargs: [{"key": "foo"}]
    )

    response = call_route(plugin, "export_plugin_list")

    assert body(response) == [{"key": "foo"}]
    assert "plugin_list.json" in response.headers["Content-Disposition"]


def test_upload_starts_an_install(plugin, routes, tmp_path, monkeypatch):
    upload = tmp_path / "plugin.zip"
    upload.write_bytes(b"PK")
    installs = []
    monkeypatch.setattr(
        plugin, "command_install", lambda **kwargs: installs.append(kwargs)
    )
    uploadtemp = tmp_path / "uploadtemp"
    monkeypatch.setattr(
        pluginmanager_module.tempfile,
        "TemporaryDirectory",
        lambda: DummyTempDir(uploadtemp),
    )

    with flask.Flask(__name__).test_request_context(
        "/upload",
        method="POST",
        data={"file.path": str(upload), "file.name": "plugin.zip"},
    ):
        response = call_route(plugin, "upload_file")

    assert body(response) == {"in_progress": True}
    thread = RecordedThread.instances[-1]
    assert thread.started is True
    assert thread.daemon is True
    assert thread.kwargs["force"] is False
    # let the recorded install finish so the temporary folder is cleaned up
    thread.target(*thread.args, **thread.kwargs)
    assert installs[0]["name"] == "plugin.zip"


def test_upload_requires_a_file(plugin, routes):
    with (
        flask.Flask(__name__).test_request_context("/upload", method="POST", data={}),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "upload_file")

    assert getattr(exc.value, "code", None) == 400


def test_upload_rejects_unknown_extension(plugin, routes, tmp_path):
    upload = tmp_path / "notes.txt"
    upload.write_text("nope", encoding="utf-8")

    with (
        flask.Flask(__name__).test_request_context(
            "/upload",
            method="POST",
            data={"file.path": str(upload), "file.name": "notes.txt"},
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "upload_file")

    assert getattr(exc.value, "code", None) == 400


def test_upload_refuses_while_an_install_runs(plugin, routes, tmp_path):
    upload = tmp_path / "plugin.zip"
    upload.write_bytes(b"PK")
    plugin._install_task = object()

    with (
        flask.Flask(__name__).test_request_context(
            "/upload",
            method="POST",
            data={"file.path": str(upload), "file.name": "plugin.zip"},
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "upload_file")

    assert getattr(exc.value, "code", None) == 409
