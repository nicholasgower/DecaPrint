"""Restore edges: callbacks, rollback equality, restart handling and routes."""

import json
import os
import shutil
import sys
import zipfile
from types import SimpleNamespace

import flask
import pytest

import octoprint.plugins.backup as backup_module
from octoprint.access.permissions import Permissions
from octoprint.plugins.backup import UNKNOWN_PLUGINS_FILE, BackupPlugin


def restore_zip(path, version="2.0.2", config=None, extra=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json", json.dumps({"version": version, "excludes": []})
        )
        archive.writestr(
            "basedir/config.yaml",
            config if config is not None else "server:\n  firstRun: false\n",
        )
        archive.writestr("basedir/users.yaml", "users: {}\n")
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return path


@pytest.fixture
def restore_env(plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", classmethod(lambda cls, settings: True)
    )
    monkeypatch.setattr(
        BackupPlugin, "_get_plugin_repository_data", lambda url, logger=None: {}
    )
    tmpfolder = tmp_path / "tmp"
    tmpfolder.mkdir()
    datafolder = tmp_path / "plugin-data"
    datafolder.mkdir()
    return SimpleNamespace(
        plugin=plugin,
        tmpfolder=str(tmpfolder),
        datafolder=str(datafolder),
        root=tmp_path,
    )


def restore(plugin, env, path, **kwargs):
    return BackupPlugin._restore_backup(
        str(path),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        datafolder=env.datafolder,
        tmpfolder=env.tmpfolder,
        **kwargs,
    )


def snapshot(folder, ignore=()):
    result = {}
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in ignore]
        for name in files:
            path = os.path.join(root, name)
            if name in ignore:
                continue
            with open(path, "rb") as f:
                result[os.path.relpath(path, folder)] = f.read()
    return result


def test_copy_fallback_failure_restores_the_original_tree(restore_env, monkeypatch):
    plugin = restore_env.plugin
    basedir = plugin._settings._basedir
    with open(os.path.join(basedir, "config.yaml"), "w", encoding="utf-8") as f:
        f.write("server:\n  firstRun: true\n")
    with open(os.path.join(basedir, "custom.txt"), "w", encoding="utf-8") as f:
        f.write("original")
    os.makedirs(os.path.join(basedir, "data"), exist_ok=True)
    with open(os.path.join(basedir, "data", "keep.txt"), "w", encoding="utf-8") as f:
        f.write("keep")
    before = snapshot(basedir)
    path = restore_zip(restore_env.root / "backup.zip")
    errors = []
    original_move = shutil.move

    def failing_move(src, dst):
        if os.path.abspath(src) == os.path.abspath(basedir):
            raise OSError("cannot rename basedir")
        return original_move(src, dst)

    def failing_copytree(src, dst, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("shutil.move", failing_move)
    monkeypatch.setattr("shutil.copytree", failing_copytree)

    result = restore(
        plugin,
        restore_env,
        path,
        on_log_error=lambda line, exc_info=None: errors.append(line),
        on_restore_failed=lambda path: errors.append("failed"),
    )

    assert result is False
    assert "failed" in errors
    assert any("Rolling back old config data" in line for line in errors)
    after = snapshot(basedir, ignore=("basedir_before_restore.bck.zip",))
    assert after == before


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BackupPlugin._restore_backup removes the archive in its finally block even "
        "when the restore failed (delete_on_success deletes the only copy)"
    ),
)
def test_failed_restore_with_delete_on_success_keeps_the_archive(restore_env):
    plugin = restore_env.plugin
    path = restore_env.root / "corrupt.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", "{not json")
        archive.writestr("basedir/config.yaml", "server: {}\n")
        archive.writestr("basedir/users.yaml", "users: {}\n")

    result = restore(plugin, restore_env, path, delete_on_success=True)

    assert result is False
    assert path.exists()


def test_restore_runs_a_configured_restart_command(restore_env, monkeypatch):
    plugin = restore_env.plugin
    plugin._settings.global_set(
        ["server", "commands", "serverRestartCommand"], "restart-cmd", force=True
    )
    path = restore_zip(restore_env.root / "backup.zip")
    progress = []
    done = []
    calls = []
    monkeypatch.setattr(backup_module.sarge, "run", lambda *a, **kw: calls.append(a))

    result = restore(
        plugin,
        restore_env,
        path,
        on_log_progress=progress.append,
        on_restore_done=done.append,
    )

    assert result is True
    assert "Restarting..." in progress
    assert done == [str(path)]
    assert calls and calls[0][0] == "restart-cmd"


