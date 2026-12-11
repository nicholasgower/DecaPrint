"""Install/uninstall bookkeeping of the Plugin Manager plugin."""

import json
import os
import zipfile

import flask
import pytest
import requests
import werkzeug.exceptions
from responses import RequestsMock

from octoprint.plugin.core import EntryPointOrigin, FolderOrigin


class FakePipCaller:
    def __init__(self, results):
        self.available = True
        self.version_string = "24.0"
        self.install_dir = "/tmp/install"
        self.use_user = False
        self.virtual_env = False
        self.force_user = False
        self.results = list(results)
        self.calls = []

    def execute(self, *args, **kwargs):
        self.calls.append(list(args))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def app_context():
    app = flask.Flask(__name__)
    with app.app_context():
        yield app


def _make_archive(path, setup_py=b"from setuptools import setup\n"):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("setup.py", setup_py)


def _prepare_install(plugin, info):
    plugin._plugin_manager.find_plugins.side_effect = [
        {},
        {info.key: info},
    ]
    plugin._plugin_manager.is_restart_needing_plugin.return_value = False
    plugin._plugin_manager.has_any_of_hooks.return_value = False


def test_command_install_rejects_unknown_file(plugin, tmp_path):
    invalid = tmp_path / "notes.txt"
    invalid.write_text("this is not a plugin", encoding="utf-8")

    result = plugin.command_install(path=str(invalid))

    assert result["result"] is False
    assert "neither a plugin archive nor a single file plugin" in result["reason"]


def test_command_install_rejects_broken_python_file(plugin, tmp_path):
    invalid = tmp_path / "plugin.py"
    invalid.write_text("this is not valid python !!!", encoding="utf-8")

    result = plugin.command_install(path=str(invalid))

    assert result["result"] is False
    assert "neither a plugin archive nor a single file plugin" in result["reason"]


def test_command_install_reports_http_error(plugin, monkeypatch):
    def fail(*args, **kwargs):
        raise requests.exceptions.HTTPError("404 Not Found")

    monkeypatch.setattr("octoprint.plugins.pluginmanager.download_file", fail)

    result = plugin.command_install(url="https://example.com/missing.zip")

    assert result["result"] is False
    assert "Download of https://example.com/missing.zip failed" in result["reason"]
    assert "404 Not Found" in result["reason"]
    plugin._plugin_manager.send_plugin_message.assert_called()


def test_command_install_rejects_invalid_json_export(plugin, tmp_path):
    export = tmp_path / "export.json"
    export.write_text(json.dumps({"not": "a list"}), encoding="utf-8")

    result = plugin.command_install(path=str(export))

    assert result["result"] is False
    assert result["reason"] == "Invalid export"


def test_command_install_archive_success(plugin, plugin_info_factory, tmp_path):
    info = plugin_info_factory(key="foo", version="1.0.0")
    _prepare_install(plugin, info)
    plugin._pip_caller = FakePipCaller(
        [(0, ["Successfully installed OctoPrint-Test-1.0.0"], [])]
    )
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is True
    assert result["needs_restart"] is False
    assert result["was_reinstalled"] is False
    assert result["plugin"]["key"] == "foo"
    assert plugin._pip_caller.calls
    args = plugin._pip_caller.calls[0]
    assert "install" in args
    assert "--no-cache-dir" in args
    plugin._plugin_manager.reload_plugins.assert_called_once()
    plugin._event_bus.fire.assert_called_once()


def test_command_install_archive_parses_new_plugin_by_package_name(
    plugin, plugin_info_factory, tmp_path
):
    info = plugin_info_factory(
        key="foo",
        version="1.2.3",
        origin=EntryPointOrigin(
            "entry_point", "octoprint.plugin", "foo", "OctoPrint-Foo", "1.2.3"
        ),
    )
    _prepare_install(plugin, info)
    plugin._pip_caller = FakePipCaller(
        [(0, ["Successfully installed OctoPrint-Foo-1.2.3"], [])]
    )
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    plugin._command_install_archive(str(archive), source="plugin.zip", source_type="path")

    assert (
        plugin._find_installed_plugin(["OctoPrint-Foo-1.2.3"], plugins={"foo": info})
        is info
    )


def test_command_install_archive_force_reinstall_when_already_installed(
    plugin, plugin_info_factory, tmp_path
):
    info = plugin_info_factory(key="foo")
    _prepare_install(plugin, info)
    plugin._pip_caller = FakePipCaller(
        [
            (0, ["Requirement already satisfied: OctoPrint-Test"], []),
            (0, ["Successfully installed OctoPrint-Test-1.0.0"], []),
        ]
    )
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is True
    assert len(plugin._pip_caller.calls) == 2
    retry_args = plugin._pip_caller.calls[1]
    assert "--force-reinstall" in retry_args
    assert "--ignore-installed" in retry_args
    assert "--no-deps" in retry_args


def test_command_install_archive_python_mismatch(plugin, tmp_path):
    plugin._pip_caller = FakePipCaller(
        [
            (
                0,
                [],
                ["ERROR: Package requires a different Python: 3.8.0 not in '>=3.10'"],
            )
        ]
    )
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert result["faq"] == "https://faq.octoprint.org/plugin-python-mismatch"


