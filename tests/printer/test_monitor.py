"""The state monitor that turns printer changes into throttled pushes.

Its worker thread is replaced by the fake thread double so no test waits on a
timer; the dirty flags are exercised through ``get_current_data``.
"""

import time

import pytest
from _fakes.printer import make_fake_threading

import octoprint.printer.standard as standard


@pytest.fixture
def monitor_factory(monkeypatch):
    threads = []
    monkeypatch.setattr(standard, "threading", make_fake_threading(threads))

    def factory(**kwargs):
        monitor = standard.StateMonitor(**kwargs)
        return monitor, threads

    return factory


def test_monitor_returns_the_last_set_values(monitor_factory):
    monitor, _ = monitor_factory()
    monitor.set_progress({"completion": 25})
    monitor.set_health({"count": 1})

    data = monitor.get_current_data()

    assert data["progress"] == {"completion": 25}
    assert data["health"] == {"count": 1}
    assert data["state"] is None


def test_monitor_reset_accepts_the_legacy_resends_alias(monitor_factory):
    monitor, _ = monitor_factory()

    monitor.reset(resends={"count": 2, "transmitted": 4})

    assert monitor.get_current_data()["health"] == {
        "count": 2,
        "transmitted": 4,
    }


def test_monitor_health_getter_can_still_be_called_resends(monitor_factory):
    monitor, _ = monitor_factory(
        on_get_resends=lambda: {"count": 3}, on_add_log=lambda line: None
    )
    monitor.add_log("Recv: ok")

    assert monitor.get_current_data()["health"] == {"count": 3}


def test_monitor_add_message_reaches_the_callback(monitor_factory):
    messages = []
    monitor, _ = monitor_factory(on_add_message=messages.append)

    monitor.add_message("hello")

    assert messages == ["hello"]


def test_monitor_worker_errors_are_logged(monitor_factory, caplog):
    def on_update(_data):
        raise RuntimeError("push broke")

    monitor, threads = monitor_factory(on_update=on_update)
    monitor._last_update = time.monotonic() - 1
    monitor.set_state({"text": "Operational"})

    threads[0].run()

    assert "crashed inside the state update worker" in caplog.text
