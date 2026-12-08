"""Tests for plugin discovery, loading and enable/disable."""

import textwrap

import pytest

from octoprint.plugin.core import PluginManager

PLUGIN = """
import octoprint.plugin

__plugin_name__ = "Demo Plugin"
__plugin_version__ = "1.2.3"
__plugin_description__ = "A demo"
__plugin_author__ = "Tester"
__plugin_pythoncompat__ = ">=3.11,<4"

class DemoPlugin(octoprint.plugin.StartupPlugin):
    def __init__(self):
        self.initialized = False

    def initialize(self):
        self.initialized = True

__plugin_implementation__ = DemoPlugin()
__plugin_hooks__ = {}
"""


@pytest.fixture
def plugin_folder(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    return folder


def write_plugin(folder, module, body=PLUGIN):
    (folder / f"{module}.py").write_text(textwrap.dedent(body), encoding="utf-8")


def make_manager(folder, **kwargs):
    return PluginManager(
        plugin_folders=[str(folder)],
        plugin_bases=[],
        plugin_entry_points=[],
        **kwargs,
    )


def test_discovers_and_loads_plugin(plugin_folder):
    write_plugin(plugin_folder, "demo_plugin")
    manager = make_manager(plugin_folder)

    manager.reload_plugins()

    assert "demo_plugin" in manager.plugins
    info = manager.get_plugin_info("demo_plugin")
    assert info.name == "Demo Plugin"
    assert info.version == "1.2.3"
    assert info.description == "A demo"
    assert info.author == "Tester"
    assert info.enabled
    assert manager.get_plugin("demo_plugin") is not None


def test_initializes_plugin_implementation(plugin_folder):
    write_plugin(plugin_folder, "demo_plugin")
    manager = make_manager(plugin_folder)

    manager.reload_plugins()

    info = manager.get_plugin_info("demo_plugin")
    assert info.implementation is not None
    assert info.implementation.initialized


def test_missing_python_compatibility_is_not_loaded(plugin_folder, caplog):
    write_plugin(
        plugin_folder,
        "old_plugin",
        PLUGIN.replace('__plugin_pythoncompat__ = ">=3.11,<4"', ""),
    )
    manager = make_manager(plugin_folder)

    manager.reload_plugins()

    assert "old_plugin" in manager.plugins
    assert not manager.get_plugin_info("old_plugin", require_enabled=False).enabled
    assert "is not compatible to Python" in caplog.text


def test_incompatible_python_version_is_not_loaded(plugin_folder, caplog):
    write_plugin(
        plugin_folder,
        "future_plugin",
        PLUGIN.replace('">=3.11,<4"', '">=99"'),
    )
    manager = make_manager(plugin_folder)

    manager.reload_plugins()

    assert "future_plugin" in manager.plugins
    info = manager.get_plugin_info("future_plugin", require_enabled=False)
    assert not info.enabled
    assert "compatibility string: >=99" in caplog.text


def test_broken_plugin_does_not_stop_discovery(plugin_folder):
    write_plugin(plugin_folder, "demo_plugin")
    write_plugin(plugin_folder, "broken_plugin", "raise RuntimeError('boom')")
    manager = make_manager(plugin_folder)

    manager.reload_plugins()

    assert "demo_plugin" in manager.plugins
    assert manager.get_plugin("demo_plugin") is not None
    assert manager.get_plugin("broken_plugin") is None


def test_disabled_list_is_respected(plugin_folder):
    write_plugin(plugin_folder, "demo_plugin")
    manager = make_manager(plugin_folder, plugin_disabled_list=["demo_plugin"])

    manager.reload_plugins()

    assert "demo_plugin" in manager.plugins
    assert "demo_plugin" in manager.disabled_plugins
    assert manager.get_plugin("demo_plugin") is None
    info = manager.get_plugin_info("demo_plugin", require_enabled=False)
    assert info is not None
    assert not info.enabled


def test_disable_and_enable_plugin(plugin_folder):
    write_plugin(plugin_folder, "demo_plugin")
    manager = make_manager(plugin_folder)
    manager.reload_plugins()

    manager.disable_plugin("demo_plugin")
    assert "demo_plugin" in manager.disabled_plugins
    assert manager.get_plugin("demo_plugin") is None
    assert not manager.get_plugin_info("demo_plugin", require_enabled=False).enabled

    manager.enable_plugin("demo_plugin")
    assert "demo_plugin" not in manager.disabled_plugins
    assert manager.get_plugin("demo_plugin") is not None
    assert manager.get_plugin_info("demo_plugin").enabled


def test_enable_unknown_plugin(plugin_folder):
    manager = make_manager(plugin_folder)
    manager.reload_plugins()

    manager.enable_plugin("does_not_exist")

    assert "does_not_exist" not in manager.enabled_plugins


def test_disable_unknown_plugin(plugin_folder):
    manager = make_manager(plugin_folder)
    manager.reload_plugins()

    manager.disable_plugin("does_not_exist")

    assert "does_not_exist" not in manager.disabled_plugins


HOOK_PLUGIN = """
import octoprint.plugin


def on_sent(*args, **kwargs):
    return True


__plugin_name__ = "Hook Plugin"
__plugin_version__ = "1.0.0"
__plugin_pythoncompat__ = ">=3.11,<4"
__plugin_implementation__ = object()
__plugin_hooks__ = {"octoprint.comm.protocol.gcode.sent": on_sent}
"""

HELPER_PLUGIN = """
__plugin_name__ = "Helper Plugin"
__plugin_version__ = "1.0.0"
__plugin_pythoncompat__ = ">=3.11,<4"


class Implementation:
    def initialize(self):
        pass

    def on_plugin_enabled(self):
        pass

    def on_plugin_disabled(self):
        pass


__plugin_implementation__ = Implementation()
__plugin_hooks__ = {}
__plugin_helpers__ = {"answer": lambda: 42}
"""


def test_hooks_are_collected(plugin_folder):
    write_plugin(plugin_folder, "hook_plugin", HOOK_PLUGIN)
    manager = make_manager(plugin_folder)

    manager.reload_plugins()

    hooks = manager.get_hooks("octoprint.comm.protocol.gcode.sent")
    assert len(hooks) == 1
    assert "hook_plugin" in hooks


def test_plugin_helpers(plugin_folder):
    write_plugin(plugin_folder, "helper_plugin", HELPER_PLUGIN)
    manager = make_manager(plugin_folder)
    manager.reload_plugins()

    helpers = manager.get_helpers("helper_plugin", "answer")
    assert helpers is not None
    assert helpers["answer"]() == 42
