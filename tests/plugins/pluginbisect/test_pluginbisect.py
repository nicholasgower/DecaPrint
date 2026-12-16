import json
import logging
import os
from collections import OrderedDict
from types import SimpleNamespace
from unittest import mock

import flask
import pytest
import werkzeug.exceptions

import octoprint.plugin_bisect.inventory as inventory_module
import octoprint.server
from octoprint.access.permissions import Permissions, PluginOctoPrintPermission
from octoprint.plugin import PluginSettings
from octoprint.plugins import pluginbisect as pluginbisect_module
from octoprint.plugins.pluginbisect import PluginBisectPlugin


def make_inventory(*ids):
    suspects = [
        {"id": plugin_id, "name": f"Plugin {plugin_id}", "version": "1.0.0"}
        for plugin_id in ids
    ]
    return {"installed": [dict(entry) for entry in suspects], "suspects": suspects}


class FakePermission:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


@pytest.fixture
def plugin(settings_manager, monkeypatch):
    instance = PluginBisectPlugin()
    instance._identifier = "pluginbisect"
    instance._settings = PluginSettings(settings_manager, "pluginbisect")
    instance._printer = mock.MagicMock()
    instance._printer.is_printing.return_value = False
    instance._printer.is_paused.return_value = False
    instance._logger = logging.getLogger("octoprint.plugins.pluginbisect.test")

    monkeypatch.setattr(
        inventory_module,
        "scan_plugins",
        lambda settings: make_inventory("plugin_a", "plugin_b", "plugin_c", "plugin_d"),
    )
    monkeypatch.setattr(octoprint.server, "disable_login", True)
    monkeypatch.setattr(octoprint.server, "safe_mode", None)
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_PLUGINBISECT_MANAGE",
        FakePermission(True),
    )
    yield instance


def session_path(settings_manager):
    return os.path.join(
        settings_manager.getBaseFolder("data"), "plugin_bisect", "session.json"
    )


def read_session(settings_manager):
    with open(session_path(settings_manager), encoding="utf-8") as handle:
        return json.load(handle)


def write_session(settings_manager, session):
    path = session_path(settings_manager)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(session, handle)


def boot_current_round(settings_manager, safe_mode=False, completed=True, reason=None):
    session = read_session(settings_manager)
    round_data = session["rounds"][session["current_round_index"]]
    round_data["boot"] = {
        "round_id": round_data["id"],
        "started_at": "2026-01-01T00:00:00+00:00",
        "completed": completed,
        "safe_mode": safe_mode,
        "safe_mode_reason": reason if safe_mode else None,
    }
    write_session(settings_manager, session)


def request(method, path="/", json_data=None):
    app = flask.Flask(__name__)
    kwargs = {"method": method, "path": path}
    if json_data is not None:
        kwargs["json"] = json_data
    return app.test_request_context(**kwargs)


def call(plugin, method_name, method="GET", path="/", json_data=None):
    with request(method, path, json_data=json_data):
        return getattr(plugin, method_name)()


def body(response):
    return json.loads(response.get_data(as_text=True))


def test_plugin_metadata_permission_assets_and_templates(plugin):
    impl = pluginbisect_module.__plugin_implementation__
    assert isinstance(impl, PluginBisectPlugin)
    assert pluginbisect_module.__plugin_version__ == "1.0.0"
    assert ">=3.11" in pluginbisect_module.__plugin_pythoncompat__
    assert (
        pluginbisect_module.__plugin_hooks__["octoprint.access.permissions"]
        == impl.get_additional_permissions
    )

    permissions = plugin.get_additional_permissions()
    assert len(permissions) == 1
    definition = permissions[0]
    assert definition["key"] == "MANAGE"
    assert definition["roles"] == ["manage"]
    assert definition["default_groups"] == ["admins"]

    assets = plugin.get_assets()
    assert "js/pluginbisect.js" in assets["js"]
    assert "clientjs/pluginbisect.js" in assets["clientjs"]
    assert "less/pluginbisect.less" in assets["less"]
    assert "css/pluginbisect.css" in assets["css"]

    configs = plugin.get_template_configs()
    assert configs[0]["type"] == "settings"
    assert configs[0]["name"] == "Plugin Bisect"
    assert configs[0]["custom_bindings"] is True
    assert "PLUGIN_PLUGINBISECT_MANAGE" in configs[0]["data_bind"]


