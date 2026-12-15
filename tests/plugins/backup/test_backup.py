"""Backup creation, listing, deletion and bookkeeping."""

import json
import os
import zipfile

import flask
import pytest

import octoprint.plugins.backup as backup_module
from octoprint.plugins.backup import UNKNOWN_PLUGINS_FILE, BackupPlugin
from octoprint.settings.secrets import SecretsResolver


@pytest.fixture
def app_context():
    app = flask.Flask(__name__)

    def index():
        return ""

    app.add_url_rule("/", "index", index)
    with app.test_request_context("/"):
        yield app


def _valid_zip(path, version="2.0.2", extra=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "metadata.json", json.dumps({"version": version, "excludes": []})
        )
        archive.writestr("basedir/config.yaml", "server: {}\n")
        archive.writestr("basedir/users.yaml", "users: {}\n")
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return path


def _create_backup(plugin, **kwargs):
    datafolder = kwargs.pop("datafolder", plugin.backups_path)
    os.makedirs(datafolder, exist_ok=True)
    return BackupPlugin._create_backup(
        settings=plugin._settings,
        plugin_manager=plugin._plugin_manager,
        logger=plugin._logger,
        datafolder=datafolder,
        **kwargs,
    )


def test_settings_defaults(plugin):
    assert plugin.get_settings_defaults() == {
        "path": None,
        "restore_unsupported": False,
        "restore_continue_on_install_error": True,
    }


def test_create_backup_contains_config_and_excludes_defaults(plugin, backup_settings):
    basedir = backup_settings._basedir
    os.makedirs(os.path.join(basedir, "logs"), exist_ok=True)
    with open(os.path.join(basedir, "logs", "secret.log"), "w", encoding="utf-8") as f:
        f.write("secret")
    with open(os.path.join(basedir, "custom.txt"), "w", encoding="utf-8") as f:
        f.write("custom")
    with open(os.path.join(basedir, "data", "keep.txt"), "w", encoding="utf-8") as f:
        f.write("keep")

    path = _create_backup(plugin, name="test-backup.zip")

    assert path == os.path.join(plugin.backups_path, "test-backup.zip")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        metadata = json.loads(archive.read("metadata.json"))

    assert "basedir/config.yaml" in names
    assert "basedir/custom.txt" in names
    assert "basedir/data/keep.txt" in names
    assert not any("secret.log" in name for name in names)
    assert metadata["excludes"] == []
    assert metadata["version"]


def test_create_backup_leaves_the_secrets_file_out(plugin, backup_settings):
    basedir = backup_settings._basedir
    secrets_path = os.path.join(basedir, "secrets.yaml")
    with open(secrets_path, "w", encoding="utf-8") as f:
        f.write("token: top-secret\n")

    path = _create_backup(plugin, name="test-backup.zip")

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        contents = b"".join(archive.read(name) for name in names)

    assert not any("secrets.yaml" in name for name in names)
    assert b"top-secret" not in contents
    assert "basedir/config.yaml" in names


def test_create_backup_leaves_secrets_out_for_a_relative_config_path(
    plugin, backup_settings, monkeypatch
):
    basedir = backup_settings._basedir
    config_path = os.path.join(basedir, "config.yaml")
    if not os.path.exists(config_path):
        with open(config_path, "w", encoding="utf-8") as f:
            f.write("{}\n")
    secrets_path = os.path.join(basedir, "secrets.yaml")
    with open(secrets_path, "w", encoding="utf-8") as f:
        f.write("token: top-secret\n")

    main_settings = backup_settings.settings
    monkeypatch.chdir(basedir)
    monkeypatch.setattr(main_settings, "_configfile", "config.yaml")
    monkeypatch.setattr(main_settings, "_secrets", SecretsResolver("config.yaml"))

    path = _create_backup(plugin, name="relative-backup.zip")

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        contents = b"".join(archive.read(name) for name in names)

    assert not any("secrets.yaml" in name for name in names)
    assert b"top-secret" not in contents
    assert "basedir/config.yaml" in names


def test_create_backup_adds_timelapse_tmp_exclude(plugin, backup_settings):
    path = _create_backup(plugin, name="test-backup.zip", exclude=("timelapse",))

    with zipfile.ZipFile(path) as archive:
        metadata = json.loads(archive.read("metadata.json"))

    assert "timelapse" in metadata["excludes"]
    assert "timelapse_tmp" in metadata["excludes"]


