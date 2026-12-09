"""Behavioural tests for switching the core source between OctoPrint and DecaPrint."""

import importlib.util
import sys
from pathlib import Path

import pytest
from _doubles import FakeSettings, make_plugin_manager

import octoprint
from octoprint.events import Events
from octoprint.plugins.softwareupdate import sources

SWITCH_PLUGIN_PATH = (
    Path(__file__).parents[3]
    / "src"
    / "octoprint"
    / "plugins"
    / "softwareupdate"
    / "switch_plugin"
    / "__init__.py"
)


@pytest.fixture(autouse=True)
def plugin_events(monkeypatch):
    # The real plugin manager registers these dynamically from __plugin_hooks__.
    monkeypatch.setattr(
        Events, "PLUGIN_SOFTWAREUPDATE_UPDATE_SUCCEEDED", "succeeded", raising=False
    )
    monkeypatch.setattr(
        Events, "PLUGIN_SOFTWAREUPDATE_UPDATE_FAILED", "failed", raising=False
    )


def load_switch_plugin(monkeypatch, *, decaprint, platform="linux"):
    monkeypatch.setattr(octoprint, "__decaprint__", decaprint, raising=False)
    monkeypatch.setattr(sys, "platform", platform)

    spec = importlib.util.spec_from_file_location(
        "decaprint_switch_behaviour", SWITCH_PLUGIN_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeChecker:
    def __init__(self, information, is_current):
        self.information = information
        self.is_current = is_current
        self.calls = []

    def get_latest(self, target, check, online=True, credentials=None):
        self.calls.append((target, check))
        return self.information, self.is_current


class FakeUpdater:
    def __init__(self, can=True):
        self.can = can
        self.calls = []

    def can_perform_update(self, target, check, online=True):
        return self.can

    def perform_update(self, target, check, target_version, **kwargs):
        self.calls.append(
            {
                "target": target,
                "check": check,
                "target_version": target_version,
                **kwargs,
            }
        )
        return "ok"


def information(value="abc123"):
    return {
        "local": {"name": f"Commit {value}", "value": value},
        "remote": {"name": f"Commit {value}", "value": value},
    }


def connect_switch_check(plugin, monkeypatch, module, *, is_current=True):
    checks = module.get_update_information()
    plugin._plugin_manager = make_plugin_manager(
        hooks={"decaprint_switch": lambda: checks},
        enabled_plugins={"decaprint_switch"},
    )
    plugin._get_check_overlays = lambda force=False: {}
    plugin._version_cache_dirty = False
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: None)
    checker = FakeChecker(information(), is_current)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())
    return checks, checker


def test_switch_check_is_disabled_and_parsed(make_update_plugin, monkeypatch):
    module = load_switch_plugin(monkeypatch, decaprint=False)
    plugin = make_update_plugin()

    checks, _ = connect_switch_check(plugin, monkeypatch, module)
    configured = plugin._get_configured_checks()

    assert set(checks) == {"decaprint"}
    assert configured["decaprint"]["disabled"] is True

    populated = plugin._populated_check("decaprint", configured["decaprint"])

    assert populated["displayName"] == "DecaPrint"
    assert populated["displayVersion"] == "latest dev commit"
    assert populated["type"] == "github_commit"
    assert populated["method"] == "pip"
    assert populated["branch"] == "dev"
    assert populated["restart"] == "octoprint"


def test_disabled_switch_check_does_not_trigger_update(make_update_plugin, monkeypatch):
    module = load_switch_plugin(monkeypatch, decaprint=False)
    plugin = make_update_plugin()

    connect_switch_check(plugin, monkeypatch, module, is_current=False)
    information_result, available, possible = plugin.get_current_versions()

    assert information_result["decaprint"]["updateAvailable"] is True
    assert information_result["decaprint"]["disabled"] is True
    assert available is False
    assert possible is False


def test_switch_check_absent_on_decaprint(make_update_plugin, monkeypatch):
    module = load_switch_plugin(monkeypatch, decaprint=True)
    plugin = make_update_plugin()

    connect_switch_check(plugin, monkeypatch, module)
    configured = plugin._get_configured_checks()

    assert "decaprint" not in configured