def test_plugin_permission_registers_admin_only_manage(plugin, monkeypatch):
    from _fakes.plugins import RecordingPluginManager

    from octoprint.server import Server

    original = OrderedDict(Permissions.permissions)
    monkeypatch.delitem(
        Permissions.permissions, "PLUGIN_PLUGINBISECT_MANAGE", raising=False
    )

    class PermissionPluginManager(RecordingPluginManager):
        def __init__(self):
            super().__init__(
                hooks={
                    "octoprint.access.permissions": {
                        "pluginbisect": plugin.get_additional_permissions
                    }
                }
            )

        def get_plugin_info(self, identifier, require_enabled=True):
            return SimpleNamespace(key="pluginbisect", name="Plugin Bisect", bundled=True)

    server = object.__new__(Server)
    server._plugin_manager = PermissionPluginManager()
    server._logger = logging.getLogger("octoprint.test.pluginbisect.permissions")
    try:
        server._setup_plugin_permissions()
        permission = Permissions.PLUGIN_PLUGINBISECT_MANAGE
        assert isinstance(permission, PluginOctoPrintPermission)
        assert permission.plugin == "pluginbisect"
        assert permission.default_groups == ["admins"]
        assert permission.dangerous is True
        assert any(
            need.value == "plugin_pluginbisect_manage" for need in permission.needs
        )
    finally:
        Permissions.permissions.clear()
        Permissions.permissions.update(original)