def test_restore_reports_a_failing_restart_command(restore_env, monkeypatch):
    plugin = restore_env.plugin
    plugin._settings.global_set(
        ["server", "commands", "serverRestartCommand"], "restart-cmd", force=True
    )
    path = restore_zip(restore_env.root / "backup.zip")
    errors = []

    def failing_run(*args, **kwargs):
        raise OSError("cannot restart")

    monkeypatch.setattr(backup_module.sarge, "run", failing_run)

    result = restore(
        plugin,
        restore_env,
        path,
        on_log_error=lambda line, exc_info=None: errors.append(line),
    )

    assert result is False
    assert any("Error while restarting" in line for line in errors)


def test_restore_reports_unknown_plugin_persistence_failure(restore_env):
    plugin = restore_env.plugin
    path = restore_zip(
        restore_env.root / "backup.zip",
        extra={
            "plugin_list.json": json.dumps(
                [{"key": "unknown", "name": "Unknown", "url": "https://example.com"}]
            )
        },
    )
    datafolder = restore_env.root / "plugin-data"
    # a directory where the info file should be makes writing it fail
    os.makedirs(datafolder / UNKNOWN_PLUGINS_FILE)
    errors = []
    reported = []

    result = BackupPlugin._restore_backup(
        str(path),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        datafolder=str(datafolder),
        tmpfolder=restore_env.tmpfolder,
        on_report_unknown_plugins=reported.extend,
        on_log_error=lambda line, exc_info=None: errors.append(line),
    )

    assert result is True
    assert reported
    assert any("Could not persist list of unknown plugins" in line for line in errors)
    assert os.path.isdir(datafolder / UNKNOWN_PLUGINS_FILE)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BackupPlugin._restore_backup compares tmpfolder with basedir + '/' but Windows "
        "paths use a backslash, so a temporary folder inside the basedir is not rejected"
    ),
)
def test_restore_rejects_temp_folder_inside_basedir(plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", classmethod(lambda cls, settings: True)
    )
    basedir = plugin._settings._basedir
    errors = []
    failed = []

    result = BackupPlugin._restore_backup(
        str(tmp_path / "backup.zip"),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        datafolder=str(plugin.backups_path),
        tmpfolder=os.path.join(basedir, "tmp"),
        on_log_error=lambda line, exc_info=None: errors.append(line),
        on_restore_failed=failed.append,
    )

    assert result is False
    assert any("sub path of basedir" in line for line in errors)
    assert failed


# ~~ the HTTP routes


class RecordedThread:
    instances = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon
        self.started = False
        RecordedThread.instances.append(self)

    def start(self):
        self.started = True


class FakePermission:
    def can(self):
        return True


@pytest.fixture
def route(plugin, monkeypatch):
    monkeypatch.setitem(Permissions.permissions, "ADMIN", FakePermission())
    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", classmethod(lambda cls, settings: True)
    )
    monkeypatch.setattr(backup_module, "credentials_checked_recently", lambda: True)
    plugin._settings.global_set(["server", "firstRun"], True)
    RecordedThread.instances = []
    monkeypatch.setattr(backup_module.threading, "Thread", RecordedThread)
    app = flask.Flask(__name__)
    with app.test_request_context("/"):
        yield plugin


def call(plugin, name, **kwargs):
    return getattr(plugin, name)(**kwargs)


