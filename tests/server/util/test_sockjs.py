import logging
import re
import time
from unittest import mock

import pytest

from octoprint.access.permissions import Permissions
from octoprint.access.users import AnonymousUser, SessionUser, User
from octoprint.events import Events
from octoprint.server.util.sockjs import (
    JsonEncodingSessionWrapper,
    PrinterStateConnection,
    ThreadSafeSession,
    filter_lines,
    list_or_boolean,
    pattern_or_boolean,
    to_pattern,
)

LINES = ["1 2 3", "foo bar fnord", "a b cdef ghi"]


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param(False, False, id="False"),
        pytest.param(True, True, id="True"),
        pytest.param("", True, id="empty string"),
        pytest.param("  \t \r\n", True, id="only whitespace"),
        pytest.param("*", True, id="single star"),
        pytest.param("***", True, id="multi star"),
        pytest.param("foo", "foo", id="simple string"),
        pytest.param("*foo*", "foo", id="valid pattern turns string"),
        pytest.param(
            "****foo*****",
            "foo",
            id="valid pattern w/ multi star turns string",
        ),
        pytest.param("*foo", ".*foo", id="valid suffix pattern"),
        pytest.param("foo*", "foo.*", id="valid prefix pattern"),
        pytest.param("*foo.+bar$", r".*foo\.\+bar\$", id="attempted regex injection"),
    ],
)
def test_fnmatch_or_boolean(value, expected):
    actual = pattern_or_boolean(value)
    if isinstance(actual, re.Pattern):
        assert actual.pattern == expected
    else:
        assert actual == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="None"),
        pytest.param(1, id="neither str nor bool"),
        pytest.param("a*b", id="no stars in between"),
    ],
)
def test_fnmatch_or_boolean_error(value):
    with pytest.raises(ValueError):
        pattern_or_boolean(value)


@pytest.mark.parametrize(
    "sub, expected",
    [
        pytest.param(True, LINES, id="match everything"),
        pytest.param("f", LINES[1:], id="substring match"),
        pytest.param(" ", LINES, id="substring match in all lines"),
        pytest.param("foo", LINES[1:2], id="longer substring match"),
        pytest.param(to_pattern("foo", after=True), LINES[1:2], id="suffix match"),
        pytest.param(to_pattern("fnord", before=True), LINES[1:2], id="prefix match"),
        pytest.param(to_pattern("bar", after=True), [], id="unsuccessful suffix match"),
        pytest.param(to_pattern("bar", before=True), [], id="unsuccessful prefix match"),
    ],
)
def test_filter_lines(sub, expected):
    actual = filter_lines(LINES, sub)
    assert actual == expected


@pytest.mark.parametrize(
    "value, before, after, expected",
    [
        pytest.param("foo", False, False, "foo"),
        pytest.param("foo", False, True, "foo.*"),
        pytest.param("foo", True, False, ".*foo"),
        pytest.param("foo", True, True, ".*foo.*"),
        pytest.param("^foo.*bar", False, False, r"\^foo\.\*bar"),
    ],
)
def test_to_pattern(value, before, after, expected):
    actual = to_pattern(value, before=before, after=after)
    assert actual.pattern == expected


##~~ list_or_boolean


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param([], [], id="empty list"),
        pytest.param(["a", "b"], ["a", "b"], id="list"),
        pytest.param(True, None, id="True means everything"),
        pytest.param(False, [], id="False means nothing"),
    ],
)
def test_list_or_boolean(value, expected):
    assert list_or_boolean(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("string", id="string"),
        pytest.param(1, id="int"),
        pytest.param(None, id="None"),
        pytest.param({"a": 1}, id="dict"),
    ],
)
def test_list_or_boolean_invalid(value):
    with pytest.raises(ValueError):
        list_or_boolean(value)


##~~ session wrappers


class _SessionStub:
    """Minimal object standing in for a SockJS session."""

    def __init__(self):
        self.is_closed = False
        self.messages = []
        self.jsonified = []

    def send_message(self, message, binary=False):
        self.messages.append(message)

    def send_jsonified(self, message, stats=True):
        self.jsonified.append((message, stats))


def test_json_encoding_session_wrapper():
    stub = _SessionStub()
    session = JsonEncodingSessionWrapper(stub)

    session.send_message(b"hello")
    session.send_message("wörld", stats=False)

    assert stub.jsonified == [('"hello"', True), ('"w\\u00f6rld"', False)]
    assert stub.messages == []


