import importlib.util
import sys
from pathlib import Path

import pytest

import octoprint

PLUGIN_PATH = (
    Path(__file__).parents[3]
    / "src"
    / "octoprint"
    / "plugins"
    / "softwareupdate"
    / "switch_plugin"
    / "__init__.py"
)


class _PluginManager:
    def __init__(self, softwareupdate):
        self._softwareupdate = softwareupdate

    def get_plugin_info(self, identifier, require_enabled=True):
        if self._softwareupdate and identifier == "softwareupdate":
            return object()
        return None


def _load_plugin(monkeypatch, *, decaprint, platform, softwareupdate=True):
    monkeypatch.setattr(octoprint, "__decaprint__", decaprint, raising=False)
    monkeypatch.setattr(sys, "platform", platform)

    spec = importlib.util.spec_from_file_location(
        "decaprint_switch_under_test", PLUGIN_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__plugin_implementation__._plugin_manager = (
        None if softwareupdate is None else _PluginManager(softwareupdate)
    )
    return module


def test_update_check_available_on_octoprint(monkeypatch):
    module = _load_plugin(monkeypatch, decaprint=False, platform="linux")

    checks = module.get_update_information()

    assert set(checks) == {"decaprint"}
    check = checks["decaprint"]
    assert check["displayName"] == "DecaPrint"
    assert check["type"] == "github_commit"
    assert check["user"] == "nicholasgower"
    assert check["repo"] == "DecaPrint"
    assert check["branch"] == "dev"
    assert check["method"] == "pip"
    assert "{target_version}" in check["pip"]
    assert check["restart"] == "octoprint"
    assert check["disabled"] is True


def test_update_check_hidden_on_decaprint(monkeypatch):
    module = _load_plugin(monkeypatch, decaprint=True, platform="linux")

    assert module.get_update_information() == {}


def test_update_check_hidden_on_windows(monkeypatch):
    module = _load_plugin(monkeypatch, decaprint=False, platform="win32")

    assert module.get_update_information() == {}


def test_ui_hidden_on_decaprint(monkeypatch):
    module = _load_plugin(monkeypatch, decaprint=True, platform="linux")
    implementation = module.__plugin_implementation__

    assert implementation.get_assets() == {}
    assert implementation.get_template_configs() == []


def test_ui_hidden_on_windows(monkeypatch):
    module = _load_plugin(monkeypatch, decaprint=False, platform="win32")
    implementation = module.__plugin_implementation__

    assert implementation.get_assets() == {}
    assert implementation.get_template_configs() == []


def test_ui_available_on_octoprint(monkeypatch):
    module = _load_plugin(monkeypatch, decaprint=False, platform="linux")
    implementation = module.__plugin_implementation__

    assert implementation.get_assets() == {"js": ["js/decaprint_switch.js"]}
    templates = implementation.get_template_configs()
    assert len(templates) == 1
    assert templates[0]["type"] == "settings"
    assert templates[0]["template"] == "decaprint_switch_settings.jinja2"


@pytest.mark.parametrize(
    "softwareupdate",
    [False, None],
    ids=["plugin-unavailable", "no-plugin-manager"],
)
def test_ui_hidden_without_software_update(monkeypatch, softwareupdate):
    module = _load_plugin(
        monkeypatch,
        decaprint=False,
        platform="linux",
        softwareupdate=softwareupdate,
    )
    implementation = module.__plugin_implementation__

    assert implementation.get_assets() == {}
    assert implementation.get_template_configs() == []
