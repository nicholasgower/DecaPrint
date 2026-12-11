__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

import logging

from flask import jsonify

from octoprint.access.permissions import Permissions
from octoprint.plugin import plugin_manager
from octoprint.server.api import api
from octoprint.server.util.flask import api_versioned, no_firstrun_access

logger = logging.getLogger(__name__)


def _plugin_timings_payload():
    try:
        manager = plugin_manager()
    except Exception:
        logger.debug("Plugin manager not initialized, no plugin timings available")
        return {
            "window": {"max_calls_per_entry": 500, "window_seconds": 86400},
            "timings": [],
        }

    get_timings = getattr(manager, "get_plugin_timings", None)
    if callable(get_timings):
        return get_timings()

    recorder = getattr(manager, "plugin_timings_recorder", None)
    if recorder is not None:
        return recorder.snapshot()

    return {
        "window": {"max_calls_per_entry": 500, "window_seconds": 86400},
        "timings": [],
    }


@api.route("/plugins/timings", methods=["GET"])
@api_versioned
@no_firstrun_access
@Permissions.PLUGIN_PLUGINMANAGER_MANAGE.require(403)
def pluginTimings():
    return jsonify(**_plugin_timings_payload())


@pluginTimings.version(">=2.0.0")
@no_firstrun_access
@Permissions.PLUGIN_PLUGINMANAGER_MANAGE.require(403)
def pluginTimings_post_2_0_0():
    return jsonify(**_plugin_timings_payload())
