"""Installation paths that need real files on disk, and orphan cleanup.

No test here reaches an index: the wheel is built in ``tmp_path`` and pip is
run with ``--no-index --no-deps`` against that file only.
"""

import os
import subprocess
import sys
import zipfile

import flask

from octoprint.plugins.pluginmanager import PluginManagerPlugin

WHEEL_METADATA = """Metadata-Version: 2.1
Name: Demo-Plugin
Version: 1.0.0
Summary: A demo plugin

"""

WHEEL_WHEEL = """Wheel-Version: 1.0
Generator: test
Root-Is-Purelib: true
Tag: py3-none-any

"""


def build_wheel(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("demo_plugin/__init__.py", "VALUE = 1\n")
        archive.writestr("demo_plugin-1.0.0.dist-info/METADATA", WHEEL_METADATA)
        archive.writestr("demo_plugin-1.0.0.dist-info/WHEEL", WHEEL_WHEEL)
        archive.writestr("demo_plugin-1.0.0.dist-info/RECORD", "")
    return path


def test_real_local_wheel_installs_without_network(tmp_path):
    wheel = build_wheel(tmp_path / "demo_plugin-1.0.0-py3-none-any.whl")
    target = tmp_path / "site"

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--target",
            str(target),
            str(wheel),
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (target / "demo_plugin" / "__init__.py").is_file()
    assert (target / "demo_plugin-1.0.0.dist-info" / "METADATA").is_file()


def test_archive_install_without_pip_reports_failure(plugin, tmp_path):
    plugin._pip_caller = None
    archive = build_wheel(tmp_path / "demo_plugin-1.0.0-py3-none-any.whl")

    result = plugin._command_install_archive(
        str(archive), source=archive.name, source_type="path"
    )

    assert result["result"] is False
    assert "Could not install plugin" in result["reason"]


def test_get_orphans_collects_settings_data_and_disabled(
    plugin, plugin_info_factory, tmp_path
):
    installed = plugin_info_factory(key="installed")
    plugin._plugin_manager.plugins = {"installed": installed}
    plugin._settings.global_set(["plugins", "stale"], {"keep": "me"}, force=True)
    plugin._settings.global_set(["plugins", "_disabled"], ["stale", "installed"])
    data_folder = os.path.join(plugin._settings.getBaseFolder("data"), "stale")
    os.makedirs(data_folder)
    for installed_key in ("installed",):
        os.makedirs(
            os.path.join(plugin._settings.getBaseFolder("data"), installed_key),
            exist_ok=True,
        )

    orphans = plugin._get_orphans(refresh=True)

    assert orphans == {"stale": {"settings": True, "data": True, "disabled": True}}
    # the cache is returned until a refresh is requested
    assert plugin._get_orphans() is orphans


def test_cleanup_all_removes_orphaned_state(plugin, plugin_info_factory, monkeypatch):
    app = flask.Flask(__name__)
    plugin._plugin_manager.plugins = {"installed": plugin_info_factory(key="installed")}
    plugin._settings.global_set(["plugins", "stale"], {"keep": "me"}, force=True)
    plugin._settings.global_set(["plugins", "installed"], {"keep": "me"}, force=True)
    plugin._settings.global_set(["plugins", "_disabled"], ["stale"])
    data_folder = os.path.join(plugin._settings.getBaseFolder("data"), "stale")
    os.makedirs(data_folder)
    with open(os.path.join(data_folder, "file.txt"), "w", encoding="utf-8") as f:
        f.write("data")
    monkeypatch.setattr(
        PluginManagerPlugin,
        "_get_orphans",
        lambda self=None, refresh=False: {
            "stale": {"settings": True, "data": True, "disabled": True}
        },
    )

    with app.test_request_context("/"):
        response = plugin.command_cleanup_all()

    payload = response.get_json()
    assert payload["result"] is True
    assert payload["cleaned_up"] == ["stale"]
    assert payload["needs_restart"] is True
    assert plugin._settings.global_get(["plugins", "stale"]) is None
    # the installed plugin's settings and the data of the orphan are gone/kept
    assert plugin._settings.global_get(["plugins", "installed"]) == {"keep": "me"}
    assert not os.path.exists(data_folder)
    assert plugin._orphans is None
