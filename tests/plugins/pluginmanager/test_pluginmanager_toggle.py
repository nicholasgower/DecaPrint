"""Enable/disable and pending-restart bookkeeping of the Plugin Manager."""

import json

import flask
import pytest
import werkzeug.exceptions

from octoprint.events import Events
from octoprint.util import yaml


@pytest.fixture
def app_context():
    app = flask.Flask(__name__)
    with app.app_context():
        yield app


def _disabled_in_config(settings):
    return (
        yaml.load_from_file(path=settings._configfile)
        .get("plugins", {})
        .get("_disabled", [])
    )


def test_get_api_commands(plugin):
    assert plugin.get_api_commands() == {
        "install": ["url"],
        "uninstall": ["plugin"],
        "enable": ["plugin"],
        "disable": ["plugin"],
        "cleanup": ["plugin"],
        "cleanup_all": [],
        "refresh_repository": [],
        "clear_queued_plugin": ["plugin"],
        "clear_queued_installs": [],
    }


def test_disable_persists_plugin_in_settings(
    plugin, plugin_info_factory, recording_events
):
    info = plugin_info_factory(key="foo")
    plugin._event_bus = recording_events

    plugin._mark_plugin_disabled(info, needs_restart=False)

    assert info.key in plugin._settings.global_get(["plugins", "_disabled"])
    assert _disabled_in_config(plugin._settings) == ["foo"]
    plugin._plugin_manager.disable_plugin.assert_called_once_with("foo")
    assert not plugin._pending_disable
    assert recording_events.names() == [Events.PLUGIN_PLUGINMANAGER_DISABLE_PLUGIN]


