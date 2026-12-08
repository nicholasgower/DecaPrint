"""Observe a real printer state change over a real SockJS connection.

The unit tests in ``tests/server/util/test_sockjs.py`` drive
:class:`~octoprint.server.util.sockjs.PrinterStateConnection` with a fake
session. This module is the one place that proves the wire really carries the
state: a :class:`ServerHarness` serves the application over a loopback port,
the virtual printer is connected through the REST API, and a websocket client
reads the pushed ``connected``, ``history``, ``event`` and ``current``
messages.

The raw SockJS websocket endpoint is ``/sockjs/websocket`` (see
``octoprint.vendor.sockjs.tornado.router.STATIC_HANDLERS``); it sends plain
JSON frames and accepts plain JSON messages, so no SockJS client library is
needed.
"""

from __future__ import annotations

import http.cookiejar
import json
import shutil
import time
import urllib.request
from pathlib import Path

import websocket
from _fakes.server import ServerHarness

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E_CONFIG = REPO_ROOT / ".github" / "ci" / "e2econfig"

ADMIN_USER = "admin"
ADMIN_PASSWORD = "test"
OBSERVER_USER = "observer"
OBSERVER_PASSWORD = "test"


class HttpClient:
    """A cookie aware HTTP client for one user session."""

    def __init__(self, port):
        self.base = f"http://127.0.0.1:{port}"
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.jar),
        )

    def request(self, method, path, payload=None, timeout=5.0):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method
        )
        with self.opener.open(request, timeout=timeout) as response:
            return response.status, response.read()

    def json(self, method, path, payload=None, timeout=5.0):
        status, body = self.request(method, path, payload=payload, timeout=timeout)
        return status, json.loads(body) if body else None

    def login(self, username, password):
        status, data = self.json(
            "POST", "/api/login", {"user": username, "pass": password}
        )
        assert status == 200, data
        return data["session"]


class SocketClient:
    """A raw SockJS websocket client that records nothing it has not seen."""

    def __init__(self, port):
        self.ws = websocket.create_connection(
            f"ws://127.0.0.1:{port}/sockjs/websocket",
            timeout=10,
            http_proxy_host=None,
        )
        self.seen = []
        self.connected = self.wait_for(
            lambda message: "connected" in message, what="connected"
        )["connected"]

    def close(self):
        self.ws.close(timeout=2)

    def send(self, payload):
        self.ws.send(json.dumps(payload))

    def authenticate(self, username, session):
        self.send({"auth": f"{username}:{session}"})

    def wait_for(self, predicate, timeout=15.0, what="message"):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"no {what} within {timeout}s; saw "
                    f"{[sorted(message) for message in self.seen]}"
                )

            self.ws.settimeout(remaining)
            try:
                raw = self.ws.recv()
            except websocket.WebSocketTimeoutException:
                raise AssertionError(
                    f"no {what} within {timeout}s; saw "
                    f"{[sorted(message) for message in self.seen]}"
                ) from None

            if not raw:
                raise AssertionError(
                    f"websocket closed while waiting for {what}; saw "
                    f"{[sorted(message) for message in self.seen]}"
                )

            message = json.loads(raw)
            self.seen.append(message)
            if predicate(message):
                return message


def _assert_status_only_history(payload):
    assert isinstance(payload["state"], dict)
    assert payload["state"]["flags"]["operational"] is True
    assert isinstance(payload["temps"], list)
    assert payload["temps"], "the connected printer should have reported a temperature"
    assert "job" in payload
    assert "logs" not in payload
    assert "messages" not in payload


def test_sockjs_delivers_printer_state_changes(tmp_path):
    basedir = tmp_path / "basedir"
    shutil.copytree(E2E_CONFIG, basedir)

    with ServerHarness(
        basedir, plugins=("serial_connector", "virtual_printer")
    ) as harness:
        http = HttpClient(harness.port)
        admin_session = http.login(ADMIN_USER, ADMIN_PASSWORD)

        # A user with STATUS but without MONITOR_TERMINAL. Terminal output must
        # never reach it, not even in the initial state.
        status, _ = http.json(
            "POST",
            "/api/access/users",
            {
                "name": OBSERVER_USER,
                "password": OBSERVER_PASSWORD,
                "active": True,
                "groups": [],
                "permissions": ["STATUS"],
            },
        )
        assert status == 200

        # Guests get STATUS too, so the anonymous socket receives the filtered
        # printer state instead of nothing at all.
        status, _ = http.json(
            "PUT", "/api/access/groups/guests", {"permissions": ["STATUS"]}
        )
        assert status == 200

        admin = SocketClient(harness.port)
        assert admin.connected["version"]
        assert admin.connected["permissions"]
        admin.authenticate(ADMIN_USER, admin_session)
        admin_history = admin.wait_for(
            lambda message: "history" in message, what="history"
        )["history"]
        assert "state" in admin_history

        # Connect the virtual printer through the real REST endpoint and wait
        # for the service to push the resulting state change down the socket.
        status, _ = http.json(
            "POST",
            "/api/connection",
            {"command": "connect", "port": "VIRTUAL", "baudrate": 115200},
        )
        assert status == 204

        connected_event = admin.wait_for(
            lambda message: "event" in message
            and message["event"]["type"] == "Connected",
            what="Connected event",
        )
        assert connected_event["event"]["payload"]["connector"] == "serial"

        operational = admin.wait_for(
            lambda message: "current" in message
            and message["current"]["state"]["flags"]["operational"] is True,
            what="operational current state",
        )
        assert operational["current"]["job"]["file"]["path"] is None

        # A real temperature command must come back with the target we asked
        # for, on the same socket.
        status, _ = http.json(
            "POST",
            "/api/printer/command",
            {"commands": ["M104 S210", "M105"]},
        )
        assert status == 204

        temperature = admin.wait_for(
            lambda message: "current" in message
            and any(
                entry.get("tool0", {}).get("target") == 210
                for entry in message["current"].get("temps", [])
            ),
            what="temperature update with target 210",
        )
        tool0 = next(
            entry["tool0"]
            for entry in temperature["current"]["temps"]
            if entry.get("tool0", {}).get("target") == 210
        )
        assert "actual" in tool0

        observer_session = http.login(OBSERVER_USER, OBSERVER_PASSWORD)
        observer = SocketClient(harness.port)
        observer.authenticate(OBSERVER_USER, observer_session)
        observer_history = observer.wait_for(
            lambda message: "history" in message, what="observer history"
        )["history"]
        _assert_status_only_history(observer_history)
        observer.close()

        anonymous = SocketClient(harness.port)
        anonymous_history = anonymous.wait_for(
            lambda message: "history" in message, what="anonymous history"
        )["history"]
        _assert_status_only_history(anonymous_history)
        anonymous.close()

        # A fresh connection gets a fresh initial state, not a replay of the
        # one the first admin socket received.
        admin.close()
        reconnected = SocketClient(harness.port)
        reconnected.authenticate(ADMIN_USER, admin_session)
        reconnected_history = reconnected.wait_for(
            lambda message: "history" in message, what="history after reconnect"
        )["history"]
        assert reconnected_history["serverTime"] > admin_history["serverTime"]
        assert reconnected_history["state"]["flags"]["operational"] is True
        assert reconnected_history["temps"]
        reconnected.close()
