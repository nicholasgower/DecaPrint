"""Tests for the bundled Upload Manager plugin.

The Python plugin is an asset-only shell; upload interception and the drag and
drop handling happen in ``uploadmanager.js``.  The tests pin the Python
contract and check that the advertised assets and template are shipped.
"""

from pathlib import Path

import octoprint.plugins.uploadmanager as plugin_module
from octoprint.plugins.uploadmanager import UploadmanagerPlugin


def test_assets():
    assert UploadmanagerPlugin().get_assets() == {
        "js": [
            "js/ko.click.single.js",
            "js/ko.click.double.js",
            "js/ko.marquee.js",
            "js/uploadmanager.js",
        ],
        "css": ["css/uploadmanager.css"],
        "less": ["less/uploadmanager.less"],
    }


def test_template_configs_are_empty():
    assert UploadmanagerPlugin().get_template_configs() == []


def test_assets_and_template_exist_on_disk():
    package = Path(plugin_module.__file__).parent
    for asset in UploadmanagerPlugin().get_assets().values():
        for filename in asset:
            assert (package / "static" / filename).is_file(), filename
    assert (package / "templates" / "uploadmanager.jinja2").is_file()


def test_plugin_metadata():
    assert plugin_module.__plugin_name__ == "Upload Manager"
    assert plugin_module.__plugin_license__ == "AGPLv3"
    assert plugin_module.__plugin_pythoncompat__ == ">=3.10,<4"
    assert plugin_module.__plugin_implementation__ is not None
