"""Tests for the bundled Core Wizard plugin.

The plugin's Python side is a dispatcher: it asks every sub wizard whether it is
required, names it and supplies template data.  The tests drive the real sub
wizard implementations against a fake settings store and fake managers, and
cover the ACL wizard endpoint through a real Flask test client.
"""

import flask
import pytest

import octoprint.plugin
import octoprint.server.api  # noqa: F401  (imported before any request context)
from octoprint.plugins.corewizard import CoreWizardPlugin
from octoprint.plugins.corewizard.subwizards import Subwizards


class FakeSettings:
    def __init__(self, data=None):
        self.data = data or {}
        self.saved = 0

    def global_get(self, path, defaults=None):
        value = self.data
        try:
            for key in path:
                value = value[key]
        except (KeyError, TypeError):
            return defaults
        return value

    def save(self):
        self.saved += 1


class FakeUserManager:
    def __init__(self, customized=False):
        self.customized = customized
        self.added = []

    def has_been_customized(self):
        return self.customized

    def add_user(self, username, password, active, permissions, groups, overwrite=False):
        self.added.append(
            {
                "username": username,
                "password": password,
                "active": active,
                "permissions": permissions,
                "groups": groups,
                "overwrite": overwrite,
            }
        )


class FakeProfileManager:
    def __init__(self, unmodified=True, count=1):
        self.unmodified = unmodified
        self.profile_count = count

    def is_default_unmodified(self):
        return self.unmodified


def complete_server_settings(first_run=True, customized=False, profile_unmodified=False):
    return (
        {
            "server": {
                "firstRun": first_run,
                "commands": {
                    "systemShutdownCommand": "sudo shutdown",
                    "systemRestartCommand": "sudo reboot",
                    "serverRestartCommand": "sudo systemctl restart octoprint",
                },
                "onlineCheck": {"enabled": True},
                "pluginBlocklist": {"enabled": True},
            }
        },
        FakeUserManager(customized),
        FakeProfileManager(unmodified=profile_unmodified),
    )


@pytest.fixture
def make_plugin():
    def factory(data=None, user_customized=False, profile_unmodified=False):
        settings = FakeSettings(
            data if data is not None else complete_server_settings()[0]
        )
        plugin = CoreWizardPlugin()
        plugin._settings = settings
        plugin._user_manager = FakeUserManager(user_customized)
        plugin._printer_profile_manager = FakeProfileManager(
            unmodified=profile_unmodified
        )
        return plugin

    return factory


def test_plugin_composes_all_subwizards(make_plugin):
    plugin = make_plugin()

    assert isinstance(plugin, Subwizards)
    for name in (
        "_is_servercommands_wizard_required",
        "_is_acl_wizard_required",
        "_is_onlinecheck_wizard_required",
        "_is_pluginblocklist_wizard_required",
        "_is_printerprofile_wizard_required",
    ):
        assert callable(getattr(plugin, name))


def test_wizard_version(make_plugin):
    assert make_plugin().get_wizard_version() == 4


def test_nothing_required_when_everything_is_configured(make_plugin):
    plugin = make_plugin(profile_unmodified=False, user_customized=True)

    assert plugin.is_wizard_required() is False
    assert plugin.get_template_configs() == []


def test_missing_server_commands_require_wizard(make_plugin):
    data, _, _ = complete_server_settings()
    data["server"]["commands"].pop("serverRestartCommand")
    plugin = make_plugin(data, user_customized=True)

    assert plugin.is_wizard_required() is True


def test_unmodified_profile_requires_wizard(make_plugin):
    plugin = make_plugin(user_customized=True, profile_unmodified=True)

    assert plugin.is_wizard_required() is True


def test_uncustomized_user_manager_requires_acl_wizard(make_plugin):
    plugin = make_plugin(profile_unmodified=False, user_customized=False)

    assert plugin.is_wizard_required() is True


def test_missing_onlinecheck_and_blocklist_require_wizard(make_plugin):
    data, _, _ = complete_server_settings()
    data["server"]["onlineCheck"] = {}
    plugin = make_plugin(data, user_customized=True)
    assert plugin.is_wizard_required() is True

    data, _, _ = complete_server_settings()
    data["server"]["pluginBlocklist"] = {}
    plugin = make_plugin(data, user_customized=True)
    assert plugin.is_wizard_required() is True


def test_firstrun_only_wizards_are_skipped_after_first_run(make_plugin):
    data, _, _ = complete_server_settings(first_run=False)
    # break the two first-run-only requirements on purpose
    data["server"]["commands"] = {}
    plugin = make_plugin(data, user_customized=True, profile_unmodified=True)

    assert plugin.is_wizard_required() is False
    assert plugin.get_template_configs() == []


def test_non_firstrun_wizards_still_apply_after_first_run(make_plugin):
    data, _, _ = complete_server_settings(first_run=False)
    plugin = make_plugin(data, user_customized=False)

    assert plugin.is_wizard_required() is True
    types = {config["suffix"] for config in plugin.get_template_configs()}
    assert "_acl" in types
    assert "_servercommands" not in types


