"""Per-method tests for the cheapest ``Server._setup_*`` helpers.

These run without a full :class:`octoprint.server.Server` instance: the helpers
only read ``self._settings``, ``self._plugin_manager`` and the module globals
they assign. Constructing the real server would start the server heartbeat and
bind a port, neither of which is needed to check what a helper binds and which
configuration it reads.
"""

from __future__ import annotations

import logging
import os
from types import SimpleNamespace

import pytest
from _fakes.plugins import RecordingPluginManager

import octoprint.access.groups
import octoprint.access.users
import octoprint.server
import octoprint.settings

_SERVER_GLOBALS = (
    "analysisQueue",
    "connectivityChecker",
    "fileManager",
    "groupManager",
    "printer",
    "printers",
    "printerProfileManager",
    "slicingManager",
    "userManager",
)


@pytest.fixture
def server(monkeypatch, settings_manager):
    """A ``Server`` without ``__init__``, plus restoration of its globals."""
    monkeypatch.setattr(octoprint.settings, "_instance", settings_manager)
    for name in _SERVER_GLOBALS:
        monkeypatch.setattr(octoprint.server, name, getattr(octoprint.server, name, None))

    instance = object.__new__(octoprint.server.Server)
    instance._settings = settings_manager
    instance._plugin_manager = RecordingPluginManager()
    instance._logger = logging.getLogger("octoprint.test")
    return instance


def test_setup_json_encoding_registers_access_types(server):
    from octoprint.access.groups import Group
    from octoprint.access.permissions import OctoPrintPermission
    from octoprint.access.users import User
    from octoprint.util.json import JsonEncoding

    server._setup_json_encoding()

    for typ in (User, Group, OctoPrintPermission):
        assert typ in JsonEncoding.encoders


def test_setup_storage_managers_binds_the_uploads_folder(server, settings_manager):
    from octoprint.filemanager import FileDestinations
    from octoprint.filemanager.storage.local import LocalFileStorage

    managers = server._setup_storage_managers()

    assert list(managers) == [FileDestinations.LOCAL]
    local = managers[FileDestinations.LOCAL]
    assert isinstance(local, LocalFileStorage)
    assert local.basefolder == os.path.realpath(settings_manager.getBaseFolder("uploads"))
    assert local._really_universal is False

    settings_manager.setBoolean(["feature", "enforceReallyUniversalFilenames"], True)
    assert server._setup_storage_managers()[FileDestinations.LOCAL]._really_universal


def test_setup_file_manager_uses_the_storage_and_analysis_queue(
    server, monkeypatch, settings_manager
):
    from octoprint.filemanager import FileDestinations

    finish_callbacks = []
    analysis_queue = SimpleNamespace(register_finish_callback=finish_callbacks.append)
    slicing_manager = object()
    profile_manager = object()
    monkeypatch.setattr(octoprint.server, "analysisQueue", analysis_queue)
    monkeypatch.setattr(octoprint.server, "slicingManager", slicing_manager)
    monkeypatch.setattr(octoprint.server, "printerProfileManager", profile_manager)

    server._setup_file_manager()

    manager = octoprint.server.fileManager
    assert manager._analysis_queue is analysis_queue
    assert manager._slicing_manager is slicing_manager
    assert manager._printer_profile_manager is profile_manager
    assert FileDestinations.LOCAL in manager._storage_managers
    assert finish_callbacks == [manager._on_analysis_finished]


def test_setup_group_and_user_manager_fall_back_to_filebased(server):
    server._setup_group_manager({})
    group_manager = octoprint.server.groupManager
    assert isinstance(group_manager, octoprint.access.groups.FilebasedGroupManager)

    server._setup_user_manager({})
    user_manager = octoprint.server.userManager
    assert isinstance(user_manager, octoprint.access.users.FilebasedUserManager)
    assert user_manager._group_manager is group_manager


def test_setup_printer_prefers_a_plugin_factory(server):
    created = []
    printer = object()

    def factory(components):
        created.append(components)
        return printer

    server._plugin_manager = RecordingPluginManager(
        hooks={"octoprint.printer.factory": {"fake": factory}}
    )

    components = {"name": "value"}
    server._setup_printer(components)

    assert octoprint.server.printer is printer
    assert created == [components]


def test_setup_printer_skips_invalid_additional_ids_before_construction(
    server, settings_manager, monkeypatch
):
    from octoprint.server.util import printer_resolution

    created = []

    def factory(printer_id, printer_config):
        created.append(printer_id)
        return object()

    monkeypatch.setattr(printer_resolution, "_default_printer_factory", factory)
    settings_manager.set(["printers"], {"Bad Id!": {"name": "Bad"}}, force=True)

    printer = object()
    server._plugin_manager = RecordingPluginManager(
        hooks={"octoprint.printer.factory": {"fake": lambda components: printer}}
    )

    server._setup_printer({})

    assert created == []
    assert octoprint.server.printers.ids() == ["default"]
    assert octoprint.server.printers.resolve("default") is printer


def test_setup_connectivity_checker_binds_and_follows_settings(
    server, monkeypatch, settings_manager, recording_events
):
    from octoprint.events import Events

    class FakeChecker:
        def __init__(self, **values):
            self.__dict__.update(values)
            self.checks = 0

        def check_immediately(self):
            self.checks += 1

    def current_values():
        return {
            "enabled": settings_manager.getBoolean(["server", "onlineCheck", "enabled"]),
            "interval": settings_manager.getInt(["server", "onlineCheck", "interval"]),
            "host": settings_manager.get(["server", "onlineCheck", "host"]),
            "port": settings_manager.getInt(["server", "onlineCheck", "port"]),
            "name": settings_manager.get(["server", "onlineCheck", "name"]),
        }

    checker = FakeChecker(**current_values())
    server._connectivity_checker = checker
    monkeypatch.setattr(octoprint.server, "eventManager", recording_events)

    server._setup_connectivity_checker()

    assert octoprint.server.connectivityChecker is checker
    assert [event for event, _ in recording_events.registrations] == [
        Events.SETTINGS_UPDATED
    ]

    callback = recording_events.registrations[0][1]

    # unchanged settings do not trigger a check
    callback()
    assert checker.checks == 0

    settings_manager.setInt(["server", "onlineCheck", "interval"], 1234)
    callback()
    assert checker.checks == 1
    assert checker.interval == 1234
