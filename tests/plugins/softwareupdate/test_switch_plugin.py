import importlib.util
import sys
from pathlib import Path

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


def _load_plugin(monkeypatch, *, decaprint, platform):
    monkeypatch.setattr(octoprint, "__decaprint__", decaprint, raising=False)
    monkeypatch.setattr(sys, "platform", platform)

    spec = importlib.util.spec_from_file_location(
        "decaprint_switch_under_test", PLUGIN_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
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
