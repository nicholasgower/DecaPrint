"""Settings loading, saving and migration of the software update plugin."""

import pytest
from _doubles import FakeSettings, make_plugin

import octoprint.plugin


class Settings(FakeSettings):
    """FakeSettings plus the typed setters the plugin implementation uses."""

    def set_int(self, path, value, **kwargs):
        self.set(path, int(value))

    def set_boolean(self, path, value, **kwargs):
        self.set(path, value in (True, "true", "True", "yes", "1", 1))

    def global_get_boolean(self, path):
        return bool(self.global_get(path))

    def global_set(self, path, value, **kwargs):
        self.set(path, value)


@pytest.fixture
def loaded(tmp_path, monkeypatch):
    """A plugin whose base on_settings_load returns the raw fake settings."""
    monkeypatch.setattr(
        octoprint.plugin.SettingsPlugin,
        "on_settings_load",
        lambda self: dict(self._settings.data),
    )
    return make_plugin(tmp_path)


def test_settings_load_hides_checks_and_reports_credentials(loaded):
    plugin = loaded
    plugin._settings.data["credentials"] = {
        "github": "token",
        "bitbucket_user": None,
        "bitbucket_password": None,
    }
    plugin._get_configured_checks = lambda: {
        "octoprint": {
            "type": "github_release",
            "source": "octoprint",
            "stable_branch": {"branch": "stable"},
            "prerelease_branches": [{"branch": "devel"}],
            "prerelease": True,
            "prerelease_channel": "devel",
        }
    }

    data = plugin.on_settings_load()

    assert "checks" not in data
    assert data["credentials"] == {
        "github_set": True,
        "bitbucket_user_set": False,
        "bitbucket_password_set": False,
    }
    assert data["octoprint_type"] == "github_release"
    assert data["octoprint_source"] == "octoprint"
    assert data["octoprint_source_managed"] is True
    assert data["octoprint_method"] == "unknown"
    assert data["octoprint_branch_mappings"] == [
        {"branch": "stable"},
        {"branch": "devel"},
    ]
    assert data["octoprint_release_channel"] == "devel"
    assert data["pip_enable_check"] is False


def test_settings_load_without_core_check(loaded):
    plugin = loaded
    plugin._settings.data["credentials"] = {}
    plugin._get_configured_checks = lambda: {
        "myplugin": {"type": "github_release", "current": "1.0"}
    }

    data = plugin.on_settings_load()

    assert data["octoprint_checkout_folder"] is None
    assert data["octoprint_type"] is None
    assert data["octoprint_release_channel"] is None
    assert data["octoprint_source"] is None
    assert data["octoprint_source_managed"] is False
    assert data["pip_enable_check"] is False


