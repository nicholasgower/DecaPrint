"""An in-process OctoPrint application for REST API tests.

The real :class:`octoprint.server.Server` is constructed with a temporary
basedir and an empty plugin manager, and every singleton the API modules bind
at import time (printer, file manager, user manager, ...) is created through the
server's own setup helpers. Only the parts that need a network socket, an event
loop or a browser are skipped: no Tornado app, no asset bundling and no plugin
discovery. Requests therefore run through the real Flask app, the real login
manager, the real permission decorators and the real storage layer.

Only one application can exist per process, because the ``api`` blueprint is
registered on the module level Flask app. The fixture is session scoped for that
reason; state that a test mutates (files, printer connection) is reset by the
function scoped ``api_client`` fixture.

Why the printer is a fake connector: connecting the shipped serial connector
would need a serial port, and the virtual printer plugin needs the plugin
manager. :class:`RecordingConnectedPrinter` registers itself as the ``fake``
connector and records what the API asks the printer layer to do, so tests can
assert both the response and the side effect.
"""

from __future__ import annotations

import copy
import io
import shutil
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

import octoprint.events
import octoprint.filemanager.storage
import octoprint.plugin
import octoprint.server
import octoprint.settings
import octoprint.timelapse
from octoprint.access.permissions import Permissions
from octoprint.environment import EnvironmentDetector
from octoprint.printer import ConnectedPrinterCapabilities, UnknownScript
from octoprint.printer.connection import (
    ConnectedPrinter,
    ConnectedPrinterRegistration,
    ConnectedPrinterState,
)
from octoprint.printer.profile import PrinterProfileManager
from octoprint.printer.standard import Printer
from octoprint.server import Server
from octoprint.util.connectivity import ConnectivityChecker

ADMIN_API_KEY = "test-admin-api-key"
LIMITED_API_KEY = "test-limited-api-key"
NOBODY_API_KEY = "test-nobody-api-key"

_PREVIOUS_CONNECTORS = None


class RecordingConnectedPrinter(ConnectedPrinter):
    """A connector that answers like a printer and remembers the requests.

    It only implements the surface the API layer reaches: connection state,
    temperature and movement commands, job control and scripts. Commands are
    recorded instead of being written to a serial port.
    """

    connector = "fake"
    name = "Fake printer"

    printer_capabilities = ConnectedPrinterCapabilities(temperature_offsets=True)

    @classmethod
    def connection_options(cls):
        return {"port": ["FAKE"], "baudrate": [115200]}

    def __init__(self, owner, listener=None, profile=None, **kwargs):
        super().__init__(owner, listener=listener, profile=profile)

        self.parameters = dict(kwargs)
        self.commands_sent = []
        self.scripts = []
        self.available_scripts = set()
        self.jogs = []
        self.homed = []
        self.extrusions = []
        self.tool = None
        self.temperatures = {}
        self._temperature_offsets = {}
        self.feed_rates = []
        self.flow_rates = []
        self.jobs = []
        self.started = 0
        self.paused = 0
        self.resumed = 0
        self.cancelled = 0
        self.repaired = 0
        self._job = None
        self._job_progress = None

    # -- connection -----------------------------------------------------

    def connect(self):
        self.set_state(ConnectedPrinterState.OPERATIONAL)

    def disconnect(self):
        self.set_state(ConnectedPrinterState.CLOSED)

    def repair_communication(self, *args, **kwargs):
        self.repaired += 1

    # -- commands -------------------------------------------------------

    def commands(self, *commands, tags=None, force=False, **kwargs):
        self.commands_sent.extend(commands)

    def script(self, name, context=None, tags=None, *args, **kwargs):
        if name not in self.available_scripts:
            raise UnknownScript(name)
        self.scripts.append((name, context))

    def jog(self, axes, relative=True, speed=None, tags=None, *args, **kwargs):
        self.jogs.append({"axes": dict(axes), "relative": relative, "speed": speed})

    def home(self, axes, tags=None, *args, **kwargs):
        self.homed.append(list(axes))

    def extrude(self, amount, speed=None, tags=None, *args, **kwargs):
        self.extrusions.append({"amount": amount, "speed": speed})

    def change_tool(self, tool, tags=None, *args, **kwargs):
        self.tool = tool

    def set_temperature(self, heater, value, tags=None, *args, **kwargs):
        self.temperatures[heater] = value

    def set_temperature_offset(self, offsets=None, tags=None, *args, **kwargs):
        self._temperature_offsets.update(offsets or {})

    @property
    def temperature_offsets(self):
        return dict(self._temperature_offsets)

    def feed_rate(self, factor, tags=None, *args, **kwargs):
        self.feed_rates.append(factor)

    def flow_rate(self, factor, tags=None, *args, **kwargs):
        self.flow_rates.append(factor)

    def get_additional_controls(self, *args, **kwargs):
        return []

    # -- jobs -----------------------------------------------------------

    @property
    def job_progress(self):
        return self._job_progress

    @job_progress.setter
    def job_progress(self, value):
        self._job_progress = value

    def supports_job(self, job):
        return True

    def set_job(self, job, *args, **kwargs):
        self.jobs.append(job)
        super().set_job(job, *args, **kwargs)

    def start_print(self, *args, **kwargs):
        self.started += 1
        self.set_state(ConnectedPrinterState.PRINTING)

    def pause_print(self, *args, **kwargs):
        self.paused += 1
        self.set_state(ConnectedPrinterState.PAUSED)

    def resume_print(self, *args, **kwargs):
        self.resumed += 1
        self.set_state(ConnectedPrinterState.PRINTING)

    def cancel_print(self, *args, **kwargs):
        self.cancelled += 1
        self.set_state(ConnectedPrinterState.OPERATIONAL)


