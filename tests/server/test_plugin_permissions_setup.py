"""Plugin permission setup during server startup.

``Server._setup_plugin_permissions`` turns the ``octoprint.access.permissions``
plugin hook into entries on :class:`Permissions`.  It has to cope with bundled
and third-party providers, factories that are callables or plain sequences,
permissions that depend on permissions declared by another plugin (in any hook
order), malformed definitions and failing providers.  The tests drive the
method with a minimal plugin manager double and check both the registered
permission objects and the diagnostics.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from types import SimpleNamespace

import pytest
from _fakes.plugins import RecordingPluginManager

import octoprint.access.permissions
import octoprint.server
from octoprint.access.permissions import (
    OctoPrintPermission,
    Permissions,
    PluginOctoPrintPermission,
    PluginPermissionDecorator,
)
from octoprint.vendor.flask_principal import RoleNeed


class PermissionsPluginManager(RecordingPluginManager):
    """Plugin manager double with plugin info records for permission setup."""

    def __init__(self, providers=None, plugin_infos=None):
        super().__init__(hooks={"octoprint.access.permissions": providers or {}})
        self.plugin_infos = plugin_infos or {}

    def get_plugin_info(self, identifier, require_enabled=True):
        return self.plugin_infos.get(identifier)


@pytest.fixture
def server():
    """A ``Server`` without ``__init__`` and a permission registry restored afterwards."""
    original = OrderedDict(Permissions.permissions)
    instance = object.__new__(octoprint.server.Server)
    instance._plugin_manager = PermissionsPluginManager()
    instance._logger = logging.getLogger("octoprint.test.permissions")
    try:
        yield instance
    finally:
        Permissions.permissions.clear()
        Permissions.permissions.update(original)


def _info(key, name, *, bundled=False):
    return SimpleNamespace(key=key, name=name, bundled=bundled)


def test_setup_plugin_permissions_registers_a_bundled_plugin_permission(server, caplog):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "bundled_plugin": lambda: [
                {
                    "key": "manage",
                    "name": "Manage bundling",
                    "description": "Allows managing the bundling",
                    "roles": ["manage", "assist"],
                    "dangerous": True,
                    "default_groups": ["admins"],
                }
            ]
        },
        plugin_infos={
            "bundled_plugin": _info("bundled_plugin", "Bundled Plugin", bundled=True)
        },
    )

    with caplog.at_level(logging.INFO, logger="octoprint.test.permissions"):
        server._setup_plugin_permissions()

    permission = Permissions.PLUGIN_BUNDLED_PLUGIN_MANAGE
    assert isinstance(permission, PluginOctoPrintPermission)
    assert isinstance(permission, OctoPrintPermission)
    assert permission.key == "PLUGIN_BUNDLED_PLUGIN_MANAGE"
    assert permission.get_name() == "Bundled Plugin: Manage bundling"
    assert permission.get_description() == "Allows managing the bundling"
    assert permission.dangerous is True
    assert permission.default_groups == ["admins"]
    assert permission.plugin == "bundled_plugin"
    assert permission.needs == {
        RoleNeed("plugin_bundled_plugin_manage"),
        RoleNeed("plugin_bundled_plugin_assist"),
    }
    assert Permissions.find("PLUGIN_BUNDLED_PLUGIN_MANAGE") is permission
    assert (
        "Added new permission from plugin bundled_plugin: "
        "PLUGIN_BUNDLED_PLUGIN_MANAGE" in caplog.text
    )


def test_setup_plugin_permissions_accepts_list_and_tuple_providers(server):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "list_provider": [
                {"key": "view", "name": "View"},
            ],
            "tuple_provider": ({"key": "edit", "name": "Edit", "roles": ["editor"]},),
        },
        plugin_infos={
            "list_provider": _info("list_provider", "List Provider"),
            "tuple_provider": _info("tuple_provider", "Tuple Provider", bundled=True),
        },
    )

    server._setup_plugin_permissions()

    view_permission = Permissions.PLUGIN_LIST_PROVIDER_VIEW
    edit_permission = Permissions.PLUGIN_TUPLE_PROVIDER_EDIT
    assert isinstance(view_permission, PluginOctoPrintPermission)
    assert view_permission.get_name() == "List Provider: View"
    assert view_permission.dangerous is False
    assert view_permission.default_groups == []
    assert view_permission.needs == set()
    assert isinstance(edit_permission, PluginOctoPrintPermission)
    assert edit_permission.get_name() == "Tuple Provider: Edit"
    assert edit_permission.needs == {RoleNeed("plugin_tuple_provider_editor")}
    assert edit_permission.plugin == "tuple_provider"


def test_setup_plugin_permissions_resolves_chained_dependencies_in_multiple_passes(
    server, caplog
):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "dependent": lambda: [
                {
                    "key": "run",
                    "name": "Run",
                    "roles": ["runner"],
                    "permissions": ["PLUGIN_MIDDLE_USE"],
                }
            ],
            "middle": lambda: [
                {
                    "key": "use",
                    "name": "Use",
                    "roles": ["user"],
                    "permissions": ["PLUGIN_FOUNDATION_BASE"],
                }
            ],
            "foundation": lambda: [
                {
                    "key": "base",
                    "name": "Base",
                    "roles": ["operator"],
                }
            ],
        },
        plugin_infos={
            "dependent": _info("dependent", "Dependent Plugin"),
            "middle": _info("middle", "Middle Plugin"),
            "foundation": _info("foundation", "Foundation Plugin", bundled=True),
        },
    )

    with caplog.at_level(logging.DEBUG, logger="octoprint.test.permissions"):
        server._setup_plugin_permissions()

    base = Permissions.PLUGIN_FOUNDATION_BASE
    middle = Permissions.PLUGIN_MIDDLE_USE
    dependent = Permissions.PLUGIN_DEPENDENT_RUN

    assert isinstance(base, PluginOctoPrintPermission)
    assert isinstance(middle, PluginOctoPrintPermission)
    assert isinstance(dependent, PluginOctoPrintPermission)
    assert middle.needs == {
        RoleNeed("plugin_middle_user"),
        RoleNeed("plugin_foundation_operator"),
    }
    assert dependent.needs == {
        RoleNeed("plugin_dependent_runner"),
        RoleNeed("plugin_middle_user"),
        RoleNeed("plugin_foundation_operator"),
    }
    assert "Plugin permission resolution pass #1, 2 unresolved permissions" in caplog.text
    assert "... pass #1 done, 1 permissions left to resolve" in caplog.text
    assert "Plugin permission resolution pass #2, 1 unresolved permissions" in caplog.text
    assert "... pass #2 done, 0 permissions left to resolve" in caplog.text


def test_setup_plugin_permissions_skips_malformed_definitions(server):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "provider": lambda: [
                "not a dict",
                {"key": "missing_name"},
                {"name": "Missing key"},
                {"key": "good", "name": "Good"},
            ]
        },
        plugin_infos={"provider": _info("provider", "Provider")},
    )

    server._setup_plugin_permissions()

    good = Permissions.PLUGIN_PROVIDER_GOOD
    assert isinstance(good, PluginOctoPrintPermission)
    assert good.get_name() == "Provider: Good"
    provider_permissions = {
        key for key in Permissions.permissions if key.startswith("PLUGIN_PROVIDER_")
    }
    assert provider_permissions == {"PLUGIN_PROVIDER_GOOD"}


def test_setup_plugin_permissions_accepts_valid_key_characters(server):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "provider": lambda: [
                {"key": "Read_Only2", "name": "Read only"},
            ]
        },
        plugin_infos={"provider": _info("provider", "Provider")},
    )

    server._setup_plugin_permissions()

    permission = Permissions.PLUGIN_PROVIDER_READ_ONLY2
    assert isinstance(permission, PluginOctoPrintPermission)
    assert permission.get_name() == "Provider: Read only"


def test_setup_plugin_permissions_rejects_invalid_keys(server, caplog):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "provider": lambda: [
                {"key": "-bad", "name": "Leading hyphen"},
                {"key": "bad-key", "name": "Hyphen"},
                {"key": "bad key", "name": "Space"},
                {"key": "bad.key", "name": "Dot"},
                {"key": "", "name": "Empty"},
                {"key": 123, "name": "Integer"},
                {"key": None, "name": "None"},
                {"key": "good", "name": "Good"},
            ]
        },
        plugin_infos={"provider": _info("provider", "Provider")},
    )

    with caplog.at_level(logging.WARNING, logger="octoprint.test.permissions"):
        server._setup_plugin_permissions()

    good = Permissions.PLUGIN_PROVIDER_GOOD
    assert isinstance(good, PluginOctoPrintPermission)
    assert good.get_name() == "Provider: Good"
    provider_permissions = {
        key for key in Permissions.permissions if key.startswith("PLUGIN_PROVIDER_")
    }
    assert provider_permissions == {"PLUGIN_PROVIDER_GOOD"}
    assert caplog.text.count("Got permission with invalid key from plugin provider") == 7
    assert "Error while creating permission instance/s from provider" not in caplog.text


def test_setup_plugin_permissions_warns_and_skips_unresolved_dependencies(server, caplog):
    definition = {
        "key": "blocked",
        "name": "Blocked",
        "permissions": ["PLUGIN_ABSENT_PROVIDER_BASE"],
    }
    server._plugin_manager = PermissionsPluginManager(
        providers={"provider": lambda: [definition]},
        plugin_infos={"provider": _info("provider", "Provider")},
    )

    with caplog.at_level(logging.WARNING, logger="octoprint.test.permissions"):
        server._setup_plugin_permissions()

    assert "PLUGIN_PROVIDER_BLOCKED" not in Permissions.permissions
    placeholder = Permissions.PLUGIN_PROVIDER_BLOCKED
    assert isinstance(placeholder, PluginPermissionDecorator)
    assert placeholder.key == "PLUGIN_PROVIDER_BLOCKED"
    assert "Unable to resolve permission from provider" in caplog.text
    assert "PLUGIN_ABSENT_PROVIDER_BASE" in caplog.text


def test_setup_plugin_permissions_isolates_failing_providers(server, caplog):
    def exploding_factory():
        raise RuntimeError("factory exploded")

    server._plugin_manager = PermissionsPluginManager(
        providers={
            "exploding": exploding_factory,
            "not_callable": object(),
            "bad_result": lambda: {"key": "ignored", "name": "Ignored"},
            "good": lambda: ({"key": "works", "name": "Works"},),
        },
        plugin_infos={
            "exploding": _info("exploding", "Exploding"),
            "not_callable": _info("not_callable", "Not Callable"),
            "bad_result": _info("bad_result", "Bad Result"),
            "good": _info("good", "Good"),
        },
    )

    with caplog.at_level(logging.ERROR, logger="octoprint.test.permissions"):
        server._setup_plugin_permissions()

    permission = Permissions.PLUGIN_GOOD_WORKS
    assert isinstance(permission, PluginOctoPrintPermission)
    assert permission.get_name() == "Good: Works"
    for plugin in ("exploding", "not_callable", "bad_result"):
        assert f"Error while creating permission instance/s from {plugin}" in caplog.text
    assert "PLUGIN_EXPLODING_WORKS" not in Permissions.permissions
    assert "PLUGIN_BAD_RESULT_IGNORED" not in Permissions.permissions


def test_setup_plugin_permissions_duplicate_key_keeps_first_and_continues(server, caplog):
    server._plugin_manager = PermissionsPluginManager(
        providers={
            "first": lambda: [{"key": "duplicate", "name": "First"}],
            "alias": lambda: [{"key": "duplicate", "name": "Second"}],
            "third": lambda: [{"key": "other", "name": "Other"}],
        },
        plugin_infos={
            "first": _info("first", "First Plugin"),
            "alias": _info("first", "First Plugin"),
            "third": _info("third", "Third Plugin"),
        },
    )

    with caplog.at_level(logging.ERROR, logger="octoprint.test.permissions"):
        server._setup_plugin_permissions()

    permission = Permissions.PLUGIN_FIRST_DUPLICATE
    assert isinstance(permission, PluginOctoPrintPermission)
    assert permission.get_name() == "First Plugin: First"
    assert "PLUGIN_SECOND_DUPLICATE" not in Permissions.permissions
    other = Permissions.PLUGIN_THIRD_OTHER
    assert isinstance(other, PluginOctoPrintPermission)
    assert other.get_name() == "Third Plugin: Other"
    assert "Error while creating permission instance/s from alias" in caplog.text
    assert "Permission PLUGIN_FIRST_DUPLICATE already exists" in caplog.text
