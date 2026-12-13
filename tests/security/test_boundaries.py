"""Regression tests for the findings in the initial security audit.

Each test here corresponds to a row in ``docs/security.md`` section 6 and must
fail if the guard it pins is removed.
"""

import logging
from types import SimpleNamespace

from octoprint.plugins.backup import _backup_upload_target
from octoprint.plugins.pluginmanager import _archive_name
from octoprint.server.util import get_user_for_apikey


def test_backup_upload_name_cannot_escape_the_backup_folder(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()

    assert _backup_upload_target(str(backups), "backup.zip") == str(
        backups / "backup.zip"
    )
    assert _backup_upload_target(str(backups), "../x.zip") is None
    assert _backup_upload_target(str(backups), "../backups-evil/x.zip") is None
    assert _backup_upload_target(str(backups), "/etc/passwd") is None


def test_plugin_archive_name_is_reduced_to_a_basename():
    assert _archive_name("plugin.zip") == "plugin.zip"
    assert _archive_name("../../plugin.zip") == "plugin.zip"
    assert _archive_name("..\\..\\plugin.zip") == "plugin.zip"


def test_api_key_validator_error_does_not_log_the_key(monkeypatch, caplog):
    def failing_hook(key):
        raise RuntimeError("validator exploded")

    class PluginManager:
        def get_hooks(self, name):
            return {"failing": failing_hook}

    user_manager = SimpleNamespace(find_user=lambda **kwargs: None)
    monkeypatch.setattr("octoprint.server.userManager", user_manager, raising=False)
    monkeypatch.setattr("octoprint.server.util.plugin_manager", lambda: PluginManager())

    with caplog.at_level(logging.ERROR):
        assert (
            get_user_for_apikey("super-secret-api-key", remote_address="10.0.0.1") is None
        )

    assert "failing" in caplog.text
    assert "super-secret-api-key" not in caplog.text


def test_deprecated_settings_write_does_not_log_the_value(tmp_path, caplog):
    from octoprint.settings import Settings

    settings = Settings(basedir=str(tmp_path))
    settings.add_overlay(
        {"server": {"secretKey": "overlay-secret"}},
        key="deprecated-key",
        deprecated="use the replacement key instead",
    )

    with caplog.at_level(logging.WARNING):
        settings.set(["server", "secretKey"], "super-secret-value")

    assert "secretKey" in caplog.text
    assert "super-secret-value" not in caplog.text
