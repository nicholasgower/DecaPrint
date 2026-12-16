"""Repository parsing, notification filtering and external plugin representation."""

import time
from types import SimpleNamespace

import pytest

from octoprint.plugins.pluginmanager import (
    DEFAULT_PLUGIN_NOTICES,
    DEFAULT_PLUGIN_REPOSITORY,
    _filter_relevant_notification,
    map_repository_entry,
)
from octoprint.util import yaml


@pytest.mark.parametrize(
    ("notification", "plugin_version", "octoprint_version", "expected"),
    [
        ({"text": "x", "date": "2020-01-01"}, "1.0.0", "1.5.0", True),
        (
            {"plugin": "foo", "text": "x", "date": "2020-01-01", "versions": ["1.0.0"]},
            "1.0.0",
            "1.5.0",
            True,
        ),
        (
            {"plugin": "foo", "text": "x", "date": "2020-01-01", "versions": ["2.0.0"]},
            "1.0.0",
            "1.5.0",
            False,
        ),
        (
            {
                "plugin": "foo",
                "text": "x",
                "date": "2020-01-01",
                "octoversions": ["<1.0.0"],
            },
            "1.0.0",
            "1.5.0",
            False,
        ),
        (
            {"plugin": "foo", "date": "2020-01-01", "versions": ["1.0.0"]},
            "1.0.0",
            "1.5.0",
            False,  # no text
        ),
    ],
)
def test_filter_relevant_notification(
    notification, plugin_version, octoprint_version, expected
):
    assert (
        _filter_relevant_notification(notification, plugin_version, octoprint_version)
        is expected
    )


def test_filter_relevant_notification_parses_version_ranges():
    notification = {
        "plugin": "foo",
        "text": "x",
        "date": "2020-01-01",
        "pluginversions": [">=2.0.0", "0.9.0", "1.0.0"],
    }

    assert _filter_relevant_notification(notification, "1.0.0", "1.5.0") is True
    assert _filter_relevant_notification(notification, "1.1.0", "1.5.0") is False


def test_settings_defaults(plugin):
    defaults = plugin.get_settings_defaults()
    assert defaults["repository"] == DEFAULT_PLUGIN_REPOSITORY
    assert defaults["notices"] == DEFAULT_PLUGIN_NOTICES
    assert defaults["hidden"] == []
    assert defaults["plugin_install_warning_acknowledged"] is False


def test_plugin_install_warning_acknowledgement_persists(plugin, settings_manager):
    plugin._pip_caller = SimpleNamespace(force_user=False)
    plugin.on_settings_save({"plugin_install_warning_acknowledged": True})

    assert plugin._settings.get_boolean(["plugin_install_warning_acknowledged"]) is True
    settings_manager.save(force=True)
    saved = yaml.load_from_file(path=settings_manager._configfile)
    assert (
        saved["plugins"]["pluginmanager"]["plugin_install_warning_acknowledged"] is True
    )


def test_map_repository_entry_defaults():
    entry = {"id": "foo", "name": "Foo"}

    result = map_repository_entry(entry)

    assert result["follow_dependency_links"] is False
    assert result["no_build_isolation"] is False
    assert result["privacypolicy"] is False
    assert result["is_compatible"] == {"octoprint": True, "os": True, "python": True}
    assert result["attributes"] == []
    # must not mutate the input
    assert "follow_dependency_links" not in entry


def test_map_repository_entry_rejects_non_dict():
    assert map_repository_entry("foo") is None


def test_map_repository_entry_compatibility():
    entry = {
        "id": "foo",
        "name": "Foo",
        "compatibility": {
            "octoprint": [">=1.0.0"],
            "python": ">=3.8",
        },
        "abandoned": True,
    }

    result = map_repository_entry(entry)

    assert result["is_compatible"]["octoprint"] is True
    assert result["is_compatible"]["python"] is True
    assert "abandoned" in result["attributes"]


def test_map_repository_entry_defaults_to_python_2_only():
    entry = {
        "id": "foo",
        "name": "Foo",
        "compatibility": {"octoprint": [">=1.0.0"]},
    }

    assert map_repository_entry(entry)["is_compatible"]["python"] is False