class _SendPackHandler:
    def __init__(self):
        self.calls = []

    def send_pack(self, *args, **kwargs):
        self.calls.append((args, kwargs))


def test_thread_safe_session_wraps_send_pack():
    session = object.__new__(ThreadSafeSession)
    handler = _SendPackHandler()
    original = handler.send_pack

    with mock.patch(
        "octoprint.vendor.sockjs.tornado.session.Session.set_handler",
        return_value=True,
    ) as set_handler:
        assert session.set_handler(handler) is True

    assert set_handler.call_count == 1
    assert handler.send_pack != original
    assert getattr(handler, "_ThreadSafeSession__orig_send_pack", None) == original

    handler.send_pack("payload")
    assert handler.calls == [(("payload",), {})]


def test_thread_safe_session_restores_send_pack():
    session = object.__new__(ThreadSafeSession)
    handler = _SendPackHandler()
    original = handler.send_pack

    with (
        mock.patch(
            "octoprint.vendor.sockjs.tornado.session.Session.set_handler",
            return_value=True,
        ),
        mock.patch(
            "octoprint.vendor.sockjs.tornado.session.Session.remove_handler",
            return_value=True,
        ),
    ):
        session.set_handler(handler)
        session.set_handler(handler)
        session.remove_handler(handler)

    assert handler.send_pack == original


##~~ PrinterStateConnection helpers


def _user(*permissions, printer_permissions=None):
    return User(
        "test",
        "hash",
        True,
        list(permissions),
        groups=[],
        printer_permissions=printer_permissions,
    )


def make_connection(user=None, session=None, hooks=None, printers=None):
    """Create a PrinterStateConnection with mocked collaborators, no server."""
    session = session if session is not None else _SessionStub()

    printer = mock.MagicMock()
    printer.get_markings.return_value = []
    printer.is_printing.return_value = False
    printer.is_paused.return_value = False

    file_manager = mock.MagicMock()
    file_manager.get_busy_files.return_value = []

    user_manager = mock.MagicMock()
    user_manager.anonymous_user_factory.return_value = AnonymousUser(groups=[])

    plugin_manager = mock.MagicMock()
    plugin_manager.get_hooks.side_effect = lambda name: (hooks or {}).get(name, {})

    connectivity_checker = mock.MagicMock()
    connectivity_checker.online = True

    with mock.patch("octoprint.server.util.sockjs.RepeatedTimer"):
        connection = PrinterStateConnection(
            printer,
            file_manager,
            mock.MagicMock(),
            user_manager,
            mock.MagicMock(),
            mock.MagicMock(),
            plugin_manager,
            connectivity_checker,
            session,
            printers=printers,
        )

    if user is not None:
        connection._user = user

    return connection


def test_emit_connected_works_without_permissions():
    connection = make_connection()

    connection._emit("connected", {"version": "1.0"})

    assert connection.session.messages == [{"connected": {"version": "1.0"}}]
    assert connection._unauthed_backlog == []


def test_emit_drops_and_backlogs_for_unauthed_user():
    connection = make_connection()

    connection._emit("current", {"state": "operational"})

    assert connection.session.messages == []
    assert connection._unauthed_backlog == [("current", {"state": "operational"})]


def test_emit_backlog_is_limited():
    connection = make_connection()
    connection._unauthed_backlog_max = 2

    for index in range(5):
        connection._emit("current", {"index": index})

    assert [payload["index"] for _, payload in connection._unauthed_backlog] == [0, 1]
    assert connection.session.messages == []


def test_emit_does_not_backlog_authed_user_without_permission():
    connection = make_connection()
    connection._authed = True

    connection._emit("current", {"state": "operational"})

    assert connection.session.messages == []
    assert connection._unauthed_backlog == []


def test_emit_hook_can_veto():
    connection = make_connection(
        user=_user(Permissions.STATUS),
        hooks={"octoprint.server.sockjs.emit": {"plugin": lambda *a: False}},
    )

    connection._emit("connected", {"version": "1.0"})

    assert connection.session.messages == []


def test_emit_hook_error_does_not_block():
    def broken_hook(*args):
        raise RuntimeError("nope")

    connection = make_connection(
        user=_user(Permissions.STATUS),
        hooks={"octoprint.server.sockjs.emit": {"plugin": broken_hook}},
    )

    connection._emit("connected", {"version": "1.0"})

    assert connection.session.messages == [{"connected": {"version": "1.0"}}]


