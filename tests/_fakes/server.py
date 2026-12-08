"""A real :class:`octoprint.server.Server` on a loopback port.

``Server.run`` is the only code path that assembles the Tornado application,
binds the port and starts the IOLoop. The harness keeps everything a normal
start needs - a temporary basedir, an isolated settings singleton, an isolated
plugin manager, an event manager and a connectivity checker that never leaves
the machine - and runs the server in a thread so the test can talk HTTP to it.

Two concessions to running inside a test process:

* the server thread is not the main thread, so ``signal.signal`` cannot be
  used. ``_register_shutdown_handlers`` is skipped and :meth:`close` drives the
  same shutdown steps instead.
* ``Server.__init__`` starts a heartbeat ``RepeatedTimer`` that it never keeps
  a reference to, so it can never be cancelled. The timer is not started and
  the leak is reported with the phase as a source observation.

The Flask application is swapped for a fresh one because the class level
``app`` is the process wide instance the REST API tests register their
blueprint on. The original is restored on :meth:`close`, and ``views`` is
imported before the swap so its routes stay on the original application.
"""

from __future__ import annotations

import http.client
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import Flask
from flask_login import session_protected, user_loaded_from_cookie, user_logged_out

import octoprint.events
import octoprint.plugin
import octoprint.plugins
import octoprint.server
import octoprint.settings
from octoprint.environment import EnvironmentDetector
from octoprint.events import EventManager, Events
from octoprint.server import Server
from octoprint.util.connectivity import ConnectivityChecker
from octoprint.vendor.flask_principal import identity_loaded

# names ``Server.run`` binds on the ``octoprint.server`` module
_SERVER_GLOBALS = (
    "analysisQueue",
    "assets",
    "babel",
    "connectivityChecker",
    "debug",
    "disable_login",
    "environmentDetector",
    "eventManager",
    "fileManager",
    "groupManager",
    "jsonDecoder",
    "jsonEncoder",
    "limiter",
    "loginManager",
    "permissionManager",
    "pluginLifecycleManager",
    "pluginManager",
    "preemptiveCache",
    "printer",
    "printerProfileManager",
    "safe_mode",
    "slicingManager",
    "systemCommandManager",
    "userManager",
)


# Flask-Limiter decorates the API views with a weak reference to the instance
# that existed when they were imported. A second server in the same process
# would otherwise collect the first instance and every decorated view would
# raise ReferenceError on call.


