"""Restoring backups, including corrupt archives and rollback behaviour."""

import json
import os
import shutil
import zipfile
from types import SimpleNamespace

import flask
import pytest
import werkzeug.exceptions

from octoprint.plugins.backup import UNKNOWN_PLUGINS_FILE, BackupPlugin


def _restore_zip(path, version="2.0.2", config=True, users=True, extra=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json", json.dumps({"version": version, "excludes": []})
        )
        if config:
            archive.writestr("basedir/config.yaml", "server:\n  firstRun: false\n")
        if users:
            archive.writestr("basedir/users.yaml", "users: {}\n")
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return path


@pytest.fixture
def restore_env(plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(BackupPlugin, "_restore_supported", lambda settings: True)
    monkeypatch.setattr(
        BackupPlugin, "_get_plugin_repository_data", lambda url, logger=None: {}
    )
    tmpfolder = tmp_path / "tmp"
    tmpfolder.mkdir()
    datafolder = tmp_path / "plugin-data"
    datafolder.mkdir()
    return {
        "tmpfolder": str(tmpfolder),
        "datafolder": str(datafolder),
        "root": tmp_path,
    }


def _restore(plugin, env, path, **kwargs):
    return BackupPlugin._restore_backup(
        str(path),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        datafolder=env["datafolder"],
        tmpfolder=env["tmpfolder"],
        **kwargs,
    )


def test_restore_rejects_corrupt_archive(plugin, restore_env):
    errors = []
    path = restore_env["root"] / "corrupt.zip"
    path.write_text("this is not a zip", encoding="utf-8")

    result = _restore(
        plugin,
        restore_env,
        path,
        on_log_error=lambda line, exc_info=None: errors.append(line),
        on_restore_failed=lambda path: errors.append("failed"),
    )

    assert result is False
    assert "failed" in errors
    assert any("Error while running restore" in line for line in errors)


def test_restore_rejects_archive_without_metadata(plugin, restore_env):
    invalid = []
    path = restore_env["root"] / "backup.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("basedir/config.yaml", "server: {}\n")

    result = _restore(plugin, restore_env, path, on_invalid_backup=invalid.append)

    assert result is False
    assert invalid == ["Not an OctoPrint backup, lacks metadata.json"]


def test_restore_rejects_newer_backup(plugin, restore_env):
    invalid = []
    path = _restore_zip(restore_env["root"] / "backup.zip", version="99.0.0")

    result = _restore(plugin, restore_env, path, on_invalid_backup=invalid.append)

    assert result is False
    assert invalid and "newer version" in invalid[0]


def test_restore_rejects_archive_without_config(plugin, restore_env):
    invalid = []
    path = _restore_zip(restore_env["root"] / "backup.zip", config=False)

    result = _restore(plugin, restore_env, path, on_invalid_backup=invalid.append)

    assert result is False
    assert invalid == ["Backup lacks config.yaml"]


def test_restore_rejects_archive_without_users(plugin, restore_env):
    invalid = []
    path = _restore_zip(restore_env["root"] / "backup.zip", users=False)

    result = _restore(plugin, restore_env, path, on_invalid_backup=invalid.append)

    assert result is False
    assert invalid == ["Backup lacks users.yaml"]


def test_restore_replaces_config_and_deletes_archive(plugin, restore_env):
    basedir = plugin._settings._basedir
    path = _restore_zip(restore_env["root"] / "backup.zip")
    progress = []
    done = []

    result = _restore(
        plugin,
        restore_env,
        path,
        delete_on_success=True,
        on_log_progress=progress.append,
        on_restore_done=done.append,
    )

    assert result is True
    with open(os.path.join(basedir, "config.yaml"), encoding="utf-8") as f:
        assert "firstRun: false" in f.read()
    assert os.path.exists(os.path.join(basedir, "users.yaml"))
    assert not path.exists()
    assert done == [str(path)]
    assert any("Unpacking backup" in line for line in progress)


def test_restore_keeps_archive_without_delete_on_success(plugin, restore_env):
    path = _restore_zip(restore_env["root"] / "backup.zip")

    assert _restore(plugin, restore_env, path) is True
    assert path.exists()


def test_restore_reports_unknown_plugins(plugin, restore_env, monkeypatch):
    basedir = plugin._settings._basedir
    os.makedirs(basedir, exist_ok=True)
    path = _restore_zip(
        restore_env["root"] / "backup.zip",
        extra={
            "plugin_list.json": json.dumps(
                [
                    {"key": "known", "name": "Known", "url": "https://example.com"},
                    {"key": "unknown", "name": "Unknown", "url": "https://example.com"},
                ]
            )
        },
    )
    monkeypatch.setattr(
        BackupPlugin,
        "_get_plugin_repository_data",
        lambda url, logger=None: {"known": {"id": "known", "archive": "url"}},
    )
    installed = []
    unknown = []

    result = _restore(
        plugin,
        restore_env,
        path,
        on_install_plugins=installed.extend,
        on_report_unknown_plugins=unknown.extend,
    )

    assert result is True
    assert installed == [{"id": "known", "archive": "url"}]
    assert [entry["key"] for entry in unknown] == ["unknown"]

    unknown_file = os.path.join(restore_env["datafolder"], UNKNOWN_PLUGINS_FILE)
    with open(unknown_file, encoding="utf-8") as f:
        persisted = json.load(f)
    assert [entry["key"] for entry in persisted] == ["unknown"]


def test_restore_rolls_back_when_moving_extracted_data_fails(
    plugin, restore_env, monkeypatch
):
    basedir = plugin._settings._basedir
    marker = os.path.join(basedir, "original.txt")
    with open(marker, "w", encoding="utf-8") as f:
        f.write("original")
    path = _restore_zip(restore_env["root"] / "backup.zip")
    errors = []
    original_move = shutil.move
    calls = []

    def flaky_move(src, dst):
        calls.append((src, dst))
        if len(calls) == 2:
            raise OSError("cannot move")
        return original_move(src, dst)

    monkeypatch.setattr("shutil.move", flaky_move)

    result = _restore(
        plugin,
        restore_env,
        path,
        on_log_error=lambda line, exc_info=None: errors.append(line),
        on_restore_failed=lambda path: errors.append("failed"),
    )

    assert result is False
    assert "failed" in errors
    assert any("Rolling back old config data" in line for line in errors)
    assert os.path.exists(marker)
    with open(marker, encoding="utf-8") as f:
        assert f.read() == "original"


def test_restore_falls_back_to_copy_when_basedir_cannot_be_moved(
    plugin, restore_env, monkeypatch
):
    basedir = plugin._settings._basedir
    path = _restore_zip(restore_env["root"] / "backup.zip")
    errors = []
    original_move = shutil.move

    def failing_move(src, dst):
        if src == basedir:
            raise OSError("cannot rename basedir")
        return original_move(src, dst)

    monkeypatch.setattr("shutil.move", failing_move)

    result = _restore(
        plugin,
        restore_env,
        path,
        on_log_error=lambda line, exc_info=None: errors.append(line),
    )

    assert result is True
    with open(os.path.join(basedir, "config.yaml"), encoding="utf-8") as f:
        assert "firstRun: false" in f.read()
    # the copy based fallback keeps a rollback archive inside the basedir
    assert os.path.exists(os.path.join(basedir, "basedir_before_restore.bck.zip"))


@pytest.mark.skipif(os.name != "nt", reason="restore is unsupported on Windows only")
def test_restore_fails_fast_when_unsupported(plugin, tmp_path):
    failed = []

    result = BackupPlugin._restore_backup(
        str(tmp_path / "backup.zip"),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        datafolder=str(tmp_path),
        on_restore_failed=failed.append,
    )

    assert result is False
    assert failed == [str(tmp_path / "backup.zip")]


def test_restore_rejects_missing_temporary_folder(plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(BackupPlugin, "_restore_supported", lambda settings: True)
    errors = []
    failed = []

    result = BackupPlugin._restore_backup(
        str(tmp_path / "backup.zip"),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        datafolder=str(tmp_path),
        tmpfolder=str(tmp_path / "missing"),
        on_log_error=lambda line, exc_info=None: errors.append(line),
        on_restore_failed=failed.append,
    )

    assert result is False
    assert any("does not exist or is not writable" in line for line in errors)
    assert failed == [str(tmp_path / "backup.zip")]


def test_restore_upload_rejects_a_name_that_leaves_the_backup_folder(
    plugin, tmp_path, monkeypatch
):
    backups = tmp_path / "backups"
    backups.mkdir()
    source = tmp_path / "backup.zip"
    source.write_bytes(b"")

    monkeypatch.setattr(BackupPlugin, "backups_path", str(backups))
    monkeypatch.setattr(
        "octoprint.plugins.backup.Permissions",
        SimpleNamespace(ADMIN=SimpleNamespace(can=lambda: True)),
    )
    monkeypatch.setattr(
        "octoprint.plugins.backup.credentials_checked_recently", lambda: True
    )
    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", staticmethod(lambda settings: True)
    )

    app = flask.Flask(__name__)
    with app.test_request_context(
        method="POST",
        data={"file.path": str(source), "file.name": "../backups-evil/backup.zip"},
    ):
        with pytest.raises(werkzeug.exceptions.BadRequest):
            plugin.perform_restore()