def test_emit_plugin_permissions_depend_on_first_run():
    connection = make_connection()

    with mock.patch("octoprint.server.util.sockjs.settings") as settings_mock:
        settings_mock.return_value.getBoolean.return_value = True
        connection._emit("plugin", {"plugin": "softwareupdate", "data": {}})

    assert connection.session.messages == [
        {"plugin": {"plugin": "softwareupdate", "data": {}}}
    ]


def test_emit_plugin_requires_status_outside_first_run():
    connection = make_connection()
    connection._authed = True

    with mock.patch("octoprint.server.util.sockjs.settings") as settings_mock:
        settings_mock.return_value.getBoolean.return_value = False
        connection._emit("plugin", {"plugin": "softwareupdate", "data": {}})

    assert connection.session.messages == []
    assert connection._unauthed_backlog == []


def test_send_event_requires_permissions():
    connection = make_connection()

    connection.sendEvent(Events.USER_LOGGED_IN, {"username": "admin"})

    assert connection.session.messages == []


def test_send_event_payload_processor_redacts_for_non_admin():
    connection = make_connection(user=_user(Permissions.STATUS))

    connection.sendEvent(Events.CLIENT_OPENED, {"remoteAddress": "1.2.3.4"})

    assert connection.session.messages == [
        {"event": {"type": Events.CLIENT_OPENED, "payload": {}}}
    ]


def test_send_event_payload_processor_keeps_payload_for_admin():
    connection = make_connection(user=_user(Permissions.ADMIN, Permissions.STATUS))

    connection.sendEvent(Events.CLIENT_OPENED, {"remoteAddress": "1.2.3.4"})

    assert connection.session.messages == [
        {
            "event": {
                "type": Events.CLIENT_OPENED,
                "payload": {"remoteAddress": "1.2.3.4"},
            }
        }
    ]


def test_send_event_unknown_type_has_no_permission_requirements():
    connection = make_connection(user=_user(Permissions.STATUS))

    connection.sendEvent("someCustomEvent", {"foo": "bar"})

    assert connection.session.messages == [
        {"event": {"type": "someCustomEvent", "payload": {"foo": "bar"}}}
    ]


def test_filter_state_subscription():
    connection = make_connection(user=_user(Permissions.STATUS))

    # not subscribed at all -> no filtering
    assert connection._filter_logs(LINES) == LINES

    connection._subscriptions_active = True
    connection._subscriptions["state"] = {"logs": True, "messages": "fnord"}

    assert connection._filter_logs(LINES) == LINES
    assert connection._filter_messages(LINES) == [LINES[1]]

    connection._subscriptions["state"] = {"logs": False, "messages": False}
    assert connection._filter_logs(LINES) == []
    assert connection._filter_messages(LINES) == []

    connection._subscriptions["state"] = {"logs": to_pattern("foo", after=True)}
    assert connection._filter_logs(LINES) == [LINES[1]]


def test_on_plugin_message_respects_plugin_subscription():
    connection = make_connection(user=_user(Permissions.STATUS))

    connection.on_plugin_message("alpha", {"foo": 1})
    assert connection.session.messages == [
        {"plugin": {"plugin": "alpha", "data": {"foo": 1}}}
    ]

    connection.session.messages.clear()
    connection._subscriptions_active = True
    connection._subscriptions["plugins"] = None
    connection.on_plugin_message("beta", {"foo": 2})
    assert connection.session.messages == [
        {"plugin": {"plugin": "beta", "data": {"foo": 2}}}
    ]

    connection.session.messages.clear()
    connection._subscriptions["plugins"] = ["alpha"]
    connection.on_plugin_message("beta", {"foo": 3})
    assert connection.session.messages == []

    connection.on_plugin_message("alpha", {"foo": 4})
    assert connection.session.messages == [
        {"plugin": {"plugin": "alpha", "data": {"foo": 4}}}
    ]


def test_on_plugin_message_permission_check():
    connection = make_connection()
    connection._subscriptions_active = True
    connection._subscriptions["plugins"] = ["alpha"]

    # explicit permissions override the default plugin permission set
    connection.on_plugin_message("alpha", {"foo": 1}, permissions=[])
    assert connection.session.messages == [
        {"plugin": {"plugin": "alpha", "data": {"foo": 1}}}
    ]

    connection.session.messages.clear()
    connection.on_plugin_message("alpha", {"foo": 2}, permissions=[Permissions.ADMIN])
    assert connection.session.messages == []


