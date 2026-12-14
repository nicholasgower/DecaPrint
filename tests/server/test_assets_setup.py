"""Asset environment setup during server startup.

``Server._setup_assets`` prepares the generated webasset directory, builds the
Flask-Assets environment and registers the core and plugin bundles.  These
tests run the method against a temporary basedir and a recording plugin
manager, so they observe the generated directory cleanup, the environment
configuration and the registered bundles without compiling or serving assets.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from _fakes.plugins import RecordingPluginManager
from flask import Flask

import octoprint.plugin
import octoprint.server
import octoprint.settings
from octoprint.server import util
from octoprint.server.util.webassets import JsPluginBundle


@pytest.fixture
def server(monkeypatch, settings_manager):
    monkeypatch.setattr(octoprint.settings, "_instance", settings_manager)
    manager = RecordingPluginManager(implementations={})
    monkeypatch.setattr(octoprint.plugin, "_instance", manager)
    monkeypatch.setattr(octoprint.server, "app", Flask("assets-setup-test"))
    monkeypatch.setattr(
        octoprint.server,
        "assets",
        getattr(octoprint.server, "assets", None),
    )

    instance = object.__new__(octoprint.server.Server)
    instance._settings = settings_manager
    instance._plugin_manager = manager
    instance._logger = logging.getLogger("octoprint.test.assets")
    return instance


def test_setup_assets_cleans_generated_folder_and_registers_bundles(
    server, settings_manager
):
    generated = Path(settings_manager.getBaseFolder("generated"))
    stale_dir = generated / "webassets"
    stale_dir.mkdir(parents=True, exist_ok=True)
    (stale_dir / "stale.js").write_text("stale", encoding="utf-8")
    cache_dir = generated / ".webassets-cache"
    cache_dir.mkdir()
    (cache_dir / "cached").write_text("cached", encoding="utf-8")
    manifest = generated / ".webassets-manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    settings_manager.setBoolean(["devel", "webassets", "clean_on_startup"], True)
    settings_manager.setBoolean(["devel", "webassets", "bundle"], True)

    server._setup_assets()

    environment = octoprint.server.assets
    assert environment is not None
    assert environment.directory == str(generated)
    assert environment.debug is False
    assert not environment.cache
    assert environment.manifest == "memory"
    assert isinstance(environment.updater, util.flask.SettingsCheckUpdater)
    assert stale_dir.is_dir()
    assert list(stale_dir.iterdir()) == []
    assert not cache_dir.exists()
    assert not manifest.exists()
    expected_bundles = {
        "js_libs",
        "js_client_core",
        "js_client_plugins",
        "js_client",
        "js_core",
        "js_plugins",
        "js_app",
        "css_libs",
        "css_core",
        "css_plugins",
        "css_app",
        "less_core",
        "less_plugins",
        "less_app",
    }
    assert expected_bundles <= set(environment._named_bundles)
    assert "less/octoprint.less" not in environment["css_core"].contents
    assert environment["css_app"].contents
    assert environment["js_app"].contents


def test_setup_assets_keeps_generated_files_when_cleanup_is_disabled(
    server, settings_manager
):
    generated = Path(settings_manager.getBaseFolder("generated"))
    stale_dir = generated / "webassets"
    stale_dir.mkdir(parents=True, exist_ok=True)
    keep = stale_dir / "keep.js"
    keep.write_text("keep", encoding="utf-8")
    manifest = generated / ".webassets-manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    settings_manager.setBoolean(["devel", "webassets", "clean_on_startup"], False)
    settings_manager.setBoolean(["devel", "webassets", "bundle"], False)

    server._setup_assets()

    assert keep.is_file()
    assert manifest.is_file()
    assert octoprint.server.assets.debug is True


def test_setup_assets_honours_preferred_stylesheet_for_plugin_assets(
    server, settings_manager, tmp_path
):
    asset_folder = tmp_path / "assets"
    asset_folder.mkdir()
    for name in ("script.js", "client.js", "style.css", "style.less"):
        (asset_folder / name).write_text("/* asset */", encoding="utf-8")
    server._plugin_manager.implementations = {
        (octoprint.plugin.AssetPlugin,): [_AssetPlugin(asset_folder)]
    }
    settings_manager.set(["devel", "stylesheet"], "less")
    settings_manager.setBoolean(["devel", "webassets", "bundle"], True)

    server._setup_assets()

    environment = octoprint.server.assets
    assert environment.debug is False
    assert environment["css_plugins"].contents == ()
    assert "plugin/asset_plugin/style.less" in environment["less_plugins"].contents


@pytest.mark.parametrize(
    ("stylesheet", "css_core", "less_core"),
    [
        ("css", ("css/octoprint.css",), ()),
        ("less", (), ("less/octoprint.less",)),
    ],
)
def test_setup_assets_honours_preferred_stylesheet_for_core_assets(
    server, settings_manager, stylesheet, css_core, less_core
):
    settings_manager.set(["devel", "stylesheet"], stylesheet)
    settings_manager.setBoolean(["devel", "webassets", "bundle"], True)

    server._setup_assets()

    environment = octoprint.server.assets
    assert environment["css_core"].contents == css_core
    assert environment["less_core"].contents == less_core


class _AssetPlugin:
    def __init__(self, root, *, identifier="asset_plugin", bundled=False):
        self._identifier = identifier
        self._plugin_info = SimpleNamespace(bundled=bundled)
        self.root = Path(root)

    def get_assets(self):
        return {
            "js": ["script.js"],
            "clientjs": ["client.js"],
            "css": ["style.css"],
            "less": ["style.less"],
        }

    def get_asset_folder(self):
        return str(self.root)


def test_setup_assets_registers_plugin_bundles(server, tmp_path):
    asset_folder = tmp_path / "assets"
    asset_folder.mkdir()
    for name in ("script.js", "client.js", "style.css", "style.less"):
        (asset_folder / name).write_text("/* asset */", encoding="utf-8")
    plugin = _AssetPlugin(asset_folder)
    server._plugin_manager.implementations = {(octoprint.plugin.AssetPlugin,): [plugin]}

    server._setup_assets()

    environment = octoprint.server.assets
    assert "js_plugin_asset_plugin" in environment._named_bundles
    assert "js_client_plugin_asset_plugin" in environment._named_bundles
    js_plugins = environment["js_plugins"]
    assert any(isinstance(bundle, JsPluginBundle) for bundle in js_plugins.contents)
    assert "css_plugins" in environment._named_bundles
    assert "plugin/asset_plugin/style.css" in environment["css_plugins"].contents
    assert environment["less_plugins"].contents == ()


def test_setup_assets_isolates_broken_asset_plugins(server, tmp_path, caplog):
    good_folder = tmp_path / "good"
    good_folder.mkdir()
    for name in ("good.js", "script.js", "client.js", "style.css", "style.less"):
        (good_folder / name).write_text("/* good */", encoding="utf-8")

    class BrokenPlugin:
        _identifier = "broken"
        _plugin_info = SimpleNamespace(bundled=False)

        def get_assets(self):
            raise RuntimeError("assets exploded")

        def get_asset_folder(self):
            return str(good_folder)

    class MissingAssetPlugin:
        _identifier = "missing_asset"
        _plugin_info = SimpleNamespace(bundled=False)

        def get_assets(self):
            return {"js": ["does-not-exist.js"]}

        def get_asset_folder(self):
            return str(good_folder)

    good_plugin = _AssetPlugin(good_folder, identifier="good")
    server._plugin_manager.implementations = {
        (octoprint.plugin.AssetPlugin,): [
            BrokenPlugin(),
            MissingAssetPlugin(),
            good_plugin,
        ]
    }

    with caplog.at_level(logging.WARNING):
        server._setup_assets()

    environment = octoprint.server.assets
    assert "js_plugin_good" in environment._named_bundles
    assert "js_plugin_broken" not in environment._named_bundles
    assert "js_plugin_missing_asset" not in environment._named_bundles
    assert "Got an error while trying to collect assets from broken" in caplog.text
    assert "missing_asset is referring to non existing js asset does-not-exist.js" in (
        caplog.text
    )
