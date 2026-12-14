"""Tests for the bundled logging plugin.

Covers log level reading/writing, runtime level changes, invalid input
filtering, log file listing/deletion, path traversal protection and the
permission-gated HTTP API.
"""

import logging as std_logging
import os
from pathlib import Path
from unittest import mock

import flask
import pytest

from octoprint.access.permissions import Permissions
from octoprint.plugin import PluginSettings
from octoprint.plugins import logging as logging_plugin_module
from octoprint.plugins.logging import LoggingPlugin
from octoprint.util import yaml as yaml_util


class FakePermission:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


@pytest.fixture
def plugin(settings_manager, monkeypatch):
    instance = LoggingPlugin()
    instance._identifier = "logging"
    instance._basefolder = os.path.dirname(logging_plugin_module.__file__)
    instance._settings = PluginSettings(
        settings_manager, "logging", defaults=instance.get_settings_defaults()
    )
    instance._logger = std_logging.getLogger("tests.logging_plugin")
    monkeypatch.setattr(logging_plugin_module, "settings", lambda: settings_manager)
    return instance


@pytest.fixture
def app(plugin, monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_LOGGING_MANAGE", FakePermission(True)
    )
    import octoprint.server

    monkeypatch.setattr(octoprint.server, "disable_login", True)
    application = flask.Flask(__name__)
    application.config["TESTING"] = True
    application.add_url_rule("/", "index", lambda: "")
    application.register_blueprint(
        plugin.get_blueprint(),
        url_prefix="/plugin/logging",
        name_prefix="plugin",
    )
    return application


def write_logging_config(plugin, config):
    path = plugin._get_logging_file()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    yaml_util.save_to_file(config, path=path)
    return path


def cleanup_logger(name):
    logger = std_logging.getLogger(name)
    logger.setLevel(std_logging.NOTSET)
    std_logging.Logger.manager.loggerDict.pop(name, None)


def test_plugin_metadata_and_assets(plugin):
    assert plugin.get_settings_defaults() == {"plugintimings_log_warning": True}
    permissions = plugin.get_additional_permissions()
    assert [p["key"] for p in permissions] == ["MANAGE"]
    assert permissions[0]["roles"] == ["manage"]
    assert plugin.is_blueprint_protected() is False
    assert plugin.is_blueprint_csrf_protected() is True
    templates = plugin.get_template_configs()
    assert {t["type"] for t in templates} == {"navbar", "settings"}
    assert any(t.get("suffix") == "_plugintimingslog" for t in templates)
    assets = plugin.get_assets()
    assert set(assets) == {"js", "clientjs", "less", "css"}


def test_is_managed_logger(plugin):
    assert plugin._is_managed_logger("octoprint") is True
    assert plugin._is_managed_logger("octoprint.plugins.logging") is True
    assert plugin._is_managed_logger("tornado.application") is True
    assert plugin._is_managed_logger("custom.logger") is False
    assert not plugin._is_managed_logger("")
    assert not plugin._is_managed_logger(None)


def test_logging_config_and_levels_missing_and_malformed(plugin):
    path = plugin._get_logging_file()
    assert not os.path.exists(path)
    assert plugin._get_logging_config() == {}
    assert plugin._get_logging_levels() == {}

    Path(path).write_text("", encoding="utf-8")
    assert plugin._get_logging_levels() == {}

    Path(path).write_text("- one\n- two\n", encoding="utf-8")
    assert plugin._get_logging_levels() == {}

    write_logging_config(
        plugin,
        {
            "loggers": {
                "octoprint.one": {"level": "DEBUG"},
                "octoprint.no_level": {"handlers": ["h"]},
                "octoprint.not_a_dict": "DEBUG",
                "thirdparty": {"level": "ERROR"},
            }
        },
    )
    assert plugin._get_logging_levels() == {
        "octoprint.one": "DEBUG",
        "thirdparty": "ERROR",
    }


def test_set_logging_levels_filters_writes_and_updates_runtime(plugin):
    existing = "octoprint.test_logging_existing"
    new = "octoprint.test_logging_new"
    empty = "octoprint.test_logging_empty"
    try:
        std_logging.getLogger(existing).setLevel(std_logging.DEBUG)
        write_logging_config(
            plugin,
            {
                "version": 1,
                "loggers": {
                    existing: {"level": "DEBUG", "handlers": ["console"]},
                    empty: {"level": "WARNING"},
                    "thirdparty": {"level": "DEBUG"},
                },
            },
        )

        plugin._set_logging_levels(
            {
                existing: "ERROR",
                new: "DEBUG",
                "octoprint.invalid_level": "LOUD",
                "thirdparty": "ERROR",
                "": "INFO",
            }
        )

        config = plugin._get_logging_config()
        assert config["version"] == 1
        assert config["loggers"][existing] == {
            "handlers": ["console"],
            "level": "ERROR",
        }
        assert config["loggers"][new] == {"level": "DEBUG"}
        assert config["loggers"]["thirdparty"] == {"level": "DEBUG"}
        assert empty not in config["loggers"]
        assert "octoprint.invalid_level" not in config["loggers"]
        assert plugin._get_logging_levels() == {
            existing: "ERROR",
            new: "DEBUG",
            "thirdparty": "DEBUG",
        }
        assert std_logging.getLogger(existing).level == std_logging.ERROR
        assert std_logging.getLogger(new).level == std_logging.DEBUG
    finally:
        for name in (existing, new, empty, "octoprint.invalid_level"):
            cleanup_logger(name)