def test_on_message_ignores_invalid_json():
    connection = make_connection()
    printer_calls = connection._printer.send_initial_callback.call_count

    connection.on_message("not json")
    connection.on_message("{}")

    assert connection.session.messages == []
    assert connection._printer.send_initial_callback.call_count == printer_calls


def test_on_message_throttle():
    connection = make_connection()

    connection.on_message('{"throttle": "5"}')
    assert connection._throttle_factor == 5

    for invalid in ("0", "-1", "abc", "2.5", "null"):
        connection.on_message('{"throttle": "%s"}' % invalid)
        assert connection._throttle_factor == 5


def test_on_message_subscribe_state():
    connection = make_connection(user=_user(Permissions.STATUS))

    connection.on_message(
        '{"subscribe": {"state": true, "plugins": true, "events": false}}'
    )

    assert connection._subscriptions_active is True
    assert connection._subscriptions["state"] == {
        "logs": True,
        "messages": False,
        "printers": ["default"],
    }
    assert connection._subscriptions["plugins"] is None
    assert connection._subscriptions["events"] == []
    assert connection._printer.send_initial_callback.call_count == 1


def test_on_message_subscribe_patterns():
    connection = make_connection(user=_user(Permissions.STATUS))

    connection.on_message(
        '{"subscribe": {'
        '"state": {"logs": "*", "messages": "fnord"}, '
        '"plugins": ["alpha"], "events": ["connected"]}}'
    )

    assert connection._subscriptions["state"] == {
        "logs": True,
        "messages": "fnord",
        "printers": ["default"],
    }
    assert connection._subscriptions["plugins"] == ["alpha"]
    assert connection._subscriptions["events"] == ["connected"]


def test_on_message_subscribe_printers_filters_unknown_and_targets():
    from octoprint.printer.registry import PrinterRegistry

    registry = PrinterRegistry()
    default = mock.MagicMock()
    second = mock.MagicMock()
    registry.register("default", default)
    registry.register("prusa-1", second)

    connection = make_connection(user=_user(Permissions.STATUS), printers=registry)

    connection.on_message(
        '{"subscribe": {"state": {"logs": true, "messages": false, '
        '"printers": ["prusa-1", "ghost"]}}}'
    )

    assert connection._subscriptions["state"]["printers"] == ["prusa-1"]
    assert connection._subscribedPrinters == {"prusa-1"}
    second.send_initial_callback.assert_called_once()
    default.send_initial_callback.assert_not_called()


def test_restricted_user_cannot_subscribe_to_restricted_printer():
    from octoprint.printer.registry import PrinterRegistry

    registry = PrinterRegistry()
    default = mock.MagicMock()
    second = mock.MagicMock()
    registry.register("default", default)
    registry.register("prusa-1", second)

    connection = make_connection(
        user=_user(Permissions.STATUS, printer_permissions={"prusa-1": []}),
        printers=registry,
    )

    connection.on_message(
        '{"subscribe": {"state": {"logs": true, "messages": false, '
        '"printers": ["prusa-1", "default"]}}}'
    )

    assert connection._subscriptions["state"]["printers"] == ["default"]
    assert connection._subscribedPrinters == {"default"}
    second.send_initial_callback.assert_not_called()
    default.send_initial_callback.assert_called_once()

    # "all" is filtered the same way
    connection.on_message(
        '{"subscribe": {"state": {"logs": true, "messages": false, "printers": "all"}}}'
    )
    assert connection._subscriptions["state"]["printers"] == ["default"]
    assert connection._subscribedPrinters == {"default"}


def test_subscribe_before_auth_is_reconciled_after_login():
    from octoprint.printer.registry import PrinterRegistry

    registry = PrinterRegistry()
    default = mock.MagicMock()
    second = mock.MagicMock()
    registry.register("default", default)
    registry.register("prusa-1", second)

    connection = make_connection(printers=registry)
    connection.on_message(
        '{"subscribe": {"state": {"logs": true, "messages": false, '
        '"printers": ["default", "prusa-1"]}}}'
    )
    assert connection._subscribedPrinters == {"default", "prusa-1"}

    with mock.patch("octoprint.events.eventManager"):
        connection._on_login(
            _user(Permissions.STATUS, printer_permissions={"prusa-1": []})
        )

    assert connection._subscriptions["state"]["printers"] == ["default"]
    assert connection._subscribedPrinters == {"default"}


