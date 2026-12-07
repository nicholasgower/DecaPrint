__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2020 The OctoPrint Project - Released under terms of the AGPLv3 License"

import os
import threading

import flask
from flask_babel import gettext

import octoprint.plugin
from octoprint.access.permissions import Permissions
from octoprint.plugins.gcodeviewer.statistics import compute_layer_statistics
from octoprint.server.util.flask import no_firstrun_access
from octoprint.util.files import search_through_file


class GcodeviewerPlugin(
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.BlueprintPlugin,
):
    # how many (file version, statistics) results to keep around
    _statistics_cache_size = 4

    # how many statistics computations may run at the same time
    _statistics_max_concurrent = 2

    def __init__(self):
        super().__init__()

        self._statistics_cache = {}
        self._statistics_cache_lock = threading.Lock()
        self._statistics_running = set()
        self._statistics_semaphore = threading.Semaphore(self._statistics_max_concurrent)

    def get_assets(self):
        js = [
            "js/gcodeviewer.js",
            "js/viewer/ui.js",
            "js/viewer/reader.js",
            "js/viewer/renderer.js",
            "js/lib/pako.js",
        ]

        return {
            "js": js,
            "less": ["less/gcodeviewer.less"],
            "css": ["css/gcodeviewer.css"],
        }

    def get_template_configs(self):
        return [
            {
                "type": "tab",
                "template": "gcodeviewer_tab.jinja2",
                "div": "gcode",
                "styles": ["display: none;"],
                "data_bind": "visible: loginState.hasAllPermissionsKo(access.permissions.GCODE_VIEWER, access.permissions.FILES_DOWNLOAD)",
            },
            {
                "type": "settings",
                "name": gettext("GCode Viewer"),
                "template": "gcodeviewer_settings.jinja2",
                "custom_bindings": True,
            },
            {"type": "generic", "template": "gcodeviewer_initscript.jinja2"},
        ]

    def get_settings_defaults(self):
        return {
            "mobileSizeThreshold": 2 * 1024 * 1024,  # 2MB
            "sizeThreshold": 20 * 1024 * 1024,  # 20MB
            "skipUntilThis": None,
            "alwaysCompress": False,
            "compressionSizeThreshold": 200 * 1024 * 1024,
        }

    def get_settings_version(self):
        return 1

    def on_settings_migrate(self, target, current):
        if current is None:
            config = self._settings.global_get(["gcodeViewer"])
            if config:
                self._logger.info(
                    "Migrating settings from gcodeViewer to plugins.gcodeviewer..."
                )
                if "mobileSizeThreshold" in config:
                    self._settings.set_int(
                        ["mobileSizeThreshold"], config["mobileSizeThreshold"]
                    )
                if "sizeThreshold" in config:
                    self._settings.set_int(["sizeThreshold"], config["sizeThreshold"])
                self._settings.global_remove(["gcodeViewer"])

    @octoprint.plugin.BlueprintPlugin.route(
        "/skipuntilcheck/<string:origin>/<path:filename>", methods=["GET"]
    )
    @no_firstrun_access
    @Permissions.GCODE_VIEWER.require(403)
    @Permissions.FILES_DOWNLOAD.require(403)
    def check_skip_until_presence(self, origin, filename):
        if origin not in self._file_manager.registered_storages:
            flask.abort(404)

        if not self._file_manager.capabilities(origin).path_on_disk:
            flask.abort(404)

        path = self._file_manager.path_on_disk(origin, filename)
        if not os.path.exists(path):
            # path doesn't exist
            flask.abort(404)

        skipUntilThis = self._settings.get(["skipUntilThis"])
        if not skipUntilThis:
            # no skipUntilThis, no need to search, shortcut
            return flask.jsonify(present=False)

        return flask.jsonify(present=search_through_file(path, skipUntilThis))

    @octoprint.plugin.BlueprintPlugin.route("/statistics", methods=["GET"])
    @no_firstrun_access
    @Permissions.GCODE_VIEWER.require(403)
    @Permissions.FILES_DOWNLOAD.require(403)
    def get_statistics(self):
        """
        Provides layer statistics for a GCODE file without sending the file to
        the client.

        This allows the GCODE viewer to display the estimated print time, the
        layer count, per layer print times and the current layer even for files
        which are too large to be rendered in the browser. The statistics are
        calculated in the background and cached, so polling this endpoint until
        it stops responding with ``202 Pending`` is safe. Only a limited number
        of computations run at the same time; requests above that limit stay
        pending and are picked up by a later poll.
        """
        origin = flask.request.args.get("origin")
        filename = flask.request.args.get("path")
        if not origin or not filename:
            flask.abort(400, description="origin and path are required")

        if origin not in self._file_manager.registered_storages:
            flask.abort(404)

        if not self._file_manager.capabilities(origin).path_on_disk:
            flask.abort(404)

        path = self._file_manager.path_on_disk(origin, filename)
        try:
            file_stat = os.stat(path)
        except OSError:
            flask.abort(404)

        key = (origin, filename, file_stat.st_mtime_ns, file_stat.st_size)
        entry = self._get_statistics_entry(key, path)

        if entry["status"] == "pending":
            return flask.jsonify(pending=True), 202

        if entry["status"] == "error":
            return flask.jsonify(pending=False, error=entry["error"]), 500

        result = dict(entry["data"])
        result["pending"] = False
        result["size"] = file_stat.st_size

        return flask.jsonify(result)

    def _get_statistics_entry(self, key, path):
        with self._statistics_cache_lock:
            entry = self._statistics_cache.get(key)
            if entry is None:
                entry = {"status": "pending"}
                self._statistics_cache[key] = entry
                self._prune_statistics_cache()

            if entry["status"] == "pending" and key not in self._statistics_running:
                self._schedule_statistics(key, path)

            return entry

    def _schedule_statistics(self, key, path):
        # must be called with the cache lock held
        if not self._statistics_semaphore.acquire(blocking=False):
            # all slots are taken, leave the entry pending so a later request
            # can pick it up once a computation has finished
            return

        self._statistics_running.add(key)
        try:
            threading.Thread(
                target=self._compute_statistics,
                args=(key, path),
                name="gcodeviewer-statistics",
                daemon=True,
            ).start()
        except Exception:
            self._statistics_running.discard(key)
            self._statistics_semaphore.release()
            self._logger.exception(
                "Error while scheduling statistics calculation for %s", path
            )

    def _prune_statistics_cache(self):
        # must be called with the lock held
        while len(self._statistics_cache) > self._statistics_cache_size:
            oldest = next(iter(self._statistics_cache))
            del self._statistics_cache[oldest]

    def _compute_statistics(self, key, path):
        try:
            try:
                profile = self._printer_profile_manager.get_current() or {}
                axes = profile.get("axes", {})
                extruder = profile.get("extruder", {})
                offsets = extruder.get("offsets") or []
                if offsets:
                    # tool offsets are relative to the first tool
                    offsets = [(0.0, 0.0), *offsets[1:]]

                result = compute_layer_statistics(
                    path,
                    speedx=axes.get("x", {}).get("speed") or 6000,
                    speedy=axes.get("y", {}).get("speed") or 6000,
                    offsets=offsets,
                    max_extruders=self._settings.global_get_int(
                        ["gcodeAnalysis", "maxExtruders"], fallback=10
                    )
                    or 10,
                    g90_extruder=bool(
                        self._settings.global_get_boolean(
                            ["feature", "g90InfluencesExtruder"], fallback=False
                        )
                    ),
                    bed_z=self._settings.global_get_float(
                        ["gcodeAnalysis", "bedZ"], fallback=0.0
                    )
                    or 0.0,
                )
            except Exception as exc:
                self._logger.exception(
                    "Error while calculating layer statistics for %s", path
                )
                entry = {"status": "error", "error": str(exc)}
            else:
                entry = {"status": "ready", "data": result}

            with self._statistics_cache_lock:
                # also re-inserts and re-prunes results whose entry has been
                # evicted while the computation was running, keeping the
                # cache strictly bounded
                self._statistics_cache[key] = entry
                self._prune_statistics_cache()
        finally:
            with self._statistics_cache_lock:
                self._statistics_running.discard(key)
            self._statistics_semaphore.release()

    def is_blueprint_csrf_protected(self):
        return True


__plugin_name__ = gettext("GCode Viewer")
__plugin_author__ = "Gina Häußge"
__plugin_description__ = "Provides a GCODE viewer in OctoPrint's UI."
__plugin_disabling_discouraged__ = gettext(
    "Without this plugin the GCode Viewer in OctoPrint will no longer be available."
)
__plugin_license__ = "AGPLv3"
__plugin_pythoncompat__ = ">=3.10,<4"
__plugin_implementation__ = GcodeviewerPlugin()
# __plugin_hooks__ = {
# 	"octoprint.access.permissions": __plugin_implementation__.get_additional_permissions
# }
