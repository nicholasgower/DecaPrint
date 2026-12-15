"""Failures on the way up, before anything listens on a port.

A broken ``config.yaml``, an unusable basedir, folder paths that collide or a
plugin that refuses to initialize must produce a :class:`FatalStartupError`
that names the cause, and must not leave a worker thread behind. Failures that
are deliberately survivable (a plugin raising from its own ``initialize`` or
``on_after_startup``) must be contained and logged instead.

Everything here is process level: no socket is opened, so the tests can run
anywhere and stay fast.
"""

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

import pytest

import octoprint
import octoprint.plugin
import octoprint.server
import octoprint.settings


def _thread_ids():
    return {thread.ident for thread in threading.enumerate()}


def _assert_no_leftover_threads(before):
    assert _thread_ids() - before == set()


def _cause_chain(exception):
    result = []
    current = exception
    while current is not None:
        result.append(current)
        current = getattr(current, "cause", None) or current.__cause__
    return result


@pytest.fixture
def quiet_platform(monkeypatch):
    """Silence the logging bootstrap and reset the settings singleton.

    ``preinit_logging`` reconfigures the global logging tree and
    ``init_logging`` installs file handlers in the basedir; neither is part of
    what these tests check.
    """
    monkeypatch.setattr(
        octoprint,
        "preinit_logging",
        lambda *args, **kwargs: (logging.getLogger("octoprint.test"), []),
    )
    monkeypatch.setattr(
        octoprint,
        "init_logging",
        lambda *args, **kwargs: logging.getLogger("octoprint.test"),
    )
    monkeypatch.setattr(octoprint.settings, "_instance", None)


def _init_platform(basedir):
    return octoprint.init_platform(str(basedir), None)


def test_invalid_config_yaml_is_a_fatal_startup_error(quiet_platform, tmp_path):
    basedir = tmp_path / "basedir"
    basedir.mkdir()
    config = basedir / "config.yaml"
    config.write_text("server: [unclosed\n", encoding="utf-8")

    before = _thread_ids()
    with pytest.raises(octoprint.FatalStartupError) as raised:
        _init_platform(basedir)
    _assert_no_leftover_threads(before)

    error = raised.value
    message = str(error)
    assert "Could not initialize settings manager" in message
    assert "Error parsing the configuration file" in message
    assert str(config) in message

    from octoprint.settings import InvalidYaml

    assert any(isinstance(item, InvalidYaml) for item in _cause_chain(error))
    assert isinstance(error.__cause__, octoprint.FatalStartupError)


def test_unresolved_secret_reference_is_a_fatal_startup_error(quiet_platform, tmp_path):
    from octoprint.settings import InvalidSettings

    basedir = tmp_path / "basedir"
    basedir.mkdir()
    (basedir / "config.yaml").write_text(
        "server:\n  secretKey: ${secret:boot_key}\n", encoding="utf-8"
    )

    before = _thread_ids()
    with pytest.raises(octoprint.FatalStartupError) as raised:
        _init_platform(basedir)
    _assert_no_leftover_threads(before)

    error = raised.value
    message = str(error)
    # the startup stops before login or the user manager, naming the key and the
    # reference instead of starting up with an empty secret
    assert "Could not initialize settings manager" in message
    assert "server.secretKey" in message
    assert "${secret:boot_key}" in message
    assert "secrets.yaml" in message
    assert any(isinstance(item, InvalidSettings) for item in _cause_chain(error))


def test_basedir_that_cannot_be_created_names_the_path(quiet_platform, tmp_path):
    basedir = tmp_path / "basedir"
    # a regular file where the basedir should be is enough to make creation fail
    basedir.write_text("not a directory", encoding="utf-8")

    before = _thread_ids()
    with pytest.raises(octoprint.FatalStartupError) as raised:
        _init_platform(basedir)
    _assert_no_leftover_threads(before)

    error = raised.value
    assert "Could not initialize settings manager" in str(error)
    assert "basedir" in str(error)
    assert isinstance(error.cause, OSError)