def test_restricted_user_state_history_current_and_backlog_are_dropped():
    from octoprint.printer.registry import PrinterRegistry

    registry = PrinterRegistry()
    default = mock.MagicMock()
    second = mock.MagicMock()
    registry.register("default", default)
    registry.register("prusa-1", second)

    connection = make_connection(
        user=_user(Permissions.STATUS, printer_permissions={"prusa-1": []}),
        printers=registry,
    )
    connection._subscribedPrinters = {"prusa-1"}

    connection._send_initial_for("prusa-1", {"logs": ["secret"]})
    assert connection._initialDataSentByPrinter.get("prusa-1") is not True
    connection._initialDataSentByPrinter["prusa-1"] = True
    connection._send_current_for("prusa-1", {"state": "Operational"})
    connection._add_temperature_for("prusa-1", {"tool0": [200]})
    connection._add_log_for("prusa-1", "log line")
    connection._add_message_for("prusa-1", "message")

    assert connection.session.messages == []
    assert connection._logBacklogByPrinter.get("prusa-1", []) == []
    assert connection._messageBacklogByPrinter.get("prusa-1", []) == []
    assert connection._temperatureBacklogByPrinter.get("prusa-1", []) == []


def test_restricted_default_printer_state_and_backlog_are_dropped():
    connection = make_connection(
        user=_user(Permissions.STATUS, printer_permissions={"default": []})
    )

    connection._send_initial_for("default", {"logs": ["secret"]})
    connection._initial_data_sent = True
    connection._send_current_for("default", {"state": "Operational"})
    connection._add_temperature_for("default", {"tool0": [200]})
    connection._add_log_for("default", "log line")
    connection._add_message_for("default", "message")

    assert connection.session.messages == []
    assert connection._logBacklog == []
    assert connection._messageBacklog == []
    assert connection._temperatureBacklog == []


def test_refresh_printer_targets_removes_deleted_printer():
    from octoprint.printer.registry import PrinterRegistry

    registry = PrinterRegistry()
    default = mock.MagicMock()
    second = mock.MagicMock()
    registry.register("default", default)
    registry.register("prusa-1", second)

    connection = make_connection(user=_user(Permissions.STATUS), printers=registry)
    connection._registered = True
    connection._subscribedPrinters = {"default", "prusa-1"}
    connection._subscriptions_active = True
    connection._subscriptions["state"] = {
        "logs": True,
        "messages": False,
        "printers": ["default", "prusa-1"],
    }
    connection._initialDataSentByPrinter["prusa-1"] = True
    connection._add_temperature_for("prusa-1", {"tool0": [200]})
    adapter = connection._printerAdapters["prusa-1"]

    registry.unregister("prusa-1")
    connection._refresh_printer_targets()

    assert "prusa-1" not in connection._printerTargets
    assert "prusa-1" not in connection._printerAdapters
    assert connection._subscribedPrinters == {"default"}
    assert connection._subscriptions["state"]["printers"] == ["default"]
    assert connection._temperatureBacklogByPrinter.get("prusa-1", []) == []
    second.unregister_callback.assert_called_once_with(adapter)


def test_notify_printer_targets_changed_reconciles_open_connections():
    from octoprint.printer.registry import PrinterRegistry
    from octoprint.server.util.sockjs import notify_printer_targets_changed

    registry = PrinterRegistry()
    default = mock.MagicMock()
    second = mock.MagicMock()
    registry.register("default", default)
    registry.register("prusa-1", second)

    connection = make_connection(user=_user(Permissions.STATUS), printers=registry)
    registry.unregister("prusa-1")
    notify_printer_targets_changed()

    assert "prusa-1" not in connection._printerTargets
    assert "prusa-1" not in connection._printerAdapters


def test_printer_adapter_forwards_tagged_callbacks():
    from octoprint.server.util.sockjs import _PrinterStateAdapter

    connection = mock.MagicMock()
    adapter = _PrinterStateAdapter(connection, "prusa-1")

    adapter.on_printer_send_current_data({"state": {}})
    adapter.on_printer_send_initial_data({"state": {}})
    adapter.on_printer_add_temperature({"tool0": [1]})
    adapter.on_printer_add_log("line")
    adapter.on_printer_add_message("hello")

    connection._send_current_for.assert_called_once_with("prusa-1", {"state": {}})
    connection._send_initial_for.assert_called_once_with("prusa-1", {"state": {}})
    connection._add_temperature_for.assert_called_once_with("prusa-1", {"tool0": [1]})
    connection._add_log_for.assert_called_once_with("prusa-1", "line")
    connection._add_message_for.assert_called_once_with("prusa-1", "hello")