def test_command_install_archive_unparseable_pip_output(plugin, tmp_path):
    plugin._pip_caller = FakePipCaller([(0, ["some output"], [])])
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert "Could not parse output from pip" in result["reason"]


def test_command_install_archive_pip_failure(plugin, tmp_path):
    plugin._pip_caller = FakePipCaller([RuntimeError("pip exploded")])
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert "Could not install plugin" in result["reason"]


def test_command_install_refuses_when_throttled(plugin, tmp_path):
    plugin._get_throttled = lambda: {"current_issue": True}
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is False
    assert "throttled" in result["reason"]
    assert not hasattr(plugin, "_pip_caller") or plugin._pip_caller is None


def test_command_install_ignores_throttle_when_configured(
    plugin, plugin_info_factory, tmp_path
):
    plugin._get_throttled = lambda: {"current_issue": True}
    plugin._settings.set(["ignore_throttled"], True)

    info_obj = plugin_info_factory(key="foo")
    plugin._plugin_manager.find_plugins.side_effect = [{}, {"foo": info_obj}]
    plugin._plugin_manager.is_restart_needing_plugin.return_value = False
    plugin._plugin_manager.has_any_of_hooks.return_value = False
    plugin._pip_caller = FakePipCaller(
        [(0, ["Successfully installed OctoPrint-Foo-1.0.0"], [])]
    )
    archive = tmp_path / "plugin.zip"
    _make_archive(archive)

    result = plugin._command_install_archive(
        str(archive), source="plugin.zip", source_type="path"
    )

    assert result["result"] is True


def test_find_installed_plugin_matches_package_and_version(plugin, plugin_info_factory):
    info = plugin_info_factory(
        key="foo",
        version="1.2.3",
        origin=EntryPointOrigin(
            "entry_point", "octoprint.plugin", "foo", "OctoPrint-Foo", "1.2.3"
        ),
    )
    plugins = {"foo": info}

    assert plugin._find_installed_plugin(["OctoPrint-Foo"], plugins=plugins) is info
    assert plugin._find_installed_plugin(["OctoPrint-Foo-1.2.3"], plugins=plugins) is info
    # versions get stripped by some tooling, e.g. 1.2.3a0 -> 1.2.3a
    assert (
        plugin._find_installed_plugin(["OctoPrint-Foo-1.2.3a0"], plugins=plugins) is info
    )
    assert plugin._find_installed_plugin(["Other-1.0.0"], plugins=plugins) is None


def test_find_installed_plugin_ignores_non_entrypoint_plugins(
    plugin, plugin_info_factory, tmp_path
):
    info = plugin_info_factory(key="foo", origin=FolderOrigin("folder", str(tmp_path)))

    assert (
        plugin._find_installed_plugin(["OctoPrint-Test"], plugins={"foo": info}) is None
    )


def test_is_archive_detects_extension_and_content(plugin, tmp_path):
    named = tmp_path / "plugin.zip"
    named.write_bytes(b"not a zip at all")
    assert plugin._is_archive(str(named)) is True

    with_content = tmp_path / "plugin.bin"
    _make_archive(with_content)
    assert plugin._is_archive(str(with_content)) is True

    plain = tmp_path / "plain.bin"
    plain.write_bytes(b"plain text")
    assert plugin._is_archive(str(plain)) is False


def test_is_vcs_url(plugin):
    assert plugin._is_vcs_url("git+https://example.com/repo.git") is True
    assert plugin._is_vcs_url("svn+ssh://example.com/repo") is True
    assert plugin._is_vcs_url("https://example.com/plugin.zip") is False
    assert plugin._is_vcs_url("ftp://example.com/plugin.zip") is False


def test_uninstall_refuses_unmanagable_plugin(plugin, plugin_info_factory, app_context):
    info = plugin_info_factory(managable=False)

    with pytest.raises(werkzeug.exceptions.Forbidden):
        plugin.command_uninstall(info)


def test_uninstall_refuses_bundled_plugin(plugin, plugin_info_factory, app_context):
    info = plugin_info_factory(bundled=True)

    with pytest.raises(werkzeug.exceptions.Forbidden):
        plugin.command_uninstall(info)


def test_uninstall_refuses_pluginmanager(plugin, plugin_info_factory, app_context):
    info = plugin_info_factory(key="pluginmanager")

    with pytest.raises(werkzeug.exceptions.Forbidden):
        plugin.command_uninstall(info)


def test_uninstall_refuses_unknown_origin(plugin, plugin_info_factory, app_context):
    info = plugin_info_factory(origin=FolderOrigin("module", "somewhere"))

    with pytest.raises(werkzeug.exceptions.InternalServerError):
        plugin.command_uninstall(info)