def test_clear_logging_levels_resets_managed_loggers_only(plugin):
    configured = "octoprint.test_logging_clear"
    empty = "octoprint.test_logging_clear_empty"
    try:
        std_logging.getLogger(configured).setLevel(std_logging.DEBUG)
        write_logging_config(
            plugin,
            {
                "loggers": {
                    configured: {"level": "DEBUG", "handlers": ["h"]},
                    empty: {"level": "WARNING"},
                    "thirdparty": {"level": "DEBUG"},
                }
            },
        )

        plugin._set_logging_levels({})

        config = plugin._get_logging_config()
        assert config["loggers"] == {
            configured: {"handlers": ["h"]},
            "thirdparty": {"level": "DEBUG"},
        }
        assert std_logging.getLogger(configured).level == std_logging.INFO
    finally:
        for name in (configured, empty):
            cleanup_logger(name)


def test_list_log_files_route_only_returns_visible_log_files(
    plugin, app, settings_manager
):
    logs = Path(settings_manager.getBaseFolder("logs"))
    (logs / "app.log").write_text("hello world", encoding="utf-8")
    (logs / ".hidden.log").write_text("secret", encoding="utf-8")
    (logs / "notes.txt").write_text("text", encoding="utf-8")
    (logs / "dir.log").mkdir()

    with app.test_client() as client:
        response = client.get("/plugin/logging/logs")

    assert response.status_code == 200
    data = response.get_json()
    assert set(data) == {"files", "free", "total"}
    assert isinstance(data["free"], int)
    assert isinstance(data["total"], int)
    assert [f["name"] for f in data["files"]] == ["app.log"]
    entry = data["files"][0]
    assert entry["size"] == len("hello world")
    assert isinstance(entry["date"], int)
    assert entry["refs"]["resource"].endswith("/plugin/logging/logs/app.log")
    assert entry["refs"]["download"].endswith("/downloads/logs/app.log")


def test_get_all_route_reports_logs_setup_and_timings(plugin, app, settings_manager):
    logs = Path(settings_manager.getBaseFolder("logs"))
    (logs / "app.log").write_text("log", encoding="utf-8")
    std_logging.getLogger("octoprint.test_logging_route")
    std_logging.getLogger("custom.unmanaged_route")
    try:
        with app.test_client() as client:
            response = client.get("/plugin/logging/")

        assert response.status_code == 200
        data = response.get_json()
        assert set(data) == {"logs", "setup", "plugintimings_log"}
        assert {"files", "free", "total"} == set(data["logs"])
        assert "octoprint.test_logging_route" in data["setup"]["loggers"]
        assert "custom.unmanaged_route" not in data["setup"]["loggers"]
        assert isinstance(data["setup"]["levels"], dict)
        assert isinstance(data["plugintimings_log"]["enabled"], bool)
    finally:
        cleanup_logger("octoprint.test_logging_route")
        cleanup_logger("custom.unmanaged_route")


def test_setup_and_levels_routes(plugin, app):
    with app.test_client() as client:
        setup = client.get("/plugin/logging/setup")
        levels = client.get("/plugin/logging/setup/levels")
    assert setup.status_code == 200
    assert {"loggers", "levels"} == set(setup.get_json())
    assert levels.status_code == 200
    assert levels.get_json() == {}


def test_put_levels_route_updates_config_and_filters_invalid(plugin, app):
    route_logger = "octoprint.test_logging_route_level"
    other_logger = "octoprint.test_logging_route_other"
    try:
        with app.test_client() as client:
            first = client.put(
                "/plugin/logging/setup/levels",
                json={route_logger: "DEBUG"},
            )
            assert first.status_code == 200
            assert first.get_json() == {route_logger: "DEBUG"}
            assert std_logging.getLogger(route_logger).level == std_logging.DEBUG
            assert plugin._get_logging_levels()[route_logger] == "DEBUG"

            second = client.put(
                "/plugin/logging/setup/levels",
                json={
                    route_logger: "TRACE",
                    "unmanaged": "DEBUG",
                    other_logger: "WARNING",
                },
            )
            assert second.status_code == 200
            assert second.get_json() == {other_logger: "WARNING"}
            assert plugin._get_logging_levels() == {other_logger: "WARNING"}
            assert std_logging.getLogger(route_logger).level == std_logging.INFO
            assert std_logging.getLogger(other_logger).level == std_logging.WARNING
    finally:
        cleanup_logger(route_logger)
        cleanup_logger(other_logger)


