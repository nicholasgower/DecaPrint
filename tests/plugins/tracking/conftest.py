"""Fixtures for the Anonymous Usage Tracking plugin tests."""

from unittest import mock

import pytest

import octoprint
from octoprint.plugin import PluginSettings
from octoprint.plugins.tracking import TrackingPlugin

ENVIRONMENT = {
    "os": {"id": "linux", "platform": "Linux", "bits": 64},
    "python": {"version": "3.11.0", "pip": "23.0"},
    "hardware": {"cores": 4, "freq": 1.5, "ram": 2048},
}


@pytest.fixture(autouse=True)
def upstream_octoprint(monkeypatch):
    # The inherited behaviour tests describe OctoPrint, not DecaPrint.
    monkeypatch.setattr(octoprint, "__decaprint__", False, raising=False)


@pytest.fixture(autouse=True)
def register_plugin_manager_events():
    from octoprint.events import Events

    for event in (
        "install_plugin",
        "uninstall_plugin",
        "enable_plugin",
        "disable_plugin",
    ):
        Events.register_event(event, prefix="plugin_pluginmanager_")


@pytest.fixture
def plugin(settings_manager):
    instance = TrackingPlugin()
    instance._identifier = "tracking"
    instance._settings = PluginSettings(
        settings_manager, "tracking", defaults=instance.get_settings_defaults()
    )
    instance._plugin_manager = mock.MagicMock()
    instance._plugin_manager.get_helpers.return_value = None
    instance._plugin_manager.enabled_plugins = {}
    instance._printer = mock.MagicMock()
    instance._printer.get_state_id.return_value = "OPERATIONAL"
    instance._connectivity_checker = mock.MagicMock(online=True)
    instance._logger = mock.MagicMock()
    instance._environment = ENVIRONMENT

    yield instance

    instance._executor.shutdown(wait=False)