@pytest.mark.parametrize("platform", ["win32"])
def test_switch_check_absent_on_windows(make_update_plugin, monkeypatch, platform):
    module = load_switch_plugin(monkeypatch, decaprint=False, platform=platform)
    plugin = make_update_plugin()

    connect_switch_check(plugin, monkeypatch, module)

    assert "decaprint" not in plugin._get_configured_checks()


def test_pending_switch_is_reported_without_version_difference(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin(
        settings=FakeSettings({"checks": {"octoprint": {"source": "decaprint"}}})
    )
    plugin._get_check_overlays = lambda force=False: {}
    monkeypatch.setattr(sources, "installed_source", lambda: "octoprint")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: None)
    checker = FakeChecker(information("abc123"), is_current=True)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    information_result, available, possible = plugin.get_current_versions()

    target = information_result["octoprint"]
    assert available is True
    assert possible is True
    assert target["updateAvailable"] is True
    assert target["updatePossible"] is True
    assert target["displayName"] == "DecaPrint"
    assert target["source"] == {
        "installed": "octoprint",
        "selected": "decaprint",
        "target": "decaprint",
        "label": "DecaPrint",
        "switchable": True,
    }


def test_pending_switch_forces_reinstall(make_update_plugin, monkeypatch):
    plugin = make_update_plugin(
        settings=FakeSettings({"checks": {"octoprint": {"source": "decaprint"}}})
    )
    plugin._get_check_overlays = lambda force=False: {}
    monkeypatch.setattr(sources, "installed_source", lambda: "octoprint")
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: None)
    monkeypatch.setattr(
        plugin,
        "_get_current_version",
        lambda target, check, **kwargs: (information("abc123"), False, True, True, None),
    )
    updater = FakeUpdater()
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: updater)
    plugin._version_cache["octoprint"] = {"hash": "x"}

    check = plugin._get_configured_checks()["octoprint"]
    populated = plugin._populated_check("octoprint", check)
    plugin._version_cache["octoprint"] = {"hash": "x", "check": populated}

    error, result = plugin._perform_update("octoprint", populated, False)

    assert (error, result) == (False, ("success", "ok"))
    assert updater.calls[0]["force"] is True
    assert updater.calls[0]["check"]["source"] == "decaprint"


def test_nightly_check_type_is_registered(make_update_plugin):
    plugin = make_update_plugin()

    check = sources.expand_check({"source": "nightly"})
    populated = plugin._populated_check("octoprint", check)
    checker = plugin._get_version_checker("octoprint", populated)

    assert checker.__name__.endswith("github_nightly")


def test_nightly_source_is_not_a_pending_switch(make_update_plugin, monkeypatch):
    plugin = make_update_plugin(
        settings=FakeSettings({"checks": {"octoprint": {"source": "nightly"}}})
    )
    plugin._get_check_overlays = lambda force=False: {}
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: None)
    checker = FakeChecker(information("abc123"), is_current=True)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    information_result, available, possible = plugin.get_current_versions()

    target = information_result["octoprint"]
    assert available is False
    assert possible is False
    assert target["updateAvailable"] is False
    assert target["displayName"] == "DecaPrint Nightly"
    assert target["source"]["selected"] == "nightly"


def test_nightly_source_forces_a_switch_from_octoprint(make_update_plugin, monkeypatch):
    plugin = make_update_plugin(
        settings=FakeSettings({"checks": {"octoprint": {"source": "nightly"}}})
    )
    plugin._get_check_overlays = lambda force=False: {}
    monkeypatch.setattr(sources, "installed_source", lambda: "octoprint")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: None)
    checker = FakeChecker(information("abc123"), is_current=True)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    information_result, available, possible = plugin.get_current_versions()

    target = information_result["octoprint"]
    assert available is True
    assert possible is True
    assert target["source"]["selected"] == "nightly"
    assert target["source"]["target"] == "decaprint"


