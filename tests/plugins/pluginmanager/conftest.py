"""Fixtures for the Plugin Manager plugin tests.

The plugin is instantiated directly and wired to an isolated
:class:`~octoprint.settings.Settings` instance through a
:class:`~octoprint.plugin.PluginSettings`, mirroring what the plugin manager
does at runtime.  Everything else the implementation talks to is replaced by a
mock so the tests never touch a real installation.
"""

from types import SimpleNamespace
from unittest import mock

import pytest

from octoprint.plugin import PluginSettings
from octoprint.plugin.core import EntryPointOrigin, FolderOrigin
from octoprint.plugins.pluginmanager import PluginManagerPlugin


@pytest.fixture(autouse=True)
def register_plugin_manager_events():
    """Mirror ``init_custom_events`` which normally runs at server startup."""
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
    instance = PluginManagerPlugin()
    instance._identifier = "pluginmanager"
    instance._settings = PluginSettings(
        settings_manager, "pluginmanager", defaults=instance.get_settings_defaults()
    )
    instance._plugin_manager = mock.MagicMock()
    instance._plugin_manager.is_plugin_marked.return_value = False
    instance._plugin_manager.get_hooks.return_value = {}
    instance._plugin_manager.get_helpers.return_value = {}
    instance._event_bus = mock.MagicMock()
    instance._logger = mock.MagicMock()
    instance._console_logger = mock.MagicMock()
    instance._printer = mock.MagicMock()
    instance._printer.is_operational.return_value = False
    instance._printer.is_printing.return_value = False
    instance._printer.is_paused.return_value = False
    instance._connectivity_checker = mock.MagicMock(online=True)
    instance._get_throttled = lambda: False

    yield instance


@pytest.fixture
def plugin_info_factory():
    def factory(
        key="testplugin",
        version="1.0.0",
        name="Test Plugin",
        enabled=True,
        bundled=False,
        hidden=False,
        forced_disabled=False,
        safe_mode_victim=False,
        managable=True,
        implementation=None,
        origin=None,
        location="/tmp/octoprint-testplugin",
    ):
        if origin is None:
            origin = EntryPointOrigin(
                "entry_point", "octoprint.plugin", "testplugin", "OctoPrint-Test", version
            )
        return SimpleNamespace(
            key=key,
            name=name,
            description="A test plugin",
            disabling_discouraged=False,
            author="Test Author",
            version=version,
            url="https://example.com/testplugin",
            license="AGPLv3",
            privacypolicy=False,
            pythoncompat=">=3.10",
            bundled=bundled,
            managable=managable,
            enabled=enabled,
            blocklisted=False,
            forced_disabled=forced_disabled,
            incompatible=False,
            safe_mode_victim=safe_mode_victim,
            implementation=implementation,
            needs_restart=False,
            loaded=True,
            origin=origin,
            location=location,
            hidden=hidden,
        )

    return factory


@pytest.fixture
def folder_origin():
    def factory(folder):
        return FolderOrigin("folder", str(folder))

    return factory
