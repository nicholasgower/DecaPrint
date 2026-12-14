__author__ = "DecaPrint"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The DecaPrint Project - Released under terms of the AGPLv3 License"

import sys

import octoprint.plugin

__plugin_name__ = "DecaPrint Switch"
__plugin_version__ = "0.1.0"
__plugin_author__ = "DecaPrint"
__plugin_description__ = "Adds a switch back to DecaPrint while running OctoPrint."
__plugin_pythoncompat__ = ">=3.9,<4"

# Keep in sync with CORE_SOURCES["decaprint"] in the bundled software update
# plugin's sources.py.
DECAPRINT_PIP = "https://github.com/nicholasgower/DecaPrint/archive/{target_version}.zip"


def _running_decaprint():
    import octoprint

    return bool(getattr(octoprint, "__decaprint__", False))


def _switch_supported():
    # Switching the core source is only supported off Windows, matching the
    # guard in the bundled software update plugin.
    return not _running_decaprint() and sys.platform != "win32"


def get_update_information(*args, **kwargs):
    if not _switch_supported():
        return {}

    return {
        "decaprint": {
            "displayName": "DecaPrint",
            "displayVersion": "latest dev commit",
            "type": "github_commit",
            "user": "nicholasgower",
            "repo": "DecaPrint",
            "branch": "dev",
            "method": "pip",
            "pip": DECAPRINT_PIP,
            "restart": "octoprint",
            # The switch is optional, so it must not show up in the global
            # update notification or in "Update all".
            "disabled": True,
        }
    }


class DecaPrintSwitchPlugin(
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
):
    def _available(self):
        if not _switch_supported() or self._plugin_manager is None:
            return False
        return self._plugin_manager.get_plugin_info("softwareupdate") is not None

    def get_assets(self):
        if not self._available():
            return {}
        return {"js": ["js/decaprint_switch.js"]}

    def get_template_configs(self):
        if not self._available():
            return []
        return [
            {
                "type": "settings",
                "name": "DecaPrint",
                "template": "decaprint_switch_settings.jinja2",
            }
        ]


__plugin_implementation__ = DecaPrintSwitchPlugin()
__plugin_hooks__ = {
    "octoprint.plugin.softwareupdate.check_config": get_update_information,
}
