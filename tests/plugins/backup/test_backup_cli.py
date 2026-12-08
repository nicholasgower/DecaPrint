"""CLI commands, the threaded start path and plugin installation during restore."""

import json
import os
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import requests
import responses
from click.testing import CliRunner

import octoprint.plugins.backup as backup_module
from octoprint.plugins.backup import BackupPlugin


class FakePipCaller:
    def __init__(self):
        self.calls = []
        self.on_log_call = self.on_log_stdout = self.on_log_stderr = None

    def execute(self, *args):
        self.calls.append(list(args))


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


@pytest.fixture
def cli(plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(
        BackupPlugin, "_restore_supported", classmethod(lambda cls, settings: True)
    )
    monkeypatch.setattr(
        BackupPlugin, "_get_plugin_repository_data", lambda url, logger=None: {}
    )
    plugin._plugin_manager.get_plugin_info.return_value = None
    group = SimpleNamespace(
        settings=plugin._settings.settings, plugin_manager=plugin._plugin_manager
    )
    return plugin, CliRunner(), plugin.cli_commands_hook(group, None)


def test_cli_backup_list_and_restore(cli, plugin, tmp_path):
    backup_plugin, runner, (backup_cmd, list_cmd, restore_cmd) = cli
    with open(
        os.path.join(plugin._settings._basedir, "users.yaml"), "w", encoding="utf-8"
    ) as f:
        f.write("users: {}\n")
    archive = tmp_path / "out" / "b.zip"

    result = runner.invoke(backup_cmd, ["--path", str(archive)])
    assert result.exit_code == 0, result.output
    assert "Backup located at" in result.output
    assert archive.is_file()
    # list only shows the default backup folder, so put a copy there
    import shutil

    shutil.copy(archive, os.path.join(plugin.backups_path, "b.zip"))

    result = runner.invoke(list_cmd)
    assert result.exit_code == 0
    assert "b.zip" in result.output

    result = runner.invoke(restore_cmd, [str(archive)])
    assert result.exit_code == 0, result.output
    assert "Restored from" in result.output or "No restart command" in result.output


def test_cli_restore_missing_backup(cli, tmp_path):
    _, runner, (_, _, restore_cmd) = cli

    result = runner.invoke(restore_cmd, [str(tmp_path / "missing.zip")])

    assert result.exit_code != 0
    assert "does not exist" in result.output


def test_cli_restore_reports_failure(cli, tmp_path, monkeypatch):
    plugin, runner, (_, _, restore_cmd) = cli
    path = tmp_path / "broken.zip"
    path.write_text("not a zip", encoding="utf-8")
    monkeypatch.setattr(
        BackupPlugin, "_restore_backup", classmethod(lambda cls, *a, **kw: False)
    )

    result = runner.invoke(restore_cmd, [str(path)])

    assert "failed" in result.output


def test_start_backup_runs_callbacks(plugin, monkeypatch):
    RecordedThread.instances = []
    monkeypatch.setattr(backup_module.threading, "Thread", RecordedThread)

    plugin._start_backup(["uploads"], "threaded.zip")

    thread = RecordedThread.instances[-1]
    assert thread.daemon is True
    assert thread.started is True
    thread.target(**thread.kwargs)

    messages = [
        call.args[1]["type"]
        for call in plugin._plugin_manager.send_plugin_message.call_args_list
    ]
    assert "backup_started" in messages
    assert "backup_done" in messages
    assert "backup_progress" in messages
    plugin._event_bus.fire.assert_called_once()
    assert os.path.exists(os.path.join(plugin.backups_path, "threaded.zip"))


def test_start_backup_reports_an_error(plugin, monkeypatch):
    RecordedThread.instances = []
    monkeypatch.setattr(backup_module.threading, "Thread", RecordedThread)
    monkeypatch.setattr(
        BackupPlugin, "_free_space", classmethod(lambda cls, path, size: False)
    )

    plugin._start_backup([], "too-big.zip")
    thread = RecordedThread.instances[-1]
    with pytest.raises(backup_module.InsufficientSpace):
        thread.target(**thread.kwargs)

    messages = [
        call.args[1]["type"]
        for call in plugin._plugin_manager.send_plugin_message.call_args_list
    ]
    assert "backup_error" in messages
    assert not os.path.exists(os.path.join(plugin.backups_path, "too-big.zip"))


def test_create_backup_excludes_uploads_and_timelapse(plugin, backup_settings):
    basedir = backup_settings._basedir
    for folder, name in (("uploads", "model.gcode"), ("timelapse", "movie.mp4")):
        os.makedirs(os.path.join(basedir, folder), exist_ok=True)
        with open(os.path.join(basedir, folder, name), "w", encoding="utf-8") as f:
            f.write("x")

    path = BackupPlugin._create_backup(
        name="excluded.zip",
        exclude=("uploads", "timelapse"),
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        logger=plugin._logger,
        datafolder=plugin.backups_path,
    )

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        metadata = json.loads(archive.read("metadata.json"))

    assert not any("model.gcode" in name for name in names)
    assert not any("movie.mp4" in name for name in names)
    assert "timelapse_tmp" in metadata["excludes"]


@pytest.mark.parametrize("additional", [["."], RuntimeError("hook failed")])
def test_additional_excludes_hook_edge_cases(plugin, backup_settings, additional):
    basedir = backup_settings._basedir
    os.makedirs(os.path.join(basedir, "data", "foo"), exist_ok=True)
    with open(
        os.path.join(basedir, "data", "foo", "keep.txt"), "w", encoding="utf-8"
    ) as f:
        f.write("keep")
    if isinstance(additional, Exception):
        plugin._plugin_manager.get_hooks.side_effect = None
        plugin._plugin_manager.get_hooks.return_value = {
            "foo": lambda excludes: (_ for _ in ()).throw(additional)
        }
    else:
        plugin._plugin_manager.get_hooks.side_effect = lambda hook: (
            {"foo": lambda excludes: additional}
            if hook == "octoprint.plugin.backup.additional_excludes"
            else {}
        )

    path = BackupPlugin._create_backup(
        name="hook.zip",
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        logger=plugin._logger,
        datafolder=plugin.backups_path,
    )

    assert os.path.exists(path)
    if isinstance(additional, Exception):
        plugin._logger.exception.assert_called()


def test_install_plugin_prepares_and_calls_pip(plugin, monkeypatch):
    caller = FakePipCaller()
    monkeypatch.setattr(BackupPlugin, "_pip_caller", caller)

    @contextmanager
    def prepare(archive, log=None):
        yield SimpleNamespace(path="/tmp/plugin.zip", args=["--pre"])

    monkeypatch.setattr(backup_module, "prepare_install", prepare)
    log = []

    BackupPlugin._install_plugin(
        {
            "archive": "https://example.com/plugin.zip",
            "follow_dependency_links": True,
        },
        force_user=True,
        pip_args=["--no-deps"],
        on_log=log.append,
    )

    assert len(caller.calls) == 1
    args = caller.calls[0]
    assert args[0] == "install"
    assert "/tmp/plugin.zip" in args[1]
    assert "--no-cache-dir" in args
    assert "--process-dependency-links" in args
    assert "--user" in args
    assert "--pre" in args
    assert "--no-deps" in args
    assert caller.on_log_stdout is not None


def test_repository_data_maps_entries():
    with responses.RequestsMock() as mocked:
        mocked.add(
            responses.GET,
            "https://example.invalid/plugins.json",
            json=[{"id": "foo", "name": "Foo"}],
        )

        data = BackupPlugin._get_plugin_repository_data(
            "https://example.invalid/plugins.json"
        )

    assert data["foo"]["name"] == "Foo"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BackupPlugin._get_plugin_repository_data does not filter non-dict entries like "
        "PluginManager._refresh_repository does, so a repository list containing one "
        "raises TypeError during restore"
    ),
)
def test_repository_data_skips_non_dict_entries():
    with responses.RequestsMock() as mocked:
        mocked.add(
            responses.GET,
            "https://example.invalid/plugins.json",
            json=[{"id": "foo", "name": "Foo"}, "not a dict"],
        )

        data = BackupPlugin._get_plugin_repository_data(
            "https://example.invalid/plugins.json"
        )

    assert list(data) == ["foo"]


def test_repository_data_network_error_is_empty():
    with responses.RequestsMock() as mocked:
        mocked.add(
            responses.GET,
            "https://example.invalid/plugins.json",
            body=requests.ConnectionError("down"),
        )

        assert (
            BackupPlugin._get_plugin_repository_data(
                "https://example.invalid/plugins.json"
            )
            == {}
        )