def test_get_plugins_filters_hidden(plugin, plugin_info_factory):
    visible = plugin_info_factory(key="visible")
    hidden = plugin_info_factory(key="hidden")
    bundled_hidden = plugin_info_factory(key="bundledhidden", bundled=True, hidden=True)
    plugin._plugin_manager.plugins = {
        "visible": visible,
        "hidden": hidden,
        "bundledhidden": bundled_hidden,
    }
    plugin._settings.set(["hidden"], ["hidden"])

    keys = [entry["key"] for entry in plugin._get_plugins()]

    assert keys == ["visible"]


def test_to_external_plugin(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", version="1.2.3")

    result = plugin._to_external_plugin(info)

    assert result["key"] == "foo"
    assert result["version"] == "1.2.3"
    assert result["origin"] == "entry_point"
    assert result["pending_enable"] is False
    assert result["pending_disable"] is False
    assert result["pending_install"] is False
    assert result["pending_uninstall"] is False
    assert result["safe_mode_victim"] is False


def test_to_external_plugin_reports_pending_enable(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", enabled=False)
    plugin._pending_enable.add("foo")

    result = plugin._to_external_plugin(info)

    assert result["pending_enable"] is True
    assert result["pending_disable"] is False


def test_to_external_plugin_reports_pending_disable(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", enabled=True)
    plugin._pending_disable.add("foo")

    result = plugin._to_external_plugin(info)

    assert result["pending_disable"] is True
    assert result["pending_enable"] is False


def test_to_external_plugin_reports_marked_plugins(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo")
    plugin._plugin_manager.is_plugin_marked.side_effect = (
        lambda name, flag: flag == "installed"
    )

    result = plugin._to_external_plugin(info)

    assert result["pending_install"] is True
    assert result["pending_uninstall"] is False


def test_to_external_plugin_ignores_hidden_pending_enable(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", enabled=False, safe_mode_victim=True)
    plugin._pending_enable.add("foo")

    assert plugin._to_external_plugin(info)["pending_enable"] is False


def test_get_notifications_filters_and_translates(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", version="1.0.0")
    timestamp = time.localtime()
    plugin._notices = {
        "foo": [
            {
                "plugin": "foo",
                "text": "Update available",
                "date": "2020-01-01",
                "timestamp": timestamp,
                "pluginversions": [">=1.0.0"],
                "important": True,
                "link": "https://example.com",
            },
            {
                "plugin": "foo",
                "text": "Not relevant",
                "date": "2020-01-01",
                "timestamp": timestamp,
                "pluginversions": ["<1.0.0"],
            },
        ]
    }

    notifications = plugin._get_notifications(info)

    assert len(notifications) == 1
    assert notifications[0]["key"] == "foo"
    assert notifications[0]["text"] == "Update available"
    assert notifications[0]["important"] is True
    assert notifications[0]["versions"] == [">=1.0.0"]


def test_get_notifications_disabled_plugin(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo", enabled=False)
    plugin._notices = {"foo": [{"text": "x", "date": "2020-01-01"}]}

    assert plugin._get_notifications(info) is None


def test_get_notifications_without_notices(plugin, plugin_info_factory):
    info = plugin_info_factory(key="foo")

    assert plugin._get_notifications(info) is None


def test_generate_plugins_json_ignores_bundled_and_plugins_folder(
    plugin, plugin_info_factory, tmp_path, folder_origin
):
    bundled = plugin_info_factory(key="bundled", bundled=True)
    folder = plugin._settings.getBaseFolder("plugins")
    from_folder = plugin_info_factory(key="folder", origin=folder_origin(folder))
    from_entrypoint = plugin_info_factory(key="entrypoint")
    plugin._plugin_manager.plugins = {
        "bundled": bundled,
        "folder": from_folder,
        "entrypoint": from_entrypoint,
    }
    repository = {"entrypoint": {"archive": "https://example.com/entrypoint.zip"}}

    result = plugin.generate_plugins_json(
        plugin._settings, plugin._plugin_manager, repo_plugins=repository
    )

    assert len(result) == 1
    assert result[0]["key"] == "entrypoint"
    assert result[0]["archive"] == "https://example.com/entrypoint.zip"