def test_uninstall_entry_point_calls_pip_and_marks_uninstalled(
    plugin, plugin_info_factory, app_context
):
    info = plugin_info_factory(
        key="foo",
        origin=EntryPointOrigin(
            "entry_point", "octoprint.plugin", "foo", "OctoPrint-Foo", "1.0.0"
        ),
        enabled=True,
    )
    plugin._pip_caller = FakePipCaller([(0, [], [])])
    plugin._plugin_manager.is_restart_needing_plugin.return_value = True
    plugin._plugin_manager.has_any_of_hooks.return_value = False

    response = plugin.command_uninstall(info)

    result = json.loads(response.get_data(as_text=True))
    assert result["result"] is True
    assert result["needs_restart"] is True
    assert plugin._pip_caller.calls[0][:3] == [
        "--disable-pip-version-check",
        "uninstall",
        "--yes",
    ]
    plugin._plugin_manager.mark_plugin.assert_called_once_with(
        "foo", uninstalled=True, installed=False
    )
    plugin._event_bus.fire.assert_called_once()


def test_uninstall_folder_removes_files(
    plugin, plugin_info_factory, app_context, tmp_path
):
    plugin_folder = tmp_path / "foo"
    plugin_folder.mkdir()
    (plugin_folder / "plugin.py").write_text("", encoding="utf-8")
    info = plugin_info_factory(
        key="foo",
        origin=FolderOrigin("folder", str(plugin_folder)),
        location=str(plugin_folder),
        enabled=True,
    )
    plugin._plugin_manager.is_restart_needing_plugin.return_value = False
    plugin._plugin_manager.has_any_of_hooks.return_value = False

    response = plugin.command_uninstall(info)

    assert json.loads(response.get_data(as_text=True))["result"] is True
    assert not plugin_folder.exists()
    plugin._plugin_manager.disable_plugin.assert_called_once_with("foo", plugin=info)
    plugin._plugin_manager.unload_plugin.assert_called_once_with("foo")


def test_uninstall_pending_install_does_not_mark_uninstalled(
    plugin, plugin_info_factory, app_context
):
    info = plugin_info_factory(
        key="foo",
        origin=EntryPointOrigin(
            "entry_point", "octoprint.plugin", "foo", "OctoPrint-Foo", "1.0.0"
        ),
        enabled=False,
    )
    plugin._pip_caller = FakePipCaller([(0, [], [])])
    plugin._plugin_manager.is_restart_needing_plugin.return_value = True
    plugin._plugin_manager.is_plugin_marked.side_effect = (
        lambda name, flag: flag == "installed"
    )

    plugin.command_uninstall(info)

    plugin._plugin_manager.mark_plugin.assert_called_once_with(
        "foo", uninstalled=False, installed=False
    )


def test_fetch_repository_from_url_parses_and_caches(plugin, tmp_path):
    plugin._repository_cache_path = str(tmp_path / "plugins.json")
    payload = [
        {
            "id": "foo",
            "name": "Foo",
            "archive": "https://example.com/foo.zip",
        },
        "not a dict",
    ]
    with RequestsMock() as responses:
        responses.add(responses.GET, plugin._settings.get(["repository"]), json=payload)

        assert plugin._fetch_repository_from_url() == payload

    assert (tmp_path / "plugins.json").is_file()
    assert plugin._refresh_repository(payload) is True
    assert plugin._repository_plugins_by_id["foo"]["name"] == "Foo"


def test_fetch_repository_from_url_rejects_non_list(plugin, tmp_path):
    plugin._repository_cache_path = str(tmp_path / "plugins.json")
    with RequestsMock() as responses:
        responses.add(
            responses.GET, plugin._settings.get(["repository"]), json={"foo": "bar"}
        )

        assert plugin._fetch_repository_from_url() is None


def test_fetch_repository_from_url_offline(plugin):
    plugin._connectivity_checker.online = False

    assert plugin._fetch_repository_from_url() is None


def test_repository_mapping_marks_compatibility(plugin):
    entries = [
        {
            "id": "foo",
            "name": "Foo",
            "compatibility": {"octoprint": [">=1.0.0"], "python": ">=3.8"},
            "abandoned": True,
        }
    ]

    assert plugin._refresh_repository(entries) is True
    entry = plugin._repository_plugins_by_id["foo"]
    assert entry["is_compatible"]["octoprint"] is True
    assert entry["is_compatible"]["python"] is True
    assert "abandoned" in entry["attributes"]
    assert entry["follow_dependency_links"] is False


def _undecorated(view):
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    return view


def test_upload_file_keeps_only_the_archive_basename(
    plugin, app_context, tmp_path, monkeypatch
):
    source = tmp_path / "plugin.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("setup.py", "")

    recorded = {}

    def fake_install(path=None, name=None, force=False):
        recorded["path"] = path
        recorded["name"] = name

    monkeypatch.setattr(plugin, "command_install", fake_install)

    with app_context.test_request_context(
        method="POST",
        data={"file.path": str(source), "file.name": "../../plugin.zip"},
    ):
        response = _undecorated(plugin.upload_file)(plugin)

    assert response.json["in_progress"] is True
    plugin._install_task.join(timeout=5)
    assert recorded["name"] == "plugin.zip"
    assert os.path.basename(recorded["path"]) == "plugin.zip"
    assert os.path.dirname(os.path.abspath(recorded["path"])) != str(tmp_path)