def test_put_levels_rejects_bad_content_type_malformed_and_non_object(plugin, app):
    with app.test_client() as client:
        wrong_type = client.put(
            "/plugin/logging/setup/levels",
            data='{"octoprint.x": "DEBUG"}',
            content_type="text/plain",
        )
        malformed = client.put(
            "/plugin/logging/setup/levels",
            data="{not json",
            content_type="application/json",
        )
        non_object = client.put(
            "/plugin/logging/setup/levels",
            json=["octoprint.x"],
        )

    assert wrong_type.status_code == 400
    assert "Expected content-type JSON" in wrong_type.get_data(as_text=True)
    assert malformed.status_code == 400
    assert "Malformed JSON body" in malformed.get_data(as_text=True)
    assert non_object.status_code == 400
    assert "Invalid log level configuration" in non_object.get_data(as_text=True)


def test_delete_log_removes_visible_log_file(plugin, app, settings_manager):
    logs = Path(settings_manager.getBaseFolder("logs"))
    target = logs / "app.log"
    target.write_text("bye", encoding="utf-8")

    with app.test_client() as client:
        response = client.delete("/plugin/logging/logs/app.log")

    assert response.status_code == 204
    assert not target.exists()


def test_delete_log_rejects_missing_hidden_non_log_and_traversal(
    plugin, app, settings_manager
):
    logs = Path(settings_manager.getBaseFolder("logs"))
    app_log = logs / "app.log"
    app_log.write_text("keep", encoding="utf-8")
    hidden = logs / ".hidden.log"
    hidden.write_text("secret", encoding="utf-8")
    text = logs / "notes.txt"
    text.write_text("text", encoding="utf-8")
    outside = Path(settings_manager.getBaseFolder("base")).parent / "outside.log"
    outside.write_text("outside", encoding="utf-8")

    with app.test_client() as client:
        assert client.delete("/plugin/logging/logs/missing.log").status_code == 404
        assert client.delete("/plugin/logging/logs/.hidden.log").status_code == 404
        assert client.delete("/plugin/logging/logs/notes.txt").status_code == 404
        assert client.delete("/plugin/logging/logs/..%2Foutside.log").status_code == 404
        assert client.delete("/plugin/logging/logs/..%5Coutside.log").status_code == 404

    assert hidden.exists()
    assert text.exists()
    assert outside.exists()
    assert app_log.exists()


def test_delete_log_rejects_directory_with_log_suffix(plugin, app, settings_manager):
    logs = Path(settings_manager.getBaseFolder("logs"))
    directory = logs / "directory.log"
    directory.mkdir()

    with app.test_client() as client:
        response = client.delete("/plugin/logging/logs/directory.log")

    assert response.status_code == 404
    assert directory.is_dir()


def test_logging_routes_reject_user_without_manage_permission(
    plugin, app, settings_manager, monkeypatch
):
    logs = Path(settings_manager.getBaseFolder("logs"))
    target = logs / "app.log"
    target.write_text("keep", encoding="utf-8")
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_LOGGING_MANAGE", FakePermission(False)
    )

    with app.test_client() as client:
        assert client.get("/plugin/logging/").status_code == 403
        assert client.get("/plugin/logging/logs").status_code == 403
        assert client.get("/plugin/logging/logs/app.log").status_code == 403
        assert client.delete("/plugin/logging/logs/app.log").status_code == 403
        assert client.get("/plugin/logging/setup").status_code == 403
        assert client.get("/plugin/logging/setup/levels").status_code == 403
        assert (
            client.put(
                "/plugin/logging/setup/levels",
                json={"octoprint.x": "DEBUG"},
            ).status_code
            == 403
        )

    assert target.exists()


def test_download_log_redirects_to_downloads_path(plugin, app):
    with app.test_client() as client:
        response = client.get("/plugin/logging/logs/app.log", follow_redirects=False)

    assert response.status_code == 302
    assert "/downloads/logs/app.log" in response.headers["Location"]


def test_get_usage_uses_log_folder(plugin, monkeypatch):
    usage = mock.Mock(free=123, total=456)
    called = {}

    def fake_disk_usage(path):
        called["path"] = path
        return usage

    monkeypatch.setattr("shutil.disk_usage", fake_disk_usage)

    assert plugin._get_usage() == (123, 456)
    assert called["path"] == plugin._settings.global_get_basefolder(
        "logs", check_writable=False
    )
