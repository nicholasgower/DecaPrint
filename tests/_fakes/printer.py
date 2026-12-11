"""Doubles for the printer core.

:class:`octoprint.printer.standard.Printer` looks its collaborators up through
module level functions (``settings()``, ``plugin_manager()``,
``eventManager()``), so :func:`build_printer` patches those names in the module
under test for the duration of a test and hands back a printer wired to a
:class:`FakeConnection`.

The connection is a real :class:`ConnectedPrinter` subclass. That keeps the
state predicates (``is_printing``, ``is_ready``, ...) and the state constants
honest while every command is recorded instead of touching a serial port.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import MagicMock

from octoprint.filemanager import FileDestinations
from octoprint.filemanager.storage import StorageCapabilities
from octoprint.printer import (
    ConnectedPrinterCapabilities,
    PrinterCallback,
    PrinterFilesMixin,
)
from octoprint.printer.connection import ConnectedPrinter, ConnectedPrinterState
from octoprint.printer.job import PrintJob

from .events import RecordingEventManager
from .plugins import RecordingPluginManager


class PrinterEventManager(RecordingEventManager):
    """:class:`RecordingEventManager` with the ``subscribe`` spelling the printer uses."""

    def subscribe(self, event, callback, *args, **kwargs):
        self.register(event, callback, *args, **kwargs)

    def unsubscribe(self, event, callback, *args, **kwargs):
        self.unregister(event, callback, *args, **kwargs)


class Call(NamedTuple):
    """A recorded call on :class:`FakeConnection`."""

    name: str
    args: tuple
    kwargs: dict


class FakeSettings:
    """Settings double for the accessors the printer and estimator use."""

    def __init__(self, values=None):
        self.values = {
            ("devel", "useFrozenDictForPrinterState"): False,
            ("temperature", "cutoff"): 30,
            ("feature", "sdSupport"): False,
            ("gcodeAnalysis", "runAt"): "idle",
            ("controls",): [],
            ("estimation", "printTime", "statsWeighingUntil"): 0.5,
            ("estimation", "printTime", "validityRange"): 0.05,
            ("estimation", "printTime", "forceDumbFromPercent"): 0.5,
            ("estimation", "printTime", "forceDumbAfterMin"): 5.0,
            ("estimation", "printTime", "stableThreshold"): 0.1,
        }
        if values:
            self.values.update(values)

    def get(self, path, default=None):
        return self.values.get(self._key(path), default)

    def getBoolean(self, path, default=False):
        value = self.get(path, default)
        if isinstance(value, str):
            return value.strip().lower() in {"true", "1", "yes", "on"}
        return bool(value)

    def get_boolean(self, path, default=False):
        return self.getBoolean(path, default)

    def getInt(self, path, default=0):
        value = self.get(path, default)
        return default if value is None else int(value)

    def getFloat(self, path, default=0.0):
        value = self.get(path, default)
        return default if value is None else float(value)

    def set(self, path, value):
        self.values[self._key(path)] = value

    @staticmethod
    def _key(path):
        return (path,) if isinstance(path, str) else tuple(path)


class FakeConnection(ConnectedPrinter):
    """A :class:`ConnectedPrinter` that records instead of talking to hardware.

    ``connector`` stays ``None`` in the class body so the metaclass does not
    register the fake in the process wide connector registry; the instance uses
    ``"fake"`` as its connector id.
    """

    connector = None

    def __init__(
        self,
        owner=None,
        *,
        state=ConnectedPrinterState.CLOSED,
        capabilities=None,
        **kwargs,
    ):
        super().__init__(owner=owner, listener=owner)
        self.connector = "fake"
        self.name = "Fake Connection"

        self.calls: list[Call] = []

        self._state = state
        self._capabilities = capabilities or ConnectedPrinterCapabilities()
        self._job_progress = None
        self._pause_position = None
        self._cancel_position = None
        self._temperature_offsets = {}
        self._communication_health = None
        self._error = ""
        self._supports_job = True
        self.additional_controls = []

    def connect(self, *args, **kwargs):
        self._record("connect")

    def disconnect(self, *args, **kwargs):
        self._record("disconnect")

    def get_additional_controls(self):
        return self.additional_controls

    # -- recording helpers ---------------------------------------------

    def _record(self, name, *args, **kwargs):
        call = Call(name, args, kwargs)
        self.calls.append(call)
        return call

    def calls_named(self, name):
        return [call for call in self.calls if call.name == name]

    def last_call(self, name=None):
        matches = self.calls_named(name) if name is not None else self.calls
        assert matches, f"no call recorded{f' for {name}' if name else ''}"
        return matches[-1]

    def clear_calls(self):
        self.calls.clear()

    # -- state ---------------------------------------------------------

    def force_state(self, state):
        """Set the state silently, i.e. without notifying the listener.

        Real connectors notify the printer through ``set_state``; this is for
        tests that only need the predicates to see a given state.
        """
        self._state = state

    def is_ready(self, *args, **kwargs):
        # mirror the serial connector: paused or transferring is not ready
        return (
            self.is_operational()
            and not self.is_printing()
            and self.state
            not in {ConnectedPrinterState.PAUSED, ConnectedPrinterState.TRANSFERRING_FILE}
        )

    def get_error(self):
        return self._error

    def supports_job(self, job):
        self._record("supports_job", job)
        return self._supports_job

    # -- properties ----------------------------------------------------

    @property
    def current_printer_capabilities(self):
        return self._capabilities

    @property
    def job_progress(self):
        return self._job_progress

    @job_progress.setter
    def job_progress(self, value):
        self._job_progress = value

    @property
    def pause_position(self):
        return self._pause_position

    @pause_position.setter
    def pause_position(self, value):
        self._pause_position = value

    @property
    def cancel_position(self):
        return self._cancel_position

    @cancel_position.setter
    def cancel_position(self, value):
        self._cancel_position = value

    @property
    def temperature_offsets(self):
        return self._temperature_offsets

    @temperature_offsets.setter
    def temperature_offsets(self, value):
        self._temperature_offsets = value

    @property
    def communication_health(self):
        return self._communication_health

    @communication_health.setter
    def communication_health(self, value):
        self._communication_health = value

    # -- delegated printer interface -----------------------------------

    def commands(self, *commands, tags=None, force=False, **kwargs):
        self._record("commands", *commands, tags=tags, force=force, **kwargs)

    def script(
        self,
        name,
        context=None,
        must_be_set=True,
        part_of_job=False,
        tags=None,
        **kwargs,
    ):
        self._record(
            "script",
            name,
            context=context,
            must_be_set=must_be_set,
            part_of_job=part_of_job,
            tags=tags,
            **kwargs,
        )

    def jog(self, axes, relative=True, speed=None, tags=None, **kwargs):
        self._record("jog", axes, relative=relative, speed=speed, tags=tags, **kwargs)

    def home(self, axes, tags=None, **kwargs):
        self._record("home", axes, tags=tags, **kwargs)

    def extrude(self, amount, speed=None, tags=None, **kwargs):
        self._record("extrude", amount, speed=speed, tags=tags, **kwargs)

    def change_tool(self, tool, tags=None, **kwargs):
        self._record("change_tool", tool, tags=tags, **kwargs)

    def set_temperature(self, heater, value, tags=None, **kwargs):
        self._record("set_temperature", heater, value, tags=tags, **kwargs)

    def set_temperature_offset(self, offsets=None, tags=None, **kwargs):
        self._record("set_temperature_offset", offsets=offsets, tags=tags, **kwargs)

    def feed_rate(self, factor, tags=None, **kwargs):
        self._record("feed_rate", factor, tags=tags, **kwargs)

    def flow_rate(self, factor, tags=None, **kwargs):
        self._record("flow_rate", factor, tags=tags, **kwargs)

    def set_job(self, job, *args, **kwargs):
        self._record("set_job", job, **kwargs)
        self._job = job
        if self._listener is not None:
            self._listener.on_printer_job_changed(job, user=kwargs.get("user"))

    def start_print(self, *args, **kwargs):
        self._record("start_print", **kwargs)

    def pause_print(self, *args, **kwargs):
        self._record("pause_print", **kwargs)

    def resume_print(self, *args, **kwargs):
        self._record("resume_print", **kwargs)

    def cancel_print(self, *args, **kwargs):
        self._record("cancel_print", **kwargs)

    def emergency_stop(self, *args, **kwargs):
        self._record("emergency_stop", **kwargs)

    def job_on_hold(self, blocking=True, *args, **kwargs):
        self._record("job_on_hold", blocking=blocking)

    def set_job_on_hold(self, value, blocking=True, *args, **kwargs):
        self._record("set_job_on_hold", value, blocking=blocking)

    def repair_communication(self, *args, **kwargs):
        self._record("repair_communication")


class FakeFilesConnection(FakeConnection, PrinterFilesMixin):
    """A fake connection that also implements the printer files interface."""

    def __init__(self, owner=None, **kwargs):
        super().__init__(owner, **kwargs)
        self.connector = "fake-files"
        self.name = "Fake Files Connection"
        self._files_mounted = True
        self.printer_files = []
        self._storage_capabilities = StorageCapabilities(write_file=True)

    @property
    def printer_files_mounted(self):
        return self._files_mounted

    @property
    def current_storage_capabilities(self):
        return self._storage_capabilities

    def mount_printer_files(self, *args, **kwargs):
        self._record("mount_printer_files", **kwargs)

    def unmount_printer_files(self, *args, **kwargs):
        self._record("unmount_printer_files", **kwargs)

    def refresh_printer_files(self, blocking=False, timeout=10, *args, **kwargs):
        self._record("refresh_printer_files", blocking=blocking, timeout=timeout)

    def get_printer_files(self, refresh=False, recursive=False, *args, **kwargs):
        self._record("get_printer_files", refresh=refresh, recursive=recursive)
        return list(self.printer_files)

    def upload_printer_file(self, path_or_file, path, *args, **kwargs):
        self._record("upload_printer_file", path_or_file, path)
        return path

    def delete_printer_file(self, path, *args, **kwargs):
        self._record("delete_printer_file", path)


class FakeThread:
    """Thread double that records its target instead of running it.

    ``StateMonitor`` starts a worker thread on construction. Running it would
    make every test depend on timing, so ``start`` only marks the thread as
    started; ``run`` executes the target synchronously when a test asks for it.
    """

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target = target
        self.args = tuple(args)
        self.kwargs = dict(kwargs or {})
        self.daemon = daemon
        self.started = False
        self.ran = False

    def start(self):
        self.started = True

    def run(self):
        self.ran = True
        if self.target is not None:
            self.target(*self.args, **self.kwargs)

    def join(self, timeout=None):
        pass

    def is_alive(self):
        return False


def make_fake_threading(threads):
    """Stand-in for the parts of :mod:`threading` that ``standard`` uses."""

    def spawn(target=None, args=(), kwargs=None, daemon=None, **kwargs_extra):
        thread = FakeThread(target=target, args=args, kwargs=kwargs, daemon=daemon)
        threads.append(thread)
        return thread

    return SimpleNamespace(
        Thread=spawn,
        Event=threading.Event,
        Lock=threading.Lock,
        RLock=threading.RLock,
    )


def make_file_manager():
    """A file manager double with deterministic path handling."""

    file_manager = MagicMock()
    file_manager.path_in_storage.side_effect = lambda storage, path: path.lstrip("/")
    file_manager.path_on_disk.side_effect = (
        lambda storage, path: f"/basedir/{storage}/{path}"
    )
    file_manager.capabilities.return_value = MagicMock(path_on_disk=False)
    file_manager.get_recovery_data.return_value = None
    file_manager.split_path.side_effect = _split_path
    return file_manager


def _split_path(storage, path):
    if "/" in path:
        parent, name = path.rsplit("/", 1)
        return parent, name
    return "", path


def make_profile_manager():
    manager = MagicMock()
    manager.get_current_or_default.return_value = {"id": "_default"}
    return manager


def make_job(storage=FileDestinations.LOCAL, path="folder/benchy.gcode", **kwargs):
    """Build a :class:`PrintJob` with predictable defaults."""

    kwargs.setdefault("display", path.rsplit("/", 1)[-1])
    kwargs.setdefault("size", 1234)
    return PrintJob(storage=storage, path=path, **kwargs)


class RecordingPrinterCallback(PrinterCallback):
    """Collects the callbacks the printer pushes to registered callbacks."""

    def __init__(self):
        self.logs = []
        self.messages = []
        self.temperatures = []
        self.current_data = []
        self.initial_data = []

    def on_printer_add_log(self, data):
        self.logs.append(data)

    def on_printer_add_message(self, data):
        self.messages.append(data)

    def on_printer_add_temperature(self, data):
        self.temperatures.append(data)

    def on_printer_send_current_data(self, data):
        self.current_data.append(data)

    def on_printer_send_initial_data(self, data):
        self.initial_data.append(data)


def build_printer(
    monkeypatch,
    *,
    settings=None,
    events=None,
    plugin_manager=None,
    file_manager=None,
    analysis_queue=None,
    profile_manager=None,
    threads=None,
    state=ConnectedPrinterState.OPERATIONAL,
    capabilities=None,
    connect=True,
    connection_class=FakeConnection,
    printer_id="default",
    printer_name=None,
    printer_profile_id=None,
    analysis_coordinator=None,
):
    """Construct a :class:`Printer` wired to test doubles.

    The module level collaborators of ``octoprint.printer.standard`` (and of the
    estimator, which reads the settings singleton itself) are patched through
    ``monkeypatch`` so they are restored after the test.
    """

    # imported here so collecting the fakes does not pull in the printer stack
    import octoprint.printer.connection as connection_module
    import octoprint.printer.estimation as estimation
    import octoprint.printer.standard as standard

    if settings is None:
        settings = FakeSettings()
    if events is None:
        events = PrinterEventManager()
    if plugin_manager is None:
        plugin_manager = RecordingPluginManager()
    if file_manager is None:
        file_manager = make_file_manager()
    if analysis_queue is None:
        analysis_queue = MagicMock()
    if profile_manager is None:
        profile_manager = make_profile_manager()
    if threads is None:
        threads = []

    monkeypatch.setattr(standard, "settings", lambda: settings)
    monkeypatch.setattr(standard, "plugin_manager", lambda: plugin_manager)
    monkeypatch.setattr(standard, "eventManager", lambda: events)
    monkeypatch.setattr(standard, "threading", make_fake_threading(threads))
    monkeypatch.setattr(estimation, "settings", lambda: settings)
    monkeypatch.setattr(connection_module, "eventManager", lambda: events)

    printer = standard.Printer(
        file_manager,
        analysis_queue,
        profile_manager,
        printer_id=printer_id,
        printer_name=printer_name,
        printer_profile_id=printer_profile_id,
        analysis_coordinator=analysis_coordinator,
    )

    if connect:
        connection = connection_class(printer, state=state, capabilities=capabilities)
        printer._connection = connection
        printer._state = state
        printer._last_connected_connector = connection.connector
        # mirror what on_printer_state_changed does to the state push, but
        # without firing an event during fixture setup
        printer._stateMonitor.set_state(
            printer._dict(
                text=printer.get_state_string(),
                flags=printer._get_state_flags(),
                error=printer.get_error(),
            )
        )

    return printer