def find_free_port():
    """Reserve and release an ephemeral loopback port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _urlopen(path, port, timeout=1.0):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(f"http://127.0.0.1:{port}{path}", timeout=timeout)


#: The limiters of every server this process started.
#:
#: ``flask_limiter`` decorators keep a ``weakref.proxy`` to the limiter that
#: was current when the API blueprint was imported. A later ``Server.run``
#: replaces the ``octoprint.server.limiter`` global, which would collect the
#: previous limiter and make every decorated API view raise ``ReferenceError``
#: - the second server in a process could not log in. Holding a reference for
#: the lifetime of the process keeps the proxies valid.
_LIMITERS = []


def _keep_limiter_alive():
    limiter = getattr(octoprint.server, "limiter", None)
    if limiter is not None and not any(known is limiter for known in _LIMITERS):
        _LIMITERS.append(limiter)


class _HarnessServer(Server):
    def _setup_heartbeat_logging(self):
        # the real timer is local to the method and can never be cancelled
        self.harness_heartbeat_disabled = True

    def _register_shutdown_handlers(self):
        # signal.signal only works in the main thread; atexit would outlive
        # the test. ServerHarness.close performs the shutdown steps.
        pass

    def _start_event_loop(self):
        super()._start_event_loop()

        from tornado.ioloop import IOLoop

        self.harness_loop = IOLoop.current()


class ServerHarness:
    """Start a server on ``127.0.0.1`` and stop it again.

    ``plugins`` optionally names bundled plugins to load and enable; the rest
    stay disabled. It defaults to ``None``, which leaves the manager empty.
    """

    def __init__(self, basedir, port=None, plugins=None):
        self.basedir = Path(basedir)
        self.port = port
        self.plugins = None if plugins is None else tuple(plugins)
        self.server = None
        self.settings = None
        self.event_manager = None
        self.error = None

        self._thread = None
        self._thread_done = threading.Event()
        self._closed = False
        self._snapshot = None
        self._baseline_threads = set()

    # -- lifecycle ------------------------------------------------------

    def start(self, timeout=30.0):
        self._baseline_threads = {
            thread.ident for thread in threading.enumerate() if thread.is_alive()
        }
        self._snapshot_state()
        try:
            self._build()
            self._thread = threading.Thread(
                target=self._run, name="ServerHarness", daemon=True
            )
            self._thread.start()
            self.wait_for_online(timeout=timeout)
            _keep_limiter_alive()
            self._rebind_api_globals()
        except BaseException:
            self.close()
            raise
        return self

    def _run(self):
        try:
            self.server.run()
        except BaseException as exc:
            self.error = exc
        finally:
            loop = getattr(self.server, "harness_loop", None)
            if loop is not None:
                try:
                    loop.close()
                except Exception:
                    pass
            self._thread_done.set()

    def _plugin_manager_kwargs(self):
        """Keyword arguments for the plugin manager.

        Subclasses that need plugin discovery (the HTML views do, because the
        template registry is built from the loaded ``TemplatePlugin``
        implementations) override this instead of building a second harness.
        """
        kwargs = {
            "init": True,
            "plugin_folders": [],
            "plugin_bases": [],
            "plugin_entry_points": [],
            "plugin_disabled_list": [],
        }

        if self.plugins is not None:
            bundled_folder = Path(octoprint.plugins.__file__).parent
            bundled = sorted(
                entry.name
                for entry in bundled_folder.iterdir()
                if entry.is_dir() and (entry / "__init__.py").is_file()
            )
            kwargs["plugin_folders"] = [
                (str(bundled_folder), "octoprint.plugins", True),
                str(self.basedir / "plugins"),
            ]
            kwargs["plugin_disabled_list"] = [
                name for name in bundled if name not in self.plugins
            ]

        return kwargs

    def _build(self):
        self.basedir.mkdir(parents=True, exist_ok=True)
        if self.port is None:
            self.port = find_free_port()

        octoprint.settings._instance = None
        settings = octoprint.settings.Settings(basedir=str(self.basedir))
        octoprint.settings._instance = settings
        self.settings = settings

        settings.set(["server", "firstRun"], False)
        settings.setBoolean(["server", "onlineCheck", "enabled"], False)
        settings.setBoolean(["devel", "enableRateLimiter"], False)
        settings.setBoolean(["devel", "enableCsrfProtection"], False)
        settings.setBoolean(["devel", "cache", "preemptive"], False)
        settings.setBoolean(["accessControl", "autologinLocal"], False)
        settings.setBoolean(["printerConnection", "autorefresh"], False)
        settings.set(["gcodeAnalysis", "runAt"], "never")

        octoprint.plugin._instance = None
        plugin_manager = octoprint.plugin.plugin_manager(**self._plugin_manager_kwargs())
        if self.plugins is not None:
            plugin_manager.reload_plugins(startup=True, initialize_implementations=False)

        event_manager = EventManager()
        octoprint.events._instance = event_manager
        self.event_manager = event_manager

        connectivity_checker = ConnectivityChecker(
            interval=900, host="127.0.0.1", port=9, enabled=False
        )

        # views binds its routes at import time; import it before swapping the
        # application so they stay on the process wide one
        import importlib

        importlib.import_module("octoprint.server.views")

        octoprint.server.app = Flask("octoprint-harness")

        # the app scoped signal receivers in octoprint.server were bound to the
        # process wide application at import time; bind them to the new one too
        for signal, receiver in (
            (identity_loaded, octoprint.server.on_identity_loaded),
            (session_protected, octoprint.server.on_session_protected),
            (user_logged_out, octoprint.server.on_user_logged_out),
            (user_loaded_from_cookie, octoprint.server.on_user_loaded_from_cookie),
        ):
            signal.connect_via(octoprint.server.app)(receiver)

        self.server = _HarnessServer(
            settings=settings,
            plugin_manager=plugin_manager,
            event_manager=event_manager,
            connectivity_checker=connectivity_checker,
            environment_detector=EnvironmentDetector(plugin_manager),
            host="127.0.0.1",
            port=self.port,
            safe_mode=None,
            allow_root=True,
        )

    def wait_for_online(self, timeout=30.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.error is not None:
                raise self.error
            if not self._thread.is_alive():
                raise RuntimeError("server thread exited before becoming online")
            try:
                response = _urlopen("/online.txt", self.port)
                try:
                    body = response.read()
                finally:
                    response.close()
            except urllib.error.HTTPError as exc:
                # HTTPError is also a file-like response; it has to be closed
                # or garbling its body triggers a ResourceWarning at GC time
                exc.close()
                time.sleep(0.02)
                continue
            except (
                urllib.error.URLError,
                ConnectionError,
                http.client.HTTPException,
                OSError,
            ):
                time.sleep(0.02)
                continue
            if body.strip() == b"online":
                return
            time.sleep(0.02)

        raise TimeoutError(f"server did not answer on port {self.port} in {timeout}s")

    def _rebind_api_globals(self):
        """Point the already imported API modules at this server's singletons.

        ``octoprint.server.api.*`` modules do ``from octoprint.server import
        printer`` at import time. The first server in a process binds those
        names for good; a later server would keep calling the first one's
        printer, event manager and so on.
        """
        rebind = (
            "analysisQueue",
            "connectivityChecker",
            "fileManager",
            "groupManager",
            "permissionManager",
            "pluginManager",
            "printer",
            "printerProfileManager",
            "slicingManager",
            "systemCommandManager",
            "userManager",
        )
        for name, module in list(sys.modules.items()):
            if name != "octoprint.server" and not name.startswith("octoprint.server.api"):
                continue
            for global_name in rebind:
                if hasattr(module, global_name):
                    setattr(module, global_name, getattr(octoprint.server, global_name))

    def close(self):
        if self._closed:
            return
        self._closed = True

        if self.server is not None:
            loop = getattr(self.server, "harness_loop", None)
            if loop is not None:
                try:
                    loop.add_callback(loop.stop)
                except Exception:
                    pass

        if self._thread is not None:
            self._thread.join(timeout=15)

        if self.server is not None:
            if self.server._server is not None:
                try:
                    self.server._server.stop()
                except Exception:
                    pass
            observer = getattr(self.server, "_watched_observer", None)
            if observer is not None:
                try:
                    observer.stop()
                    observer.join(timeout=5)
                except Exception:
                    pass

        if self.event_manager is not None:
            try:
                self.event_manager.fire(Events.SHUTDOWN)
            except Exception:
                pass
            self.event_manager.join(timeout=5)

        # the after-startup worker is a plain non-daemon thread; wait for it so
        # it cannot write to a basedir that is about to be deleted
        for thread in threading.enumerate():
            if thread is threading.current_thread():
                continue
            if thread.daemon or thread.ident in self._baseline_threads:
                continue
            thread.join(timeout=5)

        self._restore_state()

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.close()

    # -- requests -------------------------------------------------------

    def get(self, path, timeout=2.0):
        response = _urlopen(path, self.port, timeout=timeout)
        try:
            return response.status, response.read()
        finally:
            response.close()

    def port_is_open(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            return probe.connect_ex(("127.0.0.1", self.port)) == 0

    def thread_is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    # -- global state ---------------------------------------------------

    def _snapshot_state(self):
        self._snapshot = {
            "settings": octoprint.settings._instance,
            "plugin": octoprint.plugin._instance,
            "events": octoprint.events._instance,
            "app": octoprint.server.app,
            "globals": {
                name: getattr(octoprint.server, name)
                for name in _SERVER_GLOBALS
                if hasattr(octoprint.server, name)
            },
        }

    def _restore_state(self):
        if self._snapshot is None:
            return
        octoprint.settings._instance = self._snapshot["settings"]
        octoprint.plugin._instance = self._snapshot["plugin"]
        octoprint.events._instance = self._snapshot["events"]
        octoprint.server.app = self._snapshot["app"]
        for name, value in self._snapshot["globals"].items():
            setattr(octoprint.server, name, value)
        self._snapshot = None
