"""Tests for the bundled Custom Control Manager plugin.

The Python plugin is an asset-only shell; the control merging itself happens in
``customcontrolmanager.js``.  These tests pin the Python contract and make sure
every advertised asset is actually shipped.
"""

from pathlib import Path

import octoprint.plugins.customcontrolmanager as plugin_module
from octoprint.plugins.customcontrolmanager import CustomControlManagerPlugin


def test_assets():
    assert CustomControlManagerPlugin().get_assets() == {
        "js": ["js/customcontrolmanager.js"],
        "css": ["css/customcontrolmanager.css"],
        "less": ["less/customcontrolmanager.less"],
    }


def test_template_configs_are_empty():
    assert CustomControlManagerPlugin().get_template_configs() == []


def test_assets_exist_on_disk():
    package = Path(plugin_module.__file__).parent / "static"
    for asset in CustomControlManagerPlugin().get_assets().values():
        for filename in asset:
            assert (package / filename).is_file(), filename


def test_plugin_metadata():
    assert plugin_module.__plugin_name__ == "Custom Control Manager"
    assert plugin_module.__plugin_license__ == "AGPLv3"
    assert plugin_module.__plugin_pythoncompat__ == ">=3.10,<4"
    assert plugin_module.__plugin_implementation__ is not None
