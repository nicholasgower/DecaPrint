"""
This module holds the standard implementation of the :class:`PrinterInterface` and it helpers.
"""

__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2014 The OctoPrint Project - Released under terms of the AGPLv3 License"

import copy
import datetime
import inspect
import logging
import math
import os
import threading
import time
from typing import Any, cast

from frozendict import frozendict

import octoprint.util.json
from octoprint import util as util
from octoprint.events import Events, eventManager
from octoprint.filemanager import (
    FileDestinations,
    FileManager,
    NoSuchStorage,
)
from octoprint.filemanager.analysis import AnalysisQueue
from octoprint.filemanager.storage.printer import PrinterFileStorage
from octoprint.filemanager.util import (
    find_end_of_file_markers,
    find_slicer_footers,
    read_file_tail,
    read_trailing_comments,
)
from octoprint.plugin import ProgressPlugin, plugin_manager
from octoprint.printer import (
    INCOMPLETE_GCODE_FILE_MESSAGE,
    IncompleteGcodeFileError,
    PrinterCallback,
    PrinterFilesMixin,
    PrinterMixin,
)
from octoprint.printer.connection import (
    PRINTING_STATES,
    ConnectedPrinter,
    ConnectedPrinterListenerMixin,
    ConnectedPrinterState,
)
from octoprint.printer.estimation import PrintTimeEstimator
from octoprint.printer.job import JobValidation, PrintJob, UploadJob
from octoprint.printer.profile import (
    merge_connection_settings,
    profile_temperature_settings,
)
from octoprint.printer.resume import (
    RESUME_STATE_VERSION,
    ResumeError,
    ResumeUnsafeError,
    effective_temperatures,
    generate_preamble,
    sanitize_preamble,
    scan_gcode,
)
from octoprint.printer.sensors import SensorRegistry
from octoprint.schema.config.controls import CustomControl, CustomControlContainer
from octoprint.settings import ScriptRenderError, settings
from octoprint.util import InvariantContainer
from octoprint.util import get_fully_qualified_classname as fqcn


class PrinterCustomControl(CustomControl):
    source: str = "config"

    @classmethod
    def from_config(clz, other: CustomControl, source: str = "config"):
        return clz(source=source, **other.model_dump())


class PrinterCustomControlContainer(CustomControlContainer):
    source: str = "config"

    @classmethod
    def from_config(clz, other: CustomControlContainer, source: str = "config"):
        children = []
        for child in other.children:
            if isinstance(child, CustomControl):
                children.append(PrinterCustomControl.from_config(child, source=source))
            elif isinstance(child, CustomControlContainer):
                children.append(
                    PrinterCustomControlContainer.from_config(child, source=source)
                )

        return clz(
            children=children,
            name=other.name,
            layout=other.layout,
            collapsed=other.collapsed,
            source=source,
        )


