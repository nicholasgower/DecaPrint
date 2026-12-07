"""
Tests for the file based group manager, ``octoprint.access.groups.FilebasedGroupManager``.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2017 The OctoPrint Project - Released under terms of the AGPLv3 License"

import pytest

from octoprint.access import GUEST_GROUP
from octoprint.access.groups import (
    CyclicSubgroupReference,
    FilebasedGroupManager,
    Group,
    GroupAlreadyExists,
    GroupCantBeChanged,
    GroupUnremovable,
    UnknownGroup,
)
from octoprint.access.permissions import Permissions
from octoprint.access.users import FilebasedUserManager
from octoprint.util import yaml


def test_default_groups(group_manager):
    assert [g.key for g in group_manager.default_groups] == ["users"]

    assert group_manager.admin_group.is_changeable() is False
    assert group_manager.admin_group.is_removable() is False
    assert group_manager.user_group.is_default() is True
    assert group_manager.user_group.is_changeable() is True
    assert group_manager.guest_group.is_toggleable() is False
    assert group_manager.find_group("readonly").is_toggleable() is True

    assert group_manager.default_permissions_for_group("admins") == [Permissions.ADMIN]


def test_find_group(group_manager):
    assert group_manager.find_group(None) is None
    assert group_manager.find_group("doesnotexist") is None
    assert group_manager.find_group("admins").key == "admins"


def test_readonly_split_permissions(group_manager):
    readonly = group_manager.find_group("readonly")

    assert readonly.has_permission(Permissions.STATUS)
    assert readonly.has_permission(Permissions.SETTINGS_READ)
    assert not readonly.has_permission(Permissions.PRINT)
    assert not readonly.has_permission(Permissions.SETTINGS)
    assert not readonly.has_permission(Permissions.ADMIN)


def test_add_and_remove_group(group_manager):
    group_manager.add_group(
        "operators",
        "Operators",
        "People who operate the printer",
        permissions=[Permissions.STATUS],
        subgroups=[],
    )

    group = group_manager.find_group("operators")
    assert group is not None
    assert group.get_name() == "Operators"
    assert group.get_description() == "People who operate the printer"
    assert [p.key for p in group.permissions] == ["STATUS"]
    assert group.is_default() is False

    group_manager.remove_group("operators")
    assert group_manager.find_group("operators") is None


def test_add_group_persists_across_reload(group_manager, groupfile):
    group_manager.add_group(
        "operators",
        "Operators",
        "People who operate the printer",
        permissions=[Permissions.STATUS],
        subgroups=["readonly"],
        default=True,
    )

    reloaded = FilebasedGroupManager(path=str(groupfile))
    group = reloaded.find_group("operators")

    assert group is not None
    assert group.get_name() == "Operators"
    assert group.get_description() == "People who operate the printer"
    assert [p.key for p in group.permissions] == ["STATUS"]
    assert [g.key for g in group.subgroups] == ["readonly"]
    assert group.is_default() is True
    assert reloaded.default_groups == [reloaded.find_group("users"), group]

    data = yaml.load_from_file(path=str(groupfile))
    assert data["_version"] == FilebasedGroupManager.FILE_VERSION
    assert data["groups"]["operators"]["permissions"] == ["STATUS"]
    assert data["groups"]["operators"]["subgroups"] == ["readonly"]


def test_add_duplicate_group_raises(group_manager):
    group_manager.add_group("operators", "Operators", "", [], [])

    with pytest.raises(GroupAlreadyExists):
        group_manager.add_group("operators", "Other", "", [], [])

    group_manager.add_group("operators", "Replaced", "", [], [], overwrite=True)
    assert group_manager.find_group("operators").get_name() == "Replaced"


def test_remove_unknown_group_raises(group_manager):
    with pytest.raises(UnknownGroup):
        group_manager.remove_group("doesnotexist")


@pytest.mark.parametrize("key", ["admins", "users", "guests", "readonly"])
def test_remove_default_group_raises(group_manager, key):
    with pytest.raises(GroupUnremovable):
        group_manager.remove_group(key)


@pytest.mark.parametrize("key", ["admins", "readonly"])
def test_update_unchangeable_group_raises(group_manager, key):
    with pytest.raises(GroupCantBeChanged):
        group_manager.update_group(key, description="nope")

    with pytest.raises(GroupCantBeChanged):
        group_manager.find_group(key).add_permissions_to_group([Permissions.STATUS])

    with pytest.raises(GroupCantBeChanged):
        group_manager.find_group(key).change_default(True)


def test_update_group(group_manager, groupfile):
    group_manager.add_group("operators", "Operators", "", [], [])
    group_manager.add_group("auditors", "Auditors", "", [], [])

    group_manager.update_group(
        "operators",
        description="Updated description",
        permissions=[Permissions.STATUS],
        subgroups=["auditors"],
        default=True,
    )

    group = group_manager.find_group("operators")
    assert group.get_description() == "Updated description"
    assert [p.key for p in group.permissions] == ["STATUS"]
    assert [g.key for g in group.subgroups] == ["auditors"]
    assert group.is_default() is True

    reloaded = FilebasedGroupManager(path=str(groupfile))
    group = reloaded.find_group("operators")
    assert [p.key for p in group.permissions] == ["STATUS"]
    assert [g.key for g in group.subgroups] == ["auditors"]
    assert group.is_default() is True


def test_group_permissions_are_aggregated(group_manager):
    group_manager.add_group("child", "Child", "", [Permissions.STATUS], [])
    group_manager.add_group("parent", "Parent", "", [Permissions.PRINT], ["child"])

    parent = group_manager.find_group("parent")

    assert parent.has_permission(Permissions.STATUS)
    assert parent.has_permission(Permissions.PRINT)
    assert not parent.has_permission(Permissions.ADMIN)

    needs = {(need.method, need.value) for need in parent.needs}
    assert ("group", "parent") in needs
    assert ("group", "child") in needs
    assert ("role", "status") in needs
    assert ("role", "print") in needs


def test_admin_group_has_all_permissions(group_manager):
    admin = group_manager.admin_group

    assert {p.key for p in admin.permissions} == {p.key for p in Permissions.all()}
    assert admin.has_permission(Permissions.SETTINGS)


def test_guest_group_strips_dangerous_permissions(group_manager):
    guest = group_manager.guest_group

    assert guest.add_permissions_to_group([Permissions.ADMIN]) is False
    assert guest.add_permissions_to_group([Permissions.STATUS]) is True
    assert Permissions.ADMIN not in guest.permissions
    assert Permissions.STATUS in guest.permissions


def test_guest_group_filters_on_construction():
    group = Group(
        GUEST_GROUP,
        "Guests",
        permissions=[Permissions.ADMIN, Permissions.STATUS],
    )

    assert [p.key for p in group.permissions] == ["STATUS"]
    assert group.dangerous is False


def test_guest_permissions_are_stripped_on_load(group_manager, groupfile):
    data = {
        "_version": 2,
        "groups": {
            "guests": {
                "permissions": ["ADMIN"],
                "subgroups": [],
                "default": False,
            }
        },
        "tracked": [p.key for p in Permissions.all()],
    }
    with groupfile.open("w", encoding="utf-8") as handle:
        yaml.save_to_file(data, file=handle, pretty=True)

    reloaded = FilebasedGroupManager(path=str(groupfile))

    guest = reloaded.find_group("guests")
    assert guest is not None
    assert Permissions.ADMIN not in guest.permissions
    # the other default groups are still there
    assert reloaded.find_group("admins") is not None

    stored = yaml.load_from_file(path=str(groupfile))
    assert "ADMIN" not in stored["groups"]["guests"]["permissions"]


def test_cyclic_subgroup_reference_three_groups(group_manager):
    group_manager.add_group("alpha", "Alpha", "", [], [])
    group_manager.add_group("beta", "Beta", "", [], ["alpha"])
    group_manager.add_group("gamma", "Gamma", "", [], ["beta"])

    with pytest.raises(CyclicSubgroupReference):
        group_manager.update_group("alpha", subgroups=["gamma"])


def test_add_subgroups_to_group_detects_cycle(group_manager):
    alpha = group_manager.find_group("users")
    beta = Group("beta", "Beta", subgroups=[alpha])

    with pytest.raises(CyclicSubgroupReference):
        alpha.add_subgroups_to_group([beta])


def test_group_as_dict(group_manager):
    group = group_manager.find_group("users")

    data = group.as_dict()
    assert data["key"] == "users"
    assert data["name"] == "Operator"
    assert data["default"] is True
    assert data["removable"] is False
    assert "STATUS" in data["permissions"]
    assert data["needs"]["group"] == ["users"]


class RecordingGroupListener:
    def __init__(self):
        self.events = []

    def on_group_added(self, group):
        self.events.append(("added", group.key))

    def on_group_removed(self, group):
        self.events.append(("removed", group.key))

    def on_group_permissions_changed(self, group, added=None, removed=None):
        self.events.append(
            (
                "permissions_changed",
                group.key,
                {p.key for p in added or []},
                {p.key for p in removed or []},
            )
        )

    def on_group_subgroups_changed(self, group, added=None, removed=None):
        self.events.append(
            (
                "subgroups_changed",
                group.key,
                {g.key for g in added or []},
                {g.key for g in removed or []},
            )
        )


def test_group_listeners_are_notified(group_manager):
    listener = RecordingGroupListener()
    group_manager.register_listener(listener)

    group_manager.add_group("operators", "Operators", "", [], [])
    group_manager.update_group("operators", permissions=[Permissions.STATUS])
    group_manager.update_group("operators", permissions=[])
    group_manager.update_group("operators", subgroups=["users"])
    group_manager.remove_group("operators")
    group_manager.unregister_listener(listener)

    assert ("added", "operators") in listener.events
    assert ("permissions_changed", "operators", {"STATUS"}, set()) in listener.events
    assert ("permissions_changed", "operators", set(), {"STATUS"}) in listener.events
    assert ("subgroups_changed", "operators", {"users"}, set()) in listener.events
    assert ("removed", "operators") in listener.events


def test_removing_group_removes_it_from_users(
    user_manager, group_manager, userfile, settings_manager
):
    group_manager.add_group("operators", "Operators", "", [Permissions.STATUS], [])
    user_manager.add_user("alice", "secret", True, [], ["operators"])

    assert [g.key for g in user_manager.find_user("alice").groups] == ["operators"]

    group_manager.remove_group("operators")

    assert user_manager.find_user("alice").groups == []

    reloaded = FilebasedUserManager(
        group_manager, path=str(userfile), settings=settings_manager
    )
    assert reloaded.find_user("alice").groups == []
