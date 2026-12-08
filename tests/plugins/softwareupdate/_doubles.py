"""Doubles shared by the software update plugin tests.

They are kept in a module (instead of the conftest) so individual test modules
can import them without depending on fixture injection.
"""

import copy
import logging
import time
from pathlib import Path

from _fakes.events import RecordingEventManager
from _fakes.plugins import RecordingPluginManager

from octoprint.plugins.softwareupdate import SoftwareUpdatePlugin


class FakeSettings:
    def __init__(self, data=None, basefolder=None):
        self.data = copy.deepcopy(data or {})
        self.data.setdefault("checks", {})
        self.basefolder = Path(basefolder) if basefolder else None
        self.saved = 0
        self.loads = 0
        self.overlays = {}

    def get(self, path, incl_defaults=True, merged=False):
        value = self.data
        for key in path:
            if not isinstance(value, dict) or key not in value:
                return None
            value = value[key]
        return copy.deepcopy(value)

    def get_int(self, path):
        value = self.get(path)
        return int(value) if value is not None else 0

    def get_boolean(self, path):
        return bool(self.get(path))

    def set(self, path, value, force=False, defaults=None):
        parent = self.data
        for key in path[:-1]:
            parent = parent.setdefault(key, {})
        parent[path[-1]] = copy.deepcopy(value)

    def remove(self, path, defaults=None):
        parent = self.data
        for key in path[:-1]:
            if not isinstance(parent, dict) or key not in parent:
                return
            parent = parent[key]
        if isinstance(parent, dict):
            parent.pop(path[-1], None)

    def save(self):
        self.saved += 1

    def load(self):
        self.loads += 1

    def global_get(self, path):
        return self.get(path)

    def global_get_basefolder(self, folder):
        if self.basefolder is None:
            return None
        return str(self.basefolder / folder)

    def getBaseFolder(self, folder):
        return self.global_get_basefolder(folder)

    def get_plugin_logfile_path(self, postfix=None):
        name = f"plugin_softwareupdate_{postfix}.log" if postfix else "plugin.log"
        return str((self.basefolder or Path(".")) / name)

    def add_overlay(self, data, key=None):
        self.overlays[key] = copy.deepcopy(data)

    def remove_overlay(self, key):
        self.overlays.pop(key, None)


class FakeConnectivityChecker:
    def __init__(self, online=True):
        self.online = online
        self.checks = 0

    def check_immediately(self):
        self.checks += 1
        return self.online


class FakePrinter:
    def __init__(self, printing=False, paused=False):
        self.printing = printing
        self.paused = paused

    def is_printing(self):
        return self.printing

    def is_paused(self):
        return self.paused


class FakeSystemCommands:
    def __init__(self, server_restart=False, system_restart=False):
        self.server_restart = server_restart
        self.system_restart = system_restart
        self.calls = []

    def has_server_restart_command(self):
        return self.server_restart

    def has_system_restart_command(self):
        return self.system_restart

    def perform_server_restart(self):
        self.calls.append("server")
        return "server"

    def perform_system_restart(self):
        self.calls.append("system")
        return "system"


class RecordedThread:
    """A ``threading.Thread`` replacement that records but never runs."""

    instances = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon
        self.name = name
        self.started = False
        RecordedThread.instances.append(self)

    def start(self):
        self.started = True

    def join(self, timeout=None):
        pass


def make_plugin_manager(hooks=None, enabled_plugins=None):
    manager = RecordingPluginManager(
        hooks={"octoprint.plugin.softwareupdate.check_config": hooks or {}}
    )
    manager.enabled_plugins = set(enabled_plugins or [])
    return manager


def make_plugin(
    tmp_path,
    settings=None,
    plugin_manager=None,
    event_bus=None,
    connectivity=None,
    printer=None,
    system_commands=None,
):
    plugin = SoftwareUpdatePlugin()
    plugin._identifier = "softwareupdate"
    plugin._basefolder = str(tmp_path)
    if settings is None:
        settings = FakeSettings(basefolder=tmp_path)
    elif settings.basefolder is None:
        settings.basefolder = tmp_path
    plugin._settings = settings
    plugin._plugin_manager = plugin_manager or make_plugin_manager()
    plugin._event_bus = event_bus or RecordingEventManager()
    plugin._logger = logging.getLogger("test.softwareupdate")
    plugin._connectivity_checker = connectivity or FakeConnectivityChecker()
    plugin._printer = printer or FakePrinter()
    plugin._system_commands = system_commands or FakeSystemCommands()
    plugin._get_throttled = lambda: False
    plugin._console_logger = plugin._logger
    plugin._environment_supported = True
    plugin._storage_sufficient = True
    plugin._environment_ready.set()
    plugin._version_cache_path = str(tmp_path / "versioncache.yaml")
    plugin._update_log_path = str(tmp_path / "updatelog.yaml")
    plugin._version_cache_ttl = 300
    plugin._overlay_cache = {}
    plugin._overlay_cache_ttl = 300
    plugin._overlay_cache_timestamp = time.time()
    plugin._queued_updates_abort_timer = None
    return plugin
