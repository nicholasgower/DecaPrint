"""
Tests for the file based user manager, ``octoprint.access.users.FilebasedUserManager``.

The tests use a real manager on a temporary basedir so that the YAML persistence
layer is exercised as well.
"""

__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2017 The OctoPrint Project - Released under terms of the AGPLv3 License"

import pytest

import octoprint.access.users
from octoprint.access.permissions import Permissions
from octoprint.access.users import (
    NOLOGIN_PWHASH,
    CorruptUserStorage,
    FilebasedUserManager,
    InvalidUsername,
    LoginStatusListener,
    UnknownUser,
    UserAlreadyExists,
)
from octoprint.util import yaml


def test_add_user_defaults(user_manager, group_manager):
    user_manager.add_user("alice", "secret")

    user = user_manager.find_user("alice")
    assert user is not None
    assert user.get_name() == "alice"
    assert user.get_id() == "alice"
    assert user.is_active is False
    assert user.groups == [group_manager.user_group]
    assert user.permissions == []
    assert user.has_password() is True
    assert user.check_password("secret")
    assert not user.check_password("wrong")


def test_add_user_with_permissions_and_groups(user_manager):
    user_manager.add_user(
        "bob", "secret", True, [Permissions.STATUS, "PRINT"], ["readonly"]
    )

    user = user_manager.find_user("bob")
    assert user.is_active is True
    assert [g.key for g in user.groups] == ["readonly"]
    assert sorted(p.key for p in user.permissions) == ["PRINT", "STATUS"]
    assert user.has_permission(Permissions.STATUS)
    assert user.has_permission(Permissions.PRINT)
    assert not user.has_permission(Permissions.ADMIN)


def test_admin_group_grants_everything(user_manager):
    user_manager.add_user("root", "secret", True, [], ["admins"])

    user = user_manager.find_user("root")
    for permission in Permissions.all():
        assert user.has_permission(permission)


def test_add_duplicate_user_raises(user_manager):
    user_manager.add_user("alice", "secret", True)

    with pytest.raises(UserAlreadyExists):
        user_manager.add_user("alice", "other", True)

    # the first user must be untouched
    assert user_manager.check_password("alice", "secret")
    assert not user_manager.check_password("alice", "other")


def test_add_duplicate_user_with_overwrite(user_manager):
    user_manager.add_user("alice", "secret", True)

    user_manager.add_user("alice", "other", True, overwrite=True)

    assert user_manager.check_password("alice", "other")
    assert not user_manager.check_password("alice", "secret")


@pytest.mark.parametrize("username", ["", " ", "\t", " alice", "alice "])
def test_add_user_with_invalid_username(user_manager, username):
    with pytest.raises(InvalidUsername):
        user_manager.add_user(username, "secret", True)

    assert user_manager.get_all_users() == []


def test_remove_user(user_manager, userfile):
    user_manager.add_user("alice", "secret", True)

    user_manager.remove_user("alice")

    assert user_manager.find_user("alice") is None
    assert user_manager.get_all_users() == []
    assert "alice" not in userfile.read_text(encoding="utf-8")


def test_remove_unknown_user_raises(user_manager):
    with pytest.raises(UnknownUser):
        user_manager.remove_user("ghost")


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("change_user_activation", ("ghost", True)),
        ("change_user_permissions", ("ghost", [])),
        ("add_permissions_to_user", ("ghost", [Permissions.STATUS])),
        ("remove_permissions_from_user", ("ghost", [Permissions.STATUS])),
        ("change_user_groups", ("ghost", [])),
        ("add_groups_to_user", ("ghost", [])),
        ("remove_groups_from_user", ("ghost", [])),
        ("change_user_password", ("ghost", "secret")),
        ("change_user_setting", ("ghost", "key", "value")),
        ("change_user_settings", ("ghost", {"key": "value"})),
        ("get_all_user_settings", ("ghost",)),
        ("get_user_setting", ("ghost", "key")),
        ("generate_api_key", ("ghost",)),
        ("delete_api_key", ("ghost",)),
        ("signature_key_for_user", ("ghost", "secret")),
    ],
)
def test_unknown_user_raises(user_manager, method, args):
    with pytest.raises(UnknownUser):
        getattr(user_manager, method)(*args)


