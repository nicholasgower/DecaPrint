__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

"""
Printer Benchmarker: estimates how many printers this server can drive
concurrently by running the same generated job on N virtual printers through
the real serial connector stack and measuring throughput, CPU and memory.

No real printer is ever touched: port names are generated internally
(``VIRTUAL``, ``VIRTUAL2``, ...) and only reach the virtual printer transport.
The API is gated behind the SETTINGS permission, the printer count is capped,
and runs have a hard time bound with an explicit stop.
"""

import os
import threading
import uuid

import flask
from flask_babel import gettext

import octoprint.plugin
from octoprint.access.permissions import Permissions

from .benchmark import BenchmarkError, BenchmarkService, validate_params

# A fixed-length move at a very high feedrate: the virtual printer simulates
# movement duration, so a realistic feedrate would time-box the benchmark by
# simulated print time instead of by how fast the stack can stream commands.
GENERATED_LINE = "G1 X10 F100000\n"
GENERATED_FILENAME = "benchmarker-job.gcode"


class BenchmarkerPlugin(
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.StartupPlugin,
):
    def __init__(self):
        self._service = None
        self._service_lock = threading.Lock()
        self._job_file_lock = threading.Lock()
        self._generated = None  # (added_file, path_on_disk, line_length)

    # ~ AssetPlugin

    def get_assets(self):
        return {"js": ["js/benchmarker.js"]}

    # ~ TemplatePlugin

    def get_template_configs(self):
        return [
            {
                "type": "settings",
                "name": gettext("Printer Benchmarker"),
                "custom_bindings": True,
            }
        ]

    # ~ SettingsPlugin

    def get_settings_defaults(self):
        return {}

    # ~ SimpleApiPlugin

    def is_api_protected(self):
        return True

    def get_api_commands(self):
        return {"start": ["count", "lines", "max_seconds"], "stop": []}

    def on_api_get(self, request):
        if not Permissions.SETTINGS.can():
            return flask.abort(403)
        return flask.jsonify(self._get_service().status())

    def on_api_command(self, command, data):
        if not Permissions.SETTINGS.can():
            return flask.abort(403)
        if command == "start":
            try:
                count, lines, max_seconds = validate_params(
                    data.get("count", 10),
                    data.get("lines", 20000),
                    data.get("max_seconds", 60),
                )
            except BenchmarkError as exc:
                return flask.abort(400, description=str(exc))
            if self._get_service().status()["running"]:
                return flask.abort(400, description="A benchmark is already running")
            try:
                self._prepare_job_file(lines)
            except Exception as exc:
                self._logger.exception("Could not prepare benchmark job file")
                return flask.abort(400, description=f"Could not prepare job file: {exc}")
            try:
                status = self._get_service().start(
                    count, lines, max_seconds, line_length=len(GENERATED_LINE)
                )
            except BenchmarkError as exc:
                return flask.abort(400, description=str(exc))
            return flask.jsonify(status)
        if command == "stop":
            return flask.jsonify(self._get_service().stop())
        return flask.abort(400, description=f"Unknown command {command}")

    # ~ benchmark plumbing

    def _get_service(self):
        with self._service_lock:
            if self._service is None:
                self._service = BenchmarkService(
                    printer_factory=self._make_printer,
                    job_factory=self._make_job,
                )
            return self._service

    def _remove_generated_file(self, added_file, path_on_disk):
        try:
            import octoprint.server as server_module

            server_module.fileManager.remove_file("local", added_file)
        except Exception:
            pass
        try:
            os.remove(path_on_disk)
        except OSError:
            pass

    def _cleanup_generated(self):
        with self._job_file_lock:
            if self._generated is None:
                return
            added_file, path_on_disk, _lines, _line_length = self._generated
            self._generated = None
        self._remove_generated_file(added_file, path_on_disk)

    def on_shutdown(self):
        self._cleanup_generated()

    def _prepare_job_file(self, lines):
        with self._job_file_lock:
            if self._generated is not None:
                _added, _path, generated_lines, _line_length = self._generated
                if generated_lines == lines:
                    return self._generated
                # a new line count supersedes the previous generated file
                added_file, path_on_disk, _lines, _line_length = self._generated
                self._generated = None
                self._remove_generated_file(added_file, path_on_disk)

            import octoprint.server as server_module
            from octoprint.filemanager.util import DiskFileWrapper

            run_id = uuid.uuid4().hex[:8]
            filename = f"{GENERATED_FILENAME}.{run_id}.gcode"
            data_folder = server_module.settings().getBaseFolder("data")
            path_on_disk = os.path.join(data_folder, filename)
            with open(path_on_disk, "w", encoding="utf-8") as f:
                f.write(GENERATED_LINE * lines)

            try:
                added_file = server_module.fileManager.add_file(
                    "local",
                    filename,
                    DiskFileWrapper(filename, path_on_disk),
                    allow_overwrite=True,
                    display=filename,
                )
            except Exception:
                try:
                    os.remove(path_on_disk)
                except OSError:
                    pass
                raise
            self._generated = (added_file, path_on_disk, lines, len(GENERATED_LINE))
            return self._generated

    def _make_job(self, printer_id):
        import octoprint.server as server_module

        added_file, _path, _lines, _line_length = self._generated_or_prepare()
        return server_module.fileManager.create_job(
            "local", added_file, printer_id=printer_id
        )

    def _generated_or_prepare(self):
        if self._generated is None:
            return self._prepare_job_file(20000)
        return self._generated

    def _make_printer(self, index, printer_id, port):
        import octoprint.server as server_module
        from octoprint.printer.standard import Printer, _AnalysisPauseCoordinator

        virtual_enabled = True
        try:
            virtual_enabled = bool(
                self._settings.global_get(["plugins", "virtual_printer", "enabled"], True)
            )
        except Exception:
            virtual_enabled = True
        if not virtual_enabled:
            raise BenchmarkError(
                "The Virtual Printer plugin is disabled; the benchmarker "
                "needs it to simulate printers"
            )

        if not hasattr(self, "_analysis_coordinator"):
            self._analysis_coordinator = _AnalysisPauseCoordinator(
                server_module.analysisQueue
            )

        return Printer(
            server_module.fileManager,
            server_module.analysisQueue,
            server_module.printerProfileManager,
            printer_id=printer_id,
            printer_name=f"Benchmark {index + 1}",
            printer_profile_id="_default",
            analysis_coordinator=self._analysis_coordinator,
        )


__plugin_name__ = gettext("Printer Benchmarker")
__plugin_author__ = "DecaPrint contributors"
__plugin_description__ = (
    "Simulates a configurable number of virtual printers printing a generated "
    "job through the real serial connector stack and reports throughput, CPU "
    "and memory, to estimate how many printers this server could drive. "
    "No real printer is touched."
)
__plugin_license__ = "AGPLv3"
__plugin_pythoncompat__ = ">=3.10,<4"
__plugin_implementation__ = BenchmarkerPlugin()
