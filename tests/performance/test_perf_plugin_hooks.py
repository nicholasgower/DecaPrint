from __future__ import annotations

from types import SimpleNamespace

import pytest
from policy import FIXED_ROUNDS

import octoprint.plugin
from octoprint.plugin import StartupPlugin
from octoprint.plugin.core import PluginInfo, PluginManager

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]

PLUGINS = 16


class StartupImplementation(StartupPlugin):
    def on_startup(self, host, port):
        pass


@pytest.fixture
def plugin_manager(monkeypatch):
    manager = PluginManager([], [octoprint.plugin.OctoPrintPlugin], [])

    for index in range(PLUGINS):
        name = f"perf{index:02d}"
        implementation = StartupImplementation()
        implementation._identifier = name
        info = PluginInfo(
            name,
            None,
            SimpleNamespace(__plugin_implementation__=implementation),
        )
        manager.enabled_plugins[name] = info
        manager._activate_plugin(name, info)

    monkeypatch.setattr(octoprint.plugin, "plugin_manager", lambda: manager)
    return manager


def test_call_plugin_dispatch(benchmark, plugin_manager):
    def dispatch():
        octoprint.plugin.call_plugin(
            StartupPlugin,
            "on_startup",
            args=("127.0.0.1", 5000),
            sorting_context="StartupPlugin.on_startup",
        )

    benchmark.pedantic(dispatch, rounds=FIXED_ROUNDS, iterations=1)