def test_change_user_password(user_manager):
    user_manager.add_user("alice", "old", True)

    user_manager.change_user_password("alice", "new")

    assert user_manager.check_password("alice", "new")
    assert not user_manager.check_password("alice", "old")


def test_change_user_password_to_nologin(user_manager):
    user_manager.add_user("alice", "secret", True)

    user_manager.change_user_password("alice", None)

    user = user_manager.find_user("alice")
    assert user.has_password() is False
    assert user._passwordHash == NOLOGIN_PWHASH
    assert not user.check_password(None)
    assert not user.check_password("")
    assert not user.check_password("secret")


def test_change_user_activation(user_manager, group_manager, userfile, settings_manager):
    user_manager.add_user("alice", "secret", True)

    user_manager.change_user_activation("alice", False)

    assert user_manager.find_user("alice").is_active is False

    reloaded = FilebasedUserManager(
        group_manager, path=str(userfile), settings=settings_manager
    )
    assert reloaded.find_user("alice").is_active is False


def test_change_user_permissions(user_manager):
    user_manager.add_user("alice", "secret", True, [Permissions.STATUS])

    user_manager.change_user_permissions("alice", [Permissions.STATUS, "PRINT"])
    assert sorted(p.key for p in user_manager.find_user("alice").permissions) == [
        "PRINT",
        "STATUS",
    ]

    user_manager.change_user_permissions("alice", [Permissions.PRINT])
    assert [p.key for p in user_manager.find_user("alice").permissions] == ["PRINT"]

    user_manager.remove_permissions_from_user("alice", [Permissions.PRINT])
    assert user_manager.find_user("alice").permissions == []

    user_manager.add_permissions_to_user("alice", [Permissions.STATUS])
    assert [p.key for p in user_manager.find_user("alice").permissions] == ["STATUS"]


def test_change_user_groups(user_manager):
    user_manager.add_user("alice", "secret", True)

    user_manager.change_user_groups("alice", ["admins"])
    assert [g.key for g in user_manager.find_user("alice").groups] == ["admins"]

    user_manager.add_groups_to_user("alice", ["readonly"])
    assert sorted(g.key for g in user_manager.find_user("alice").groups) == [
        "admins",
        "readonly",
    ]

    user_manager.remove_groups_from_user("alice", ["admins"])
    assert [g.key for g in user_manager.find_user("alice").groups] == ["readonly"]


def test_non_toggleable_group_is_not_added(user_manager, group_manager):
    user_manager.add_user("alice", "secret", True)

    user_manager.add_groups_to_user("alice", [group_manager.guest_group])

    assert [g.key for g in user_manager.find_user("alice").groups] == ["users"]


def test_api_key_generation_and_rotation(
    user_manager, group_manager, userfile, settings_manager
):
    user_manager.add_user("alice", "secret", True)

    first = user_manager.generate_api_key("alice")
    assert first
    found = user_manager.find_user(apikey=first)
    assert found is not None
    assert found.get_name() == "alice"

    # no prefix matching, a truncated key must not authenticate
    assert user_manager.find_user(apikey=first[:-1]) is None

    second = user_manager.generate_api_key("alice")
    assert second != first
    assert user_manager.find_user(apikey=first) is None
    assert user_manager.find_user(apikey=second).get_name() == "alice"

    reloaded = FilebasedUserManager(
        group_manager, path=str(userfile), settings=settings_manager
    )
    assert reloaded.find_user(apikey=second).get_name() == "alice"

    user_manager.delete_api_key("alice")
    assert user_manager.find_user(apikey=second) is None


def test_api_keys_are_unique_per_user(user_manager):
    user_manager.add_user("alice", "secret", True)
    user_manager.add_user("bob", "secret", True)

    alices_key = user_manager.generate_api_key("alice")
    bobs_key = user_manager.generate_api_key("bob")

    assert alices_key != bobs_key
    assert user_manager.find_user(apikey=alices_key).get_name() == "alice"
    assert user_manager.find_user(apikey=bobs_key).get_name() == "bob"


def test_find_user_without_criteria(user_manager):
    user_manager.add_user("alice", "secret", True)

    assert user_manager.find_user() is None
    assert user_manager.find_user("ghost") is None
    assert user_manager.find_user(apikey=None) is None
    assert user_manager.find_user(session="unknown") is None