def test_create_backup_honours_additional_excludes_hook(plugin, backup_settings):
    os.makedirs(os.path.join(backup_settings._basedir, "data", "foo"), exist_ok=True)
    with open(
        os.path.join(backup_settings._basedir, "data", "foo", "secret.txt"),
        "w",
        encoding="utf-8",
    ) as f:
        f.write("secret")
    with open(
        os.path.join(backup_settings._basedir, "data", "foo", "keep.txt"),
        "w",
        encoding="utf-8",
    ) as f:
        f.write("keep")

    plugin._plugin_manager.get_hooks.side_effect = lambda hook: (
        {"foo": lambda excludes: ["secret.txt"]}
        if hook == "octoprint.plugin.backup.additional_excludes"
        else {}
    )

    path = _create_backup(plugin, name="test-backup.zip")

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()

    assert "basedir/data/foo/keep.txt" in names
    assert "basedir/data/foo/secret.txt" not in names


def test_create_backup_calls_lifecycle_callbacks(plugin):
    calls = []

    def start(name, temporary_path, excludes):
        calls.append(("start", name, temporary_path, excludes))

    def done(name, final_path, excludes):
        calls.append(("done", name, final_path, excludes))

    def error(name, exc):
        calls.append(("error", name, exc))

    def progress(name, progress):
        calls.append(("progress", name, progress))

    path = _create_backup(
        plugin,
        name="test-backup.zip",
        on_backup_start=start,
        on_backup_done=done,
        on_backup_error=error,
        on_backup_progress=progress,
    )

    kinds = [call[0] for call in calls]
    assert kinds[0] == "start"
    assert kinds[-1] == "done"
    assert "progress" in kinds
    assert "error" not in kinds
    assert calls[-1][2] == path


def test_create_backup_fails_without_space(plugin, monkeypatch):
    errors = []

    def on_error(name, exc):
        errors.append(exc)

    monkeypatch.setattr(BackupPlugin, "_free_space", classmethod(lambda cls, p, s: False))

    with pytest.raises(backup_module.InsufficientSpace):
        _create_backup(plugin, name="test-backup.zip", on_backup_error=on_error)

    assert len(errors) == 1
    assert isinstance(errors[0], backup_module.InsufficientSpace)
    assert not os.path.exists(os.path.join(plugin.backups_path, "test-backup.zip"))
    # no temporary file may be left behind either
    assert not [name for name in os.listdir(plugin.backups_path) if name.startswith(".")]


def test_create_backup_cleans_up_temporary_file_on_error(plugin, monkeypatch):
    def exploding_move(src, dst):
        raise OSError("permission denied")

    monkeypatch.setattr("shutil.move", exploding_move)

    with pytest.raises(OSError):
        _create_backup(plugin, name="test-backup.zip")

    assert not os.path.exists(os.path.join(plugin.backups_path, "test-backup.zip"))
    assert not [name for name in os.listdir(plugin.backups_path) if name.startswith(".")]


def test_valid_backup_detection(tmp_path):
    valid = _valid_zip(tmp_path / "valid.zip")

    no_metadata = tmp_path / "no-metadata.zip"
    with zipfile.ZipFile(no_metadata, "w") as archive:
        archive.writestr("basedir/config.yaml", "")

    not_a_zip = tmp_path / "not-a-zip.zip"
    not_a_zip.write_text("nope", encoding="utf-8")

    wrong_extension = tmp_path / "valid.bin"
    wrong_extension.write_bytes(valid.read_bytes())

    assert BackupPlugin._valid_backup(str(valid)) is True
    assert BackupPlugin._valid_backup(str(no_metadata)) is False
    assert BackupPlugin._valid_backup(str(not_a_zip)) is False
    assert BackupPlugin._valid_backup(str(wrong_extension)) is False