def test_on_message_subscribe_resend_nonce_forces_new_initial_data():
    connection = make_connection(user=_user(Permissions.STATUS))
    subscribe = (
        '{"subscribe": {"state": {"logs": true, "messages": false, '
        '"printers": ["default"], "resend": %s}}}'
    )

    connection.on_message(subscribe % "1")
    assert connection._subscriptions["state"]["resend"] == 1
    assert connection._printer.send_initial_callback.call_count == 1

    # identical subscription without a new nonce does not resend
    connection.on_message(subscribe % "1")
    assert connection._printer.send_initial_callback.call_count == 1

    # a new nonce forces a fresh history push even though nothing else changed
    connection.on_message(subscribe % "2")
    assert connection._subscriptions["state"]["resend"] == 2
    assert connection._printer.send_initial_callback.call_count == 2


def test_on_message_subscribe_invalid_keeps_old_subscription():
    connection = make_connection(user=_user(Permissions.STATUS))
    old = dict(connection._subscriptions)

    connection.on_message('{"subscribe": {"plugins": "not-a-list"}}')

    assert connection._subscriptions == old
    assert connection._printer.send_initial_callback.call_count == 0


def test_on_message_subscribe_disabled_resets_initial_data():
    connection = make_connection(user=_user(Permissions.STATUS))
    connection._subscriptions_active = True
    connection._subscriptions["state"] = {"logs": True, "messages": False}
    connection._initial_data_sent = True

    connection.on_message('{"subscribe": {"state": false}}')

    assert connection._subscriptions["state"] is False
    assert connection._initial_data_sent is False
    assert connection._printer.send_initial_callback.call_count == 0


def test_on_message_auth_success():
    connection = make_connection()
    admin = _user(Permissions.ADMIN, Permissions.STATUS)
    connection._userManager.validate_user_session.return_value = True
    connection._userManager.find_user.return_value = admin

    with mock.patch("octoprint.events.eventManager") as event_manager:
        connection.on_message('{"auth": "admin:session"}')

    assert connection._user is admin
    assert connection._authed is True
    connection._userManager.validate_user_session.assert_called_once_with(
        "admin", "session"
    )
    connection._userManager.find_user.assert_called_once_with(
        userid="admin", session="session"
    )
    event_manager.return_value.fire.assert_called_once()
    assert connection._unauthed_backlog == []


def test_on_message_auth_invalid_session(caplog):
    connection = make_connection()
    connection._userManager.validate_user_session.return_value = False

    with caplog.at_level(logging.WARNING):
        connection.on_message('{"auth": "admin:secret-session-token"}')

    assert connection._authed is False
    assert connection._user.is_anonymous
    assert connection.session.messages == [{"reauthRequired": {"reason": "stale"}}]
    assert "secret-session-token" not in caplog.text


@pytest.mark.parametrize(
    "message",
    [
        pytest.param('{"auth": "secret-session-token"}', id="no separator"),
        pytest.param('{"auth": "admin:secret:session"}', id="too many parts"),
    ],
)
def test_on_message_auth_malformed(message, caplog):
    connection = make_connection()

    with caplog.at_level(logging.WARNING):
        connection.on_message(message)

    assert connection._userManager.validate_user_session.call_count == 0
    assert connection._authed is False
    assert "secret" not in caplog.text


def test_on_login_flushes_backlog():
    connection = make_connection()
    connection._unauthed_backlog = [
        ("connected", {"version": "1.0"}),
        ("current", {"state": "operational"}),
    ]

    with mock.patch("octoprint.events.eventManager"):
        connection._on_login(_user(Permissions.ADMIN, Permissions.STATUS))

    assert connection.session.messages == [
        {"connected": {"version": "1.0"}},
        {"current": {"state": "operational"}},
    ]
    assert connection._unauthed_backlog == []
    assert connection._authed is True


