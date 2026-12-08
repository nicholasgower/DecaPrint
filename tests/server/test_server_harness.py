"""Smoke tests for the real server startup path.

Only the few things that cannot be verified without binding a socket live
here: the server answers HTTP, stopping releases the port and the thread, and
an occupied port fails immediately instead of hanging. Everything else about
startup is covered by the unit level tests next to this module.

The harness is imported from ``tests/_fakes/server.py``. It cannot run twice
in one process because the Tornado handlers and the Flask blueprint registration
are process wide; the module therefore runs exactly one successful start.
"""

from __future__ import annotations

import socket
import threading
import time

import pytest
from _fakes.server import ServerHarness

from octoprint.server import CannotStartServerException


def _non_daemon_threads(baseline):
    return [
        thread
        for thread in threading.enumerate()
        if thread is not threading.main_thread()
        and not thread.daemon
        and thread.ident not in baseline
    ]


def _baseline_threads():
    return {thread.ident for thread in threading.enumerate()}


def test_server_serves_http_and_stops_cleanly(tmp_path):
    baseline = _baseline_threads()
    harness = ServerHarness(tmp_path / "basedir")

    harness.start()
    try:
        status, body = harness.get("/online.txt")
        assert status == 200
        assert body.strip() == b"online"
        assert harness.port_is_open()
        assert harness.thread_is_alive()
    finally:
        harness.close()

    assert not harness.thread_is_alive()
    assert not harness.port_is_open()
    assert _non_daemon_threads(baseline) == []
    assert not any(
        thread.name == "ServerHarness" and thread.is_alive()
        for thread in threading.enumerate()
    )


def test_occupied_port_fails_fast_and_leaves_a_startup_marker(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupant:
        occupant.bind(("127.0.0.1", 0))
        occupant.listen(1)
        port = occupant.getsockname()[1]

        harness = ServerHarness(tmp_path / "basedir", port=port)
        started = time.monotonic()
        with pytest.raises(CannotStartServerException) as raised:
            harness.start()
        elapsed = time.monotonic() - started

        assert elapsed < 10
        assert str(port) in str(raised.value)
        assert not harness.thread_is_alive()
        assert (tmp_path / "basedir" / ".incomplete_startup").exists()
        # the occupant still owns the port; the failed start did not take it
        assert occupant.getsockname()[1] == port

    assert _non_daemon_threads(_baseline_threads()) == []