def test_duplicate_folder_paths_fail_the_sanity_check(quiet_platform, tmp_path):
    basedir = tmp_path / "basedir"
    basedir.mkdir()
    shared = tmp_path / "shared"
    shared.mkdir()
    (basedir / "config.yaml").write_text(
        f"folder:\n  uploads: {shared}\n  timelapse: {shared}\n", encoding="utf-8"
    )

    before = _thread_ids()
    with pytest.raises(octoprint.FatalStartupError) as raised:
        _init_platform(basedir)
    _assert_no_leftover_threads(before)

    error = raised.value
    assert "Configured folders didn't pass sanity check" in str(error)
    assert error.cause is not None
    assert "duplicate folder paths" in str(error.cause).lower()
    assert "uploads" in str(error.cause) and "timelapse" in str(error.cause)


def test_plugin_manager_initialization_failure_is_fatal(
    quiet_platform, monkeypatch, tmp_path
):
    from octoprint.plugin.core import PluginCantInitialize

    def failing_plugin_system(*args, **kwargs):
        raise PluginCantInitialize("boom", "kapow")

    monkeypatch.setattr(octoprint, "init_event_manager", lambda settings: None)
    monkeypatch.setattr(
        octoprint, "init_connectivity_checker", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(octoprint, "init_pluginsystem", failing_plugin_system)

    basedir = tmp_path / "basedir"
    basedir.mkdir()

    before = _thread_ids()
    with pytest.raises(octoprint.FatalStartupError) as raised:
        _init_platform(basedir)
    _assert_no_leftover_threads(before)

    error = raised.value
    assert "Could not initialize plugin manager" in str(error)
    assert "Plugin boom cannot be initialized: kapow" in str(error)
    assert isinstance(error.cause, PluginCantInitialize)


def test_plugin_initialize_error_disables_the_plugin(monkeypatch, tmp_path):
    """An ordinary exception is contained by the plugin manager."""
    from octoprint.plugin.core import PluginManager

    monkeypatch.setattr(octoprint.plugin, "_instance", None)
    manager = PluginManager(
        plugin_folders=[],
        plugin_bases=[],
        plugin_entry_points=[],
        plugin_disabled_list=[],
    )

    class FailingPlugin:
        def __init__(self):
            self.enabled = True
            self.hooks = {}

        def initialize(self):
            raise RuntimeError("kapow")

    implementation = FailingPlugin()
    plugin = SimpleNamespace(
        name="Boom",
        version="1.0.0",
        location=str(tmp_path),
        hooks={},
        implementation=implementation,
        enabled=True,
    )
    manager.enabled_plugins["boom"] = plugin

    assert manager.initialize_implementations() is None
    assert plugin.enabled is False
    assert "boom" not in manager.plugin_implementations


def test_plugin_error_in_on_after_startup_is_logged_and_contained(monkeypatch, caplog):
    from octoprint.plugin import StartupPlugin

    class FailingPlugin:
        _identifier = "boom"

        def on_after_startup(self):
            raise RuntimeError("kapow")

    class FakePluginManager:
        def get_implementations(self, *types, **kwargs):
            assert StartupPlugin in types
            return [FailingPlugin()]

    class FakeLifecycleManager:
        def __init__(self):
            self.callbacks = []

        def add_callback(self, events, callback):
            self.callbacks.append((events, callback))

    monkeypatch.setattr(octoprint.plugin, "_instance", FakePluginManager())
    lifecycle_manager = FakeLifecycleManager()
    monkeypatch.setattr(octoprint.server, "pluginLifecycleManager", lifecycle_manager)
    caplog.set_level(logging.ERROR, logger="octoprint.plugin")

    server = object.__new__(octoprint.server.Server)
    server._call_afterstartup_plugins()

    assert "Error while calling plugin boom" in caplog.text
    assert "kapow" in caplog.text
    assert lifecycle_manager.callbacks