def test_routes_require_manage_permission(plugin, monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_PLUGINBISECT_MANAGE",
        FakePermission(False),
    )
    with request("GET", "/session"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.get_session_state()
    assert exc.value.code == 403

    with request("POST", "/session"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.start_bisect_session()
    assert exc.value.code == 403


def test_blueprint_csrf_protected(plugin):
    assert plugin.is_blueprint_csrf_protected() is True


def test_status_and_start_and_result_flow(plugin, settings_manager):
    status = body(call(plugin, "get_session_state"))
    assert status["active"] is False
    assert status["candidate_count"] == 4
    assert status["printing"] is False

    started = body(call(plugin, "start_bisect_session", method="POST"))
    assert started["active"] is True
    assert started["current_round"]["id"] == 1
    assert started["current_round"]["disabled"] == ["plugin_a", "plugin_b"]
    assert started["validity"]["invalid_reason"] == "not_started"

    # Result before restart is refused.
    with request("POST", "/session/result", {"result": "good"}):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.record_bisect_result()
    assert exc.value.code == 409

    boot_current_round(settings_manager)
    response = body(
        call(plugin, "record_bisect_result", method="POST", json_data={"result": "bad"})
    )
    assert response["finished"] is False
    assert response["status"]["active"] is True
    assert response["status"]["current_round"]["disabled"] == ["plugin_c"]

    boot_current_round(settings_manager)
    response = body(
        call(plugin, "record_bisect_result", method="POST", json_data={"result": "good"})
    )
    assert response["finished"] is True
    assert response["outcome"] == "culprit"
    assert response["culprit"]["id"] == "plugin_c"
    assert response["restored"] is True
    assert response["status"]["active"] is False
    assert response["status"]["last_report"]["outcome"] == "culprit"


def test_result_strict_json_validation(plugin, settings_manager):
    body(call(plugin, "start_bisect_session", method="POST"))
    boot_current_round(settings_manager)

    for payload in (
        None,
        [],
        {},
        {"result": "maybe"},
        {"result": "good", "extra": True},
        {"result": 1},
    ):
        with request("POST", "/session/result", payload):
            with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
                plugin.record_bisect_result()
        assert exc.value.code == 400


def test_start_refused_while_printing_or_paused(plugin):
    plugin._printer.is_printing.return_value = True
    with request("POST", "/session"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.start_bisect_session()
    assert exc.value.code == 409

    plugin._printer.is_printing.return_value = False
    plugin._printer.is_paused.return_value = True
    with request("POST", "/session"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.start_bisect_session()
    assert exc.value.code == 409


def test_start_refused_in_safe_mode(plugin, monkeypatch):
    monkeypatch.setattr(octoprint.server, "safe_mode", "flag")
    with request("POST", "/session"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.start_bisect_session()
    assert exc.value.code == 409
    assert "safe mode" in exc.value.description.lower()


def test_start_refused_with_existing_session(plugin):
    body(call(plugin, "start_bisect_session", method="POST"))
    with request("POST", "/session"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.start_bisect_session()
    assert exc.value.code == 409


def test_safe_mode_boot_blocks_result(plugin, settings_manager):
    body(call(plugin, "start_bisect_session", method="POST"))
    boot_current_round(settings_manager, safe_mode=True, reason="settings")
    with request("POST", "/session/result", {"result": "good"}):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.record_bisect_result()
    assert exc.value.code == 409
    assert "safe mode" in exc.value.description.lower()


def test_drift_blocks_result_and_abort_restores(plugin, settings_manager):
    settings_manager.set(["plugins", "_disabled"], ["pre_disabled"])
    settings_manager.save()
    body(call(plugin, "start_bisect_session", method="POST"))
    boot_current_round(settings_manager)

    settings_manager.set(["plugins", "_disabled"], ["outside_change"])
    settings_manager.save()
    with request("POST", "/session/result", {"result": "good"}):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.record_bisect_result()
    assert exc.value.code == 409
    assert "tainted" in exc.value.description.lower()

    response = body(call(plugin, "abort_bisect_session", method="POST"))
    assert response["outcome"] == "aborted"
    assert response["drifted"] is True
    assert response["restored"] is True
    assert settings_manager.get(["plugins", "_disabled"]) == ["pre_disabled"]


def test_abort_route_without_session_is_409(plugin):
    with request("POST", "/session/abort"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.abort_bisect_session()
    assert exc.value.code == 409


def test_report_routes_and_download_attachment(plugin, settings_manager, tmp_path):
    with request("GET", "/report"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.get_latest_report()
    assert exc.value.code == 404

    with request("GET", "/report/download"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.download_latest_report()
    assert exc.value.code == 404

    body(call(plugin, "start_bisect_session", method="POST"))
    boot_current_round(settings_manager)
    response = body(
        call(
            plugin,
            "record_bisect_result",
            method="POST",
            json_data={"result": "good"},
        )
    )
    assert response["finished"] is False
    boot_current_round(settings_manager)
    response = body(
        call(
            plugin,
            "record_bisect_result",
            method="POST",
            json_data={"result": "good"},
        )
    )
    assert response["finished"] is True
    report_name = response["report_filename"]

    report = body(call(plugin, "get_latest_report"))
    assert report["outcome"] == "culprit"
    assert report["culprit"]["id"] == "plugin_a"

    # Path traversal attempts cannot change which file is served.
    download = call(
        plugin,
        "download_latest_report",
        method="GET",
        path="/report/download?file=../../config.yaml",
    )
    assert download.mimetype == "application/json"
    assert report_name in download.headers["Content-Disposition"]
    assert "attachment;" in download.headers["Content-Disposition"]
    assert download.headers["X-Content-Type-Options"] == "nosniff"
    assert json.loads(download.get_data(as_text=True))["outcome"] == "culprit"


def test_report_download_rejects_suspicious_report_name(plugin, monkeypatch):
    import octoprint.plugins.pluginbisect as plugin_module

    monkeypatch.setattr(
        plugin_module.bisect_storage,
        "latest_report",
        lambda directory: ("../../config.yaml", {}),
    )
    with request("GET", "/report/download"):
        with pytest.raises(werkzeug.exceptions.HTTPException) as exc:
            plugin.download_latest_report()
    assert exc.value.code == 404


def test_get_session_exposes_last_report_summary(plugin, settings_manager):
    body(call(plugin, "start_bisect_session", method="POST"))
    initial = body(call(plugin, "get_session_state"))
    assert initial["last_report"] is None
    boot_current_round(settings_manager)
    body(
        call(
            plugin,
            "record_bisect_result",
            method="POST",
            json_data={"result": "good"},
        )
    )
    boot_current_round(settings_manager)
    body(
        call(
            plugin,
            "record_bisect_result",
            method="POST",
            json_data={"result": "good"},
        )
    )
    status = body(call(plugin, "get_session_state"))
    assert status["active"] is False
    assert status["last_report"]["outcome"] == "culprit"
    assert status["last_report"]["filename"].startswith("report-")
    assert os.path.exists(
        os.path.join(
            settings_manager.getBaseFolder("data"),
            "plugin_bisect",
            status["last_report"]["filename"],
        )
    )
