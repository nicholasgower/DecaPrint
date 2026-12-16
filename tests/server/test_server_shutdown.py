"""The server's stop path.

``Server.stop`` stops the HTTP server and its event loop, cancels the heartbeat
timer and then runs the same shutdown steps as a clean process exit: the
``SHUTDOWN`` event, the ``ShutdownPlugin`` implementations and the daemon
cleanup. These tests use the real in-process server from ``tests/_fakes`` so
the listener, the loop and the event manager are all real.
"""

from __future__ import annotations

import threading
import time
from unittest import mock

from _fakes.server import ServerHarness

from octoprint.events import Events
from octoprint.server import Server


def test_stop_is_idempotent_and_fires_shutdown(tmp_path):
    harness = ServerHarness(tmp_path / "basedir")
    harness.start()
    try:
        fired = threading.Event()
        harness.event_manager.subscribe(
            Events.SHUTDOWN, lambda event, payload=None: fired.set()
        )

        harness.server.stop()

        assert fired.wait(10), "the SHUTDOWN event never reached the subscriber"
        assert not harness.thread_is_alive()
        assert not harness.port_is_open()

        # a second stop is a no-op, not a second shutdown
        harness.server.stop()
        assert fired.is_set()
    finally:
        harness.close()


def test_stop_calls_shutdown_plugins_exactly_once(tmp_path):
    harness = ServerHarness(tmp_path / "basedir")
    harness.start()

    calls = []
    harness.server._call_shutdown_plugins = lambda: calls.append(1)

    try:
        harness.server.stop()
        harness.server.stop()
    finally:
        harness.close()

    assert calls == [1]


def test_stop_cancels_the_heartbeat_timer(tmp_path):
    harness = ServerHarness(tmp_path / "basedir")
    harness.start()

    timer = harness.server._heartbeat_timer
    try:
        assert timer is not None
        assert timer.is_alive()

        harness.server.stop()

        deadline = time.monotonic() + 5
        while timer.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)

        assert not timer.is_alive()
    finally:
        harness.close()


def test_stop_cancels_the_diskspace_monitor_timer(tmp_path):
    harness = ServerHarness(tmp_path / "basedir")
    harness.start()

    timer = harness.server._diskspace_monitor_timer
    try:
        assert timer is not None
        assert timer.is_alive()

        harness.server.stop()

        deadline = time.monotonic() + 5
        while timer.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)

        assert not timer.is_alive()
        assert harness.server._diskspace_monitor_timer is None
    finally:
        harness.close()


def test_register_shutdown_handlers_registers_stop():
    server = object.__new__(Server)

    with (
        mock.patch("octoprint.server.atexit.register") as register,
        mock.patch("octoprint.server.signal.signal") as signal,
    ):
        server._register_shutdown_handlers()

    registered = register.call_args.args[0]
    assert registered.__self__ is server
    assert signal.call_count == 1


def test_close_after_stop_is_a_noop(tmp_path):
    harness = ServerHarness(tmp_path / "basedir")
    harness.start()

    harness.server.stop()
    harness.close()
    harness.close()

    assert not harness.thread_is_alive()
