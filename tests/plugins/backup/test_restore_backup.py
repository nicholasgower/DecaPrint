__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

import json
import zipfile

import pytest
import requests
import yaml

from octoprint.plugins.backup import BackupPlugin


class FakeSettings:
    def __init__(self, basedir):
        self._basedir = str(basedir)

    def global_get(self, path, **kwargs):
        return None

    def get_boolean(self, path, **kwargs):
        return False

    def get(self, path, **kwargs):
        return None


class FakePluginManager:
    def __init__(self, installed=None):
        self.plugins = installed or {}

    def get_hooks(self, name, *args, **kwargs):
        return {}


def _read_config(basedir):
    with open(basedir / "config.yaml") as f:
        return yaml.safe_load(f)


def _create_backup_zip(
    path, plugin_list=None, config="restored: true\n", unknown_plugins=None
):
    with zipfile.ZipFile(path, "w") as zip:
        zip.writestr("metadata.json", json.dumps({"version": "1.0.0"}))
        zip.writestr("basedir/config.yaml", config)
        zip.writestr("basedir/users.yaml", "{}\n")
        if plugin_list is not None:
            zip.writestr("plugin_list.json", json.dumps(plugin_list))
    return path


@pytest.fixture
def restore_environment(tmp_path, monkeypatch):
    basedir = tmp_path / "basedir"
    basedir.mkdir()
    (basedir / "config.yaml").write_text("initial: true\n")
    datafolder = tmp_path / "data"
    datafolder.mkdir()

    backup_path = _create_backup_zip(
        tmp_path / "backup.zip",
        plugin_list=[
            {"key": "plugin_a", "name": "Plugin A", "url": None},
            {"key": "plugin_b", "name": "Plugin B", "url": None},
        ],
    )

    plugin_repo = {
        "plugin_a": {
            "id": "plugin_a",
            "title": "Plugin A",
            "archive": "https://example.com/plugin_a.zip",
        },
        "plugin_b": {
            "id": "plugin_b",
            "title": "Plugin B",
            "archive": "https://example.com/plugin_b.zip",
        },
    }

    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", classmethod(lambda cls, settings: True)
    )
    monkeypatch.setattr(
        BackupPlugin,
        "_clean_dir_backup",
        classmethod(lambda cls, basedir, on_log_progress=None: None),
    )
    monkeypatch.setattr(
        BackupPlugin,
        "_get_plugin_repository_data",
        classmethod(lambda cls, url: plugin_repo),
    )

    return {
        "basedir": basedir,
        "datafolder": datafolder,
        "backup_path": backup_path,
        "settings": FakeSettings(basedir),
        "plugin_manager": FakePluginManager(),
        "plugin_repo": plugin_repo,
    }


def _restore(env, monkeypatch, on_install_plugins=None, **kwargs):
    reported_failed = []
    reported_unknown = []
    restore_failed = []

    result = BackupPlugin._restore_backup(
        str(env["backup_path"]),
        settings=env["settings"],
        plugin_manager=env["plugin_manager"],
        datafolder=str(env["datafolder"]),
        on_install_plugins=on_install_plugins,
        on_report_unknown_plugins=reported_unknown.append,
        on_report_failed_plugins=reported_failed.append,
        on_restore_failed=lambda path: restore_failed.append(path),
        **kwargs,
    )

    return result, reported_failed, reported_unknown, restore_failed


def test_restore_continues_on_plugin_install_failure(restore_environment, monkeypatch):
    env = restore_environment
    installed = []

    def on_install_plugins(plugins):
        installed.extend(plugin["id"] for plugin in plugins)
        return [
            {
                "id": "plugin_b",
                "name": "Plugin B",
                "reason": "Download of https://example.com/plugin_b.zip timed out "
                "after 60 seconds.",
            }
        ]

    result, reported_failed, reported_unknown, restore_failed = _restore(
        env,
        monkeypatch,
        on_install_plugins=on_install_plugins,
        continue_on_plugin_error=True,
    )

    assert result is True
    assert installed == ["plugin_a", "plugin_b"]
    assert restore_failed == []

    # the failure is reported as a summary, including the reason
    assert len(reported_failed) == 1
    assert reported_failed[0] == [
        {
            "id": "plugin_b",
            "name": "Plugin B",
            "reason": "Download of https://example.com/plugin_b.zip timed out "
            "after 60 seconds.",
        }
    ]

    # unknown plugins are still reported and the config was restored
    assert reported_unknown == [[]]
    config = _read_config(env["basedir"])
    assert config == {"restored": True}