class Printer(PrinterMixin, ConnectedPrinterListenerMixin):
    """
    Default implementation of the :class:`PrinterInterface`. Encapsulates the :class:`~octoprint.printer.connection.ConnectedPrinter`,
    registers itself as a callback for it and forwards calls as necessary.
    """

    def __init__(
        self,
        file_manager: FileManager,
        analysis_queue: AnalysisQueue,
        printer_profile_manager,
    ):
        from collections import deque

        self._logger = logging.getLogger(__name__)
        self._logger_job = logging.getLogger(f"{__name__}.job")

        self._dict = (
            frozendict
            if settings().getBoolean(["devel", "useFrozenDictForPrinterState"])
            else dict
        )

        self._analysis_queue = analysis_queue
        self._file_manager = file_manager
        self._printer_profile_manager = printer_profile_manager

        self._temps = DataHistory(
            cutoff=settings().getInt(["temperature", "cutoff"]) * 60
        )
        self._markings = DataHistory(
            cutoff=settings().getInt(["temperature", "cutoff"]) * 60
        )

        self._messages = deque([], 300)
        self._log = deque([], 300)

        self._sensors = SensorRegistry()
        self._sensors_lock = threading.Lock()

        self._last_z = None
        self._last_t = None
        self._fan_speed = None

        self._state: ConnectedPrinterState = ConnectedPrinterState.CLOSED

        self._print_after_select = False
        self._pos_after_select = None
        self._force_after_select = False

        # sd handling
        self._sdPrinting = False
        self._sdStreaming = False
        self._streamingFinishedCallback = None
        self._streamingFailedCallback = None

        # job handling & estimation
        self._selected_job_mutex = threading.RLock()
        self._selected_job: PrintJob = None
        self._last_resume_state = None
        self._resume_scan_cache = {}

        self._estimator_factory = PrintTimeEstimator
        self._estimator = None
        analysis_queue_hooks = plugin_manager().get_hooks(
            "octoprint.printer.estimation.factory"
        )
        for name, hook in analysis_queue_hooks.items():
            try:
                estimator = hook()
                if estimator is not None:
                    self._logger.info(f"Using print time estimator provided by {name}")
                    self._estimator_factory = estimator
            except Exception:
                self._logger.exception(
                    f"Error while processing analysis queues from {name}",
                    extra={"plugin": name},
                )

        # hook card upload
        self.sd_card_upload_hooks = plugin_manager().get_hooks(
            "octoprint.printer.sdcardupload"
        )

        # comm
        self._connection: ConnectedPrinter = None
        self._last_connected_connector: str = "unknown"
        self._last_error: str = ""
        self._auto_profile_evaluated = False

        # callbacks
        self._callbacks = []

        # progress plugins
        self._lastProgressReport = None
        self._progressPlugins = plugin_manager().get_implementations(ProgressPlugin)
        # (plugin, failure kind) pairs already logged for the current job, to keep
        # a broken octoprint.printer.progress hook from flooding the log
        self._progress_hook_logged = set()

        self._additional_data_hooks = plugin_manager().get_hooks(
            "octoprint.printer.additional_state_data"
        )
        self._blocklisted_data_hooks = []

        self._additional_control_hooks = plugin_manager().get_hooks(
            "octoprint.printer.additional_custom_controls"
        )

        self._stateMonitor = StateMonitor(
            interval=0.5,
            on_update=self._send_current_data_callbacks,
            on_add_temperature=self._send_add_temperature_callbacks,
            on_add_log=self._send_add_log_callbacks,
            on_add_message=self._send_add_message_callbacks,
            on_get_progress=self._update_progress_data_callback,
            on_get_health=self._update_health_data_callback,
        )
        self._stateMonitor.reset(
            state=self._state_dict(),
            job_data=self._dict(
                file=self._dict(name=None, path=None, size=None, origin=None, date=None),
                estimatedPrintTime=None,
                lastPrintTime=None,
                filament=self._dict(),
                user=None,
                validation=None,
            ),
            progress=self._dict(
                completion=None,
                filepos=None,
                printTime=None,
                printTimeLeft=None,
                printTimeLeftOrigin=None,
                source=None,
            ),
            offsets=self._dict(),
            health=self._dict(count=0, transmitted=0, ratio=0),
        )

        eventManager().subscribe(
            Events.METADATA_ANALYSIS_FINISHED, self._on_event_MetadataAnalysisFinished
        )
        eventManager().subscribe(
            Events.METADATA_STATISTICS_UPDATED, self._on_event_MetadataStatisticsUpdated
        )
        eventManager().subscribe(Events.CONNECTED, self._on_event_Connected)
        eventManager().subscribe(Events.DISCONNECTED, self._on_event_Disconnected)
        eventManager().subscribe(Events.CHART_MARKED, self._on_event_ChartMarked)

        self._handle_connect_hooks = plugin_manager().get_hooks(
            "octoprint.printer.handle_connect"
        )

    def _create_estimator(self, job_type=None):
        if job_type is None:
            with self._selected_job_mutex:
                if self._selected_job is None:
                    return

                job_type = self._selected_job.storage

        kwargs = {}
        if "job_status_interval" in inspect.signature(self._estimator_factory).parameters:
            kwargs["job_status_interval"] = self._connection.job_status_interval
        self._estimator = self._estimator_factory(job_type, **kwargs)

    @property
    def firmware_info(self):
        if not self._connection:
            return None
        firmware_info = self._connection.firmware_info
        if firmware_info is None:
            return None
        return firmware_info.model_dump()

    @property
    def error_info(self):
        if not self._connection:
            return None
        error_info = self._connection.error_info
        if error_info is None:
            return None
        return error_info.model_dump()

    @property
    def connection_state(self) -> dict:
        if self._connection is None:
            return {"state": "Offline"}

        parameters = self._connection.connection_parameters
        parameters["state"] = self._connection.get_state_string()
        parameters["printer_capabilities"] = (
            self._connection.current_printer_capabilities.model_dump()
        )
        return parameters

    @property
    def _selectedFile(self) -> dict:
        # only here for reasons of backwards compatibility
        result = {
            "filename": None,
            "filesize": None,
            "sd": None,
            "user": None,
            "estimatedPrintTime": None,
        }
        if self._selected_job is not None:
            result.update(
                {
                    "filename": self._selected_job.path,
                    "filesize": self._selected_job.size,
                    "sd": self._selected_job.storage == FileDestinations.PRINTER,
                    "user": self._selected_job.owner,
                }
            )

        return result

    # ~~ handling of PrinterCallbacks

    def register_callback(self, callback, *args, **kwargs):
        if not isinstance(callback, PrinterCallback):
            self._logger.warning(
                "Registering an object as printer callback which doesn't implement the PrinterCallback interface"
            )
        self._callbacks.append(callback)

    def unregister_callback(self, callback, *args, **kwargs):
        try:
            self._callbacks.remove(callback)
        except ValueError:
            # not registered
            pass

    def send_initial_callback(self, callback):
        if callback in self._callbacks:
            self._send_initial_state_update(callback)

    def _send_add_temperature_callbacks(self, data):
        for callback in self._callbacks:
            try:
                callback.on_printer_add_temperature(data)
            except Exception:
                self._logger.exception(
                    "Exception while adding temperature data point to callback {}".format(
                        callback
                    ),
                    extra={"callback": fqcn(callback)},
                )

    def _send_add_log_callbacks(self, data):
        for callback in self._callbacks:
            try:
                callback.on_printer_add_log(data)
            except Exception:
                self._logger.exception(
                    "Exception while adding communication log entry to callback {}".format(
                        callback
                    ),
                    extra={"callback": fqcn(callback)},
                )

    def _send_add_message_callbacks(self, data):
        for callback in self._callbacks:
            try:
                callback.on_printer_add_message(data)
            except Exception:
                self._logger.exception(
                    "Exception while adding printer message to callback {}".format(
                        callback
                    ),
                    extra={"callback": fqcn(callback)},
                )

    def _send_current_data_callbacks(self, data):
        plugin_data = self._get_additional_plugin_data(initial=False)
        for callback in self._callbacks:
            try:
                data_copy = copy.deepcopy(data)
                if plugin_data:
                    data_copy.update(plugins=copy.deepcopy(plugin_data))
                callback.on_printer_send_current_data(data_copy)
            except Exception:
                self._logger.exception(
                    "Exception while pushing current data to callback {}".format(
                        callback
                    ),
                    extra={"callback": fqcn(callback)},
                )

    def _get_additional_plugin_data(self, initial=False):
        plugin_data = {}

        for name, hook in self._additional_data_hooks.items():
            if name in self._blocklisted_data_hooks:
                continue
            try:
                additional = hook(initial=initial)
                if additional and isinstance(additional, dict):
                    octoprint.util.json.dumps({name: additional})
                    plugin_data[name] = additional
            except ValueError:
                self._logger.exception(
                    f"Invalid additional data from plugin {name}",
                    extra={"plugin": name},
                )
            except Exception:
                self._logger.exception(
                    "Error while retrieving additional data from plugin {}, blocklisting it for further loops".format(
                        name
                    ),
                    extra={"plugin": name},
                )
                self._blocklisted_data_hooks.append(name)

        return plugin_data

    # ~~ callback from metadata analysis event

    def _on_event_MetadataAnalysisFinished(self, event, data):
        with self._selected_job_mutex:
            self._refresh_job_data()

    def _on_event_MetadataStatisticsUpdated(self, event, data):
        with self._selected_job_mutex:
            self._refresh_job_data()

    # ~~ connection events

    def _on_event_Connected(self, event, data):
        self._markings.append(
            {"type": "connected", "label": "Connected", "time": time.time()}
        )

    def _on_event_Disconnected(self, event, data):
        self._markings.append(
            {"type": "disconnected", "label": "Disconnected", "time": time.time()}
        )

    # ~~ chart marking insertions

    def _on_event_ChartMarked(self, event, data):
        self._markings.append(
            {
                "type": data.get("type", "unknown"),
                "label": data.get("label"),
                "time": data.get("time", time.time()),
            }
        )

    # ~~ progress plugin reporting

    def _report_print_progress_to_plugins(self, progress):
        with self._selected_job_mutex:
            if progress is None or not self._selected_job:
                return

            storage = self._selected_job.storage
            path = self._selected_job.path

        def call_plugins(storage, filename, progress):
            for plugin in self._progressPlugins:
                try:
                    plugin.on_print_progress(storage, filename, progress)
                except Exception:
                    self._logger.exception(
                        "Exception while sending print progress to plugin %s"
                        % plugin._identifier,
                        extra={"plugin": plugin._identifier},
                    )

        thread = threading.Thread(target=call_plugins, args=(storage, path, progress))
        thread.daemon = False
        thread.start()

    # ~~ PrinterInterface implementation

    def connect(self, connector=None, parameters=None, profile=None, *args, **kwargs):
        """
        Connects to the printer. If port and/or baudrate is provided, uses these settings, otherwise autodetection
        will be attempted.

        Connection settings stored on the selected printer profile are used for
        parameters that are not explicitly provided, falling back to the global
        connection settings for everything else.
        """
        if self._connection is not None:
            return

        if parameters is None:
            parameters = {}
            if "port" in kwargs:
                parameters["port"] = kwargs["port"]
            if "baudrate" in kwargs:
                parameters["baudrate"] = kwargs["baudrate"]

        # profile defaults for anything not explicitly requested, explicit
        # values always take precedence
        profile_data = None
        if profile is not None:
            profile_data = self._printer_profile_manager.get(profile)
        if profile_data is None:
            profile_data = self._printer_profile_manager.get_default()

        connector, parameters = merge_connection_settings(
            profile_data, connector=connector, parameters=parameters
        )

        if connector is None:
            connector = "serial"

        for name, hook in self._handle_connect_hooks.items():
            try:
                if hook(
                    self,
                    *args,
                    connector=connector,
                    parameters=parameters,
                    profile=profile,
                    **kwargs,
                ):
                    self._logger.info(f"Connect signalled as handled by plugin {name}")
                    return
            except Exception:
                self._logger.exception(
                    f"Exception while handling connect in plugin {name}",
                    extra={"plugin": name},
                )

        eventManager().fire(Events.CONNECTING, {"connector": connector})
        self._printer_profile_manager.select(profile)
        printer_profile = self._printer_profile_manager.get_current_or_default()

        connector_class = ConnectedPrinter.find(connector)
        identifier = None
        if connector_class is not None:
            try:
                identifier = self._normalize_connector_identifier(
                    connector_class.printer_identifier_from_parameters(parameters)
                )
            except Exception:
                self._logger.exception(
                    "Error while determining the printer identifier for automatic profile selection"
                )
                identifier = None

        if identifier is not None:
            self._select_profile_for_printer_identifier(identifier, connector=connector)
        self._auto_profile_evaluated = identifier is not None
        printer_profile = self._printer_profile_manager.get_current_or_default()

        try:
            self._connection = connector_class(
                self,
                **parameters,
                profile=printer_profile,
            )
            self._connection.connect()
        except Exception as exc:
            self._connection = None
            self._set_state(
                ConnectedPrinterState.ERROR, state_string="Error", error_string=str(exc)
            )
            raise exc

        self._last_connected_connector = connector

    def disconnect(self, *args, **kwargs):
        """
        Closes the connection to the printer.
        """
        self._file_manager.remove_storage(FileDestinations.PRINTER)

        payload = {"connector": self._last_connected_connector}
        if self._connection and self._connection.connector:
            payload["connector"] = self._connection.connector

        eventManager().fire(Events.DISCONNECTING, payload=payload)
        if self._connection is not None:
            self._connection.disconnect()
            self._connection = None
        else:
            eventManager().fire(Events.DISCONNECTED)

    @property
    def current_connection(self) -> ConnectedPrinter | None:
        return self._connection

    def emergency_stop(self, *args, **kwargs):
        if self._connection is None:
            return

        tags = kwargs.get("tags", set()) | {"trigger:printer.emergency_stop"}

        self._connection.emergency_stop(tags=tags)

    def job_on_hold(self, blocking=True, *args, **kwargs):
        if self._connection is None:
            raise RuntimeError("No connection to the printer")
        return self._connection.job_on_hold(blocking=blocking)

    def set_job_on_hold(self, value, blocking=True, *args, **kwargs):
        if self._connection is None:
            raise RuntimeError("No connection to the printer")
        return self._connection.set_job_on_hold(value, blocking=blocking)

    def repair_communication(self, *args, **kwargs):
        if self._connection is None:
            return

        self._connection.repair_communication()

    def commands(self, *commands, tags=None, force=False, **kwargs):
        """
        Sends one or more gcode commands to the printer.
        """
        if self._connection is None:
            return

        if len(commands) == 1 and isinstance(commands[0], (list, tuple)):
            commands = commands[0]

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.commands"}

        self._connection.commands(*commands, tags=tags, force=force)

    def script(
        self,
        name,
        context=None,
        tags=None,
        must_be_set=True,
        part_of_job=False,
        *args,
        **kwargs,
    ):
        if self._connection is None:
            return

        if name is None or not name:
            raise ValueError("name must be set")

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.script"}

        self._connection.script(
            name,
            context=context,
            must_be_set=must_be_set,
            part_of_job=part_of_job,
            tags=tags,
        )

    def get_additional_controls(
        self,
    ) -> list[PrinterCustomControl | PrinterCustomControlContainer]:
        controls = []

        if self._connection is not None:
            for item in self._connection.get_additional_controls():
                if isinstance(item, CustomControl):
                    controls.append(
                        PrinterCustomControl.from_config(item, source="printer")
                    )
                elif isinstance(item, CustomControlContainer):
                    controls.append(
                        PrinterCustomControlContainer.from_config(item, source="printer")
                    )

        controls_from_config = settings().get(["controls"])
        if isinstance(controls_from_config, list):
            for data in controls_from_config:
                try:
                    if "children" in data:
                        control = PrinterCustomControlContainer(source="config", **data)
                    else:
                        control = PrinterCustomControl(source="config", **data)
                    controls.append(control)
                except Exception:
                    self._logger.exception("Skipping invalid custom control")

        for name, hook in self._additional_control_hooks.items():
            try:
                additional = hook()
                if isinstance(additional, list):
                    for add in additional:
                        if isinstance(add, CustomControl):
                            controls.append(
                                PrinterCustomControl.from_config(
                                    add, source=f"plugin_{name}"
                                )
                            )
                        elif isinstance(add, CustomControlContainer):
                            controls.append(
                                PrinterCustomControlContainer.from_config(
                                    add, source=f"plugin_{name}"
                                )
                            )
            except Exception:
                self._logger.error(
                    f"Error while retrieving additional custom controls from {name}, ignoring",
                    {"plugin": name},
                )

        return controls

    def jog(self, axes, relative=True, speed=None, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        if isinstance(axes, str):
            # legacy parameter format, there should be an amount as first anonymous positional arguments too
            axis = axes

            if (
                not args
                and isinstance(relative, (int, float))
                and not isinstance(relative, bool)
            ):
                # legacy jog(axis, amount), amount got bound to ``relative``
                args = (relative,)
                relative = True

            if not len(args) >= 1:
                raise ValueError("amount not set")
            amount = args[0]
            if not isinstance(amount, (int, float)):
                raise ValueError(f"amount must be a valid number: {amount}")

            axes = {}
            axes[axis] = amount

        if not axes:
            raise ValueError("At least one axis to jog must be provided")

        for axis in axes:
            if axis not in PrinterMixin.valid_axes:
                raise ValueError(
                    "Invalid axis {}, valid axes are {}".format(
                        axis, ", ".join(PrinterMixin.valid_axes)
                    )
                )

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.jog"}

        self._connection.jog(axes, relative=relative, speed=speed, tags=tags)

    def home(self, axes, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        if not isinstance(axes, (list, tuple)):
            if isinstance(axes, str):
                axes = [axes]
            else:
                raise ValueError(f"axes is neither a list nor a string: {axes}")

        validated_axes = list(
            filter(lambda x: x in PrinterMixin.valid_axes, (x.lower() for x in axes))
        )
        if len(axes) != len(validated_axes):
            raise ValueError(f"axes contains invalid axes: {axes}")

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.home"}

        self._connection.home(axes, tags=tags)

    def extrude(self, amount, speed=None, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        if not isinstance(amount, (int, float)):
            raise ValueError(f"amount must be a valid number: {amount}")

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.extrude"}

        self._connection.extrude(amount, speed=speed, tags=tags)

    def change_tool(self, tool, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        if not PrinterMixin.valid_tool_regex.match(tool):
            raise ValueError(f'tool must match "tool[0-9]+": {tool}')

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.change_tool"}

        self._connection.change_tool(tool, tags=tags)

    def set_temperature(self, heater, value, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        if not PrinterMixin.valid_heater_regex.match(heater):
            raise ValueError(
                'heater must match "tool", "tool([0-9])", "bed" or "chamber": {heater}'.format(
                    heater=heater
                )
            )

        if not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"value must be a valid number >= 0: {value}")

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.set_temperature"}

        self._connection.set_temperature(heater, value, tags=tags)

    def set_temperature_offset(self, offsets=None, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        if not self._connection.current_printer_capabilities.temperature_offsets:
            return

        if offsets is None:
            offsets = {}

        if not isinstance(offsets, dict):
            raise ValueError("offsets must be a dict")

        validated_keys = list(
            filter(
                lambda x: PrinterMixin.valid_heater_regex_no_current.match(x),
                offsets.keys(),
            )
        )
        validated_values = list(
            filter(lambda x: isinstance(x, (int, float)), offsets.values())
        )

        if len(validated_keys) != len(offsets):
            raise ValueError(f"offsets contains invalid keys: {offsets}")
        if len(validated_values) != len(offsets):
            raise ValueError(f"offsets contains invalid values: {offsets}")

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.set_temperature_offset"}

        self._connection.set_temperature_offset(offsets=offsets, tags=tags)
        self._set_offsets(self._connection.temperature_offsets)

    def _convert_rate_value(self, factor, min_val=None, max_val=None):
        if not isinstance(factor, (int, float)):
            raise ValueError("factor is not a number")

        if isinstance(factor, float):
            factor = int(factor * 100)

        if min_val and factor < min_val:
            raise ValueError(f"factor must be a value >={min_val}")
        elif max_val and factor > max_val:
            raise ValueError(f"factor must be a value <={max_val}")

        return factor

    def feed_rate(self, factor, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        factor = self._convert_rate_value(factor, min_val=1)

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.feed_rate"}

        self._connection.feed_rate(factor, tags=tags)

    def flow_rate(self, factor, tags=None, *args, **kwargs):
        if self._connection is None:
            return

        factor = self._convert_rate_value(factor, min_val=1)

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.flow_rate"}

        self._connection.flow_rate(factor, tags=tags)

    @property
    def current_job(self):
        with self._selected_job_mutex:
            return self._selected_job

    def set_job(
        self,
        job: PrintJob | None,
        print_after_select=False,
        pos=None,
        tags=None,
        user=None,
        force=False,
        *args,
        **kwargs,
    ):
        if self._connection is None or not self._connection.is_ready():
            self._logger.info("Cannot load job: printer not connected or currently busy")
            return

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.set_job"}

        if job is None:
            self._force_after_select = False
            super().set_job(None, tags=tags, user=user)
            self._connection.set_job(None, tags=tags, user=user)
            self._update_progress_data()
            return

        # canonicalize
        job.path = self._file_manager.path_in_storage(job.storage, job.path)
        if self._file_manager.capabilities(job.storage).path_on_disk:
            job.path_on_disk = self._file_manager.path_on_disk(job.storage, job.path)

        if not self._connection.supports_job(job):
            self._logger.info("Cannot load job: printer doesn't support it")
            return

        job.validation = self._validate_job(job)
        if (
            print_after_select
            and not force
            and job.validation is not None
            and job.validation.state == "incomplete"
        ):
            raise IncompleteGcodeFileError(INCOMPLETE_GCODE_FILE_MESSAGE)

        try:
            recovery_data = self._file_manager.get_recovery_data()
            if recovery_data:
                # clean up recovery data if we just selected a different file
                actual_origin = recovery_data.get("origin", None)
                actual_path = recovery_data.get("path", None)

                if (
                    actual_origin is None
                    or actual_path is None
                    or actual_origin != job.storage
                    or actual_path != job.path
                ):
                    self._file_manager.delete_recovery_data()
        except Exception:
            # anything goes wrong with the recovery data, we ignore it
            self._logger.exception(
                "Something was wrong with processing the recovery data"
            )

        self._print_after_select = print_after_select
        self._pos_after_select = pos
        self._force_after_select = force

        super().set_job(
            job, print_after_select=print_after_select, pos=pos, tags=tags, user=user
        )
        self._connection.set_job(
            job, print_after_select=print_after_select, pos=pos, tags=tags, user=user
        )

        self._update_progress_data()

    def get_file_position(self):
        if self._connection is None:
            return None

        with self._selected_job_mutex:
            if self._selected_job is None:
                return None

        job_progress = self._connection.job_progress
        if job_progress is None:
            return None

        return job_progress.pos

    def get_markings(self):
        return self._markings

    def start_print(
        self,
        pos=None,
        user=None,
        tags=None,
        params: dict | None = None,
        resume_line: int | None = None,
        preamble: list[str] | None = None,
        force: bool = False,
        *args,
        **kwargs,
    ):
        """
        Starts the currently loaded print job.
        Only starts if the printer is connected and operational, not currently printing and a printjob is loaded

        ``resume_line`` and ``preamble`` are used for resuming a job from a
        specific g-code line. Connectors that don't support this will refuse.
        """
        if (
            self._connection is None
            or not self._connection.is_operational()
            or self._connection.is_printing()
        ):
            return

        with self._selected_job_mutex:
            if self._selected_job is None:
                return
            incomplete = (
                self._selected_job.validation is not None
                and self._selected_job.validation.state == "incomplete"
            )

        # a restart from pause and a resume from a line continue a job that was
        # already accepted, so the check does not apply to them
        if (
            incomplete
            and not force
            and resume_line is None
            and not self._connection.is_paused()
        ):
            raise IncompleteGcodeFileError(INCOMPLETE_GCODE_FILE_MESSAGE)

        if resume_line is not None or preamble is not None:
            if not getattr(self._connection, "supports_resume_from_line", False):
                raise ResumeUnsafeError(
                    "The connected printer does not support resuming from a g-code line"
                )

        if (
            resume_line is None
            and preamble is None
            and settings().getBoolean(["scripts", "failOnBrokenBeforePrintStarted"])
        ):
            # The script runs after PRINT_STARTED has fired, so a broken one would
            # otherwise abort a print that is already under way. The sample context
            # validates the template statically; an unset script is valid.
            validation = settings().validateScript("gcode", "beforePrintStarted")
            if not validation["valid"]:
                raise ScriptRenderError(
                    "gcode",
                    "beforePrintStarted",
                    validation["error"],
                    line=validation["line"],
                )

        self._lastProgressReport = None
        self._update_progress_data()

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.start_print"}

        if resume_line is not None or preamble is not None:
            self._connection.start_print(
                pos=pos,
                user=user,
                tags=tags,
                params=params,
                resume_line=resume_line,
                preamble=preamble,
            )
        else:
            self._connection.start_print(pos=pos, user=user, tags=tags, params=params)

        self._last_resume_state = None
        self._file_manager.delete_recovery_data()

    def pause_print(
        self, user=None, tags=None, params: dict | None = None, *args, **kwargs
    ):
        """
        Pause the current printjob.
        """
        if self._connection is None:
            return

        if self._connection.is_paused():
            return

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.pause_print"}

        self._connection.pause_print(user=user, tags=tags, params=params)

    def resume_print(
        self, user=None, tags=None, params: dict | None = None, *args, **kwargs
    ):
        if self._connection is None:
            return

        if not self._connection.is_paused():
            return

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.resume_print"}

        self._connection.resume_print(user=user, tags=tags, params=params)

    def cancel_print(
        self, user=None, tags=None, params: dict | None = None, *args, **kwargs
    ):
        if self._connection is None:
            return

        if tags is None:
            tags = set()
        tags |= {"trigger:printer.cancel_print"}

        self._connection.cancel_print(user=user, tags=tags, params=params)

    def get_resume_info(self, line=None):
        """
        Return information about the last interrupted job and a reviewable
        preamble to resume it from a g-code line.

        Returns a dict with ``available`` and ``blockers``/``warnings``. This
        never changes any printer state.
        """

        info, _job, _scan = self._resume_context(line=line)
        return info

    def resume_print_from_line(self, line=None, preamble=None, user=None, tags=None):
        """
        Resume the last interrupted job from ``line`` (or the recorded line).

        The preamble is sent before the job continues streaming from the
        requested line. When ``preamble`` is ``None`` the generated preamble is
        used.
        """

        info, job, _scan = self._resume_context(line=line)
        if not info["available"]:
            raise ResumeUnsafeError("; ".join(info["blockers"]))
        if job is None:
            raise ResumeUnsafeError("The job to resume is no longer available")

        if preamble is not None:
            lines = sanitize_preamble(preamble)
        else:
            lines = sanitize_preamble(info["preamble"])

        if not lines:
            raise ResumeUnsafeError("The resume preamble is empty")

        if tags is None:
            tags = set()
        tags |= {"source:resume", "trigger:printer.resume_print_from_line"}

        if self._connection is None:
            raise ResumeUnsafeError("The printer is not connected")

        current_job = self._connection.current_job
        if (
            current_job is None
            or current_job.storage != job.storage
            or current_job.path != job.path
        ):
            self.set_job(job, user=user)
            current_job = self._connection.current_job

        if (
            current_job is None
            or current_job.storage != job.storage
            or current_job.path != job.path
        ):
            raise ResumeUnsafeError("Could not select the job to resume")

        self.start_print(
            pos=info["pos"],
            resume_line=info["line"],
            preamble=lines,
            user=user,
            tags=tags,
        )

        return {
            "line": info["line"],
            "pos": info["pos"],
            "preamble": lines,
        }

    def _live_resume_state(self):
        if self._connection is None:
            return None

        try:
            return self._connection.get_resume_state()
        except Exception:
            self._logger.exception("Error while querying the resume state")
            return None

    def _resume_context(self, line=None):
        try:
            data = self._file_manager.get_recovery_data()
        except Exception:
            self._logger.exception("Error while reading the resume information")
            data = None

        if not data:
            return (
                {
                    "available": False,
                    "blockers": ["No resume information is available"],
                    "warnings": [],
                    "reason": None,
                    "date": None,
                    "job": None,
                    "line": None,
                    "pos": None,
                    "layer": None,
                    "layerZ": None,
                    "position": {"x": None, "y": None, "z": None, "e": None},
                    "positionValid": False,
                    "livePosition": None,
                    "homedAxes": [],
                    "extrusionMode": None,
                    "activeTool": None,
                    "fanSpeed": None,
                    "feedrateFactor": None,
                    "flowrateFactor": None,
                    "temperatures": {},
                    "temperatureOffsets": {},
                    "preamble": [],
                },
                None,
                None,
            )

        resume = data.get("resume") or {}
        storage = data.get("origin")
        path = data.get("path")
        pos = resume.get("pos", data.get("pos"))
        stored_line = resume.get("line")

        blockers = []
        warnings = []

        job = None
        try:
            job = self._file_manager.create_job(
                storage, path, owner=(resume.get("job") or {}).get("owner")
            )
        except Exception:
            job_data = resume.get("job") or {}
            if storage and path:
                job = PrintJob(
                    storage=storage,
                    path=path,
                    display=job_data.get("display") or path,
                    size=job_data.get("size") or 0,
                    owner=job_data.get("owner"),
                )

        if not storage or not path:
            blockers.append("The resume information does not reference a file")

        if job is None:
            blockers.append("The job of the resume information is no longer available")

        path_on_disk = None
        if storage and path:
            try:
                if self._file_manager.capabilities(storage).path_on_disk:
                    path_on_disk = self._file_manager.path_on_disk(storage, path)
            except Exception:
                blockers.append("The file storage of the job is no longer available")

        if storage and path and path_on_disk is None:
            blockers.append("Only files in local storage can be resumed")

        stored_size = resume.get("fileSize")
        stored_mtime = resume.get("fileMtime")
        actual_mtime = None
        actual_size = None
        if path_on_disk and os.path.isfile(path_on_disk):
            try:
                stat = os.stat(path_on_disk)
                actual_size = stat.st_size
                actual_mtime = stat.st_mtime
            except Exception:
                pass

        scan = None
        if path_on_disk and os.path.isfile(path_on_disk):
            scan_key = (
                path_on_disk,
                actual_size,
                actual_mtime,
                line,
                pos,
                stored_line,
            )
            if scan_key in self._resume_scan_cache:
                scan = self._resume_scan_cache[scan_key]
            else:
                try:
                    if line is not None:
                        scan = scan_gcode(path_on_disk, line=line)
                    elif pos is not None:
                        scan = scan_gcode(path_on_disk, offset=pos)
                    elif stored_line is not None:
                        scan = scan_gcode(path_on_disk, line=stored_line)
                    else:
                        blockers.append(
                            "The resume information does not contain a line or position"
                        )
                except ResumeError as exc:
                    blockers.append(str(exc))
                except Exception:
                    self._logger.exception("Error while scanning the g-code file")
                    blockers.append("The g-code file could not be scanned")

                if scan is not None:
                    if len(self._resume_scan_cache) >= 8:
                        self._resume_scan_cache.clear()
                    self._resume_scan_cache[scan_key] = scan
        elif path_on_disk:
            blockers.append("The file is no longer available")

        if stored_size is not None and actual_size is not None:
            if stored_size != actual_size:
                blockers.append(
                    "The file has changed since the print job was interrupted"
                )
        if stored_mtime is not None and actual_mtime is not None:
            if abs(stored_mtime - actual_mtime) > 1:
                blockers.append(
                    "The file has changed since the print job was interrupted"
                )

        if stored_size is not None and actual_size is not None:
            if stored_size != actual_size:
                blockers.append(
                    "The file has changed since the print job was interrupted"
                )
        if stored_mtime is not None and actual_mtime is not None:
            if abs(stored_mtime - actual_mtime) > 1:
                blockers.append(
                    "The file has changed since the print job was interrupted"
                )

        live = self._live_resume_state()

        if self._connection is None or not self._connection.is_operational():
            blockers.append("The printer is not connected or not operational")
        elif self._connection.is_printing() or self._connection.is_paused():
            blockers.append("The printer is currently printing or paused")
        elif not getattr(self._connection, "supports_resume_from_line", False):
            blockers.append(
                "The connected printer does not support resuming from a g-code line"
            )

        homed_axes = []
        if live:
            homed_axes = list(live.get("homedAxes") or [])
        if live is not None and not {"x", "y", "z"}.issubset(
            {axis.lower() for axis in homed_axes}
        ):
            blockers.append("The printer is not homed. Home all axes before resuming.")

        position = {"x": None, "y": None, "z": None, "e": None}
        if scan is not None:
            position = scan.position
        live_position = (live or {}).get("position") or {}
        if live and live.get("positionValid"):
            for axis in ("x", "y", "z"):
                if position[axis] is None:
                    position[axis] = live_position.get(axis)

        if not all(position[axis] is not None for axis in ("x", "y", "z")):
            blockers.append(
                "The machine position is unknown, refusing to resume from a g-code line"
            )

        extrusion_mode = None
        if scan is not None:
            extrusion_mode = scan.extrusion_mode
            if scan.absolute_extrusion and scan.e is None:
                blockers.append(
                    "The extruder position is unknown while the file uses "
                    "absolute extrusion, refusing to resume"
                )

        temperatures = copy.deepcopy(resume.get("temperatures") or {})
        if not temperatures and scan is not None:
            temperatures = effective_temperatures(
                scan.temperatures, (live or {}).get("temperatureOffsets")
            )

        temperature_offsets = (live or {}).get("temperatureOffsets") or {}
        if (
            not temperature_offsets
            and (resume.get("temperatureOffsets") or {})
            and any((resume.get("temperatureOffsets") or {}).values())
        ):
            warnings.append(
                "Temperature offsets from the interrupted session are no longer "
                "active; resumed g-code will not have them applied"
            )

        fan_speed = resume.get("fanSpeed")
        if fan_speed is None and scan is not None:
            fan_speed = scan.fan_speed
        feedrate_factor = resume.get("feedrateFactor")
        if feedrate_factor is None and scan is not None:
            feedrate_factor = scan.feedrate_factor
        flowrate_factor = resume.get("flowrateFactor")
        if flowrate_factor is None and scan is not None:
            flowrate_factor = scan.flowrate_factor
        active_tool = scan.tool if scan is not None else resume.get("activeTool")

        if scan is not None and scan.layer is None:
            warnings.append(
                "Could not determine the layer from the g-code; only the line "
                "number and position are available"
            )

        max_z = None
        try:
            max_z = self._printer_profile_manager.get_current_or_default()["volume"][
                "height"
            ]
        except Exception:
            pass
        if (
            scan is not None
            and max_z
            and scan.physical_z is not None
            and scan.physical_z > max_z
        ):
            warnings.append(
                "The recorded Z position is above the configured build volume"
            )

        preamble = []
        if not blockers and scan is not None:
            preamble_state = copy.copy(scan)
            preamble_state.x = preamble_state.physical_x = position["x"]
            preamble_state.y = preamble_state.physical_y = position["y"]
            preamble_state.z = preamble_state.physical_z = position["z"]
            preamble_state.e = scan.e
            try:
                preamble = generate_preamble(
                    preamble_state,
                    homed_axes=homed_axes,
                    active_tool=active_tool,
                    temperatures=temperatures,
                    fan_speed=fan_speed,
                    feedrate_factor=feedrate_factor,
                    flowrate_factor=flowrate_factor,
                    max_z=max_z,
                )
            except ResumeError as exc:
                blockers.append(str(exc))

        info = {
            "available": not blockers,
            "blockers": blockers,
            "warnings": warnings,
            "reason": resume.get("reason"),
            "date": data.get("date"),
            "job": job.model_dump(mode="json", exclude={"path_on_disk"})
            if job is not None
            else None,
            "line": scan.line if scan is not None else stored_line,
            "pos": scan.pos if scan is not None else pos,
            "layer": scan.layer if scan is not None else resume.get("layer"),
            "layerZ": scan.layer_z if scan is not None else resume.get("layerZ"),
            "position": position,
            "positionValid": bool(live and live.get("positionValid")),
            "livePosition": live_position if live else None,
            "homedAxes": homed_axes,
            "extrusionMode": extrusion_mode,
            "activeTool": active_tool,
            "fanSpeed": fan_speed,
            "feedrateFactor": feedrate_factor,
            "flowrateFactor": flowrate_factor,
            "temperatures": temperatures,
            "temperatureOffsets": temperature_offsets,
            "preamble": preamble,
        }
        return info, job, scan

    def get_state_string(self, state=None, *args, **kwargs):
        if state is None:
            state = self._state
        if self._connection is not None:
            return self._connection.get_state_string(
                state=state
            )  # get the connector's custom state string
        return state.value

    def get_state_id(self, state=None, *args, **kwargs):
        if state is None:
            state = self._state
        return state.name

    def get_error(self):
        if self._connection is not None:
            self._last_error = self._connection.get_error()
        return self._last_error

    def get_current_data(self, *args, **kwargs):
        return util.thaw_frozendict(self._stateMonitor.get_current_data())

    def set_sensors(self, sensors, *args, **kwargs):
        with self._sensors_lock:
            self._sensors.set_many(sensors)
            self._stateMonitor.set_sensors(self._sensors.snapshot(self._dict))
        return True

    def remove_sensor(self, sensor_id, *args, **kwargs):
        with self._sensors_lock:
            removed = self._sensors.remove(sensor_id)
            if removed:
                self._stateMonitor.set_sensors(self._sensors.snapshot(self._dict))
        return removed

    def clear_sensors(self, *args, **kwargs):
        with self._sensors_lock:
            self._sensors.clear()
            self._stateMonitor.set_sensors(self._sensors.snapshot(self._dict))
        return True

    def get_sensors(self, *args, **kwargs):
        return self._sensors.snapshot()

    def get_current_job(self, *args, **kwargs):
        currentData = self._stateMonitor.get_current_data()
        return util.thaw_frozendict(currentData["job"])

    def get_current_temperatures(self, *args, **kwargs):
        if self._connection is None:
            offsets = {}
        elif not self._connection.current_printer_capabilities.temperature_offsets:
            offsets = {}
        else:
            offsets = self._connection.temperature_offsets

        last = self._temps.last
        if last is None:
            return {}

        return {
            key: {
                "actual": value["actual"],
                "target": value["target"],
                "offset": offsets[key] if offsets.get(key) is not None else 0,
            }
            for key, value in last.items()
            if key not in ("time", "fanSpeed")
        }

    def get_temperature_history(self, *args, **kwargs):
        return list(self._temps)

    def is_closed_or_error(self, *args, **kwargs):
        return self._connection is None or self._connection.is_closed_or_error()

    def is_operational(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_operational()

    def is_printing(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_printing()

    def is_cancelling(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_cancelling()

    def is_pausing(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_pausing()

    def is_paused(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_paused()

    def is_resuming(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_resuming()

    def is_finishing(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_finishing()

    def is_error(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_error()

    def is_ready(self, *args, **kwargs):
        return self._connection is not None and self._connection.is_ready()

    def log_lines(self, *lines, **kwargs):
        for line in lines:
            self._add_log(line)

    # ~~ printer storage

    def mount_storage(self, *args, **kwargs):
        if (
            not self._connection
            or not isinstance(self._connection, PrinterFilesMixin)
            or self.is_storage_mounted()
        ):
            return

        tags = kwargs.get("tags", set()) | {"trigger:printer.mount_storage"}

        self._connection.mount_printer_files(tags=tags)

    def unmount_storage(self, *args, **kwargs):
        if not self.is_storage_mounted():
            return

        tags = kwargs.get("tags", set()) | {"trigger:printer.unmount_storage"}

        cast(PrinterFilesMixin, self._connection).unmount_printer_files(tags=tags)

    # ~~ deprecated printer storage stuff, now to be done through dedicated PrinterStorage

    def is_storage_mounted(self, *args, **kwargs):
        if (
            not settings().getBoolean(["feature", "sdSupport"])
            or self._connection is None
            or not isinstance(self._connection, PrinterFilesMixin)
        ):
            return False

        return self._connection.printer_files_mounted

    @util.deprecated(
        message="get_sd_files has been deprecated and will be removed in a future version. Please use the PrinterStorage instead.",
        includedoc="Functionality moved to :class:`~octoprint.filemanager.storage.printer.PrinterStorage`",
        since="2.0.0",
    )
    def get_sd_files(self, *args, **kwargs):
        if not self.is_storage_mounted():
            return []

        refresh = kwargs.get("refresh", False)

        return [
            {"name": x.path, "size": x.size, "display": x.display, "date": x.date}
            for x in cast(PrinterFilesMixin, self._connection).get_printer_files(
                refresh=refresh
            )
        ]

    @util.deprecated(
        message="add_sd_file has been deprecated and will be removed in a future version. Please use the PrinterStorage instead.",
        includedoc="Functionality moved to :class:`~octoprint.filemanager.storage.printer.PrinterStorage`",
        since="2.0.0",
    )
    def add_sd_file(
        self, filename, path, on_success=None, on_failure=None, *args, **kwargs
    ):
        if not self.is_storage_mounted() or not self._connection.is_ready():
            self._logger.error("No connection to printer or printer is busy")
            return

        connection = cast(PrinterFilesMixin, self._connection)
        if not connection.current_storage_capabilities.write_file:
            return

        self._streamingFinishedCallback = on_success
        self._streamingFailedCallback = on_failure

        def sd_upload_started(local_filename, remote_filename):
            eventManager().fire(
                Events.TRANSFER_STARTED,
                {"local": local_filename, "remote": remote_filename},
            )

        def sd_upload_succeeded(local_filename, remote_filename, elapsed):
            payload = {
                "local": local_filename,
                "remote": remote_filename,
                "time": elapsed,
            }
            eventManager().fire(Events.TRANSFER_DONE, payload)
            if callable(self._streamingFinishedCallback):
                self._streamingFinishedCallback(
                    remote_filename, remote_filename, FileDestinations.PRINTER
                )

        def sd_upload_failed(local_filename, remote_filename, elapsed):
            payload = {
                "local": local_filename,
                "remote": remote_filename,
                "time": elapsed,
            }
            eventManager().fire(Events.TRANSFER_FAILED, payload)
            if callable(self._streamingFailedCallback):
                self._streamingFailedCallback(
                    remote_filename, remote_filename, FileDestinations.PRINTER
                )

        for name, hook in self.sd_card_upload_hooks.items():
            # first sd card upload plugin that feels responsible gets the job
            try:
                result = hook(
                    self,
                    filename,
                    path,
                    sd_upload_started,
                    sd_upload_succeeded,
                    sd_upload_failed,
                    *args,
                    **kwargs,
                )
                if result is not None:
                    return result
            except Exception:
                self._logger.exception(
                    "There was an error running the sd upload "
                    "hook provided by plugin {}".format(name),
                    extra={"plugin": name},
                )

        else:
            # no plugin feels responsible, use the default implementation
            local = self._file_manager.path_on_disk(FileDestinations.LOCAL, filename)
            remote = connection.upload_printer_file(local, path)
            return remote

    @util.deprecated(
        message="delete_sd_file has been deprecated and will be removed in a future version. Please use the PrinterStorage instead.",
        includedoc="Functionality moved to :class:`~octoprint.filemanager.storage.printer.PrinterStorage`",
        since="2.0.0",
    )
    def delete_sd_file(self, filename, *args, **kwargs):
        if not self.is_storage_mounted():
            return

        cast(PrinterFilesMixin, self._connection).delete_printer_file("/" + filename)

    @util.deprecated(
        message="refresh_sd_files has been deprecated and will be removed in a future version. Please use the PrinterStorage instead.",
        includedoc="Functionality moved to :class:`~octoprint.filemanager.storage.printer.PrinterStorage`",
        since="2.0.0",
    )
    def refresh_sd_files(self, blocking=False, *args, **kwargs):
        if not self.is_storage_mounted():
            return

        timeout = kwargs.get("timeout", 10)

        cast(PrinterFilesMixin, self._connection).refresh_printer_files(
            blocking=blocking, timeout=timeout
        )

    # ~~ ConnectedPrinterListenerMixin

    def on_printer_state_changed(
        self,
        state: ConnectedPrinterState,
        state_str: str | None = None,
        error_str: str | None = None,
    ):
        old_state = self._state

        # keep resume information when a print is interrupted by an error or a
        # connection loss; a successful finish must not overwrite it
        was_printing = old_state in PRINTING_STATES or old_state == (
            ConnectedPrinterState.PAUSED
        )
        if was_printing and state in {
            ConnectedPrinterState.ERROR,
            ConnectedPrinterState.CLOSED_WITH_ERROR,
        }:
            self._capture_resume_state("error", persist=True)
        elif was_printing and state == ConnectedPrinterState.CLOSED:
            self._capture_resume_state("disconnected", persist=True)

        if old_state in PRINTING_STATES:
            if state not in PRINTING_STATES:
                # formerly printing, now no longer printing, restart analysis queue
                try:
                    self._analysis_queue.resume()  # printing done, put those cpu cycles to good use
                except Exception:
                    self._logger.exception("Error while resuming the analysis queue")

            if state in {
                ConnectedPrinterState.CLOSED,
                ConnectedPrinterState.ERROR,
                ConnectedPrinterState.CLOSED_WITH_ERROR,
            }:
                # if we were in any print-related state and went into an error state, mark the print as failed
                with self._selected_job_mutex:
                    if self._selected_job is not None:
                        payload = self._payload_for_print_job_event()
                        if payload:
                            job_progress = (
                                self._connection.job_progress
                                if self._connection
                                else None
                            )
                            error_info = (
                                self._connection.error_info if self._connection else None
                            )

                            payload["reason"] = "error"
                            payload["error"] = (
                                error_info.error if error_info else "unknown"
                            )
                            payload["time"] = job_progress.elapsed if job_progress else 0
                            payload["progress"] = (
                                job_progress.progress if job_progress else 0
                            )

                            def finalize(pl):
                                self._file_manager.log_print(
                                    pl["origin"],
                                    pl["path"],
                                    time.time(),
                                    pl["time"],
                                    False,
                                    self._printer_profile_manager.get_current_or_default()[
                                        "id"
                                    ],
                                )
                                eventManager().fire(Events.PRINT_FAILED, pl)

                            thread = threading.Thread(target=finalize, args=(payload,))
                            thread.daemon = True
                            thread.start()

        elif state in PRINTING_STATES:
            # else we went from a non-printing to a printing state and need to pause the analysis queue
            if settings().get(["gcodeAnalysis", "runAt"]) == "idle":
                try:
                    self._analysis_queue.pause()  # only analyse files while idle
                except Exception:
                    self._logger.exception("Error while pausing the analysis queue")

        ### other checks

        if state == ConnectedPrinterState.PRINTING and state != old_state:
            # we are printing now but weren't before
            eventManager().fire(
                Events.CHART_MARKED,
                {"type": "printing", "label": "Printing"},
            )

        elif (
            state == ConnectedPrinterState.CLOSED
            or state == ConnectedPrinterState.CLOSED_WITH_ERROR
        ):
            connector = self._last_connected_connector

            # we closed the connection
            if self._connection is not None:
                connector = self._connection.connector
                self._connection = None

            self._fan_speed = None

            self.on_printer_job_changed(None)

            self._update_progress_data()
            self._set_offsets(None)
            self._add_temperature_data()
            self._printer_profile_manager.deselect()

            payload = {"connector": connector}
            eventManager().fire(Events.DISCONNECTED, payload=payload)

        self._set_state(state, state_string=state_str, error_string=error_str)

        if state == ConnectedPrinterState.OPERATIONAL and state != old_state:
            if not self._auto_profile_evaluated:
                self._auto_profile_evaluated = True
                identifier = None
                if self._connection is not None:
                    try:
                        identifier = self._normalize_connector_identifier(
                            self._connection.printer_identifier
                        )
                    except Exception:
                        self._logger.exception(
                            "Error while reading the printer identifier from the connector"
                        )
                if identifier is not None:
                    connector = (
                        self._connection.connector
                        if self._connection is not None and self._connection.connector
                        else self._last_connected_connector
                    )
                    self._select_profile_for_printer_identifier(
                        identifier, connector=connector
                    )
            self._apply_profile_temperature_offsets()

    def _is_print_active_for_profile_switch(self):
        state = self._state
        if state in PRINTING_STATES or state == ConnectedPrinterState.PAUSED:
            return True
        if self._connection is not None:
            connection_state = getattr(self._connection, "state", None)
            if (
                connection_state in PRINTING_STATES
                or connection_state == ConnectedPrinterState.PAUSED
            ):
                return True
        return False

    def _normalize_connector_identifier(self, identifier):
        if identifier is None:
            return None
        if not isinstance(identifier, str):
            self._logger.warning(
                "Ignoring invalid printer identifier reported by connector: %r",
                identifier,
            )
            return None
        identifier = identifier.strip()
        return identifier or None

    def _select_profile_for_printer_identifier(self, identifier, connector=None):
        """
        Selects the printer profile configured for a connected printer identifier.

        Leaves the selected profile untouched when the identifier is unknown or
        the matching profile opted out of automatic selection, and never changes
        the profile while a print is active. Every evaluated outcome is logged and
        published as ``PrinterProfileAutoSelection`` for the UI and plugins.
        """
        identifier = self._normalize_connector_identifier(identifier)
        if identifier is None:
            return None

        manager = self._printer_profile_manager
        current = manager.get_current_or_default()
        current_id = current.get("id") if isinstance(current, dict) else None

        match = manager.find_for_printer_identifier(identifier)
        if match is None:
            disabled = manager.find_for_printer_identifier(
                identifier, include_disabled=True
            )
            reason = (
                "automatic_selection_disabled"
                if disabled is not None
                else "unknown_identifier"
            )
            payload = {
                "status": "fallback",
                "reason": reason,
                "identifier": identifier,
                "profile": current_id,
                "matchedProfile": disabled.get("id") if disabled else None,
                "connector": connector,
            }
            self._logger.info(
                "No profile eligible for automatic selection for printer identifier %s, keeping profile %s (%s)",
                identifier,
                current_id,
                reason,
            )
            eventManager().fire(Events.PRINTER_PROFILE_AUTO_SELECTION, payload)
            return None

        if self._is_print_active_for_profile_switch():
            payload = {
                "status": "blocked",
                "reason": "active_print",
                "identifier": identifier,
                "profile": current_id,
                "matchedProfile": match.get("id"),
                "connector": connector,
            }
            self._logger.warning(
                "Not switching to printer profile %s for printer identifier %s because a print is active; keeping profile %s",
                match.get("id"),
                identifier,
                current_id,
            )
            eventManager().fire(Events.PRINTER_PROFILE_AUTO_SELECTION, payload)
            return None

        manager.select(match["id"])
        selected = manager.get_current_or_default()
        selected_id = selected.get("id") if isinstance(selected, dict) else None
        if self._connection is not None:
            try:
                self._connection.set_printer_profile(selected)
            except Exception:
                self._logger.exception(
                    "Error while updating the connector with the automatically selected printer profile"
                )

        payload = {
            "status": "selected",
            "reason": "matched",
            "identifier": identifier,
            "profile": selected_id,
            "matchedProfile": match.get("id"),
            "connector": connector,
        }
        self._logger.info(
            "Selected printer profile %s automatically for printer identifier %s",
            selected_id,
            identifier,
        )
        eventManager().fire(Events.PRINTER_PROFILE_AUTO_SELECTION, payload)
        return match["id"]

    def _apply_profile_temperature_offsets(self):
        """
        Applies temperature offsets configured on the current printer profile.

        Only called when a connection becomes operational, and only if the
        connected printer supports temperature offsets. Profiles without
        offsets are left untouched.
        """
        if self._connection is None:
            return
        if not self._connection.current_printer_capabilities.temperature_offsets:
            return

        profile = self._printer_profile_manager.get_current_or_default()
        offsets = {
            key: value
            for key, value in profile_temperature_settings(profile)["offsets"].items()
            if value is not None
        }
        if not offsets:
            return

        try:
            self.set_temperature_offset(offsets)
        except Exception:
            self._logger.exception(
                "Error while applying the temperature offsets from the current printer profile"
            )

    def on_printer_job_changed(self, job, user=None, data=None):
        self._last_resume_state = None
        if job is not None:
            if job.validation is None:
                job.validation = self._validate_job(job)

            payload = self._payload_for_print_job_event(
                job=job,
                action_user=user,
            )
            eventManager().fire(Events.FILE_SELECTED, payload)
            self._logger_job.info(
                "Print job selected - origin: {}, path: {}, owner: {}, user: {}".format(
                    payload.get("origin"),
                    payload.get("path"),
                    payload.get("owner"),
                    payload.get("user"),
                )
            )
        else:
            with self._selected_job_mutex:
                if self._selected_job is not None:
                    eventManager().fire(Events.FILE_DESELECTED)
                    self._logger_job.info(
                        "Print job deselected - user: {}".format(user if user else "n/a")
                    )

        self._set_job_data(
            job,
            user=user,
            data=data,
        )
        self._stateMonitor.set_state(self._state_dict())

        self._create_estimator()

        if self._print_after_select:
            self._print_after_select = False
            force = self._force_after_select
            self._force_after_select = False
            try:
                self.start_print(pos=self._pos_after_select, user=user, force=force)
            except IncompleteGcodeFileError:
                self._logger_job.warning(
                    "Not starting the selected job: the file appears to be incomplete "
                    "and the start was not forced"
                )

    def on_printer_job_started(self, suppress_script=False, user=None):
        self._update_job_user(
            user
        )  # the final job owner should always be whoever _started_ the job
        self._stateMonitor.trigger_progress_update()
        payload = self._payload_for_print_job_event(action_user=user)
        if payload:
            eventManager().fire(Events.PRINT_STARTED, payload)
            eventManager().fire(
                Events.CHART_MARKED,
                {"type": "print", "label": "Start"},
            )
            self._logger_job.info(
                "Print job started - origin: {}, path: {}, owner: {}, user: {}".format(
                    payload.get("origin"),
                    payload.get("path"),
                    payload.get("owner"),
                    payload.get("user"),
                )
            )

            if not suppress_script:
                self.script(
                    "beforePrintStarted",
                    context={"event": payload},
                    part_of_job=True,
                    must_be_set=False,
                )

    def on_printer_job_paused(self, suppress_script=False, user=None):
        job_progress = self._connection.job_progress if self._connection else None

        if job_progress:
            fileposition = job_progress.pos
            progress = job_progress.progress
        else:
            fileposition = None
            progress = None

        payload = self._payload_for_print_job_event(
            position=self._connection.pause_position if self._connection else None,
            fileposition=fileposition,
            progress=progress,
            action_user=user,
        )
        if payload:
            eventManager().fire(Events.PRINT_PAUSED, payload)
            self._logger_job.info(
                "Print job paused - origin: {}, path: {}, owner: {}, user: {}, fileposition: {}, position: {}".format(
                    payload.get("origin"),
                    payload.get("path"),
                    payload.get("owner"),
                    payload.get("user"),
                    payload.get("fileposition"),
                    payload.get("position"),
                )
            )
            eventManager().fire(
                Events.CHART_MARKED,
                {"type": "pause", "label": "Pause"},
            )
            if not suppress_script:
                self.script(
                    "afterPrintPaused",
                    context={"event": payload},
                    part_of_job=True,
                    must_be_set=False,
                )

    def on_printer_job_resumed(self, suppress_script=False, user=None):
        payload = self._payload_for_print_job_event(action_user=user)
        if payload:
            eventManager().fire(Events.PRINT_RESUMED, payload)
            eventManager().fire(
                Events.CHART_MARKED,
                {"type": "resume", "label": "Resume"},
            )
            self._logger_job.info(
                "Print job resumed - origin: {}, path: {}, owner: {}, user: {}".format(
                    payload.get("origin"),
                    payload.get("path"),
                    payload.get("owner"),
                    payload.get("user"),
                )
            )

            if not suppress_script:
                self.script(
                    "beforePrintResumed",
                    context={"event": payload},
                    part_of_job=True,
                    must_be_set=False,
                )

    def on_printer_job_progress(self):
        self._capture_resume_state("progress", persist=False)
        self._stateMonitor.trigger_progress_update()

    def on_printer_job_done(self, suppress_script=False):
        self._last_resume_state = None
        self._file_manager.delete_recovery_data()

        payload = self._payload_for_print_job_event()
        if payload:
            job_progress = self._connection.job_progress if self._connection else None
            payload["time"] = job_progress.elapsed if job_progress else 0
            eventManager().fire(
                Events.CHART_MARKED,
                {"type": "done", "label": "Done"},
            )
            # completion is set by the core on job completion, not derived from the
            # file position or reported by the connector or a plugin
            self._update_progress_data(
                completion=1.0,
                filepos=payload["size"],
                printTime=payload["time"],
                printTimeLeft=0,
                source=None,
            )
            self._stateMonitor.set_state(self._state_dict())

            eventManager().fire(Events.PRINT_DONE, payload)
            self._logger_job.info(
                "Print job done - origin: {}, path: {}, owner: {}".format(
                    payload.get("origin"),
                    payload.get("path"),
                    payload.get("owner"),
                )
            )

            if not suppress_script:
                self.script(
                    "afterPrintDone",
                    context={"event": payload},
                    part_of_job=True,
                    must_be_set=False,
                )

            def log_print():
                self._file_manager.log_print(
                    payload["origin"],
                    payload["path"],
                    time.time(),
                    payload["time"],
                    True,
                    self._printer_profile_manager.get_current_or_default()["id"],
                )

            thread = threading.Thread(target=log_print)
            thread.daemon = True
            thread.start()

        else:
            self._update_progress_data()
            self._stateMonitor.set_state(self._state_dict())

    def on_printer_job_cancelled(self, suppress_script=False, user=None):
        self._capture_resume_state("cancelled", persist=True)
        self._update_progress_data()

        job_progress = self._connection.job_progress if self._connection else None

        if job_progress:
            fileposition = job_progress.pos
            progress = job_progress.progress
        else:
            fileposition = None
            progress = None

        payload = self._payload_for_print_job_event(
            position=self._connection.cancel_position if self._connection else None,
            fileposition=fileposition,
            progress=progress,
            action_user=user,
        )
        if payload:
            payload["time"] = job_progress.elapsed if job_progress else 0

            eventManager().fire(Events.PRINT_CANCELLED, payload)
            eventManager().fire(
                Events.CHART_MARKED,
                {"type": "cancel", "label": "Cancel"},
            )
            self._logger_job.info(
                "Print job cancelled - origin: {}, path: {}, owner: {}, user: {}, fileposition: {}, position: {}".format(
                    payload.get("origin"),
                    payload.get("path"),
                    payload.get("owner"),
                    payload.get("user"),
                    payload.get("fileposition"),
                    payload.get("position"),
                )
            )

            if not suppress_script:
                self.script(
                    "afterPrintCancelled",
                    context={"event": payload},
                    part_of_job=True,
                    must_be_set=False,
                )

            payload["reason"] = "cancelled"

            def finalize(pl):
                self._file_manager.log_print(
                    pl["origin"],
                    pl["path"],
                    time.time(),
                    pl["time"],
                    False,
                    self._printer_profile_manager.get_current_or_default()["id"],
                )
                eventManager().fire(Events.PRINT_FAILED, pl)

            thread = threading.Thread(target=finalize, args=(payload,))
            thread.daemon = True
            thread.start()

    def on_printer_position_changed(self, position, reason: str | None = None):
        if "z" in position:
            # track z changes (we know of)
            self._stateMonitor.set_current_z(position["z"])

        if "t" in position:
            # track tool changes (we know of)
            self._stateMonitor.set_current_t(position["t"])

        if all(axis in position for axis in ("x", "y", "z", "e", "t", "f")):
            # only send full position reports onwards
            payload = {"reason": reason}
            payload.update(position)
            eventManager().fire(Events.POSITION_UPDATE, payload)

    def on_printer_temperature_update(self, temperatures):
        self._add_temperature_data(temperatures)

    def on_printer_fan_speed_update(self, fan_speed: int | None):
        if not settings().getBoolean(["feature", "fanSpeed"]):
            return

        if fan_speed is None:
            cleaned = None
        else:
            try:
                cleaned = max(0, min(100, int(fan_speed)))
            except (TypeError, ValueError, OverflowError):
                self._logger.warning(f"Invalid fan speed value: {fan_speed!r}")
                return

        if cleaned == self._fan_speed:
            return

        self._fan_speed = cleaned
        self._stateMonitor.set_state(self._state_dict())

    def on_printer_controls_updated(self, controls: list[dict[str, Any]]):
        payload = {"connector": self._last_connected_connector}
        if self._connection and self._connection.connector:
            payload["connector"] = self._connection.connector
        eventManager().fire(Events.PRINTER_CONTROLS_CHANGED, payload=payload)

    def on_printer_logs(self, *lines):
        self.log_lines(*lines)

    def on_printer_disconnect(self):
        self.disconnect()

    def on_printer_record_recovery_position(self, job: PrintJob, pos: int):
        try:
            self._file_manager.save_recovery_data(job.storage, job.path, pos)
        except NoSuchStorage:
            pass
        except Exception:
            self._logger.exception("Error while trying to persist print recovery data")

    def _capture_resume_state(self, reason, persist=False):
        """
        Capture (and optionally persist) the current resume state.

        Called periodically while printing (``persist=False``) so a
        connection loss can still be resumed, and on cancel/error with
        ``persist=True`` to keep the information after the job ends.
        """

        with self._selected_job_mutex:
            job = self._selected_job
        if job is None:
            return

        state = self._live_resume_state()
        if state is None:
            state = self._last_resume_state
        if state is None:
            return

        state = dict(state)
        state["version"] = RESUME_STATE_VERSION
        state["reason"] = reason
        state["date"] = time.time()
        state["job"] = {
            "storage": job.storage,
            "path": job.path,
            "display": job.display,
            "size": job.size,
            "owner": job.owner,
        }

        try:
            if self._file_manager.capabilities(job.storage).path_on_disk:
                path_on_disk = self._file_manager.path_on_disk(job.storage, job.path)
                stat = os.stat(path_on_disk)
                state["fileSize"] = stat.st_size
                state["fileMtime"] = stat.st_mtime
        except Exception:
            pass

        self._last_resume_state = state

        if not persist:
            return

        pos = state.get("pos")
        if isinstance(pos, bool) or not isinstance(pos, int) or pos < 0:
            return

        try:
            self._file_manager.save_recovery_data(
                job.storage, job.path, pos, resume=state
            )
        except NoSuchStorage:
            pass
        except Exception:
            self._logger.exception("Error while trying to persist resume data")

    def on_printer_files_available(self, available):
        if available:
            storage = PrinterFileStorage(self._connection)
            self._file_manager.add_storage(FileDestinations.PRINTER, storage)
        else:
            self._file_manager.remove_storage(FileDestinations.PRINTER)

        self._stateMonitor.set_state(self._state_dict())

        eventManager().fire(Events.UPDATED_FILES, {"type": "printables"})

    def on_printer_files_refreshed(self, files):
        eventManager().fire(Events.UPDATED_FILES, {"type": "printables"})

    def on_printer_files_upload_start(self, job: UploadJob):
        eventManager().fire(
            Events.TRANSFER_STARTED,
            {
                "local": job.path,
                "remote": job.path,
            },  # TODO local is deprecated as of 2.0.0
        )

        self._sdStreaming = True

        self._set_job_data(job)
        self._update_progress_data(completion=0.0, filepos=0, printTime=0)
        self._stateMonitor.set_state(self._state_dict())

    def on_printer_files_upload_done(
        self, job: UploadJob, elapsed: float, failed: bool = False
    ):
        self._sdStreaming = False

        payload = {
            "local": job.path,
            "remote": job.path,
            "time": elapsed,
        }  # TODO local is deprecated as of 2.0.0, remove in 3.0.0

        if failed:
            eventManager().fire(Events.TRANSFER_FAILED, payload)
            if callable(self._streamingFailedCallback):
                self._streamingFailedCallback(
                    job.path, job.path, FileDestinations.PRINTER
                )
                self._streamingFailedCallback = self._streamingFinishedCallback = None
        else:
            eventManager().fire(Events.TRANSFER_DONE, payload)
            if callable(self._streamingFinishedCallback):
                self._streamingFinishedCallback(
                    job.path, job.path, FileDestinations.PRINTER
                )
                self._streamingFailedCallback = self._streamingFinishedCallback = None

        self._set_job_data(None)
        self._update_progress_data()
        self._stateMonitor.set_state(self._state_dict())

    def trigger_printjob_event(
        self,
        event,
        job: PrintJob | None = None,
        print_head_position: dict | None = None,
        job_position: dict | None = None,
        progress: float | None = None,
        user: str | None = None,
        payload: dict | None = None,
    ):
        kwargs = {
            "position": print_head_position,
            "fileposition": job_position,
            "progress": progress,
            "action_user": user,
        }

        event_payload = self._payload_for_print_job_event(job=job, **kwargs)
        if event_payload:
            if payload is not None:
                event_payload.update(**payload)
            eventManager().fire(event, event_payload)

        return event_payload

    # ~~ state monitoring

    def _set_offsets(self, offsets):
        self._stateMonitor.set_temp_offsets(offsets)

    def _set_state(self, state, state_string=None, error_string=None):
        self._state = state

        if state_string is None:
            state_string = self.get_state_string()
        if error_string is None:
            error_string = self.get_error()
        else:
            self._last_error = error_string

        self._stateMonitor.set_state(
            self._state_dict(state_string=state_string, error_string=error_string)
        )

        payload = {
            "state_id": self.get_state_id(),
            "state_string": state_string,
            "connector": self._last_connected_connector,
        }
        if self._connection and self._connection.connector:
            payload["connector"] = self._connection.connector
        eventManager().fire(Events.PRINTER_STATE_CHANGED, payload)

    def _add_log(self, log):
        try:
            show_timestamps = settings().getBoolean(["terminal", "showTimestamps"])
        except ValueError:
            # settings may not be initialized any more when a background
            # connector thread flushes its last log lines during shutdown
            show_timestamps = False
        if show_timestamps:
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log = f"{timestamp} {log}"
        self._log.append(log)
        self._stateMonitor.add_log(log)

    def _add_message(self, message):
        self._messages.append(message)
        self._stateMonitor.add_message(message)

    def _update_progress_data(
        self,
        completion=None,
        filepos=None,
        printTime=None,
        printTimeLeft=None,
        printTimeLeftOrigin=None,
        source=None,
    ):
        self._stateMonitor.set_progress(
            self._dict(
                completion=int(completion * 100) if completion is not None else None,
                filepos=filepos,
                printTime=int(printTime) if printTime is not None else None,
                printTimeLeft=int(printTimeLeft) if printTimeLeft is not None else None,
                printTimeLeftOrigin=printTimeLeftOrigin,
                source=source,
            )
        )

    @staticmethod
    def _connector_progress_source(job_progress):
        # Only an explicit "printer" report (e.g. M73 progress in the serial
        # connector) names printer-supplied progress. Connectors written before
        # JobProgress.source existed, and unknown values, are treated as
        # file-position based.
        if getattr(job_progress, "source", None) == "printer":
            return "printer"
        return "file"

    def _record_progress_hook_failure(self, name, kind):
        key = (name, kind)
        if key in self._progress_hook_logged:
            return False
        self._progress_hook_logged.add(key)
        return True

    @staticmethod
    def _parse_plugin_progress(result):
        if isinstance(result, bool) or not isinstance(result, (int, float)):
            return None
        try:
            value = float(result)
        except (OverflowError, ValueError, TypeError):
            return None
        if not math.isfinite(value):
            return None
        return max(0.0, min(100.0, value))

    def _resolve_plugin_progress(self, job, filepos, progress, elapsed, left_estimate):
        try:
            hooks = plugin_manager().get_hooks("octoprint.printer.progress") or {}
        except Exception:
            if self._record_progress_hook_failure("", "lookup"):
                self._logger.exception(
                    "Error while retrieving octoprint.printer.progress hooks"
                )
            return None

        for name, hook in hooks.items():
            try:
                result = hook(job, filepos, progress, elapsed, left_estimate)
            except Exception:
                if self._record_progress_hook_failure(name, "exception"):
                    self._logger.exception(
                        "Exception while calling octoprint.printer.progress hook of plugin %s",
                        name,
                        extra={"plugin": name},
                    )
                continue

            if result is None:
                continue

            percentage = self._parse_plugin_progress(result)
            if percentage is None:
                if self._record_progress_hook_failure(name, "invalid"):
                    self._logger.warning(
                        "Plugin %s returned invalid progress %r via "
                        "octoprint.printer.progress, ignoring it",
                        name,
                        result,
                        extra={"plugin": name},
                    )
                continue

            return percentage, f"plugin:{name}"

        return None

    def _update_progress_data_callback(self):
        printTimeLeftOrigin = None

        progress = None
        filepos = None
        printTime = None
        cleanedPrintTime = None
        printTimeLeft = None
        progress_source = None

        if self._connection is not None:
            job_progress = self._connection.job_progress
            if job_progress:
                progress = job_progress.progress
                filepos = job_progress.pos
                printTime = job_progress.elapsed
                cleanedPrintTime = job_progress.cleaned_elapsed
                printTimeLeft = job_progress.left_estimate
                progress_source = self._connector_progress_source(job_progress)

                plugin_progress = self._resolve_plugin_progress(
                    getattr(job_progress, "job", None),
                    filepos,
                    progress,
                    printTime,
                    printTimeLeft,
                )
                if plugin_progress is not None:
                    percentage, progress_source = plugin_progress
                    progress = percentage / 100.0

        if printTimeLeft is None:
            # no print time estimation from printer, let's do our own
            estimator = self._estimator
            if progress is not None:
                if progress == 0:
                    printTimeLeft = None
                    printTimeLeftOrigin = None
                elif progress == 1:
                    printTimeLeft = 0
                    printTimeLeftOrigin = None
                elif estimator is not None:
                    statisticalTotalPrintTime = None
                    statisticalTotalPrintTimeType = None
                    with self._selected_job_mutex:
                        if self._selected_job and self._selected_job.duration_estimate:
                            statisticalTotalPrintTime = (
                                self._selected_job.duration_estimate.estimate
                            )
                            statisticalTotalPrintTimeType = (
                                self._selected_job.duration_estimate.source
                            )

                    try:
                        printTimeLeft, printTimeLeftOrigin = estimator.estimate(
                            progress,
                            printTime,
                            cleanedPrintTime,
                            statisticalTotalPrintTime,
                            statisticalTotalPrintTimeType,
                        )
                        if printTimeLeft is not None:
                            printTimeLeft = int(printTimeLeft)
                    except Exception:
                        self._logger.exception(
                            f"Error while estimating print time via {estimator}"
                        )
        else:
            # we have an estimate from the printer/connector, let's trust that
            printTimeLeftOrigin = "printer"

        if progress is not None:
            try:
                progress_int = int(progress * 100)
            except Exception:
                self._logger.warning(f"Invalid progress value: {progress!r}")
                progress_int = None
            if progress_int is not None and self._lastProgressReport != progress_int:
                self._lastProgressReport = progress_int
                self._report_print_progress_to_plugins(progress_int)

        return self._dict(
            completion=progress * 100 if progress is not None else None,
            filepos=filepos,
            printTime=int(printTime) if printTime is not None else None,
            printTimeLeft=int(printTimeLeft) if printTimeLeft is not None else None,
            printTimeLeftOrigin=printTimeLeftOrigin,
            source=progress_source,
        )

    def _update_health_data_callback(self):
        NO_RESULT = self._dict(count=0, transmitted=0, ratio=0, critical=False)

        if self._connection is None:
            return NO_RESULT

        communication_health = self._connection.communication_health
        if communication_health is None:
            return NO_RESULT

        return self._dict(
            count=communication_health.errors,
            transmitted=communication_health.total,
            ratio=round(communication_health.ratio * 100),
            critical=communication_health.critical,
        )

    def _add_temperature_data(self, temperatures=None):
        data = {"time": int(time.time())}
        if self._fan_speed is not None and settings().getBoolean(["feature", "fanSpeed"]):
            data["fanSpeed"] = self._fan_speed
        if temperatures:
            for key, value in temperatures.items():
                if not isinstance(value, tuple) or not len(value) == 2:
                    continue
                data[key] = self._dict(actual=value[0], target=value[1])

        self._temps.append(data)
        self._stateMonitor.add_temperature(self._dict(**data))

    def _refresh_job_data(self):
        self._set_job_data(self._selected_job)

    def _validate_job(self, job: PrintJob) -> JobValidation | None:
        """
        Checks the tail of ``job`` for a configured end-of-file marker or a slicer
        footer. Trailing comments do not count towards the tail window.

        Returns ``None`` when the check is disabled, ``unverifiable`` when the
        tail cannot be read (so the result never blocks a print), and otherwise
        ``ok`` or ``incomplete``. Only the end of the file is read, through the file
        manager so the path stays canonical.
        """
        try:
            if not settings().getBoolean(["files", "completenessCheck"]):
                return None

            markers = settings().get(["files", "endOfFileMarkers"])
            if not isinstance(markers, list):
                return JobValidation(state="unverifiable")
            markers = [
                marker.strip()
                for marker in markers
                if isinstance(marker, str) and marker.strip()
            ]
            if not markers:
                # an empty marker list would otherwise flag every file
                return JobValidation(state="unverifiable")

            window = settings().getInt(["files", "tailWindowBytes"])
            if window <= 0:
                return JobValidation(state="unverifiable")

            if not self._file_manager.capabilities(job.storage).read_file:
                return JobValidation(state="unverifiable")

            with self._file_manager.read_file(job.storage, job.path) as file_object:
                trailing = read_trailing_comments(file_object)
                if trailing is None:
                    return JobValidation(state="unverifiable")
                code_end, comments = trailing
                tail = read_file_tail(file_object, window, end=code_end)

            if tail is None:
                return JobValidation(state="unverifiable")

            found = find_end_of_file_markers(tail, markers) or find_slicer_footers(
                comments, tail
            )
            return JobValidation(
                state="ok" if found else "incomplete",
                markers=found,
            )
        except Exception:
            # never turn an unreadable tail into a blocked print
            self._logger.exception(
                f"Could not check completeness of {job}, treating it as unverifiable"
            )
            return JobValidation(state="unverifiable")

    def _set_job_data(
        self, job: PrintJob, user: str | None = None, data: dict | None = None
    ):
        with self._selected_job_mutex:
            if job is None:
                self._selected_job = None
                self._progress_hook_logged.clear()
                self._stateMonitor.set_job_data(
                    self._dict(
                        id=None,
                        file=self._dict(
                            name=None,
                            path=None,
                            display=None,
                            origin=None,
                            size=None,
                            date=None,
                            upload=None,
                        ),
                        estimatedPrintTime=None,
                        filament=None,
                        user=None,
                        plate=None,
                        validation=None,
                    )
                )
                return

            _, name = self._file_manager.split_path(job.storage, job.path)

            estimatedPrintTime = None
            filament = None
            validation = job.validation.model_dump() if job.validation else None

            if job.display:
                display_name = job.display
            else:
                display_name = name

            if user is None:
                user = job.owner

            if job.duration_estimate:
                estimatedPrintTime = job.duration_estimate.estimate

            if job.filament_estimate:
                filament = {k: v.model_dump() for k, v in job.filament_estimate.items()}

            self._stateMonitor.set_job_data(
                self._dict(
                    id=job.id,
                    file=self._dict(
                        name=name,
                        path=job.path,
                        display=display_name,
                        origin=job.storage,
                        size=job.size,
                        date=int(job.date.astimezone(None).timestamp())
                        if job.date
                        else None,
                        upload=isinstance(job, UploadJob),
                    ),
                    estimatedPrintTime=estimatedPrintTime,
                    filament=filament,
                    user=user,
                    plate=job.plate,
                    validation=validation,
                )
            )
            if self._selected_job is not job:
                self._progress_hook_logged.clear()
            self._selected_job = job

    def _update_job_user(self, user):
        with self._selected_job_mutex:
            if self._selected_job and self._selected_job.owner != user:
                self._selected_job.owner = user

                job_data = self.get_current_job()
                self._stateMonitor.set_job_data(
                    self._dict(
                        id=job_data["id"],
                        file=job_data["file"],
                        estimatedPrintTime=job_data["estimatedPrintTime"],
                        filament=job_data["filament"],
                        user=user,
                        plate=job_data["plate"],
                        validation=job_data.get("validation"),
                    )
                )

    def _send_initial_state_update(self, callback):
        try:
            data = self._stateMonitor.get_current_data()
            data.update(
                temps=list(self._temps),
                logs=list(self._log),
                messages=list(self._messages),
                markings=list(self._markings),
            )

            plugin_data = self._get_additional_plugin_data(initial=False)
            if plugin_data:
                data.update(plugins=copy.deepcopy(plugin_data))

            callback.on_printer_send_initial_data(data)
        except Exception:
            self._logger.exception(
                "Error while pushing initial state update to callback {}".format(
                    callback
                ),
                extra={"callback": fqcn(callback)},
            )

    def _state_dict(self, state_string=None, error_string=None):
        if state_string is None:
            state_string = self.get_state_string()
        if error_string is None:
            error_string = self.get_error()

        state = {
            "text": state_string,
            "flags": self._get_state_flags(),
            "error": error_string,
        }
        if settings().getBoolean(["feature", "fanSpeed"]):
            state["fanSpeed"] = self._fan_speed
        return self._dict(state)

    def _get_state_flags(self):
        return self._dict(
            operational=self.is_operational(),
            printing=self.is_printing(),
            cancelling=self.is_cancelling(),
            pausing=self.is_pausing(),
            resuming=self.is_resuming(),
            finishing=self.is_finishing(),
            closedOrError=self.is_closed_or_error(),
            error=self.is_error(),
            paused=self.is_paused(),
            ready=self.is_ready(),
            sdReady=self.is_storage_mounted(),
        )

    def _payload_for_print_job_event(
        self,
        job=None,
        position=None,
        fileposition=None,
        progress=None,
        action_user=None,
    ):
        if job is None:
            with self._selected_job_mutex:
                if not self._selected_job:
                    return {}
                job = self._selected_job

        path = job.path
        storage = job.storage
        size = job.size

        name = path
        if "/" in name:
            name = path.rpartition("/")[2]

        result = {
            "connector": self._last_connected_connector,
            "id": job.id,
            "name": name,
            "path": path,
            "origin": storage,
            "size": size,
        }

        if self._connection and self._connection.connector:
            result["connector"] = self._connection.connector

        if position is not None:
            result["position"] = position

        if fileposition is not None:
            result["fileposition"] = fileposition

        if progress is not None:
            result["progress"] = int(progress * 100)

        if job.owner is not None:
            result["owner"] = job.owner

        if action_user is not None:
            result["user"] = action_user

        return result


class StateMonitor:
    def __init__(
        self,
        interval=0.5,
        on_update=None,
        on_add_temperature=None,
        on_add_log=None,
        on_add_message=None,
        on_get_progress=None,
        on_get_health=None,
        **kwargs,
    ):
        if on_get_health is None:
            on_get_health = kwargs.get("on_get_resends")

        self._interval = interval
        self._update_callback = on_update
        self._on_add_temperature = on_add_temperature
        self._on_add_log = on_add_log
        self._on_add_message = on_add_message
        self._on_get_progress = on_get_progress
        self._on_get_health = on_get_health

        self._state = None
        self._job_data = None
        self._offsets = {}
        self._progress = None
        self._health = None
        self._current_z = None
        self._current_t = None
        self._sensors = {}

        self._progress_dirty = False
        self._health_dirty = False

        self._change_event = threading.Event()
        self._state_lock = threading.Lock()
        self._progress_lock = threading.Lock()
        self._health_lock = threading.Lock()
        self._sensors_lock = threading.Lock()

        self._last_update = time.monotonic()
        self._worker = threading.Thread(target=self._work)
        self._worker.daemon = True
        self._worker.start()

    def _get_current_progress(self):
        if callable(self._on_get_progress):
            return self._on_get_progress()
        return self._progress

    def _get_current_health(self):
        if callable(self._on_get_health):
            return self._on_get_health()
        return self._health

    def reset(
        self,
        state=None,
        job_data=None,
        progress=None,
        offsets=None,
        health=None,
        z=None,
        t=None,
        sensors=None,
        **kwargs,
    ):
        if health is None:
            health = kwargs.get("resends")

        self.set_state(state)
        self.set_job_data(job_data)
        self.set_progress(progress)
        self.set_temp_offsets(offsets)
        self.set_health(health)
        self.set_current_z(z)
        self.set_current_t(t)
        self.set_sensors(sensors)

    def add_temperature(self, temperature):
        self._on_add_temperature(temperature)
        self._change_event.set()

    def add_log(self, log):
        self._on_add_log(log)
        with self._health_lock:
            self._health_dirty = True
        self._change_event.set()

    def add_message(self, message):
        self._on_add_message(message)
        self._change_event.set()

    def set_state(self, state):
        with self._state_lock:
            self._state = state
            self._change_event.set()

    def set_job_data(self, job_data):
        self._job_data = job_data
        self._change_event.set()

    def trigger_progress_update(self):
        with self._progress_lock:
            self._progress_dirty = True
            self._change_event.set()

    def set_progress(self, progress):
        with self._progress_lock:
            self._progress_dirty = False
            self._progress = progress
            self._change_event.set()

    def set_health(self, health):
        with self._health_lock:
            self._health_dirty = False
            self._health = health
            self._change_event.set()

    def set_temp_offsets(self, offsets):
        if offsets is None:
            offsets = {}
        self._offsets = offsets
        self._change_event.set()

    def set_sensors(self, sensors):
        if sensors is None:
            sensors = {}
        with self._sensors_lock:
            self._sensors = sensors
            self._change_event.set()

    def set_current_z(self, z):
        if z != self._current_z:
            self._current_z = z
            self._change_event.set()

    def set_current_t(self, t):
        if t != self._current_t:
            self._current_t = t
            self._change_event.set()

    def _work(self):
        try:
            while True:
                self._change_event.wait()

                now = time.monotonic()
                delta = now - self._last_update
                additional_wait_time = self._interval - delta
                if additional_wait_time > 0:
                    time.sleep(additional_wait_time)

                with self._state_lock:
                    data = self.get_current_data()
                    self._update_callback(data)
                    self._last_update = time.monotonic()
                    self._change_event.clear()
        except Exception:
            logging.getLogger(__name__).exception(
                "Looks like something crashed inside the state update worker. "
                "Please report this on the OctoPrint issue tracker (make sure "
                "to include logs!)"
            )

    def get_current_data(self):
        with self._progress_lock:
            if self._progress_dirty:
                self._progress = self._get_current_progress()
                self._progress_dirty = False

        with self._health_lock:
            if self._health_dirty:
                self._health = self._get_current_health()
                self._health_dirty = False

        with self._sensors_lock:
            sensors = self._sensors

        return {
            "state": self._state,
            "job": self._job_data,
            "progress": self._progress,
            "offsets": self._offsets,
            "health": self._health,
            "sensors": sensors,
            "currentZ": self._current_z,
            "currentTool": self._current_t,
        }


class DataHistory(InvariantContainer):
    def __init__(self, cutoff=30 * 60):
        def data_invariant(data):
            data.sort(key=lambda x: x["time"])
            now = int(time.time())
            return [item for item in data if item["time"] >= now - cutoff]

        InvariantContainer.__init__(self, guarantee_invariant=data_invariant)
        self._last = None

    @property
    def last(self):
        return self._last

    def append(self, item):
        try:
            return super().append(item)
        finally:
            self._last = self._data[-1] if len(self._data) else None
