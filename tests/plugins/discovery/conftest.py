"""Fixtures for the Discovery plugin tests."""

from unittest import mock

import pytest

from octoprint.plugin import PluginSettings
from octoprint.plugins.discovery import DiscoveryPlugin


@pytest.fixture
def plugin(settings_manager):
    instance = DiscoveryPlugin()
    instance._identifier = "discovery"
    instance._settings = PluginSettings(
        settings_manager, "discovery", defaults=instance.get_settings_defaults()
    )
    instance._logger = mock.MagicMock()
    instance._zeroconf = mock.MagicMock()

    return instance