def test_restore_aborts_on_plugin_install_failure(restore_environment, monkeypatch):
    env = restore_environment
    failure = {"id": "plugin_a", "name": "Plugin A", "reason": "download failed"}

    result, reported_failed, _, restore_failed = _restore(
        env,
        monkeypatch,
        on_install_plugins=lambda plugins: [failure],
        continue_on_plugin_error=False,
    )

    assert result is False
    assert restore_failed == [str(env["backup_path"])]
    assert reported_failed == [[failure]]

    # config data was not replaced
    config = _read_config(env["basedir"])
    assert config == {"initial": True}


def test_restore_handles_install_callback_exception(restore_environment, monkeypatch):
    env = restore_environment

    def on_install_plugins(plugins):
        raise RuntimeError("something broke")

    result, reported_failed, _, restore_failed = _restore(
        env,
        monkeypatch,
        on_install_plugins=on_install_plugins,
        continue_on_plugin_error=True,
    )

    assert result is True
    assert restore_failed == []
    assert len(reported_failed) == 1
    assert reported_failed[0][0]["id"] == "unknown"
    assert "Unexpected error" in reported_failed[0][0]["reason"]


def test_restore_reports_unknown_plugins_as_before(restore_environment, monkeypatch):
    env = restore_environment
    env["plugin_repo"].pop("plugin_b")

    result, reported_failed, reported_unknown, _ = _restore(
        env,
        monkeypatch,
        on_install_plugins=lambda plugins: [],
        continue_on_plugin_error=True,
    )

    assert result is True
    assert reported_failed == []
    assert len(reported_unknown) == 1
    assert [plugin["key"] for plugin in reported_unknown[0]] == ["plugin_b"]


class FakePipCaller:
    def __init__(self, returncode=0, stderr=None):
        self.returncode = returncode
        self.stderr = stderr or []
        self.on_log_call = None
        self.on_log_stdout = None
        self.on_log_stderr = None

    def execute(self, *args, **kwargs):
        return self.returncode, [], self.stderr


class FakePrepareInstall:
    def __init__(self, path="/tmp/plugin.zip"):
        self.path = path

    def __enter__(self):
        return type("InstallPreparationResult", (), {"path": self.path, "args": []})()

    def __exit__(self, *args):
        return False


def test_install_plugin_reports_download_timeout(monkeypatch):
    logs = []

    def fail(*args, **kwargs):
        raise requests.exceptions.ReadTimeout("read timed out")

    monkeypatch.setattr("octoprint.plugins.backup.prepare_install", fail)
    monkeypatch.setattr(BackupPlugin, "_pip_caller", FakePipCaller())

    result = BackupPlugin._install_plugin(
        {
            "id": "plugin_a",
            "title": "Plugin A",
            "archive": "https://example.com/plugin_a.zip",
        },
        download_timeout=60,
        on_log=logs.append,
    )

    assert result["result"] is False
    assert result["id"] == "plugin_a"
    assert "timed out after 60 seconds" in result["reason"]
    assert "https://example.com/plugin_a.zip" in result["reason"]
    assert any("timed out" in line for line in logs)


def test_install_plugin_reports_pip_failure(monkeypatch):
    monkeypatch.setattr(
        "octoprint.plugins.backup.prepare_install", lambda *a, **k: FakePrepareInstall()
    )
    monkeypatch.setattr(
        BackupPlugin,
        "_pip_caller",
        FakePipCaller(returncode=1, stderr=["ERROR: Could not find a version"]),
    )

    result = BackupPlugin._install_plugin(
        {
            "id": "plugin_a",
            "title": "Plugin A",
            "archive": "https://example.com/plugin_a.zip",
        }
    )

    assert result["result"] is False
    assert result["reason"] == "ERROR: Could not find a version"


def test_install_plugin_reports_success(monkeypatch):
    monkeypatch.setattr(
        "octoprint.plugins.backup.prepare_install", lambda *a, **k: FakePrepareInstall()
    )
    monkeypatch.setattr(BackupPlugin, "_pip_caller", FakePipCaller())

    result = BackupPlugin._install_plugin(
        {
            "id": "plugin_a",
            "title": "Plugin A",
            "archive": "https://example.com/plugin_a.zip",
        }
    )

    assert result == {"result": True, "id": "plugin_a", "name": "Plugin A"}