@dataclass
class ApiApp:
    """The process wide application with its singletons."""

    app: object
    server: Server
    settings: object
    plugin_manager: object
    user_manager: object
    group_manager: object
    file_manager: object
    slicing_manager: object
    printer: Printer
    profile_manager: PrinterProfileManager
    event_manager: object
    environment_detector: object
    connectivity_checker: object
    basedir: Path
    upload_dir: Path
    settings_baseline: object = None
    config_baseline: bytes | None = None

    @property
    def connector(self):
        """The connector of the currently active connection, if any."""
        return self.printer.current_connection

    def reset(self):
        """Return the application to a clean state between tests."""
        if self.printer.current_connection is not None:
            self.printer.disconnect()
        self.printer.set_job(None)
        self.printer.clear_sensors()

        for leftover in self.upload_dir.iterdir():
            if leftover.is_file():
                leftover.unlink(missing_ok=True)

        # Cleanup is best effort: a test may have moved or removed an entry
        # between the listing and this pass, and a vanished file must not fail
        # the fixture setup of the next test.
        for entry in self._local_entries():
            try:
                if entry.entry_is_dir:
                    self.file_manager.remove_folder("local", entry.path, recursive=True)
                else:
                    self.file_manager.remove_file("local", entry.path)
            except (octoprint.filemanager.storage.StorageError, FileNotFoundError):
                continue

        from octoprint.server.api import files as files_api

        files_api._file_cache.clear()

        octoprint.timelapse.configure_timelapse({"type": "off"})
        self.settings.set(["server", "firstRun"], False)
        self.settings.setBoolean(["feature", "sdSupport"], True)

    def _local_entries(self):
        storage = self.file_manager._storage("local")
        storage._filelist_cache.clear()
        storage._metadata_cache.clear()

        root = Path(self.settings.getBaseFolder("uploads"))
        result = []

        class _Entry:
            def __init__(self, path, relpath):
                self.path = relpath
                self.entry_is_dir = path.is_dir()

        for child in sorted(root.iterdir()):
            if child.name.startswith("."):
                continue
            result.append(_Entry(child, child.name))
        return result


