"""Install, uninstall and discovery failures of the Plugin Manager plugin.

Unlike the bookkeeping tests next door, these drive the real
:class:`~octoprint.plugin.core.PluginManager` against a real plugins folder in
``tmp_path`` and assert the files on disk before and after a failure.
"""

import json
import logging
import pathlib
import zipfile
from types import SimpleNamespace

import flask
import pytest
from _fakes.events import RecordingEventManager

import octoprint.plugin
from octoprint.plugin import PluginSettings
from octoprint.plugin.core import PluginManager
from octoprint.plugins.pluginmanager import PluginManagerPlugin
from octoprint.util.commandline import CommandlineError

PLUGIN = """
import octoprint.plugin


class Plugin(octoprint.plugin.OctoPrintPlugin):
    pass


__plugin_name__ = "{name}"
__plugin_version__ = "1.0.0"
__plugin_pythoncompat__ = ">=3.11,<4"
__plugin_implementation__ = Plugin()
__plugin_hooks__ = {{}}
"""


class FakePipCaller:
    """Stand-in for the pip subprocess boundary only."""

    def __init__(self, results):
        self.available = True
        self.version_string = "24.0"
        self.install_dir = "/tmp/install"
        self.use_user = False
        self.virtual_env = False
        self.force_user = False
        self.results = list(results)
        self.calls = []

    def execute(self, *args, **kwargs):
        self.calls.append(list(args))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def app_context():
    app = flask.Flask(__name__)
    with app.app_context():
        yield app


@pytest.fixture
def env(tmp_path, settings_manager, monkeypatch):
    plugins_folder = pathlib.Path(settings_manager.getBaseFolder("plugins"))
    plugins_folder.mkdir(parents=True, exist_ok=True)

    manager = PluginManager([str(plugins_folder)], [octoprint.plugin.OctoPrintPlugin], [])
    manager.reload_plugins()
    monkeypatch.setattr(octoprint.plugin, "_instance", manager)

    instance = PluginManagerPlugin()
    instance._identifier = "pluginmanager"
    instance._settings = PluginSettings(
        settings_manager, "pluginmanager", defaults=instance.get_settings_defaults()
    )
    instance._plugin_manager = manager
    instance._logger = logging.getLogger("test.pluginmanager")
    instance._console_logger = logging.getLogger("test.pluginmanager.console")
    instance._event_bus = RecordingEventManager()
    instance._printer = SimpleNamespace(is_operational=lambda: False)
    instance._connectivity_checker = SimpleNamespace(online=True)
    instance._get_throttled = lambda: False

    return SimpleNamespace(
        plugin=instance,
        manager=manager,
        plugins_folder=plugins_folder,
        tmp_path=tmp_path,
    )


def write_plugin(plugins_folder, name, source=PLUGIN):
    path = plugins_folder / f"{name}.py"
    path.write_text(source.format(name=name), encoding="utf-8")
    return path


def folder_contents(plugins_folder):
    return sorted(path.name for path in plugins_folder.iterdir())


def make_archive(tmp_path, name="plugin.zip"):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("setup.py", "from setuptools import setup\n")
    return path


def test_single_file_install_succeeds_into_plugins_folder(env):
    env.plugin._pip_caller = FakePipCaller([])

    result = env.plugin._command_install_pythonfile(
        str(write_plugin(env.tmp_path, "installed_plugin")),
        source="installed_plugin.py",
        source_type="path",
        name="installed_plugin.py",
    )

    assert result["result"] is True
    assert (env.plugins_folder / "installed_plugin.py").is_file()
    assert "installed_plugin" in env.manager.enabled_plugins


def test_invalid_wheel_install_leaves_plugins_folder_untouched(env):
    wheel = env.tmp_path / "broken-1.0.0-py3-none-any.whl"
    wheel.write_bytes(b"this is not a wheel")
    env.plugin._pip_caller = FakePipCaller(
        [CommandlineError(1, [], ["ERROR: broken.whl is not a valid wheel file"])]
    )
    before = folder_contents(env.plugins_folder)

    result = env.plugin._command_install_archive(
        str(wheel), source=wheel.name, source_type="path"
    )

    assert result["result"] is False
    assert "Could not install plugin" in result["reason"]
    assert folder_contents(env.plugins_folder) == before
    # the archive itself is left alone, the plugin folder never received a copy
    assert wheel.is_file()
    assert env.plugin._install_task is None


