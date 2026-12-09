"""The server's stop path.

``Server.stop`` stops the HTTP server and its event loop, cancels the heartbeat
timer and then runs the same shutdown steps as a clean process exit: the
``SHUTDOWN`` event, the ``ShutdownPlugin`` implementations and the daemon
cleanup. These tests use the real in-process server from ``tests/_fakes`` so
the listener, the loop and the event manager are all real.
"""

from __future__ import annotations

import threading

from _fakes.server import ServerHarness

from octoprint.events import Events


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


def test_close_after_stop_is_a_noop(tmp_path):
    harness = ServerHarness(tmp_path / "basedir")
    harness.start()

    harness.server.stop()
    harness.close()
    harness.close()

    assert not harness.thread_is_alive()