@dataclass
class ApiClient:
    """A Flask test client bound to :class:`ApiApp`.

    ``user`` selects the credentials for a request: ``"admin"``, ``"limited"``
    (only the status permission), ``"nobody"`` (no permissions at all) or
    ``None`` for an anonymous request.
    """

    client: object
    application: ApiApp

    _keys = {
        "admin": ADMIN_API_KEY,
        "limited": LIMITED_API_KEY,
        "nobody": NOBODY_API_KEY,
    }

    def headers_for(self, user):
        if user is None:
            return {}
        return {"X-Api-Key": self._keys[user]}

    def request(self, method, path, *, user="admin", headers=None, **kwargs):
        merged = self.headers_for(user)
        merged.update(headers or {})
        return self.client.open(path, method=method, headers=merged, **kwargs)

    def get(self, path, *, user="admin", **kwargs):
        return self.request("GET", path, user=user, **kwargs)

    def post(self, path, *, user="admin", **kwargs):
        return self.request("POST", path, user=user, **kwargs)

    def put(self, path, *, user="admin", **kwargs):
        return self.request("PUT", path, user=user, **kwargs)

    def patch(self, path, *, user="admin", **kwargs):
        return self.request("PATCH", path, user=user, **kwargs)

    def delete(self, path, *, user="admin", **kwargs):
        return self.request("DELETE", path, user=user, **kwargs)

    def post_json(self, path, data, *, user="admin", **kwargs):
        return self.request("POST", path, user=user, json=data, **kwargs)

    def upload(
        self,
        filename,
        content=b"G28\n",
        *,
        target="local",
        user="admin",
        headers=None,
        **extra,
    ):
        """POST a multipart upload the way the Tornado upload handler delivers it.

        The production stack streams file parts through
        ``UploadStorageFallbackHandler``, which stores the bytes and hands Flask
        the ``file.name`` and ``file.path`` form fields. A Flask test client has
        no such handler, so the bytes are written to a temporary file first and
        the same two fields are sent along with the multipart part.

        ``target`` is the storage the file is uploaded to; the remaining keyword
        arguments become form fields (``path``, ``select``, ``print``, ...).
        """
        # the Tornado upload handler stores the bytes under a random name; keep
        # the user supplied name out of the path so traversal names are only
        # rejected by the view, not by the filesystem helper
        temporary = self.application.upload_dir / uuid.uuid4().hex
        temporary.write_bytes(content)

        data = {
            "file.name": filename,
            "file.path": str(temporary),
            "file": (io.BytesIO(content), filename),
        }
        data.update(extra)
        return self.post(f"/api/files/{target}", user=user, data=data, headers=headers)


def _create_users(app):
    """Create the three accounts the permission table needs.

    ``_load`` afterwards re-reads the file written by ``add_user`` so that
    ``has_been_customized()`` reports ``True`` like it would after a restart.
    That flag decides whether the first run wizard gates the API.
    """
    app.user_manager.add_user(
        "admin", "admin-password", True, groups=["admins"], apikey=ADMIN_API_KEY
    )
    app.user_manager.add_user(
        "limited",
        "limited-password",
        True,
        permissions=[Permissions.STATUS],
        groups=[],
        apikey=LIMITED_API_KEY,
    )
    app.user_manager.add_user(
        "nobody",
        "nobody-password",
        True,
        permissions=[],
        groups=[],
        apikey=NOBODY_API_KEY,
    )
    app.user_manager._load()


_SYNCED_GLOBALS = (
    "analysisQueue",
    "connectivityChecker",
    "disable_login",
    "environmentDetector",
    "eventManager",
    "fileManager",
    "groupManager",
    "pluginLifecycleManager",
    "pluginManager",
    "preemptiveCache",
    "printer",
    "printerProfileManager",
    "slicingManager",
    "userManager",
)


def _sync_server_globals():
    """Rebind server globals in modules that imported them earlier.

    ``octoprint.server.api.*`` and friends do ``from octoprint.server import
    userManager`` at import time. When another test imported them before this
    fixture built the application, they kept the ``None`` they saw back then.
    Refresh every already imported module so the app sees the real singletons.
    """
    originals = {}
    for module_name, module in list(sys.modules.items()):
        if module_name != "octoprint.server" and not module_name.startswith(
            "octoprint.server."
        ):
            continue
        for attribute in _SYNCED_GLOBALS:
            if not hasattr(module, attribute) or not hasattr(octoprint.server, attribute):
                continue
            current = getattr(module, attribute)
            if attribute == "eventManager" and callable(current):
                # some modules bind the eventManager() factory, not the instance
                continue
            originals[(module_name, attribute)] = current
            setattr(module, attribute, getattr(octoprint.server, attribute))
    return originals


