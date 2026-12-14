__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2014 The OctoPrint Project - Released under terms of the AGPLv3 License"

import logging
import re
import threading
import time
import weakref

import wrapt

import octoprint.access.users
import octoprint.events
import octoprint.plugin
import octoprint.printer
import octoprint.server
import octoprint.timelapse
import octoprint.vendor.sockjs.tornado
import octoprint.vendor.sockjs.tornado.proto
import octoprint.vendor.sockjs.tornado.session
import octoprint.vendor.sockjs.tornado.util
from octoprint.access.groups import GroupChangeListener
from octoprint.access.permissions import Permissions, can_for_printer
from octoprint.access.users import LoginStatusListener, SessionUser
from octoprint.events import Events
from octoprint.settings import settings
from octoprint.util import RepeatedTimer
from octoprint.util.json import dumps as json_dumps
from octoprint.util.version import get_python_version_string

_connections_lock = threading.Lock()
_connections = weakref.WeakSet()


def notify_printer_targets_changed():
    """Refreshes the printer target maps of all open SockJS connections."""
    with _connections_lock:
        connections = list(_connections)
    for connection in connections:
        try:
            connection._refresh_printer_targets()
        except Exception:
            logging.getLogger(__name__).exception(
                "Error while refreshing printer targets of socket connection"
            )


class ThreadSafeSession(octoprint.vendor.sockjs.tornado.session.Session):
    def __init__(self, conn, server, session_id, expiry=None):
        octoprint.vendor.sockjs.tornado.session.Session.__init__(
            self, conn, server, session_id, expiry=expiry
        )

    def set_handler(self, handler, start_heartbeat=True):
        if getattr(handler, "_ThreadSafeSession__orig_send_pack", None) is None:
            orig_send_pack = handler.send_pack
            mutex = threading.RLock()

            def send_pack(*args, **kwargs):
                with mutex:
                    return orig_send_pack(*args, **kwargs)

            handler.send_pack = send_pack
            handler.__orig_send_pack = orig_send_pack

        return octoprint.vendor.sockjs.tornado.session.Session.set_handler(
            self, handler, start_heartbeat=start_heartbeat
        )

    def remove_handler(self, handler):
        result = octoprint.vendor.sockjs.tornado.session.Session.remove_handler(
            self, handler
        )

        if getattr(handler, "_ThreadSafeSession__orig_send_pack", None) is not None:
            handler.send_pack = handler._ThreadSafeSession__orig_send_pack
            delattr(handler, "_ThreadSafeSession__orig_send_pack")

        return result


class JsonEncodingSessionWrapper(wrapt.ObjectProxy):
    def send_message(self, msg, stats=True, binary=False):
        self.send_jsonified(
            json_dumps(octoprint.vendor.sockjs.tornado.util.bytes_to_str(msg)),
            stats,
        )


class _PrinterStateAdapter(octoprint.printer.PrinterCallback):
    """
    Forwards one non-default printer's callbacks into a PrinterStateConnection,
    tagged with that printer's id. The connection itself stays registered
    directly on the default printer (legacy behaviour); adapters are only
    registered on additional printers.
    """

    def __init__(self, connection, printer_id):
        self._connection = connection
        self._printer_id = printer_id

    def on_printer_send_current_data(self, data):
        self._connection._send_current_for(self._printer_id, data)

    def on_printer_send_initial_data(self, data):
        self._connection._send_initial_for(self._printer_id, data)

    def on_printer_add_temperature(self, data):
        self._connection._add_temperature_for(self._printer_id, data)

    def on_printer_add_log(self, data):
        self._connection._add_log_for(self._printer_id, data)

    def on_printer_add_message(self, data):
        self._connection._add_message_for(self._printer_id, data)


