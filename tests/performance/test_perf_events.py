from __future__ import annotations

import threading

import pytest
from policy import FIXED_ROUNDS

import octoprint.plugin
from octoprint.events import EventManager, Events

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]

SUBSCRIBERS = 32


@pytest.fixture
def event_manager(monkeypatch):
    monkeypatch.setattr(octoprint.plugin, "call_plugin", lambda *args, **kwargs: None)
    manager = EventManager()
    manager.fire(Events.STARTUP)
    yield manager
    manager.fire(Events.SHUTDOWN)
    assert manager.join(2) is False


def test_fire_to_subscribers(benchmark, event_manager):
    done = threading.Event()
    remaining = [SUBSCRIBERS]

    def make_listener():
        def listener(event, payload):
            remaining[0] -= 1
            if remaining[0] == 0:
                done.set()

        return listener

    for _ in range(SUBSCRIBERS):
        event_manager.subscribe("bench", make_listener())

    def dispatch():
        remaining[0] = SUBSCRIBERS
        done.clear()
        event_manager.fire("bench", {"value": 1})
        assert done.wait(5)

    benchmark.pedantic(dispatch, rounds=FIXED_ROUNDS, iterations=1)