def _restore_server_globals(originals):
    for (module_name, attribute), value in originals.items():
        module = sys.modules.get(module_name)
        if module is not None:
            setattr(module, attribute, value)


def build_app(basedir):
    """Create the process wide application. Only call this once per process."""
    global _PREVIOUS_CONNECTORS

    basedir = Path(basedir)
    upload_dir = basedir / "upload-tmp"
    upload_dir.mkdir(parents=True, exist_ok=True)

    octoprint.settings._instance = None
    settings = octoprint.settings.Settings(basedir=str(basedir))
    octoprint.settings._instance = settings

    # Deterministic, offline and unthrottled behaviour.
    settings.set(["server", "firstRun"], False)
    settings.setBoolean(["server", "onlineCheck", "enabled"], False)
    settings.setBoolean(["devel", "enableRateLimiter"], False)
    settings.setBoolean(["devel", "enableCsrfProtection"], False)
    settings.setBoolean(["accessControl", "autologinLocal"], False)

    plugin_manager = octoprint.plugin.plugin_manager(
        init=True,
        plugin_folders=[],
        plugin_bases=[],
        plugin_entry_points=[],
        plugin_disabled_list=[],
    )

    server = Server(settings=settings, plugin_manager=plugin_manager, disable_login=False)
    flask_app = octoprint.server.app

    server._setup_monkey_patching()
    server._setup_mimetypes()
    server._setup_flask_app(flask_app)
    server._setup_i18n(flask_app)

    event_manager = octoprint.events.EventManager()
    octoprint.events._instance = event_manager
    octoprint.server.eventManager = event_manager

    profile_manager = PrinterProfileManager()
    octoprint.server.printerProfileManager = profile_manager

    server._setup_json_encoding()
    server._setup_group_manager({})
    server._setup_user_manager({})
    server._setup_analysis_queue()
    server._setup_slicing_manager()
    server._setup_file_manager()

    printer = Printer(
        octoprint.server.fileManager,
        octoprint.server.analysisQueue,
        octoprint.server.printerProfileManager,
    )
    octoprint.server.printer = printer
    octoprint.server.pluginManager = plugin_manager
    octoprint.server.pluginLifecycleManager = octoprint.server.LifecycleManager(
        plugin_manager
    )
    octoprint.server.preemptiveCache = None

    octoprint.server.disable_login = False
    server._setup_login_manager()
    server._setup_jinja2()

    environment_detector = EnvironmentDetector(plugin_manager)
    octoprint.server.environmentDetector = environment_detector

    connectivity_checker = ConnectivityChecker(
        interval=900, host="localhost", port=9, enabled=False
    )
    octoprint.server.connectivityChecker = connectivity_checker

    octoprint.server.fileManager.initialize()
    octoprint.server.slicingManager.initialize()

    # Views are normally imported while the blueprints are registered. Importing
    # them here (before the first request) gives the API the ``index`` endpoint it
    # uses for resource URLs, and keeps later imports from registering routes too
    # late.
    from flask import request
    from werkzeug.exceptions import HTTPException

    from octoprint.server import views  # noqa: F401
    from octoprint.server.api import api
    from octoprint.server.util.flask import make_api_error

    flask_app.register_blueprint(api, url_prefix="/api")

    @flask_app.errorhandler(HTTPException)
    def _handle_api_error(ex):
        if request.path.startswith("/api"):
            return make_api_error(ex.description, ex.code)
        return ex

    app = ApiApp(
        app=flask_app,
        server=server,
        settings=settings,
        plugin_manager=plugin_manager,
        user_manager=octoprint.server.userManager,
        group_manager=octoprint.server.groupManager,
        file_manager=octoprint.server.fileManager,
        slicing_manager=octoprint.server.slicingManager,
        printer=printer,
        profile_manager=profile_manager,
        event_manager=event_manager,
        environment_detector=environment_detector,
        connectivity_checker=connectivity_checker,
        basedir=basedir,
        upload_dir=upload_dir,
    )
    _create_users(app)

    # Tests elsewhere import the serial connector, which registers itself
    # process wide. Keep the application's connector list deterministic so the
    # connection API only ever sees the fake printer.
    _PREVIOUS_CONNECTORS = dict(ConnectedPrinterRegistration.connectors)
    ConnectedPrinterRegistration.connectors = {"fake": RecordingConnectedPrinter}

    app.original_module_globals = _sync_server_globals()
    return app