def test_asset_override_is_used_for_the_update(make_update_plugin, monkeypatch):
    plugin = make_update_plugin(
        settings=FakeSettings({"checks": {"octoprint": {"source": "nightly"}}})
    )
    info = information("2.1.0.dev42+gabc1234")
    info["remote"]["asset"] = (
        "https://github.com/nicholasgower/DecaPrint/releases/download/"
        "nightly/octoprint-2.1.0.dev42+gabc1234-cp311-abi3-win_amd64.whl"
    )
    monkeypatch.setattr(
        plugin,
        "_get_current_version",
        lambda target, check, **kwargs: (info, True, True, True, None),
    )
    updater = FakeUpdater()
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: updater)
    plugin._version_cache["octoprint"] = {"hash": "x"}

    check = plugin._get_configured_checks()["octoprint"]
    populated = plugin._populated_check("octoprint", check)
    error, result = plugin._perform_update("octoprint", populated, False)

    assert (error, result) == (False, ("success", "ok"))
    assert updater.calls[0]["check"]["pip"] == info["remote"]["asset"]
    assert updater.calls[0]["target_version"] == "2.1.0.dev42+gabc1234"


def test_interrupted_switch_plugin_copy_is_repaired(tmp_path):
    plugins = tmp_path / "plugins"
    target = plugins / sources.SWITCH_PLUGIN_KEY
    (target / "templates").mkdir(parents=True)
    (target / "__init__.py").write_text(
        '__plugin_name__ = "DecaPrint Switch"\n', encoding="utf-8"
    )

    success, message = sources.ensure_switch_plugin(str(plugins))

    assert success, message
    assert (target / sources.SWITCH_PLUGIN_MARKER).read_text(encoding="utf-8") == (
        sources.SWITCH_PLUGIN_VERSION
    )
    assert (target / "static" / "js" / "decaprint_switch.js").is_file()
    assert '"DecaPrint Switch"' in (target / "__init__.py").read_text(encoding="utf-8")


def test_interrupted_switch_plugin_with_marker_is_repaired(tmp_path):
    plugins = tmp_path / "plugins"
    target = plugins / sources.SWITCH_PLUGIN_KEY
    target.mkdir(parents=True)
    (target / sources.SWITCH_PLUGIN_MARKER).write_text("0.0.0", encoding="utf-8")

    success, message = sources.ensure_switch_plugin(str(plugins))

    assert success, message
    assert (target / "__init__.py").is_file()
    assert (target / sources.SWITCH_PLUGIN_MARKER).read_text(encoding="utf-8") == (
        sources.SWITCH_PLUGIN_VERSION
    )


def test_interrupted_switch_does_not_overwrite_foreign_plugin(tmp_path):
    plugins = tmp_path / "plugins"
    target = plugins / sources.SWITCH_PLUGIN_KEY
    target.mkdir(parents=True)
    (target / "__init__.py").write_text("# foreign\n", encoding="utf-8")

    success, message = sources.ensure_switch_plugin(str(plugins))

    assert not success
    assert "not managed" in message
    assert not (target / sources.SWITCH_PLUGIN_MARKER).exists()


def test_after_startup_recovers_from_interrupted_switch(make_update_plugin, monkeypatch):
    settings = FakeSettings({"checks": {"octoprint": {"source": "octoprint"}}})
    plugin = make_update_plugin(settings=settings)
    plugin._check_environment = lambda: None
    plugin._check_storage = lambda: None
    checked = []
    plugin.get_current_versions = lambda: checked.append(True)
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")

    plugin.on_after_startup()

    assert settings.get(["checks", "octoprint"]) == {"source": "decaprint"}
    assert settings.saved >= 1
    assert plugin._refresh_configured_checks is True
    assert checked == [True]
    assert (Path(settings.basefolder) / "plugins" / sources.SWITCH_PLUGIN_KEY).is_dir()


def test_after_startup_leaves_octoprint_switch_plugin_alone(
    make_update_plugin, monkeypatch
):
    settings = FakeSettings({"checks": {"octoprint": {"source": "octoprint"}}})
    plugin = make_update_plugin(settings=settings)
    plugin._check_environment = lambda: None
    plugin._check_storage = lambda: None
    plugin.get_current_versions = lambda: None
    monkeypatch.setattr(sources, "installed_source", lambda: "octoprint")

    plugin.on_after_startup()

    assert settings.get(["checks", "octoprint"]) == {"source": "octoprint"}
    assert settings.saved == 0
    assert not (Path(settings.basefolder) / "plugins").exists()