class PrinterStateConnection(
    octoprint.vendor.sockjs.tornado.SockJSConnection,
    octoprint.printer.PrinterCallback,
    LoginStatusListener,
    GroupChangeListener,
):
    _event_permissions = {
        Events.USER_LOGGED_IN: [Permissions.ADMIN],
        Events.USER_LOGGED_OUT: [Permissions.ADMIN],
        "*": [],
    }

    _event_payload_processors = {
        Events.CLIENT_OPENED: [
            lambda user, payload: (
                payload if user.has_permission(Permissions.ADMIN) else {}
            )
        ],
        Events.CLIENT_AUTHED: [
            lambda user, payload: (
                payload if user.has_permission(Permissions.ADMIN) else {}
            )
        ],
        Events.CONNECTIONS_AUTOREFRESHED: [
            lambda user, payload: (
                payload if user.has_permission(Permissions.CONNECTION) else {}
            )
        ],
        "*": [],
    }

    # FIXME permissions should be overridable from plugins, this special case stuff here is a hack
    _emit_permissions = {
        "connected": [],
        "reauthRequired": [],
        "plugin": lambda payload: (
            []
            if payload.get("plugin") in ("backup", "softwareupdate")
            and settings().getBoolean(["server", "firstRun"])
            else [Permissions.STATUS]
        ),
        "*": [Permissions.STATUS],
    }

    _unauthed_backlog_max = 100

    def __init__(
        self,
        printer,
        fileManager,
        analysisQueue,
        userManager,
        groupManager,
        eventManager,
        pluginManager,
        connectivityChecker,
        session,
        printers=None,
    ):
        if isinstance(session, octoprint.vendor.sockjs.tornado.session.Session):
            session = JsonEncodingSessionWrapper(session)

        octoprint.vendor.sockjs.tornado.SockJSConnection.__init__(self, session)

        self._logger = logging.getLogger(__name__)

        self._temperatureBacklog = []
        self._temperatureBacklogMutex = threading.Lock()
        self._logBacklog = []
        self._logBacklogMutex = threading.Lock()
        self._messageBacklog = []
        self._messageBacklogMutex = threading.Lock()

        self._unauthed_backlog = []
        self._unauthed_backlog_mutex = threading.RLock()

        self._printer = printer
        self._fileManager = fileManager
        self._analysisQueue = analysisQueue
        self._userManager = userManager
        self._groupManager = groupManager
        self._eventManager = eventManager
        self._pluginManager = pluginManager
        self._connectivityChecker = connectivityChecker

        self._remoteAddress = None
        self._user = self._userManager.anonymous_user_factory()

        self._throttle_factor = 1
        self._last_current = 0
        self._base_rate_limit = 0.5

        self._held_back_current = None
        self._held_back_mutex = threading.RLock()
        self._targets_lock = threading.RLock()

        # multi-printer multiplexing: targets, per-printer backlogs/throttle/subscription
        self._printerRegistry = printers
        if printers is not None and len(printers) > 0:
            self._printerTargets = dict(printers.items())
        else:
            self._printerTargets = {"default": printer}
        self._subscribedPrinters = {"default"}
        self._printerAdapters = {
            pid: _PrinterStateAdapter(self, pid)
            for pid in self._printerTargets
            if pid != "default"
        }
        self._temperatureBacklogByPrinter = {}
        self._logBacklogByPrinter = {}
        self._messageBacklogByPrinter = {}
        self._lastCurrentByPrinter = {}
        self._heldBackByPrinter = {}
        self._initialDataSentByPrinter = {}

        self._register_hooks = self._pluginManager.get_hooks(
            "octoprint.server.sockjs.register"
        )
        self._authed_hooks = self._pluginManager.get_hooks(
            "octoprint.server.sockjs.authed"
        )
        self._emit_hooks = self._pluginManager.get_hooks("octoprint.server.sockjs.emit")

        self._registered = False
        self._authed = False
        self._initial_data_sent = False

        self._subscriptions_active = False
        self._subscriptions = {"state": False, "plugins": [], "events": []}

        self._keep_alive = RepeatedTimer(
            60, self._keep_alive_callback, condition=lambda: self._authed
        )
        with _connections_lock:
            _connections.add(self)

    def _can_receive_printer_state(self, printer_id):
        return (
            self._user is not None
            and self._user.has_permission(Permissions.STATUS)
            and can_for_printer(self._user, Permissions.STATUS, printer_id)
        )

    def _printer_restriction_allows(self, printer_id):
        from octoprint.server.util.printer_resolution import has_printer_restriction

        if not has_printer_restriction(self._user, printer_id):
            return True
        return can_for_printer(self._user, Permissions.STATUS, printer_id)

    def _listable_printer(self, printer_id):
        return self._printer_restriction_allows(printer_id)

    def _subscription_allows_printer(self, printer_id):
        if getattr(self._user, "is_anonymous", False):
            # the browser may subscribe before its auth message arrives; the
            # send paths still enforce STATUS once the user is known
            return self._printer_restriction_allows(printer_id)
        return self._can_receive_printer_state(printer_id)

    def _reconcile_subscribed_printers(self):
        state = self._subscriptions.get("state")
        if not isinstance(state, dict) or not isinstance(state.get("printers"), list):
            return
        allowed = [
            pid
            for pid in state["printers"]
            if pid in self._printerTargets and self._subscription_allows_printer(pid)
        ]
        state["printers"] = allowed
        self._subscribedPrinters = set(allowed)

    @staticmethod
    def _get_remote_address(info):
        from octoprint.util.net import (
            get_http_client_ip,
            usable_trusted_proxies_from_settings,
        )

        trusted_proxies = usable_trusted_proxies_from_settings(settings())

        return get_http_client_ip(
            info.ip, info.headers.get("X-Forwarded-For"), trusted_proxies
        )

    def _keep_alive_callback(self):
        if not self._authed:
            return
        if not isinstance(self._user, SessionUser):
            return
        self._logger.debug(
            f"Browser session of {self._user.get_name()} still active, keeping it alive"
        )
        self._user.touch()

    def __str__(self):
        if self._remoteAddress:
            return f"{self!r} connected to {self._remoteAddress}"
        else:
            return f"Unconnected {self!r}"

    def on_open(self, info):
        self._pluginManager.register_message_receiver(self.on_plugin_message)
        self._remoteAddress = self._get_remote_address(info)
        self._logger.info("New connection from client: %s" % self._remoteAddress)

        self._userManager.register_login_status_listener(self)
        self._groupManager.register_listener(self)

        plugin_signature = lambda impl: "{}:{}".format(
            impl._identifier, impl._plugin_version
        )
        template_plugins = list(
            map(
                plugin_signature,
                self._pluginManager.get_implementations(octoprint.plugin.TemplatePlugin),
            )
        )
        asset_plugins = list(
            map(
                plugin_signature,
                self._pluginManager.get_implementations(octoprint.plugin.AssetPlugin),
            )
        )
        ui_plugins = sorted(set(template_plugins + asset_plugins))

        import hashlib

        plugin_hash = hashlib.md5(usedforsecurity=False)
        plugin_hash.update(",".join(ui_plugins).encode("utf-8"))

        config_hash = settings().config_hash

        # connected => update the API key, might be necessary if the client was left open while the server restarted
        self._emit(
            "connected",
            {
                "version": octoprint.server.VERSION,
                "display_version": octoprint.server.DISPLAY_VERSION,
                "branch": octoprint.server.BRANCH,
                "python_version": get_python_version_string(),
                "plugin_hash": plugin_hash.hexdigest(),
                "config_hash": config_hash,
                "debug": octoprint.server.debug,
                "safe_mode": octoprint.server.safe_mode,
                "online": self._connectivityChecker.online,
                "permissions": [permission.as_dict() for permission in Permissions.all()],
                "printers": [
                    {
                        "id": pid,
                        "name": getattr(target, "printer_name", None) or pid,
                        "default": pid == "default",
                    }
                    for pid, target in self._printerTargets.items()
                    if self._listable_printer(pid)
                ],
            },
        )

        self._eventManager.fire(
            Events.CLIENT_OPENED, {"remoteAddress": self._remoteAddress}
        )
        self._register()

    def on_close(self):
        self._user = self._userManager.anonymous_user_factory()
        self._groupManager.unregister_listener(self)
        self._userManager.unregister_login_status_listener(self)

        self._unregister()
        self._eventManager.fire(
            Events.CLIENT_CLOSED, {"remoteAddress": self._remoteAddress}
        )

        self._logger.info("Client connection closed: %s" % self._remoteAddress)

        self._on_logout()
        self._remoteAddress = None
        self._pluginManager.unregister_message_receiver(self.on_plugin_message)
        with _connections_lock:
            _connections.discard(self)

    def on_message(self, message):
        try:
            import json

            message = json.loads(message)
        except Exception:
            self._logger.warning(
                "Invalid JSON received from client {}, ignoring: {!r}".format(
                    self._remoteAddress, message
                )
            )
            return

        if "auth" in message:
            try:
                parts = message["auth"].split(":")
                if not len(parts) == 2:
                    raise ValueError()
            except ValueError:
                self._logger.warning(
                    "Got invalid auth message from client {}, ignoring".format(
                        self._remoteAddress
                    )
                )
            else:
                user_id, user_session = parts

                if self._userManager.validate_user_session(user_id, user_session):
                    user = self._userManager.find_user(
                        userid=user_id, session=user_session
                    )
                    self._on_login(user)
                else:
                    self._logger.warning(f"Unknown user/session combo for user {user_id}")
                    self._on_logout()
                    self._sendReauthRequired("stale")

            self._register()

        elif "throttle" in message:
            try:
                throttle = int(message["throttle"])
                if throttle < 1:
                    raise ValueError()
            except ValueError:
                self._logger.warning(
                    "Got invalid throttle factor from client {}, ignoring: {!r}".format(
                        self._remoteAddress, message["throttle"]
                    )
                )
            else:
                self._throttle_factor = throttle
                self._logger.debug(
                    "Set throttle factor for client {} to {}".format(
                        self._remoteAddress, self._throttle_factor
                    )
                )

        elif "subscribe" in message:
            if not self._subscriptions_active:
                self._subscriptions_active = True
                self._logger.debug("Client makes use of subscriptions")

            try:
                self._refresh_printer_targets()
                subscribe = message["subscribe"]

                state = subscribe.get("state", False)
                if isinstance(state, bool):
                    if state:
                        state = {"logs": True, "messages": False, "printers": ["default"]}
                elif isinstance(state, dict):
                    logs = pattern_or_boolean(state.get("logs", False))
                    messages = pattern_or_boolean(state.get("messages", False))
                    printers_sub = state.get("printers")
                    if printers_sub == "all":
                        printers_list = sorted(
                            pid
                            for pid in self._printerTargets
                            if self._subscription_allows_printer(pid)
                        )
                    elif isinstance(printers_sub, (list, tuple)):
                        printers_list = [
                            pid
                            for pid in printers_sub
                            if pid in self._printerTargets
                            and self._subscription_allows_printer(pid)
                        ]
                    else:
                        printers_list = (
                            ["default"]
                            if self._subscription_allows_printer("default")
                            else []
                        )
                    state = {
                        "logs": logs,
                        "messages": messages,
                        "printers": printers_list,
                    }
                    # clients may include a resend nonce to force a fresh
                    # history push (e.g. after switching the selected printer
                    # in a multi-printer setup); keep it so the change
                    # detection below notices the subscription changed
                    if "resend" in subscribe.get("state", {}):
                        state["resend"] = subscribe["state"]["resend"]

                plugins = list_or_boolean(subscribe.get("plugins", []))
                events = list_or_boolean(subscribe.get("events", []))

            except ValueError as e:
                self._logger.warning(
                    "Got invalid subscription message from client {}, ignoring: {!r} ({}) ".format(
                        self._remoteAddress, message["subscribe"], str(e)
                    )
                )
            else:
                old_state = self._subscriptions["state"]
                self._subscriptions["state"] = state
                self._subscriptions["plugins"] = plugins
                self._subscriptions["events"] = events

                if isinstance(state, dict):
                    subscribed = state.get("printers") or []
                    self._subscribedPrinters = {
                        pid
                        for pid in subscribed
                        if pid in self._printerTargets
                        and self._subscription_allows_printer(pid)
                    }
                else:
                    self._subscribedPrinters = {"default"}

                if state and state != old_state:
                    # state is requested and was changed from previous state
                    # we should send a history message to send the update data
                    for pid in sorted(self._subscribedPrinters):
                        target = self._printerTargets.get(pid, self._printer)
                        callback = (
                            self if pid == "default" else self._printerAdapters.get(pid)
                        )
                        if callback is not None:
                            target.send_initial_callback(callback)
                elif old_state and not state:
                    # we no longer should send state updates
                    self._initial_data_sent = False
                    self._initialDataSentByPrinter = {}

    def _temp_backlog(self, printer_id):
        if printer_id == "default":
            return self._temperatureBacklog
        return self._temperatureBacklogByPrinter.setdefault(printer_id, [])

    def _log_backlog(self, printer_id):
        if printer_id == "default":
            return self._logBacklog
        return self._logBacklogByPrinter.setdefault(printer_id, [])

    def _message_backlog(self, printer_id):
        if printer_id == "default":
            return self._messageBacklog
        return self._messageBacklogByPrinter.setdefault(printer_id, [])

    def _drain_backlog(self, printer_id, kind):
        if kind == "temperature":
            with self._temperatureBacklogMutex:
                drained = self._temp_backlog(printer_id)
                if printer_id == "default":
                    self._temperatureBacklog = []
                else:
                    self._temperatureBacklogByPrinter[printer_id] = []
                return drained
        if kind == "log":
            with self._logBacklogMutex:
                drained = self._log_backlog(printer_id)
                if printer_id == "default":
                    self._logBacklog = []
                else:
                    self._logBacklogByPrinter[printer_id] = []
                return drained
        with self._messageBacklogMutex:
            drained = self._message_backlog(printer_id)
            if printer_id == "default":
                self._messageBacklog = []
            else:
                self._messageBacklogByPrinter[printer_id] = []
            return drained

    def on_printer_send_current_data(self, data):
        printer_id = (
            data.get("printer_id", "default") if isinstance(data, dict) else "default"
        )
        self._send_current_for(printer_id, data)

    def _send_current_for(self, printer_id, data):
        if not self._can_receive_printer_state(printer_id):
            return

        if printer_id not in self._subscribedPrinters:
            return

        if self._subscriptions_active and not self._subscriptions["state"]:
            return

        initial_sent = (
            self._initial_data_sent
            if printer_id == "default"
            else self._initialDataSentByPrinter.get(printer_id, False)
        )
        if not initial_sent:
            self._logger.debug("Initial data not yet send, dropping current message")
            return

        target = self._printerTargets.get(printer_id, self._printer)

        # make sure we rate limit the updates according to our throttle factor (per printer)
        with self._held_back_mutex:
            held = self._heldBackByPrinter.get(printer_id)
            if held is not None:
                held.cancel()
                self._heldBackByPrinter[printer_id] = None
            if printer_id == "default" and self._held_back_current is not None:
                self._held_back_current.cancel()
                self._held_back_current = None

            now = time.time()
            last_current = self._lastCurrentByPrinter.get(
                printer_id, self._last_current if printer_id == "default" else 0
            )
            delta = last_current + self._base_rate_limit * self._throttle_factor - now
            if delta > 0:
                timer = threading.Timer(
                    delta, lambda: self._send_current_for(printer_id, data)
                )
                self._heldBackByPrinter[printer_id] = timer
                if printer_id == "default":
                    self._held_back_current = timer
                timer.start()
                return

        self._lastCurrentByPrinter[printer_id] = now
        if printer_id == "default":
            self._last_current = now

        temperatures = self._drain_backlog(printer_id, "temperature")
        logs = self._drain_backlog(printer_id, "log")
        messages = self._drain_backlog(printer_id, "message")

        busy_files = [
            {"origin": v[0], "path": v[1]} for v in self._fileManager.get_busy_files()
        ]
        if (
            "job" in data
            and data["job"] is not None
            and "file" in data["job"]
            and "path" in data["job"]["file"]
            and "origin" in data["job"]["file"]
            and data["job"]["file"]["path"] is not None
            and data["job"]["file"]["origin"] is not None
            and (target.is_printing() or target.is_paused())
        ):
            busy_files.append(
                {
                    "origin": data["job"]["file"]["origin"],
                    "path": data["job"]["file"]["path"],
                }
            )

        if printer_id != "default":
            data["printer_id"] = printer_id

        data.update(
            {
                "serverTime": time.time(),
                "temps": temperatures,
                "busyFiles": busy_files,
                "markings": list(target.get_markings()),
            }
        )
        if self._user.has_permission(Permissions.MONITOR_TERMINAL):
            data.update(
                {
                    "logs": self._filter_logs(logs),
                    "messages": self._filter_messages(messages),
                }
            )
        self._emit("current", payload=data)

    def on_printer_send_initial_data(self, data):
        printer_id = (
            data.get("printer_id", "default") if isinstance(data, dict) else "default"
        )
        self._send_initial_for(printer_id, data)

    def _send_initial_for(self, printer_id, data):
        if not self._can_receive_printer_state(printer_id):
            return
        if printer_id == "default":
            self._initial_data_sent = True
        self._initialDataSentByPrinter[printer_id] = True
        if printer_id not in self._subscribedPrinters:
            return
        if self._subscriptions_active and not self._subscriptions["state"]:
            self._logger.debug("Not subscribed to state, dropping history")
            return

        data_to_send = dict(data)
        if printer_id != "default":
            data_to_send["printer_id"] = printer_id

        data_to_send["serverTime"] = time.time()
        if self._user.has_permission(Permissions.MONITOR_TERMINAL):
            data_to_send["logs"] = self._filter_logs(data_to_send.get("logs", []))
            data_to_send["messages"] = self._filter_messages(
                data_to_send.get("messages", [])
            )
        else:
            # never leak terminal logs or firmware messages to clients without
            # MONITOR_TERMINAL, not even unfiltered in the initial state
            data_to_send.pop("logs", None)
            data_to_send.pop("messages", None)
        self._emit("history", payload=data_to_send)

    def _filter_state_subscription(self, sub, lines):
        if not self._subscriptions_active:
            return lines

        if sub not in self._subscriptions["state"]:
            return lines

        subscription = self._subscriptions["state"][sub]
        return filter_lines(lines, subscription)

    def _filter_logs(self, logs):
        return self._filter_state_subscription("logs", logs)

    def _filter_messages(self, messages):
        return self._filter_state_subscription("messages", messages)

    def sendEvent(self, type, payload=None):
        permissions = self._event_permissions.get(type, self._event_permissions["*"])
        permissions = [x(self._user) if callable(x) else x for x in permissions]
        if not self._user or not all(self._user.has_permission(p) for p in permissions):
            return

        processors = self._event_payload_processors.get(
            type, self._event_payload_processors["*"]
        )
        for processor in processors:
            payload = processor(self._user, payload)

        self._emit("event", payload={"type": type, "payload": payload})

    def sendTimelapseConfig(self, timelapseConfig):
        self._emit("timelapse", payload=timelapseConfig)

    def sendSlicingProgress(
        self, slicer, source_location, source_path, dest_location, dest_path, progress
    ):
        self._emit(
            "slicingProgress",
            payload={
                "slicer": slicer,
                "source_location": source_location,
                "source_path": source_path,
                "dest_location": dest_location,
                "dest_path": dest_path,
                "progress": progress,
            },
        )

    def sendRenderProgress(self, progress):
        self._emit("renderProgress", {"progress": progress})

    def on_plugin_message(self, plugin, data, permissions=None):
        if (
            self._subscriptions_active
            and self._subscriptions["plugins"] is not None
            and plugin not in self._subscriptions["plugins"]
        ):
            return

        self._emit(
            "plugin", payload={"plugin": plugin, "data": data}, permissions=permissions
        )

    def on_printer_add_log(self, data):
        self._add_log_for("default", data)

    def on_printer_add_message(self, data):
        self._add_message_for("default", data)

    def on_printer_add_temperature(self, data):
        self._add_temperature_for("default", data)

    def _add_log_for(self, printer_id, data):
        if not self._printer_restriction_allows(printer_id):
            return
        with self._logBacklogMutex:
            self._log_backlog(printer_id).append(data)

    def _add_message_for(self, printer_id, data):
        if not self._printer_restriction_allows(printer_id):
            return
        with self._messageBacklogMutex:
            self._message_backlog(printer_id).append(data)

    def _add_temperature_for(self, printer_id, data):
        if not self._printer_restriction_allows(printer_id):
            return
        with self._temperatureBacklogMutex:
            self._temp_backlog(printer_id).append(data)

    def on_user_logged_out(self, user, stale=False):
        if (
            user.get_id() == self._user.get_id()
            and hasattr(user, "session")
            and hasattr(self._user, "session")
            and user.session == self._user.session
        ):
            self._logger.info(f"User {user.get_id()} logged out, logging out on socket")
            self._on_logout()

            if stale:
                self._sendReauthRequired("stale")
            else:
                self._sendReauthRequired("logout")

    def on_user_modified(self, user):
        if user.get_id() == self._user.get_id():
            self._sendReauthRequired("modified")

    def on_user_removed(self, userid):
        if self._user.get_id() == userid:
            self._logger.info(f"User {userid} deleted, logging out on socket")
            self._on_logout()
            self._sendReauthRequired("removed")

    def on_group_permissions_changed(self, group, added=None, removed=None):
        if self._user.is_anonymous and group == self._groupManager.guest_group:
            self._sendReauthRequired("modified")

    def on_group_subgroups_changed(self, group, added=None, removed=None):
        if self._user.is_anonymous and group == self._groupManager.guest_group:
            self._sendReauthRequired("modified")

    def _onEvent(self, event, payload):
        if (
            self._subscriptions_active
            and self._subscriptions["events"] is not None
            and event not in self._subscriptions["events"]
        ):
            return

        self.sendEvent(event, payload)

    def _remove_printer_target(self, pid):
        with self._targets_lock:
            old = self._printerTargets.pop(pid, None)
            adapter = self._printerAdapters.pop(pid, None)
            if adapter is not None and old is not None and self._registered:
                try:
                    old.unregister_callback(adapter)
                except Exception:
                    self._logger.exception(
                        "Error while unregistering socket adapter for removed printer %s",
                        pid,
                    )
            self._subscribedPrinters.discard(pid)
            with self._held_back_mutex:
                timer = self._heldBackByPrinter.pop(pid, None)
                if timer is not None:
                    timer.cancel()
            self._temperatureBacklogByPrinter.pop(pid, None)
            self._logBacklogByPrinter.pop(pid, None)
            self._messageBacklogByPrinter.pop(pid, None)
            self._lastCurrentByPrinter.pop(pid, None)
            self._initialDataSentByPrinter.pop(pid, None)
            state = self._subscriptions.get("state")
            if isinstance(state, dict) and isinstance(state.get("printers"), list):
                printers = [p for p in state["printers"] if p != pid]
                if printers:
                    state["printers"] = printers
                    self._subscribedPrinters = set(printers)
                else:
                    state["printers"] = ["default"]
                    self._subscribedPrinters = (
                        {"default"}
                        if self._can_receive_printer_state("default")
                        else set()
                    )

    def _refresh_printer_targets(self):
        """Reconciles this socket's printer targets with the live registry."""
        reg = self._printerRegistry
        if reg is None:
            reg = getattr(octoprint.server, "printers", None)
        if reg is None:
            return
        current = dict(reg.items())
        with self._targets_lock:
            for pid in list(self._printerTargets.keys()):
                if pid == "default":
                    continue
                if pid not in current:
                    self._remove_printer_target(pid)
            for pid, target in current.items():
                if pid in self._printerTargets or pid == "default":
                    continue
                self._printerTargets[pid] = target
                adapter = _PrinterStateAdapter(self, pid)
                self._printerAdapters[pid] = adapter
                self._logger.debug(
                    "Registered adapter for dynamically added printer %s", pid
                )
                if self._registered:
                    target.register_callback(adapter)
                    if (
                        pid in self._subscribedPrinters
                        and self._can_receive_printer_state(pid)
                    ):
                        target.send_initial_callback(adapter)

    def _register(self):
        """Register this socket with the system if STATUS permission is available."""

        proceed = True
        for name, hook in self._register_hooks.items():
            try:
                proceed = proceed and hook(self, self._user)
            except Exception:
                self._logger.exception(
                    f"Error processing register hook handler for plugin {name}",
                    extra={"plugin": name},
                )

        if not proceed:
            return

        if self._registered:
            return

        if not self._user.has_permission(Permissions.STATUS):
            return

        self._refresh_printer_targets()

        # printer
        self._printer.register_callback(self)
        self._printer.send_initial_callback(self)
        for pid, adapter in self._printerAdapters.items():
            target = self._printerTargets.get(pid)
            if target is not None:
                target.register_callback(adapter)
                if pid in self._subscribedPrinters:
                    target.send_initial_callback(adapter)

        # files
        self._fileManager.register_slicingprogress_callback(self)

        # events
        for event in octoprint.events.all_events():
            self._eventManager.subscribe(event, self._onEvent)

        # timelapse
        octoprint.timelapse.register_callback(self)
        octoprint.timelapse.notify_callback(self, timelapse=octoprint.timelapse.current)
        if octoprint.timelapse.current_render_job is not None:
            # This is a horrible hack for now to allow displaying a notification that a render job is still
            # active in the backend on a fresh connect of a client. This needs to be substituted with a proper
            # job management for timelapse rendering, analysis stuff etc that also gets cancelled when prints
            # start and so on.
            #
            # For now this is the easiest way though to at least inform the user that a timelapse is still ongoing.
            #
            # TODO remove when central job management becomes available and takes care of this for us
            self.sendEvent(
                Events.MOVIE_RENDERING, payload=octoprint.timelapse.current_render_job
            )
        self._registered = True

    def _unregister(self):
        """Unregister this socket from the system"""

        self._printer.unregister_callback(self)
        for pid, adapter in getattr(self, "_printerAdapters", {}).items():
            target = self._printerTargets.get(pid)
            if target is not None:
                target.unregister_callback(adapter)
        self._fileManager.unregister_slicingprogress_callback(self)
        octoprint.timelapse.unregister_callback(self)
        for event in octoprint.events.all_events():
            self._eventManager.unsubscribe(event, self._onEvent)

    def _reregister(self):
        """Unregister and register again"""
        self._unregister()
        self._register()

    def _sendReauthRequired(self, reason):
        self._emit("reauthRequired", payload={"reason": reason})

    def _emit(self, type, payload=None, permissions=None):
        proceed = True
        for name, hook in self._emit_hooks.items():
            try:
                proceed = proceed and hook(self, self._user, type, payload)
            except Exception:
                self._logger.exception(
                    f"Error processing emit hook handler from plugin {name}",
                    extra={"plugin": name},
                )

        if not proceed:
            return

        if permissions is None:
            permissions = self._emit_permissions.get(type, self._emit_permissions["*"])
            permissions = (
                permissions(payload) if callable(permissions) else list(permissions)
            )

        if not self._user or not all(self._user.has_permission(p) for p in permissions):
            if not self._authed:
                with self._unauthed_backlog_mutex:
                    if len(self._unauthed_backlog) < self._unauthed_backlog_max:
                        self._unauthed_backlog.append((type, payload))
                        self._logger.debug(
                            "Socket message held back until permissions cleared, added to backlog: {}".format(
                                type
                            )
                        )
                    else:
                        self._logger.debug(
                            "Socket message held back, but backlog full. Throwing message away: {}".format(
                                type
                            )
                        )
            return

        self._do_emit(type, payload)

    def _do_emit(self, type, payload):
        try:
            self.send({type: payload})
        except Exception as e:
            if self._logger.isEnabledFor(logging.DEBUG):
                self._logger.exception(
                    f"Could not send message to client {self._remoteAddress}"
                )
            else:
                self._logger.warning(
                    "Could not send message to client {}: {}".format(
                        self._remoteAddress, e
                    )
                )

    def _on_login(self, user):
        self._user = user
        self._logger.info(
            "User {} logged in on the socket from client {}".format(
                user.get_name(), self._remoteAddress
            )
        )
        self._authed = True
        self._reconcile_subscribed_printers()

        if not self._keep_alive.is_alive():
            self._keep_alive.start()

        for name, hook in self._authed_hooks.items():
            try:
                hook(self, self._user)
            except Exception:
                self._logger.exception(
                    f"Error processing authed hook handler for plugin {name}",
                    extra={"plugin": name},
                )

        # if we have a backlog from being unauthed, process that now
        with self._unauthed_backlog_mutex:
            backlog = self._unauthed_backlog
            self._unauthed_backlog = []

        if len(backlog):
            self._logger.debug(
                "Sending {} messages on the socket that were held back".format(
                    len(backlog)
                )
            )
            for message, payload in backlog:
                self._do_emit(message, payload)

        # trigger ClientAuthed event
        octoprint.events.eventManager().fire(
            octoprint.events.Events.CLIENT_AUTHED,
            payload={"username": user.get_name(), "remoteAddress": self._remoteAddress},
        )

    def _on_logout(self):
        self._user = self._userManager.anonymous_user_factory()
        self._authed = False

        for name, hook in self._authed_hooks.items():
            try:
                hook(self, self._user)
            except Exception:
                self._logger.exception(
                    f"Error processing authed hook handler for plugin {name}",
                    extra={"plugin": name},
                )