_SERVER_GLOBALS = (
    "analysisQueue",
    "connectivityChecker",
    "disable_login",
    "environmentDetector",
    "eventManager",
    "fileManager",
    "groupManager",
    "pluginLifecycleManager",
    "pluginManager",
    "preemptiveCache",
    "printer",
    "printerProfileManager",
    "slicingManager",
    "userManager",
)


def _snapshot_process_globals():
    return {
        "settings": octoprint.settings._instance,
        "plugin": octoprint.plugin._instance,
        "events": octoprint.events._instance,
        "server": {name: getattr(octoprint.server, name) for name in _SERVER_GLOBALS},
    }


def _restore_process_globals(snapshot):
    octoprint.settings._instance = snapshot["settings"]
    octoprint.plugin._instance = snapshot["plugin"]
    octoprint.events._instance = snapshot["events"]
    for name, value in snapshot["server"].items():
        setattr(octoprint.server, name, value)


def _install_app_globals(app):
    octoprint.settings._instance = app.settings
    octoprint.plugin._instance = app.plugin_manager
    octoprint.events._instance = app.event_manager
    for name, value in app.server_globals.items():
        setattr(octoprint.server, name, value)
    ConnectedPrinterRegistration.connectors = {"fake": RecordingConnectedPrinter}
    return _sync_server_globals()


@pytest.fixture(scope="session")
def api_app(tmp_path_factory):
    """The in-process application every API test shares.

    Building the application requires the process wide singletons, but leaving
    them installed for the whole session leaks into unrelated tests that happen
    to share a worker. The app is built once, then put to sleep; ``api_client``
    installs its globals only for the duration of a test.
    """
    previous = _snapshot_process_globals()

    basedir = tmp_path_factory.mktemp("octoprint-api-basedir")
    app = build_app(basedir)
    app.server_globals = {
        name: getattr(octoprint.server, name) for name in _SERVER_GLOBALS
    }
    app.module_globals = app.original_module_globals
    app.settings_baseline = copy.deepcopy(app.settings._map)
    config_path = Path(app.settings._configfile)
    app.config_baseline = config_path.read_bytes() if config_path.exists() else None
    _deactivate_app(app, previous)

    yield app

    shutil.rmtree(basedir, ignore_errors=True)
    _restore_process_globals(previous)


def _deactivate_app(app, previous):
    _restore_server_globals(app.module_globals)
    _restore_process_globals(previous)
    ConnectedPrinterRegistration.connectors = _PREVIOUS_CONNECTORS


@pytest.fixture
def api_client(api_app):
    """A test client with the application reset to a clean state."""
    previous = _snapshot_process_globals()
    previous_connectors = ConnectedPrinterRegistration.connectors
    api_app.module_globals = _install_app_globals(api_app)

    # Every test starts from the same settings tree and config file; tests that
    # write settings through the API must not leak them into the next test in
    # the same worker. Keep the generation moving forward so caches keyed on it
    # do not mistake the restored tree for their previous payload.
    generation = api_app.settings._map._generation
    api_app.settings._map = copy.deepcopy(api_app.settings_baseline)
    api_app.settings._map._generation = generation + 1
    api_app.settings._value_cache.clear()
    config_path = Path(api_app.settings._configfile)
    if api_app.config_baseline is None:
        config_path.unlink(missing_ok=True)
    else:
        config_path.write_bytes(api_app.config_baseline)

    api_app.reset()
    try:
        yield ApiClient(client=api_app.app.test_client(), application=api_app)
    finally:
        api_app.reset()
        _restore_server_globals(api_app.module_globals)
        _restore_process_globals(previous)
        ConnectedPrinterRegistration.connectors = previous_connectors