def test_disable_does_not_duplicate_entry(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo")
    plugin._settings.global_set(["plugins", "_disabled"], ["foo"])

    plugin._mark_plugin_disabled(info)

    assert plugin._settings.global_get(["plugins", "_disabled"]) == ["foo"]


def test_disable_with_restart_defers_lifecycle_call_and_records_pending(
    plugin, plugin_info_factory
):
    info = plugin_info_factory(key="foo", enabled=True)

    plugin._mark_plugin_disabled(info, needs_restart=True)

    plugin._plugin_manager.disable_plugin.assert_not_called()
    assert "foo" in plugin._pending_disable
    assert "foo" not in plugin._pending_enable


def test_enable_removes_entry_and_calls_lifecycle(
    plugin, plugin_info_factory, recording_events
):
    info = plugin_info_factory(key="foo", enabled=False)
    plugin._settings.global_set(["plugins", "_disabled"], ["bar", "foo"])
    plugin._event_bus = recording_events

    plugin._mark_plugin_enabled(info, needs_restart=False)

    assert plugin._settings.global_get(["plugins", "_disabled"]) == ["bar"]
    assert _disabled_in_config(plugin._settings) == ["bar"]
    plugin._plugin_manager.enable_plugin.assert_called_once_with("foo")
    assert recording_events.names() == [Events.PLUGIN_PLUGINMANAGER_ENABLE_PLUGIN]


def test_enable_cancels_pending_disable(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", enabled=True)
    plugin._pending_disable.add("foo")

    plugin._mark_plugin_enabled(info, needs_restart=True)

    assert "foo" not in plugin._pending_disable
    assert "foo" not in plugin._pending_enable
    plugin._plugin_manager.enable_plugin.assert_not_called()


def test_enable_with_restart_records_pending_enable(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", enabled=False)

    plugin._mark_plugin_enabled(info, needs_restart=True)

    assert "foo" in plugin._pending_enable
    plugin._plugin_manager.enable_plugin.assert_not_called()


def test_command_toggle_disable(
    plugin, plugin_info_factory, app_context, recording_events
):
    info = plugin_info_factory(key="foo", enabled=True)
    plugin._event_bus = recording_events
    plugin._plugin_manager.is_restart_needing_plugin.return_value = False
    plugin._plugin_manager.has_any_of_hooks.return_value = False

    response = plugin.command_toggle(info, "disable")

    assert response.status_code == 200
    result = json.loads(response.get_data(as_text=True))
    assert result["result"] is True
    assert result["needs_restart"] is False
    assert result["plugin"]["key"] == "foo"
    plugin._plugin_manager.disable_plugin.assert_called_once_with("foo")
    assert plugin._settings.global_get(["plugins", "_disabled"]) == ["foo"]


def test_command_toggle_enable(plugin, plugin_info_factory, app_context):
    info = plugin_info_factory(key="foo", enabled=False)
    plugin._settings.global_set(["plugins", "_disabled"], ["foo"])
    plugin._plugin_manager.is_restart_needing_plugin.return_value = False
    plugin._plugin_manager.has_any_of_hooks.return_value = False

    response = plugin.command_toggle(info, "enable")

    result = json.loads(response.get_data(as_text=True))
    assert result["result"] is True
    plugin._plugin_manager.enable_plugin.assert_called_once_with("foo")


def test_command_toggle_forced_disabled_requires_restart(
    plugin, plugin_info_factory, app_context
):
    info = plugin_info_factory(key="foo", enabled=True, forced_disabled=True)
    plugin._plugin_manager.is_restart_needing_plugin.return_value = False
    plugin._plugin_manager.has_any_of_hooks.return_value = False

    response = plugin.command_toggle(info, "disable")

    result = json.loads(response.get_data(as_text=True))
    assert result["result"] is True
    assert result["needs_restart"] is True
    assert "foo" in plugin._pending_disable
    plugin._plugin_manager.disable_plugin.assert_not_called()


def test_command_toggle_refuses_pluginmanager(plugin, plugin_info_factory, app_context):
    info = plugin_info_factory(key="pluginmanager")

    with pytest.raises(werkzeug.exceptions.BadRequest):
        plugin.command_toggle(info, "disable")


def test_command_toggle_refuses_hidden_bundled_plugin(
    plugin, plugin_info_factory, app_context
):
    info = plugin_info_factory(key="core", bundled=True, hidden=True)

    with pytest.raises(werkzeug.exceptions.BadRequest):
        plugin.command_toggle(info, "disable")


def test_mark_plugin_disabled_uses_valid_list(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo")
    # A corrupted setting must not take the whole plugin manager down.
    plugin._settings.global_set(["plugins", "_disabled"], "not-a-list")

    plugin._mark_plugin_disabled(info)

    assert isinstance(plugin._settings.global_get(["plugins", "_disabled"]), list)
    assert "foo" in plugin._settings.global_get(["plugins", "_disabled"])


def test_cleanup_disabled_is_idempotent(plugin):
    plugin._settings.global_set(["plugins", "_disabled"], ["foo", "bar"])

    plugin._cleanup_disabled("foo")
    plugin._cleanup_disabled("unknown")

    assert plugin._settings.global_get(["plugins", "_disabled"]) == ["bar"]


def test_cleanup_settings_removes_plugin_and_wizard_data(plugin):
    plugin._settings.global_set(["plugins", "foo"], {"some": "setting"})
    plugin._settings.global_set(["server", "seenWizards", "foo"], {"wizard": True})

    plugin._cleanup_settings("foo")

    assert not plugin._settings.global_has(["plugins", "foo"])
    assert not plugin._settings.global_has(["server", "seenWizards", "foo"])


def test_cleanup_data_removes_plugin_folder(plugin):
    import os

    data_folder = os.path.join(plugin._settings.getBaseFolder("data"), "cleanup-test")
    os.makedirs(data_folder)
    with open(os.path.join(data_folder, "file.txt"), "w", encoding="utf-8") as f:
        f.write("data")

    assert plugin._cleanup_data("cleanup-test") is True
    assert not os.path.exists(data_folder)
    assert plugin._cleanup_data("cleanup-test") is True


def test_cleanup_data_failure_is_reported(plugin, monkeypatch):
    import os

    data_folder = os.path.join(plugin._settings.getBaseFolder("data"), "broken")
    os.makedirs(data_folder)

    def exploding_rmtree(*args, **kwargs):
        raise OSError("nope")

    monkeypatch.setattr("shutil.rmtree", exploding_rmtree)

    assert plugin._cleanup_data("broken") is False
    plugin._logger.exception.assert_called()