def list_or_boolean(value):
    if isinstance(value, list):
        return value
    elif isinstance(value, bool):
        return [] if not value else None
    else:
        raise ValueError("value must be a list or boolean")


STAR_REDUCER = re.compile(r"\*+")


def to_pattern(value: str, before: bool = False, after: bool = False):
    pattern = re.escape(value)
    if before:
        pattern = ".*" + pattern
    if after:
        pattern += ".*"
    return re.compile(pattern)


def pattern_or_boolean(value):
    if isinstance(value, str):
        value = value.strip()
        if not value:
            # empty string -> we consider that a "match everything"
            return True

        value = STAR_REDUCER.sub("*", value)
        if value == "*":
            # a single * means we match everything, so just subscribe to everything
            return True

        star_before = star_after = False
        if value.startswith("*"):
            star_before = True
            value = value[1:]
        if value.endswith("*"):
            star_after = True
            value = value[:-1]

        if "*" in value:
            raise ValueError(
                "pattern only supports * at start and/or end, not in between"
            )

        if not (star_before ^ star_after):
            # simple search string if no star or both stars
            return value

        try:
            return to_pattern(value, before=star_before, after=star_after)
        except Exception as exc:
            raise ValueError("cannot compile pattern to regex") from exc

    elif isinstance(value, bool):
        return value

    else:
        raise ValueError("value must be a string or boolean")


def filter_lines(lines, sub):
    if sub is True:
        return lines
    elif isinstance(sub, str):
        return [line for line in lines if sub in line]
    elif isinstance(sub, re.Pattern):
        return [line for line in lines if sub.fullmatch(line)]
    else:
        return []
