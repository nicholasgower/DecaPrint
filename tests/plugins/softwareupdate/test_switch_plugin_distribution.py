from pathlib import Path

import pytest
import tomllib

ROOT = Path(__file__).parents[3]
PLUGIN = ROOT / "src" / "octoprint" / "plugins" / "softwareupdate" / "switch_plugin"
DISTRIBUTION = ROOT / "standalone" / "decaprint_switch"
PACKAGE = DISTRIBUTION / "src" / "octoprint_decaprintswitch"

FILES = (
    "__init__.py",
    "templates/decaprint_switch_settings.jinja2",
    "static/js/decaprint_switch.js",
)


@pytest.mark.parametrize("relative", FILES)
def test_distribution_copy_is_identical_to_the_plugin(relative):
    assert (PACKAGE / relative).read_bytes() == (PLUGIN / relative).read_bytes()


def test_distribution_registers_the_plugin_and_ships_its_assets():
    project = tomllib.loads((DISTRIBUTION / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["entry-points"]["octoprint.plugin"] == {
        "decaprint_switch": "octoprint_decaprintswitch"
    }
    assert project["tool"]["setuptools"]["package-data"] == {
        "octoprint_decaprintswitch": ["templates/*", "static/js/*"]
    }