def test_restore_endpoint_starts_a_thread_and_reports(route, monkeypatch):
    plugin = route
    path = restore_zip(os.path.join(plugin.backups_path, "backup.zip"))
    captured = {}
    installs = []
    monkeypatch.setattr(
        backup_module, "is_octoprint_compatible", lambda *reqs: reqs[0] != ">=99"
    )
    monkeypatch.setattr(
        backup_module, "is_os_compatible", lambda needs: needs != ["!windows"]
    )
    monkeypatch.setattr(
        BackupPlugin,
        "_install_plugin",
        classmethod(lambda cls, plugin, **kwargs: installs.append(plugin)),
    )
    monkeypatch.setattr(
        BackupPlugin,
        "_restore_backup",
        staticmethod(lambda *args, **kwargs: captured.update(kwargs) or True),
    )

    with flask.Flask(__name__).test_request_context(
        "/restore", method="POST", json={"path": "backup.zip"}
    ):
        response = call(plugin, "perform_restore")

    assert response.get_json() == {"started": True}
    thread = RecordedThread.instances[-1]
    assert thread.started is True
    assert thread.daemon is True
    thread.target(*thread.args, **thread.kwargs)

    captured["on_restore_start"](path)
    captured["on_log_progress"]("progress")
    captured["on_log_error"]("error")
    try:
        raise ValueError("boom")
    except ValueError:
        captured["on_log_error"]("error with traceback", exc_info=sys.exc_info())
    captured["on_report_unknown_plugins"]([{"key": "unknown"}])
    captured["on_install_plugins"](
        [
            {
                "id": "ok",
                "compatibility": {"octoprint": [">=1.0.0"], "os": ["linux"]},
            },
            {
                "id": "old",
                "compatibility": {"octoprint": [">=99"], "os": ["linux"]},
            },
            {
                "id": "wrong-os",
                "compatibility": {"octoprint": [">=1.0.0"], "os": ["!windows"]},
            },
            {
                "id": "both",
                "compatibility": {"octoprint": [">=99"], "os": ["!windows"]},
            },
        ]
    )
    captured["on_restore_done"](path)

    assert installs == [
        {"id": "ok", "compatibility": {"octoprint": [">=1.0.0"], "os": ["linux"]}}
    ]
    messages = [
        c.args[1]["type"]
        for c in plugin._plugin_manager.send_plugin_message.call_args_list
    ]
    assert "restore_started" in messages
    assert "restore_done" in messages
    assert "unknown_plugins" in messages
    assert "installing_plugin" in messages
    assert "plugin_incompatible" in messages


def test_restore_endpoint_accepts_an_upload(route, tmp_path):
    plugin = route
    source = restore_zip(tmp_path / "uploaded.zip")
    with flask.Flask(__name__).test_request_context(
        "/restore",
        method="POST",
        data={
            "file.path": str(source),
            "file.name": "uploaded.zip",
        },
    ):
        response = call(plugin, "perform_restore")

    assert response.get_json() == {"started": True}
    assert os.path.exists(os.path.join(plugin.backups_path, "uploaded.zip"))


def test_restore_endpoint_renames_a_duplicate_upload(route, tmp_path):
    plugin = route
    restore_zip(os.path.join(plugin.backups_path, "uploaded.zip"))
    source = restore_zip(tmp_path / "uploaded.zip")

    with flask.Flask(__name__).test_request_context(
        "/restore",
        method="POST",
        data={"file.path": str(source), "file.name": "uploaded.zip"},
    ):
        call(plugin, "perform_restore")

    assert os.path.exists(os.path.join(plugin.backups_path, "uploaded.1.zip"))


def test_restore_endpoint_requires_a_source(route):
    plugin = route

    with (
        flask.Flask(__name__).test_request_context("/restore", method="POST", json={}),
        pytest.raises(Exception) as exc,
    ):
        call(plugin, "perform_restore")

    assert getattr(exc.value, "code", None) == 400


def test_restore_endpoint_rejects_missing_backup(route):
    plugin = route

    with (
        flask.Flask(__name__).test_request_context(
            "/restore", method="POST", json={"path": "missing.zip"}
        ),
        pytest.raises(Exception) as exc,
    ):
        call(plugin, "perform_restore")

    assert getattr(exc.value, "code", None) == 404


def test_restore_endpoint_refuses_unsupported_os(route, monkeypatch):
    plugin = route
    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", classmethod(lambda cls, settings: False)
    )

    with (
        flask.Flask(__name__).test_request_context(
            "/restore", method="POST", json={"path": "backup.zip"}
        ),
        pytest.raises(Exception) as exc,
    ):
        call(plugin, "perform_restore")

    assert getattr(exc.value, "code", None) == 400


def test_restore_endpoint_requires_admin(route, monkeypatch):
    plugin = route
    monkeypatch.setitem(
        Permissions.permissions, "ADMIN", type("Deny", (), {"can": lambda self: False})()
    )
    plugin._settings.global_set(["server", "firstRun"], False)

    with (
        flask.Flask(__name__).test_request_context(
            "/restore", method="POST", json={"path": "backup.zip"}
        ),
        pytest.raises(Exception) as exc,
    ):
        call(plugin, "perform_restore")

    assert getattr(exc.value, "code", None) == 403