def test_keep_alive_touches_session_user():
    connection = make_connection()
    connection._authed = True
    connection._user = SessionUser(_user(Permissions.STATUS))

    with mock.patch.object(SessionUser, "touch") as touch:
        connection._keep_alive_callback()

    touch.assert_called_once_with()


def test_keep_alive_skips_without_auth_or_session_user():
    connection = make_connection()
    connection._user = SessionUser(_user(Permissions.STATUS))

    with mock.patch.object(SessionUser, "touch") as touch:
        connection._authed = False
        connection._keep_alive_callback()
        touch.assert_not_called()

        connection._authed = True
        connection._user = _user(Permissions.STATUS)
        connection._keep_alive_callback()
        touch.assert_not_called()


def test_on_printer_add_backlogs():
    connection = make_connection()

    connection.on_printer_add_log("log")
    connection.on_printer_add_message("message")
    connection.on_printer_add_temperature({"tool0": {"actual": 20}})

    assert connection._logBacklog == ["log"]
    assert connection._messageBacklog == ["message"]
    assert connection._temperatureBacklog == [{"tool0": {"actual": 20}}]


def test_send_current_data_enriches_and_flushes_backlogs():
    connection = make_connection(
        user=_user(Permissions.STATUS, Permissions.MONITOR_TERMINAL)
    )
    connection._initial_data_sent = True
    connection._fileManager.get_busy_files.return_value = [("local", "busy.gcode")]
    connection._printer.get_markings.return_value = ["marking"]
    connection._printer.is_printing.return_value = True

    connection.on_printer_add_log("log")
    connection.on_printer_add_message("message")
    connection.on_printer_add_temperature({"tool0": {"actual": 20}})

    data = {
        "job": {"file": {"path": "current.gcode", "origin": "local"}},
    }
    connection.on_printer_send_current_data(data)

    assert len(connection.session.messages) == 1
    payload = connection.session.messages[0]["current"]
    assert payload["temps"] == [{"tool0": {"actual": 20}}]
    assert payload["logs"] == ["log"]
    assert payload["messages"] == ["message"]
    assert payload["markings"] == ["marking"]
    assert payload["busyFiles"] == [
        {"origin": "local", "path": "busy.gcode"},
        {"origin": "local", "path": "current.gcode"},
    ]
    assert isinstance(payload["serverTime"], float)
    assert connection._logBacklog == []
    assert connection._messageBacklog == []
    assert connection._temperatureBacklog == []


def test_send_current_data_hides_logs_without_terminal_permission():
    connection = make_connection(user=_user(Permissions.STATUS))
    connection._initial_data_sent = True
    connection.on_printer_add_log("log")
    connection.on_printer_add_message("message")

    connection.on_printer_send_current_data({})

    payload = connection.session.messages[0]["current"]
    assert "logs" not in payload
    assert "messages" not in payload


def test_send_current_data_dropped_before_initial_data():
    connection = make_connection(user=_user(Permissions.STATUS))
    connection._initial_data_sent = False

    connection.on_printer_send_current_data({})

    assert connection.session.messages == []
    assert connection._messageBacklog == []


def test_send_current_data_dropped_when_state_unsubscribed():
    connection = make_connection(user=_user(Permissions.STATUS))
    connection._initial_data_sent = True
    connection._subscriptions_active = True
    connection._subscriptions["state"] = False

    connection.on_printer_send_current_data({})

    assert connection.session.messages == []


def test_send_current_data_throttles_and_cancels_pending():
    connection = make_connection(user=_user(Permissions.STATUS))
    connection._initial_data_sent = True
    connection._throttle_factor = 3
    connection._last_current = time.time()

    timers = []

    class FakeTimer:
        def __init__(self, interval, function):
            self.interval = interval
            self.function = function
            self.started = False
            self.cancelled = False

        def start(self):
            self.started = True

        def cancel(self):
            self.cancelled = True

    def timer_factory(interval, function):
        timer = FakeTimer(interval, function)
        timers.append(timer)
        return timer

    with mock.patch(
        "octoprint.server.util.sockjs.threading.Timer", side_effect=timer_factory
    ):
        connection.on_printer_send_current_data({"first": True})
        assert len(connection.session.messages) == 0
        assert len(timers) == 1
        assert timers[0].started is True
        assert timers[0].interval == pytest.approx(
            connection._base_rate_limit * connection._throttle_factor, abs=0.1
        )
        assert connection._held_back_current is timers[0]

        connection.on_printer_send_current_data({"second": True})
        assert len(timers) == 2
        assert timers[0].cancelled is True
        assert timers[1].started is True
        assert connection._held_back_current is timers[1]

    assert connection.session.messages == []


