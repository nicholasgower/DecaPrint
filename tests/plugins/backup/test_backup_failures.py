"""Backup and restore failure handling.

The happy paths live in ``test_backup.py`` and ``test_restore.py``. These tests
cover damaged archives, a restore that fails after it has started, and plugin
hooks that raise: the previous basedir must survive byte for byte, and one bad
provider must not abort the backup.
"""

import json
import logging
import os
import pathlib
import shutil
import zipfile
from types import SimpleNamespace

import pytest

from octoprint.plugins.backup import BackupPlugin


def _restore_zip(path, version="2.0.2", extra=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json", json.dumps({"version": version, "excludes": []})
        )
        archive.writestr("basedir/config.yaml", "server:\n  firstRun: false\n")
        archive.writestr("basedir/users.yaml", "users: {}\n")
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return path


def _create_plugin(path, hooks=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("plugin.py", "PLUGIN = True\n")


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


def snapshot(root):
    """Map every entry below ``root`` to its kind and contents."""
    root = pathlib.Path(root)
    entries = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            entries[relative] = ("dir", None)
        elif path.is_file():
            entries[relative] = ("file", path.read_bytes())
    return entries


def _create_basedir_tree(plugin):
    basedir = plugin._settings._basedir
    os.makedirs(os.path.join(basedir, "data", "nested"), exist_ok=True)
    os.makedirs(os.path.join(basedir, "uploads"), exist_ok=True)
    with open(os.path.join(basedir, "config.yaml"), "w", encoding="utf-8") as f:
        f.write("server:\n  firstRun: false\n")
    with open(os.path.join(basedir, "users.yaml"), "w", encoding="utf-8") as f:
        f.write("users: {}\n")
    with open(os.path.join(basedir, "data", "nested", "keep.txt"), "w") as f:
        f.write("keep")
    with open(os.path.join(basedir, "uploads", "job.gcode"), "w") as f:
        f.write("G28")
    return basedir


# ~~ corrupt archives


def test_truncated_archive_is_rejected_and_basedir_untouched(plugin, restore_env):
    basedir = _create_basedir_tree(plugin)
    full = _restore_zip(restore_env["root"] / "full.zip")
    data = full.read_bytes()
    truncated = restore_env["root"] / "truncated.zip"
    truncated.write_bytes(data[: len(data) // 2])
    before = snapshot(basedir)
    errors = []

    result = _restore(
        plugin,
        restore_env,
        truncated,
        on_log_error=lambda line, exc_info=None: errors.append(line),
        on_restore_failed=lambda path: errors.append("failed"),
    )

    assert result is False
    assert "failed" in errors
    assert any("Error while running restore" in line for line in errors)
    assert snapshot(basedir) == before


def test_restore_failure_leaves_basedir_exactly_as_it_was(
    plugin, restore_env, monkeypatch
):
    basedir = _create_basedir_tree(plugin)
    path = _restore_zip(restore_env["root"] / "backup.zip")
    before = snapshot(basedir)
    errors = []
    original_move = shutil.move
    calls = []

    def flaky_move(src, dst):
        calls.append((src, dst))
        if len(calls) == 2:
            raise OSError("cannot move extracted data")
        return original_move(src, dst)

    monkeypatch.setattr(shutil, "move", flaky_move)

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
    assert snapshot(basedir) == before
    # the rollback did not leave the renamed basedir behind
    assert not os.path.exists(basedir + ".bck")


def test_failing_restore_hooks_are_contained(plugin, restore_env, caplog):
    basedir = _create_basedir_tree(plugin)
    path = _restore_zip(restore_env["root"] / "backup.zip")
    called = []

    def bad_hook(**kwargs):
        raise RuntimeError("restore hook exploded")

    def good_hook(**kwargs):
        called.append(kwargs)

    def hooks(name):
        if name == "octoprint.plugin.backup.before_restore":
            return {"a_bad": bad_hook, "b_good": good_hook}
        if name == "octoprint.plugin.backup.after_restore":
            return {"a_bad": bad_hook, "b_good": good_hook}
        return {}

    plugin._plugin_manager.get_hooks.side_effect = hooks

    with caplog.at_level(logging.ERROR):
        result = _restore(plugin, restore_env, path)

    assert result is True
    assert called
    with open(os.path.join(basedir, "config.yaml"), encoding="utf-8") as f:
        assert "firstRun: false" in f.read()
    assert "Error while running before_restore hook from plugin a_bad" in caplog.text
    assert "Error while running after_restore hook from plugin a_bad" in caplog.text


# ~~ backup providers and excludes


def _create_backup(plugin, logger, **kwargs):
    datafolder = kwargs.pop("datafolder", plugin.backups_path)
    os.makedirs(datafolder, exist_ok=True)
    return BackupPlugin._create_backup(
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        logger=logger,
        datafolder=datafolder,
        **kwargs,
    )


def test_raising_backup_providers_are_contained(plugin, caplog):
    basedir = plugin._settings._basedir
    plugin_data = os.path.join(basedir, "data", "good_provider")
    os.makedirs(plugin_data, exist_ok=True)
    with open(os.path.join(plugin_data, "secret.txt"), "w", encoding="utf-8") as f:
        f.write("secret")
    with open(os.path.join(plugin_data, "keep.txt"), "w", encoding="utf-8") as f:
        f.write("keep")

    def bad_excludes(excludes):
        raise RuntimeError("provider exploded")

    def good_excludes(excludes):
        return ["secret.txt"]

    def bad_lifecycle(**kwargs):
        raise RuntimeError("lifecycle exploded")

    def hooks(name):
        if name == "octoprint.plugin.backup.additional_excludes":
            return {"a_bad": bad_excludes, "good_provider": good_excludes}
        if name in (
            "octoprint.plugin.backup.before_backup",
            "octoprint.plugin.backup.after_backup",
        ):
            return {"a_bad": bad_lifecycle}
        return {}

    plugin._plugin_manager.get_hooks.side_effect = hooks
    logger = logging.getLogger("test.backup")

    with caplog.at_level(logging.ERROR):
        path = _create_backup(plugin, logger, name="providers.zip")

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()

    assert "basedir/data/good_provider/keep.txt" in names
    assert "basedir/data/good_provider/secret.txt" not in names
    assert "Error while retrieving additional excludes from plugin a_bad" in caplog.text
    assert "Error while running before_backup hook from plugin a_bad" in caplog.text
    assert "Error while running after_backup hook from plugin a_bad" in caplog.text


def test_excluded_folders_are_left_out_of_the_archive(plugin):
    basedir = _create_basedir_tree(plugin)

    path = _create_backup(
        plugin, logging.getLogger("test.backup"), name="excludes.zip", exclude=["uploads"]
    )

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()

    assert "basedir/config.yaml" in names
    assert "basedir/data/nested/keep.txt" in names
    assert not any("uploads" in name for name in names)
    assert os.path.exists(os.path.join(basedir, "uploads", "job.gcode"))


def test_backup_is_created_while_printing(plugin):
    """The backup plugin has no print guard, so a backup runs during a print."""
    plugin._printer = SimpleNamespace(is_printing=lambda: True, is_paused=lambda: False)
    _create_basedir_tree(plugin)

    path = _create_backup(plugin, logging.getLogger("test.backup"), name="printing.zip")

    with zipfile.ZipFile(path) as archive:
        assert "basedir/config.yaml" in archive.namelist()
