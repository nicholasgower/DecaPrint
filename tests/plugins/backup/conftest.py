"""Fixtures for the Backup & Restore plugin tests."""

from unittest import mock

import pytest

from octoprint.events import Events
from octoprint.plugin import PluginSettings
from octoprint.plugins.backup import BackupPlugin
from octoprint.settings import default_settings


@pytest.fixture(autouse=True)
def register_backup_events():
    """Mirror ``init_custom_events`` which normally runs at server startup."""
    Events.register_event("backup_created", prefix="plugin_backup_")


@pytest.fixture
def backup_settings(settings_manager):
    plugin_settings = PluginSettings(
        settings_manager,
        "backup",
        defaults={"path": None, "restore_unsupported": False},
    )

    # A real basedir has these folders; creating them keeps the backup code
    # from tripping over missing directories.
    for folder in default_settings["folder"]:
        plugin_settings.global_get_basefolder(folder)
    settings_manager.save(force=True)

    return plugin_settings


@pytest.fixture
def plugin(backup_settings):
    instance = BackupPlugin()
    instance._identifier = "backup"
    instance._settings = backup_settings
    instance._plugin_manager = mock.MagicMock()
    instance._plugin_manager.get_hooks.return_value = {}
    instance._plugin_manager.get_helpers.return_value = {}
    instance._plugin_manager.plugins = {}
    instance._logger = mock.MagicMock()
    instance._event_bus = mock.MagicMock()

    return instance