def test_send_initial_data():
    connection = make_connection(
        user=_user(Permissions.STATUS, Permissions.MONITOR_TERMINAL)
    )

    connection.on_printer_send_initial_data(
        {"logs": ["foo", "bar"], "messages": ["fnord"]}
    )

    assert connection._initial_data_sent is True
    payload = connection.session.messages[0]["history"]
    assert payload["logs"] == ["foo", "bar"]
    assert payload["messages"] == ["fnord"]
    assert isinstance(payload["serverTime"], float)


def test_send_initial_data_hides_logs_without_terminal_permission():
    connection = make_connection(user=_user(Permissions.STATUS))

    connection.on_printer_send_initial_data({"logs": ["foo"], "messages": ["bar"]})

    payload = connection.session.messages[0]["history"]
    assert "logs" not in payload
    assert "messages" not in payload


def test_send_initial_data_dropped_when_state_unsubscribed():
    connection = make_connection(user=_user(Permissions.STATUS))
    connection._subscriptions_active = True
    connection._subscriptions["state"] = False

    connection.on_printer_send_initial_data({"logs": [], "messages": []})

    assert connection._initial_data_sent is True
    assert connection.session.messages == []


def test_on_open_and_close():
    connection = make_connection(user=_user(Permissions.ADMIN, Permissions.STATUS))
    connection._get_remote_address = lambda info: "1.2.3.4"
    connection._pluginManager.get_implementations.return_value = []

    with mock.patch("octoprint.server.util.sockjs.settings") as settings_mock:
        settings_mock.return_value.config_hash = "config-hash"
        connection.on_open(mock.MagicMock())

    assert connection._remoteAddress == "1.2.3.4"
    assert connection._registered is True
    connection._pluginManager.register_message_receiver.assert_called_once_with(
        connection.on_plugin_message
    )
    connection._userManager.register_login_status_listener.assert_called_once_with(
        connection
    )
    connection._groupManager.register_listener.assert_called_once_with(connection)
    connection._printer.register_callback.assert_called_once_with(connection)
    connection._printer.send_initial_callback.assert_called_once_with(connection)
    connection._eventManager.fire.assert_any_call(
        Events.CLIENT_OPENED, {"remoteAddress": "1.2.3.4"}
    )

    connected = [
        message["connected"]
        for message in connection.session.messages
        if "connected" in message
    ]
    assert len(connected) == 1
    assert connected[0]["config_hash"] == "config-hash"

    connection.on_close()

    assert connection._remoteAddress is None
    assert connection._user.is_anonymous
    assert connection._registered is True  # on_close only unregisters
    connection._pluginManager.unregister_message_receiver.assert_called_once_with(
        connection.on_plugin_message
    )
    connection._groupManager.unregister_listener.assert_called_once_with(connection)
    connection._userManager.unregister_login_status_listener.assert_called_once_with(
        connection
    )
    connection._printer.unregister_callback.assert_called_once_with(connection)
    connection._eventManager.fire.assert_any_call(
        Events.CLIENT_CLOSED, {"remoteAddress": "1.2.3.4"}
    )


def test_on_close_unregisters_even_without_open():
    connection = make_connection()
    connection._remoteAddress = "1.2.3.4"

    connection.on_close()

    connection._printer.unregister_callback.assert_called_once_with(connection)
    connection._fileManager.unregister_slicingprogress_callback.assert_called_once_with(
        connection
    )
    connection._eventManager.unsubscribe.assert_called()


@pytest.mark.parametrize(
    "trusted_proxies, expected",
    [
        pytest.param(["127.0.0.1"], "1.2.3.4", id="trusted proxy"),
        pytest.param([], "127.0.0.1", id="untrusted proxy"),
    ],
)
def test_get_remote_address(trusted_proxies, expected):
    info = mock.Mock(ip="127.0.0.1", headers={"X-Forwarded-For": "1.2.3.4"})

    with (
        mock.patch("octoprint.server.util.sockjs.settings"),
        mock.patch(
            "octoprint.util.net.usable_trusted_proxies_from_settings",
            return_value=trusted_proxies,
        ),
    ):
        actual = PrinterStateConnection._get_remote_address(info)

    assert actual == expected