def test_template_configs_for_required_wizards(make_plugin):
    data, _, _ = complete_server_settings()
    data["server"]["commands"] = {}
    data["server"]["onlineCheck"] = {}
    data["server"]["pluginBlocklist"] = {}
    plugin = make_plugin(data, user_customized=False, profile_unmodified=True)

    configs = {config["suffix"]: config for config in plugin.get_template_configs()}

    assert set(configs) == {
        "_servercommands",
        "_acl",
        "_onlinecheck",
        "_pluginblocklist",
        "_printerprofile",
    }
    acl = configs["_acl"]
    assert acl["type"] == "wizard"
    assert acl["template"] == "corewizard_acl_wizard.jinja2"
    assert acl["div"] == "wizard_plugin_corewizard_acl"
    assert acl["name"]
    # additional wizard data is merged into the config
    assert acl["mandatory"] is True
    assert configs["_onlinecheck"]["mandatory"] is True
    assert configs["_pluginblocklist"]["mandatory"] is True


def test_wizard_details_cover_all_subwizards(make_plugin):
    plugin = make_plugin(user_customized=False, profile_unmodified=True)

    details = plugin.get_wizard_details()

    assert set(details) == {
        "servercommands",
        "acl",
        "onlinecheck",
        "pluginblocklist",
        "printerprofile",
    }
    assert details["acl"] == {"required": True}
    assert details["printerprofile"] == {"required": True}


def test_assets_only_when_wizard_required(make_plugin):
    plugin = make_plugin(profile_unmodified=False, user_customized=True)
    assert plugin.get_assets() == {}

    plugin = make_plugin(user_customized=False)
    assert plugin.get_assets()["js"] == ["js/corewizard.js"]


def test_blueprint_is_csrf_protected(make_plugin):
    assert make_plugin().is_blueprint_csrf_protected() is True


# ~~ seenWizards bookkeeping is provided by the WizardPlugin contract


def test_wizard_is_ignored_only_when_seen_at_same_or_higher_version(make_plugin):
    plugin = make_plugin()
    plugin._identifier = "corewizard"

    wizard = octoprint.plugin.WizardPlugin
    assert wizard.is_wizard_ignored({}, plugin) is False
    assert wizard.is_wizard_ignored({"corewizard": 3}, plugin) is False
    assert wizard.is_wizard_ignored({"corewizard": 4}, plugin) is True
    assert wizard.is_wizard_ignored({"corewizard": 5}, plugin) is True
    assert wizard.is_wizard_ignored({"corewizard": None}, plugin) is False


def test_non_wizard_is_never_ignored():
    class NotAWizard:
        _identifier = "other"

        def get_wizard_version(self):
            return 1

    assert (
        octoprint.plugin.WizardPlugin.is_wizard_ignored({"other": 1}, NotAWizard())
        is False
    )


def test_required_wizard_is_skipped_only_after_being_seen(make_plugin):
    plugin = make_plugin(user_customized=False)
    plugin._identifier = "corewizard"

    required = plugin.is_wizard_required()
    unseen = octoprint.plugin.WizardPlugin.is_wizard_ignored({}, plugin)
    seen = octoprint.plugin.WizardPlugin.is_wizard_ignored({"corewizard": 4}, plugin)

    assert required is True
    assert unseen is False
    assert seen is True


def test_version_bump_makes_previously_seen_wizard_required_again(make_plugin):
    plugin = make_plugin(user_customized=False)
    plugin._identifier = "corewizard"

    # 3 was seen, 4 is current: the upgrade must present the wizard again
    assert (
        octoprint.plugin.WizardPlugin.is_wizard_ignored({"corewizard": 3}, plugin)
        is False
    )


# ~~ ACL wizard endpoint


@pytest.fixture
def acl_client(make_plugin):
    plugin = make_plugin(user_customized=False)
    plugin._identifier = "corewizard"
    app = flask.Flask(__name__)
    app.add_url_rule("/acl", view_func=plugin.acl_wizard_api, methods=["POST"])
    with app.test_client() as client:
        yield client, plugin


def test_acl_wizard_rejects_when_already_configured(acl_client):
    client, plugin = acl_client
    plugin._settings.data["server"]["firstRun"] = False
    plugin._user_manager.customized = True

    response = client.post("/acl", json={"user": "admin", "pass1": "a", "pass2": "a"})

    assert response.status_code == 404
    assert plugin._user_manager.added == []


def test_acl_wizard_creates_admin_user(acl_client):
    client, plugin = acl_client

    response = client.post(
        "/acl", json={"user": "admin", "pass1": "secret", "pass2": "secret"}
    )

    assert response.status_code == 204
    assert len(plugin._user_manager.added) == 1
    added = plugin._user_manager.added[0]
    assert added["username"] == "admin"
    assert added["password"] == "secret"
    assert added["active"] is True
    assert added["overwrite"] is True
    assert plugin._settings.saved == 1


def test_acl_wizard_requires_matching_passwords(acl_client):
    client, plugin = acl_client

    response = client.post("/acl", json={"user": "admin", "pass1": "a", "pass2": "b"})

    assert response.status_code == 204
    assert plugin._user_manager.added == []
    assert plugin._settings.saved == 1
