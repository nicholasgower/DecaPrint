__author__ = "DecaPrint"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The DecaPrint Project - Released under terms of the AGPLv3 License"

import os
import threading

import flask
from flask_babel import gettext

import octoprint.plugin
import octoprint.server
from octoprint.access import ADMIN_GROUP
from octoprint.access.permissions import Permissions
from octoprint.plugin_bisect import engine as bisect_engine
from octoprint.plugin_bisect import state as bisect_state
from octoprint.plugin_bisect import storage as bisect_storage
from octoprint.server.util.flask import no_firstrun_access

PERMISSION_KEY = "PLUGIN_PLUGINBISECT_MANAGE"


class PluginBisectPlugin(
    octoprint.plugin.BlueprintPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.AssetPlugin,
):
    def __init__(self):
        self._bisect_mutex = threading.RLock()

    def _global_settings(self):
        injected = getattr(self, "_settings", None)
        if injected is None:
            from octoprint.settings import settings

            return settings()
        return getattr(injected, "settings", injected)

    def _engine(self):
        return bisect_engine.BisectEngine(self._global_settings())

    def _server_safe_mode(self):
        return getattr(octoprint.server, "safe_mode", None) or None

    def _print_flags(self):
        printer = getattr(self, "_printer", None)
        if printer is None:
            return False, False
        try:
            return bool(printer.is_printing()), bool(printer.is_paused())
        except Exception:
            return False, False

    def _restart_configured(self):
        try:
            command = self._global_settings().get(
                ["server", "commands", "serverRestartCommand"]
            )
            return bool(command)
        except Exception:
            return False

    def _status_payload(self, engine):
        status = engine.get_status(safe_mode=self._server_safe_mode())
        printing, paused = self._print_flags()
        status.update(
            {
                "printing": printing,
                "paused": paused,
                "print_active": printing or paused,
                "safe_mode_active": bool(self._server_safe_mode()),
                "restart_command_configured": self._restart_configured(),
            }
        )
        return status

    # ~~ Additional permissions hook

    def get_additional_permissions(self):
        return [
            {
                "key": "MANAGE",
                "name": "Manage plugin bisect",
                "description": gettext(
                    "Allows to run plugin bisect diagnostic sessions and download reports."
                ),
                "roles": ["manage"],
                "default_groups": [ADMIN_GROUP],
                "dangerous": True,
            }
        ]

    # ~~ AssetPlugin

    def get_assets(self):
        return {
            "js": ["js/pluginbisect.js"],
            "clientjs": ["clientjs/pluginbisect.js"],
            "css": ["css/pluginbisect.css"],
            "less": ["less/pluginbisect.less"],
        }

    # ~~ TemplatePlugin

    def get_template_configs(self):
        return [
            {
                "type": "settings",
                "name": gettext("Plugin Bisect"),
                "template": "pluginbisect_settings.jinja2",
                "custom_bindings": True,
                "data_bind": "visible: loginState.hasPermission(access.permissions.PLUGIN_PLUGINBISECT_MANAGE)",
            }
        ]

    # ~~ Blueprint API

    @octoprint.plugin.BlueprintPlugin.route("/session", methods=["GET"])
    @no_firstrun_access
    @Permissions.PLUGIN_PLUGINBISECT_MANAGE.require(403)
    def get_session_state(self):
        engine = self._engine()
        try:
            return flask.jsonify(self._status_payload(engine))
        except bisect_storage.CorruptStateError as exc:
            flask.abort(409, description=str(exc))

    @octoprint.plugin.BlueprintPlugin.route("/session", methods=["POST"])
    @no_firstrun_access
    @Permissions.PLUGIN_PLUGINBISECT_MANAGE.require(403)
    def start_bisect_session(self):
        printing, paused = self._print_flags()
        if printing or paused:
            flask.abort(
                409,
                description="Cannot start plugin bisect while a print is active or paused",
            )
        engine = self._engine()
        with self._bisect_mutex:
            try:
                engine.start_session(safe_mode=self._server_safe_mode())
            except bisect_storage.CorruptStateError as exc:
                flask.abort(409, description=str(exc))
            except bisect_engine.BisectError as exc:
                flask.abort(409, description=str(exc))
            return flask.jsonify(self._status_payload(engine))

    @octoprint.plugin.BlueprintPlugin.route("/session/result", methods=["POST"])
    @no_firstrun_access
    @Permissions.PLUGIN_PLUGINBISECT_MANAGE.require(403)
    def record_bisect_result(self):
        payload = flask.request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload.keys()) != {"result"}:
            flask.abort(
                400,
                description="Expected a JSON object with only a result field",
            )
        result = payload.get("result")
        if not isinstance(result, str) or result not in bisect_state.RESULTS:
            flask.abort(400, description="result must be 'good' or 'bad'")

        engine = self._engine()
        with self._bisect_mutex:
            try:
                outcome = engine.record_result(result)
            except bisect_storage.CorruptStateError as exc:
                flask.abort(409, description=str(exc))
            except bisect_engine.BisectError as exc:
                flask.abort(409, description=str(exc))

            response = {
                "finished": bool(outcome.get("finished")),
                "outcome": outcome.get("outcome"),
                "culprit": outcome.get("culprit"),
                "inconclusive_reason": outcome.get("inconclusive_reason"),
                "restored": outcome.get("restored"),
                "report_filename": outcome.get("report_filename"),
                "status": self._status_payload(engine),
            }
            return flask.jsonify(response)

    @octoprint.plugin.BlueprintPlugin.route("/session/abort", methods=["POST"])
    @no_firstrun_access
    @Permissions.PLUGIN_PLUGINBISECT_MANAGE.require(403)
    def abort_bisect_session(self):
        engine = self._engine()
        with self._bisect_mutex:
            try:
                outcome = engine.abort_session()
            except bisect_storage.CorruptStateError as exc:
                flask.abort(409, description=str(exc))
            except bisect_engine.BisectError as exc:
                flask.abort(409, description=str(exc))

            return flask.jsonify(
                {
                    "finished": True,
                    "outcome": outcome.get("outcome"),
                    "drifted": outcome.get("drifted"),
                    "restored": outcome.get("restored"),
                    "report_filename": outcome.get("report_filename"),
                    "status": self._status_payload(engine),
                }
            )

    @octoprint.plugin.BlueprintPlugin.route("/report", methods=["GET"])
    @no_firstrun_access
    @Permissions.PLUGIN_PLUGINBISECT_MANAGE.require(403)
    def get_latest_report(self):
        engine = self._engine()
        _name, report = bisect_storage.latest_report(engine.bisect_dir)
        if report is None:
            flask.abort(404, description="No plugin bisect report available")
        return flask.jsonify(report)

    @octoprint.plugin.BlueprintPlugin.route("/report/download", methods=["GET"])
    @no_firstrun_access
    @Permissions.PLUGIN_PLUGINBISECT_MANAGE.require(403)
    def download_latest_report(self):
        engine = self._engine()
        name, report = bisect_storage.latest_report(engine.bisect_dir)
        if report is None or not name:
            flask.abort(404, description="No plugin bisect report available")
        if (
            os.path.basename(name) != name
            or "/" in name
            or "\\" in name
            or not name.startswith("report-")
            or not name.endswith(".json")
        ):
            flask.abort(404, description="No plugin bisect report available")
        from octoprint.util.paths import is_sub_path_of

        path = os.path.join(engine.bisect_dir, name)
        if not is_sub_path_of(path, engine.bisect_dir):
            flask.abort(404, description="No plugin bisect report available")
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            flask.abort(404, description="No plugin bisect report available")

        response = flask.Response(data, mimetype="application/json")
        response.headers["Content-Disposition"] = f'attachment; filename="{name}"'
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def is_blueprint_protected(self):
        return False

    def is_blueprint_csrf_protected(self):
        return True


__plugin_name__ = gettext("Plugin Bisect")
__plugin_author__ = "DecaPrint"
__plugin_description__ = gettext(
    "Diagnostic mode to narrow down problems caused by third-party plugins."
)
__plugin_version__ = "1.0.0"
__plugin_license__ = "AGPLv3"
__plugin_pythoncompat__ = ">=3.11,<4"
__plugin_implementation__ = PluginBisectPlugin()
__plugin_hooks__ = {
    "octoprint.access.permissions": __plugin_implementation__.get_additional_permissions
}