def test_missing_dependency_install_failure_leaves_no_partial_artifact(env):
    env.plugin._pip_caller = FakePipCaller(
        [
            CommandlineError(
                1,
                [],
                [
                    "ERROR: Could not find a version that satisfies the requirement "
                    "octoprint-some-dependency"
                ],
            )
        ]
    )
    before = folder_contents(env.plugins_folder)

    result = env.plugin._command_install_archive(
        str(make_archive(env.tmp_path)), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert folder_contents(env.plugins_folder) == before


def test_interrupted_install_releases_the_install_lock(env):
    env.plugin._pip_caller = FakePipCaller([RuntimeError("pip was killed")])

    result = env.plugin._command_install_archive(
        str(make_archive(env.tmp_path)), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert env.plugin._install_task is None
    # a second install can start, so the lock was released
    assert env.plugin._install_lock.acquire(blocking=False) is True
    env.plugin._install_lock.release()


def test_version_conflict_is_reported_and_changes_nothing(env):
    env.plugin._pip_caller = FakePipCaller(
        [
            CommandlineError(
                1,
                [],
                [
                    "ERROR: Cannot install OctoPrint-Foo==2.0.0 and OctoPrint-Bar==1.0.0 "
                    "because these package versions have conflicting dependencies."
                ],
            )
        ]
    )
    before = folder_contents(env.plugins_folder)

    result = env.plugin._command_install_archive(
        str(make_archive(env.tmp_path)), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert result["reason"].startswith("Could not install plugin from plugin.zip")
    assert folder_contents(env.plugins_folder) == before


def test_uninstall_of_enabled_folder_plugin_removes_it(env, app_context):
    path = write_plugin(env.plugins_folder, "uninstall_me")
    env.manager.reload_plugins()
    info = env.manager.get_plugin_info("uninstall_me")
    assert info is not None and info.enabled

    response = env.plugin.command_uninstall(info)

    payload = json.loads(response.get_data(as_text=True))
    assert payload["result"] is True
    assert not path.exists()
    assert env.manager.get_plugin("uninstall_me") is None
    assert "uninstall_me" not in env.manager.enabled_plugins
    assert "plugin_uninstall_me" not in folder_contents(env.plugins_folder)


def test_blocked_plugin_is_reported_and_not_loaded(tmp_path, caplog):
    plugins_folder = tmp_path / "plugins"
    plugins_folder.mkdir()
    write_plugin(plugins_folder, "a_blocked")
    write_plugin(plugins_folder, "b_allowed")
    manager = PluginManager(
        [str(plugins_folder)],
        [octoprint.plugin.OctoPrintPlugin],
        [],
        plugin_blocklist=["a_blocked"],
    )

    with caplog.at_level(logging.WARNING):
        manager.reload_plugins()

    blocked = manager.get_plugin_info("a_blocked", require_enabled=False)
    assert blocked is not None
    assert blocked.blocklisted is True
    assert blocked.enabled is False
    assert manager.get_plugin("a_blocked") is None
    assert "a_blocked" not in manager.enabled_plugins
    assert manager.get_plugin("b_allowed") is not None
    assert "is blocklisted" in caplog.text


@pytest.mark.xfail(
    strict=True,
    reason="_command_install_pythonfile copies the file before checking that it "
    "imports, so a plugin with a missing dependency is reported as installed and "
    "left behind in the plugins folder despite find_plugins not finding it",
)
def test_single_file_install_with_import_error_leaves_no_artifact(env):
    source = env.tmp_path / "missing_dependency.py"
    source.write_text(
        "import a_dependency_that_does_not_exist\n"
        "\n"
        "__plugin_name__ = 'Missing Dependency'\n"
        "__plugin_version__ = '1.0.0'\n"
        "__plugin_pythoncompat__ = '>=3.11,<4'\n"
        "__plugin_implementation__ = object()\n"
        "__plugin_hooks__ = {}\n",
        encoding="utf-8",
    )

    result = env.plugin._command_install_pythonfile(
        str(source),
        source="missing_dependency.py",
        source_type="path",
        name="missing_dependency.py",
    )

    assert result["result"] is False
    assert not (env.plugins_folder / "missing_dependency.py").exists()