def test_find_user_by_session(user_manager):
    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))

    assert user_manager.find_user(session=session_user.session) is session_user
    assert (
        user_manager.find_user(userid="alice", session=session_user.session)
        is session_user
    )
    assert user_manager.find_user(userid="bob", session=session_user.session) is None

    # an unknown session only falls back to the plain user lookup when not fresh
    assert user_manager.find_user(userid="alice", session="unknown") is not None
    assert user_manager.find_user(userid="alice", session="unknown", fresh=True) is None


def test_user_persists_across_reload(
    user_manager, group_manager, userfile, settings_manager
):
    user_manager.add_user("alice", "secret", True, ["STATUS"], ["readonly"])
    apikey = user_manager.generate_api_key("alice")
    user_manager.change_user_setting("alice", ("ui", "theme"), "dark")

    reloaded = FilebasedUserManager(
        group_manager, path=str(userfile), settings=settings_manager
    )

    user = reloaded.find_user("alice")
    assert user is not None
    assert user.is_active is True
    assert [p.key for p in user.permissions] == ["STATUS"]
    assert [g.key for g in user.groups] == ["readonly"]
    assert user.check_password("secret")
    assert user.as_dict()["apikey"] == apikey
    assert reloaded.get_user_setting("alice", ("ui", "theme")) == "dark"

    data = yaml.load_from_file(path=str(userfile))
    assert data["_version"] == FilebasedUserManager.FILE_VERSION
    assert data["alice"]["active"] is True
    assert data["alice"]["groups"] == ["readonly"]
    assert data["alice"]["permissions"] == ["STATUS"]


def test_user_settings(user_manager):
    user_manager.add_user("alice", "secret", True)

    assert user_manager.get_user_setting("alice", "key") is None
    assert user_manager.get_all_user_settings("alice") == {}

    user_manager.change_user_setting("alice", "key", "value")
    assert user_manager.get_user_setting("alice", "key") == "value"

    user_manager.change_user_setting("alice", ("nested", "deep"), 42)
    assert user_manager.get_user_setting("alice", ["nested", "deep"]) == 42

    user_manager.change_user_settings("alice", {"other": 1, "another": 2})
    assert user_manager.get_all_user_settings("alice") == {
        "key": "value",
        "nested": {"deep": 42},
        "other": 1,
        "another": 2,
    }


def test_user_as_dict(user_manager):
    user_manager.add_user("alice", "secret", True, ["STATUS"], ["users"])
    user_manager.generate_api_key("alice")

    data = user_manager.find_user("alice").as_dict()

    assert data["name"] == "alice"
    assert data["active"] is True
    assert data["permissions"] == ["STATUS"]
    assert data["groups"] == ["users"]
    assert data["apikey"]
    assert data["settings"] == {}
    assert data["has_password"] is True
    assert data["needs"]["group"] == ["users"]


def test_has_been_customized(user_manager):
    assert user_manager.has_been_customized() is False
    assert user_manager.initialized is False

    user_manager.add_user("alice", "secret", True)

    assert user_manager.has_been_customized() is True
    assert user_manager.initialized is True
    assert user_manager.enabled is True


def test_guest_and_internal_defaults(user_manager):
    anonymous = user_manager.anonymous_user_factory()
    assert anonymous.is_anonymous is True
    assert anonymous.get_name() is None
    assert [g.key for g in anonymous.groups] == ["guests"]
    assert not anonymous.has_permission(Permissions.ADMIN)
    assert anonymous.as_dict() == {"needs": {"group": ["guests"]}}

    internal = user_manager.internal_user_factory()
    assert internal.get_name() == "_internal"
    assert internal.is_active is True
    assert [g.key for g in internal.groups] == ["admins", "users"]
    assert internal.has_permission(Permissions.ADMIN)


@pytest.mark.parametrize("content", ["", "just a string\n", "- one\n- two\n"])
def test_corrupt_user_storage(group_manager, userfile, settings_manager, content):
    userfile.write_text(content, encoding="utf-8")

    with pytest.raises(CorruptUserStorage):
        FilebasedUserManager(group_manager, path=str(userfile), settings=settings_manager)