def test_settings_save_ignores_fields_managed_by_the_source(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._get_configured_checks = lambda: {"octoprint": {"source": "decaprint"}}
    monkeypatch.setattr(plugin, "_check_storage", lambda: None)

    plugin.on_settings_save(
        {
            "cache_ttl": 5,
            "octoprint_checkout_folder": "/stale",
            "octoprint_type": "github_release",
            "octoprint_tracked_branch": "stale",
            "octoprint_pip_target": "stale",
            "octoprint_release_channel": "devel",
            "credentials": {"github": "token"},
        }
    )

    assert plugin._settings.get(["cache_ttl"]) == 5
    assert plugin._version_cache_ttl == 5 * 60
    assert plugin._settings.get(["checks", "octoprint", "checkout_folder"]) is None
    assert plugin._settings.get(["checks", "octoprint", "type"]) is None
    assert plugin._settings.get(["checks", "octoprint", "branch"]) is None
    assert plugin._settings.get(["checks", "octoprint", "pip"]) is None
    assert plugin._settings.get(["credentials", "github"]) == "token"


def test_settings_save_applies_manual_core_check(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._get_configured_checks = lambda: {"octoprint": {"source": "custom"}}
    plugin._settings.data["checks"]["octoprint"] = {
        "source": "custom",
        "prerelease_branches": [{"branch": "devel"}],
    }
    checks = []

    def check_storage():
        checks.append(True)

    monkeypatch.setattr(plugin, "_check_storage", check_storage)

    plugin.on_settings_save(
        {
            "octoprint_type": "git_commit",
            "octoprint_checkout_folder": "/repo",
            "octoprint_tracked_branch": "devel",
            "octoprint_pip_target": "octoprint==2.0",
            "octoprint_release_channel": "devel",
            "pip_enable_check": "true",
            "minimum_free_storage": 200,
            "notify_users": "false",
            "check_overlay_ttl": 7,
            "env_restart_command": None,
        }
    )

    core = plugin._settings.get(["checks", "octoprint"])
    assert core["type"] == "git_commit"
    assert core["method"] == "update_script"
    assert core["checkout_folder"] == "/repo"
    assert core["branch"] == "devel"
    assert core["pip"] == "octoprint==2.0"
    assert core["prerelease"] is True
    assert core["prerelease_channel"] == "devel"
    assert plugin._settings.get(["checks", "pip"]) == {
        "type": "pypi_release",
        "package": "pip",
        "pip": "pip=={target_version}",
    }
    assert plugin._settings.get(["minimum_free_storage"]) == 200
    assert plugin._settings.get(["notify_users"]) is False
    assert plugin._overlay_cache_ttl == 7 * 60
    assert checks == [True]
    assert "octoprint" not in plugin._version_cache


def test_settings_save_disables_pip_check(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._get_configured_checks = lambda: {"octoprint": {"source": "custom"}}
    plugin._settings.data["checks"]["pip"] = {"type": "pypi_release"}
    monkeypatch.setattr(plugin, "_check_storage", lambda: None)

    plugin.on_settings_save({"pip_enable_check": "false"})

    assert plugin._settings.get(["checks", "pip"]) is None
    assert "pip" not in plugin._version_cache


def test_settings_save_clears_release_channel_when_stable(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._get_configured_checks = lambda: {"octoprint": {"source": "custom"}}
    plugin._settings.data["checks"]["octoprint"] = {
        "source": "custom",
        "prerelease": True,
        "prerelease_channel": "devel",
        "prerelease_branches": [{"branch": "devel"}],
    }
    monkeypatch.setattr(plugin, "_check_storage", lambda: None)

    plugin.on_settings_save({"octoprint_release_channel": "stable"})

    core = plugin._settings.get(["checks", "octoprint"])
    assert "prerelease" not in core
    assert "prerelease_channel" not in core


def test_migrate_marks_legacy_check_as_custom(tmp_path):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._settings.data["checks"] = {"octoprint": {"type": "github_release"}}

    plugin.on_settings_migrate(11, None)

    assert plugin._settings.get(["checks", "octoprint", "source"]) == "custom"


def test_migrate_lifts_restart_commands_to_core(tmp_path):
    settings = Settings()
    settings.data["server"] = {"commands": {}}
    plugin = make_plugin(tmp_path, settings=settings)
    plugin._settings.data.update(
        {
            "octoprint_restart_command": "restart-octoprint",
            "environment_restart_command": "restart-env",
        }
    )

    plugin.on_settings_migrate(5, 3)

    assert (
        plugin._settings.get(["server", "commands", "serverRestartCommand"])
        == "restart-octoprint"
    )
    assert (
        plugin._settings.get(["server", "commands", "systemRestartCommand"])
        == "restart-env"
    )
    assert plugin._settings.get(["octoprint_restart_command"]) is None
    assert plugin._settings.get(["environment_restart_command"]) is None


@pytest.mark.xfail(
    strict=True,
    reason=(
        "migrating config version 4 clears octoprint_restart_command and "
        "environment_restart_command before the version<5 step reads them, so the "
        "commands are silently dropped (softwareupdate on_settings_migrate order)"
    ),
)
def test_migrate_version_4_keeps_restart_commands(tmp_path):
    settings = Settings()
    settings.data["server"] = {"commands": {}}
    plugin = make_plugin(tmp_path, settings=settings)
    plugin._settings.data.update(
        {
            "octoprint_restart_command": "restart-octoprint",
            "environment_restart_command": "restart-env",
        }
    )

    plugin.on_settings_migrate(5, 4)

    assert (
        plugin._settings.get(["server", "commands", "serverRestartCommand"])
        == "restart-octoprint"
    )


def test_migrate_cleans_legacy_nested_octoprint_check(tmp_path):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._settings.data["checks"] = {
        "octoprint": {
            "octoprint": {"type": "x"},
            "prerelease_channel": "rc/maintenance",
        }
    }

    plugin.on_settings_migrate(2, 2)

    core = plugin._settings.get(["checks", "octoprint"])
    assert core["source"] == "custom"
    assert core["prerelease_channel"] == "prerelease"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "softwareupdate on_settings_migrate leaves checks.octoprint as None for config "
        "version 1 and the later version<10 step calls dict(None), raising TypeError"
    ),
)
def test_migrate_circular_octoprint_check_from_version_1(tmp_path):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._settings.data["checks"] = {"octoprint": {"octoprint": {"type": "x"}}}

    plugin.on_settings_migrate(2, 1)

    assert plugin._settings.get(["checks", "octoprint"]) is None


def test_migrate_maps_prerelease_channels(tmp_path):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._settings.data["checks"] = {"octoprint": {"prerelease_channel": "rc/devel"}}

    plugin.on_settings_migrate(10, 9)

    assert (
        plugin._settings.get(["checks", "octoprint", "prerelease_channel"])
        == "prerelease"
    )


def test_migrate_removes_check_providers(tmp_path):
    plugin = make_plugin(tmp_path, settings=Settings())
    plugin._settings.data["check_providers"] = {"foo": "bar"}

    plugin.on_settings_migrate(11, 7)

    assert plugin._settings.get(["check_providers"]) is None
