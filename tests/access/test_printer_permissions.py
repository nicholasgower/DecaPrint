"""Hybrid per-printer permission restrictions (model C).

Global grants apply to all printers unless a per-printer restriction is
configured for the user (directly or via a group); a configured restriction
replaces the global grant for that printer only. With no restrictions
configured anywhere the behaviour is identical to ``User.has_permission``.
"""

from octoprint.access.groups import Group
from octoprint.access.permissions import Permissions, can_for_printer
from octoprint.access.users import User


def make_user(permissions, groups=None, printer_permissions=None):
    return User(
        "sam",
        "hash",
        True,
        permissions=[Permissions.find(key) for key in permissions],
        groups=groups or [],
        printer_permissions=printer_permissions,
    )


def test_normalize_printer_permissions_drops_invalid_entries():
    from octoprint.access.permissions import normalize_printer_permissions

    assert normalize_printer_permissions(None) == {}
    assert normalize_printer_permissions("nope") == {}
    assert normalize_printer_permissions(
        {
            "prusa-1": "PRINT",
            "mk4": ["STATUS", 42, None],
            "": ["PRINT"],
            42: ["PRINT"],
            "bad-value": 42,
        }
    ) == {"prusa-1": ["PRINT"], "mk4": ["STATUS"]}


def test_can_for_printer_rejects_none():
    user = make_user(["PRINT"])

    assert can_for_printer(None, Permissions.PRINT, "prusa-1") is False
    assert can_for_printer(user, None, "prusa-1") is False


def test_no_restriction_anywhere_matches_global_permission():
    user = make_user(["PRINT"])

    assert can_for_printer(user, Permissions.PRINT, "default")
    assert can_for_printer(user, Permissions.PRINT, "prusa-1")
    assert not can_for_printer(user, Permissions.CONTROL, "prusa-1")


def test_user_restriction_replaces_global_for_that_printer_only():
    user = make_user(
        ["PRINT", "CONTROL"],
        printer_permissions={"prusa-1": ["CONTROL"]},
    )

    assert can_for_printer(user, Permissions.PRINT, "default")
    assert not can_for_printer(user, Permissions.PRINT, "prusa-1")
    assert can_for_printer(user, Permissions.CONTROL, "prusa-1")
    assert can_for_printer(user, Permissions.CONTROL, "default")


def test_empty_restriction_locks_printer_out():
    user = make_user(["PRINT"], printer_permissions={"prusa-1": []})

    assert can_for_printer(user, Permissions.PRINT, "default")
    assert not can_for_printer(user, Permissions.PRINT, "prusa-1")
    assert user.can_for_printer(Permissions.PRINT, "default")


def test_group_restriction_applies_via_membership():
    group = Group(
        "operators",
        "Operators",
        permissions=[Permissions.find("PRINT")],
        printer_permissions={"prusa-1": ["STATUS"]},
    )
    user = make_user([], groups=[group])

    assert can_for_printer(user, Permissions.PRINT, "default")
    assert not can_for_printer(user, Permissions.PRINT, "prusa-1")
    assert can_for_printer(user, Permissions.STATUS, "prusa-1")


def test_restrictions_pool_across_sources():
    group = Group(
        "operators",
        "Operators",
        permissions=[],
        printer_permissions={"prusa-1": ["PRINT"]},
    )
    user = make_user(
        ["CONTROL"],
        groups=[group],
        printer_permissions={"prusa-1": ["STATUS"]},
    )

    # a restriction exists for prusa-1, so only the pooled per-printer
    # grants (PRINT from the group, STATUS from the user) count there
    assert can_for_printer(user, Permissions.PRINT, "prusa-1")
    assert can_for_printer(user, Permissions.STATUS, "prusa-1")
    assert not can_for_printer(user, Permissions.CONTROL, "prusa-1")
    assert can_for_printer(user, Permissions.CONTROL, "default")


def test_admin_restriction_key_grants_everything_for_that_printer():
    user = make_user(["PRINT"], printer_permissions={"prusa-1": ["ADMIN"]})

    assert can_for_printer(user, Permissions.CONTROL, "prusa-1")
    assert not can_for_printer(user, Permissions.CONTROL, "default")


def test_guest_group_strips_dangerous_restriction_keys():
    group = Group(
        "guests",
        "Guests",
        permissions=[],
        printer_permissions={"prusa-1": ["ADMIN", "STATUS"]},
    )

    assert group.printer_permissions == {"prusa-1": ["STATUS"]}


def test_user_as_dict_omits_empty_restrictions():
    assert "printer_permissions" not in make_user(["PRINT"]).as_dict()

    restricted = make_user(["PRINT"], printer_permissions={"prusa-1": ["PRINT"]})
    assert restricted.as_dict()["printer_permissions"] == {"prusa-1": ["PRINT"]}
