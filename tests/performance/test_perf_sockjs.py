from __future__ import annotations

from unittest import mock

import pytest
from _fakes.plugins import RecordingPluginManager
from policy import FIXED_ROUNDS

from octoprint.access.permissions import Permissions
from octoprint.access.users import User
from octoprint.server.util.sockjs import (
    JsonEncodingSessionWrapper,
    PrinterStateConnection,
)

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]

CLIENTS = 32

PAYLOAD = {
    "state": {"text": "Operational", "flags": {"operational": True}},
    "temps": [{"tool0": {"actual": 210.0, "target": 210.0}}],
    "job": {"file": {"name": "cube.gcode", "origin": "local", "path": "cube.gcode"}},
    "progress": {"completion": 12.3, "printTime": 42, "printTimeLeft": 300},
}


class FakeSession:
    is_closed = False

    def __init__(self):
        self.frames = 0

    def send_jsonified(self, msg, stats=True):
        self.frames += 1


def make_connection():
    session = JsonEncodingSessionWrapper(FakeSession())
    with mock.patch("octoprint.server.util.sockjs.RepeatedTimer"):
        connection = PrinterStateConnection(
            mock.MagicMock(),
            mock.MagicMock(),
            mock.MagicMock(),
            mock.MagicMock(),
            mock.MagicMock(),
            mock.MagicMock(),
            RecordingPluginManager(),
            mock.MagicMock(),
            session,
        )
    connection._user = User("bench", "hash", True, [Permissions.STATUS], groups=[])
    return connection


def test_sockjs_fanout(benchmark):
    connections = [make_connection() for _ in range(CLIENTS)]
    connections[0]._emit("current", PAYLOAD)

    def fanout():
        for connection in connections:
            connection._emit("current", PAYLOAD)

    benchmark.pedantic(fanout, rounds=FIXED_ROUNDS, iterations=1)