def test_legacy_roles_are_migrated(group_manager, userfile, settings_manager):
    password_hash = FilebasedUserManager.create_password_hash("secret")
    data = {
        "_version": 1,
        "legacyadmin": {"password": password_hash, "active": True, "roles": ["admin"]},
        "legacyuser": {"password": password_hash, "active": True, "roles": ["user"]},
    }
    with userfile.open("w", encoding="utf-8") as handle:
        yaml.save_to_file(data, file=handle, pretty=True)

    user_manager = FilebasedUserManager(
        group_manager, path=str(userfile), settings=settings_manager
    )

    assert sorted(g.key for g in user_manager.find_user("legacyadmin").groups) == [
        "admins",
        "users",
    ]
    assert [g.key for g in user_manager.find_user("legacyuser").groups] == ["users"]

    migrated = yaml.load_from_file(path=str(userfile))
    assert migrated["_version"] == FilebasedUserManager.FILE_VERSION
    assert (userfile.parent / "users.v1.yaml").exists()


def test_legacy_password_hash_is_migrated(user_manager, settings_manager):
    user_manager.add_user("alice", "secret", True)
    user = user_manager.find_user("alice")
    user._passwordHash = octoprint.access.users.UserManager.create_legacy_password_hash(
        "secret", "salt"
    )
    user_manager._dirty = True
    user_manager._save(force=True)

    settings_manager.set(["accessControl", "salt"], "salt")
    # cleanup_legacy_hashes() makes a backup of config.yaml, which therefore must
    # exist before the legacy hash gets replaced
    settings_manager.save()

    assert user_manager.check_password("alice", "secret")
    assert user_manager.find_user("alice")._passwordHash.startswith(
        ("$argon2id$", "$pbkdf2-")
    )
    assert not user_manager.check_password("alice", "wrong")


def test_signature_key_depends_on_password(user_manager):
    user_manager.add_user("alice", "secret", True)

    first = user_manager.signature_key_for_user("alice", "secret-key")
    assert first
    assert user_manager.signature_key_for_user("alice", "secret-key") == first
    assert user_manager.signature_key_for_user("alice", "other-key") != first

    user_manager.change_user_password("alice", "new")

    assert user_manager.signature_key_for_user("alice", "secret-key") != first
    # the internal user has no password and therefore no stored hash
    assert user_manager.signature_key_for_user("_internal", "secret-key")


@pytest.mark.xfail(
    strict=True,
    raises=AttributeError,
    reason="FilebasedUserManager.remove_permissions_from_users iterates the dict "
    "keys instead of the User objects, see src/octoprint/access/users.py:649",
)
def test_remove_permissions_from_users(user_manager):
    """Removing a permission from all users should update every user."""
    user_manager.add_user("alice", "secret", True, [Permissions.STATUS])
    user_manager.add_user("bob", "secret", True, [Permissions.STATUS, "PRINT"])

    user_manager.remove_permissions_from_users([Permissions.STATUS])

    assert user_manager.find_user("alice").permissions == []
    assert [p.key for p in user_manager.find_user("bob").permissions] == ["PRINT"]


class RecordingLoginListener(LoginStatusListener):
    def __init__(self):
        self.events = []

    def on_user_logged_in(self, user):
        self.events.append(("logged_in", user.get_name()))

    def on_user_logged_out(self, user, stale=False):
        self.events.append(("logged_out", user.get_name(), stale))

    def on_user_added(self, user):
        self.events.append(("added", user.get_name()))

    def on_user_modified(self, user):
        self.events.append(("modified", user.get_name()))


def test_login_status_listeners(user_manager):
    listener = RecordingLoginListener()
    user_manager.register_login_status_listener(listener)

    user_manager.add_user("alice", "secret", True)
    session_user = user_manager.login_user(user_manager.find_user("alice"))
    user_manager.change_user_activation("alice", False)
    user_manager.logout_user(session_user)
    user_manager.unregister_login_status_listener(listener)

    assert ("added", "alice") in listener.events
    assert ("logged_in", "alice") in listener.events
    assert ("modified", "alice") in listener.events
    assert ("logged_out", "alice", False) in listener.events