def test_get_backups_lists_valid_archives(plugin, app_context):
    _valid_zip(os.path.join(plugin.backups_path, "valid.zip"), version="1.2.3")
    with zipfile.ZipFile(
        os.path.join(plugin.backups_path, "invalid.zip"), "w"
    ) as archive:
        archive.writestr("other.txt", "x")

    backups = plugin._get_backups()

    assert len(backups) == 1
    assert backups[0]["name"] == "valid.zip"
    assert backups[0]["version"] == "1.2.3"
    assert backups[0]["size"] > 0
    assert backups[0]["uncompressed"] > 0
    assert "valid.zip" in backups[0]["url"]


def test_get_backups_tolerates_broken_metadata(plugin, app_context):
    with zipfile.ZipFile(os.path.join(plugin.backups_path, "broken.zip"), "w") as archive:
        archive.writestr("metadata.json", "{not json")

    backups = plugin._get_backups()

    assert backups[0]["name"] == "broken.zip"
    assert backups[0]["version"] == "?"


def test_delete_backup_removes_file(plugin):
    path = os.path.join(plugin.backups_path, "delete-me.zip")
    _valid_zip(path)

    plugin._delete_backup("delete-me.zip")

    assert not os.path.exists(path)


def test_delete_backup_refuses_path_traversal(plugin, tmp_path):
    outside = tmp_path / "outside.zip"
    _valid_zip(outside)

    plugin._delete_backup(os.path.join("..", "outside.zip"))

    assert outside.exists()


def test_delete_backup_reports_permission_error(plugin, monkeypatch):
    path = os.path.join(plugin.backups_path, "stubborn.zip")
    _valid_zip(path)

    def deny(path):
        raise PermissionError("denied")

    monkeypatch.setattr("os.remove", deny)

    with pytest.raises(PermissionError):
        plugin._delete_backup("stubborn.zip")

    plugin._logger.exception.assert_called()


def test_get_unknown_plugins_filters_installed(plugin):
    path = os.path.join(plugin.backups_path, UNKNOWN_PLUGINS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            [
                {"key": "installed", "name": "Installed", "url": "https://example.com"},
                {"key": "missing", "name": "Missing", "url": "https://example.com"},
            ],
            f,
        )
    plugin._plugin_manager.plugins = {"installed": object()}

    unknown = plugin._get_unknown_plugins()

    assert [entry["key"] for entry in unknown] == ["missing"]
    assert os.path.exists(path)


def test_get_unknown_plugins_deletes_file_when_all_installed(plugin):
    path = os.path.join(plugin.backups_path, UNKNOWN_PLUGINS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            [{"key": "installed", "name": "Installed", "url": "https://example.com"}],
            f,
        )
    plugin._plugin_manager.plugins = {"installed": object()}

    assert plugin._get_unknown_plugins() == []
    assert not os.path.exists(path)


def test_get_unknown_plugins_discards_invalid_file(plugin):
    path = os.path.join(plugin.backups_path, UNKNOWN_PLUGINS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")

    assert plugin._get_unknown_plugins() == []
    assert not os.path.exists(path)


def test_backup_prefix_uses_appearance_name(plugin, backup_settings):
    backup_settings.global_set(["appearance", "name"], "My Printer!")

    prefix = BackupPlugin._get_backup_prefix(backup_settings)

    assert prefix != ""
    assert "My" in prefix


def test_backup_prefix_defaults_to_octoprint(plugin, backup_settings):
    backup_settings.global_set(["appearance", "name"], "")

    assert BackupPlugin._get_backup_prefix(backup_settings) == "octoprint"


def test_build_backup_filename(plugin, backup_settings):
    backup_settings.global_set(["appearance", "name"], "octoprint")

    filename = BackupPlugin._build_backup_filename(backup_settings)

    assert filename.startswith("octoprint-backup-")
    assert filename.endswith(".zip")


def test_backups_path_uses_configured_path(plugin, tmp_path):
    custom = tmp_path / "custom-backups"
    plugin._settings.set(["path"], str(custom))

    assert plugin.backups_path == str(custom)
    assert custom.is_dir()


def test_default_backups_path(plugin):
    assert plugin.default_backups_path == os.path.join(
        plugin._settings.getBaseFolder("data"), "backup"
    )


@pytest.mark.skipif(os.name != "nt", reason="restore is only unsupported on Windows")
def test_restore_supported_is_false_on_windows(plugin):
    # Restoring is deliberately only supported on POSIX systems.
    assert BackupPlugin._restore_supported(plugin._settings) is False
