"""Tests for the event bus itself."""

import threading

import pytest

import octoprint.events
import octoprint.plugin
from octoprint.events import EventManager, Events


@pytest.fixture
def manager(monkeypatch):
    calls = []
    monkeypatch.setattr(octoprint.plugin, "call_plugin", lambda *a, **kw: calls.append(a))
    instance = EventManager()
    yield instance, calls
    instance.fire(Events.SHUTDOWN)
    instance.join(2)


def wait_for(flag, timeout=2):
    assert flag.wait(timeout), "timed out waiting for the event bus"


def test_subscribe_and_unsubscribe(manager):
    instance, _ = manager
    seen = []
    received = threading.Event()
    sentinel = threading.Event()

    def listener(event, payload):
        seen.append((event, payload))
        received.set()

    def on_sentinel(event, payload):
        sentinel.set()

    instance.subscribe("test", listener)
    instance.subscribe("test", listener)  # duplicate is ignored
    instance.subscribe("sentinel", on_sentinel)

    instance.fire(Events.STARTUP)
    instance.fire("test", {"a": 1})
    wait_for(received)

    instance.unsubscribe("test", listener)
    instance.unsubscribe("test", listener)  # unknown is a no-op
    instance.fire("test", {"a": 2})
    instance.fire("sentinel")
    wait_for(sentinel)

    assert seen == [("test", {"a": 1})]


def test_events_before_startup_are_held_back(manager):
    instance, _ = manager
    seen = []
    done = threading.Event()

    def listener(event, payload):
        seen.append((event, payload))
        if len(seen) >= 2:
            done.set()

    instance.subscribe(Events.STARTUP, listener)
    instance.subscribe("early", listener)
    instance.fire("early", 1)

    assert instance._held_back.qsize() == 1
    assert instance._queue.qsize() == 0

    instance.fire(Events.STARTUP)
    wait_for(done)

    assert [event for event, _ in seen] == [Events.STARTUP, "early"]
    assert instance._held_back.qsize() == 0


def test_listener_exception_does_not_stop_dispatch(manager, caplog):
    instance, _ = manager
    seen = []
    done = threading.Event()

    def failing(event, payload):
        raise RuntimeError("boom")

    def working(event, payload):
        seen.append((event, payload))
        done.set()

    instance.subscribe(Events.STARTUP, failing)
    instance.subscribe(Events.STARTUP, working)

    instance.fire(Events.STARTUP)
    wait_for(done)

    assert seen == [(Events.STARTUP, None)]
    assert "Got an exception while sending event" in caplog.text


def test_plugin_event_handlers_are_called(manager):
    instance, calls = manager
    done = threading.Event()

    def listener(event, payload):
        done.set()

    instance.subscribe(Events.STARTUP, listener)
    instance.fire(Events.STARTUP)
    wait_for(done)

    assert calls
    assert any(
        call[:2] == (octoprint.plugin.types.EventHandlerPlugin, "on_event")
        for call in calls
    )


def test_shutdown_stops_processing(manager):
    instance, _ = manager
    seen = []

    def listener(event, payload):
        seen.append(event)

    for event in (Events.STARTUP, Events.SHUTDOWN, "after_shutdown"):
        instance.subscribe(event, listener)

    instance.fire(Events.STARTUP)
    instance.fire(Events.SHUTDOWN)
    instance.fire("after_shutdown")

    assert instance.join(2) is False
    assert seen == [Events.STARTUP, Events.SHUTDOWN]


def test_join_returns_while_running(manager):
    instance, _ = manager
    instance.fire(Events.STARTUP)

    assert instance.join(0) is True


def test_generic_event_listener_subscribes_via_global_manager(monkeypatch):
    recorder = EventManager()
    monkeypatch.setattr(octoprint.events, "eventManager", lambda: recorder)
    listener = octoprint.events.GenericEventListener()

    listener.subscribe(["a", "b"])
    assert sorted(recorder._registeredListeners) == ["a", "b"]

    listener.unsubscribe(["a", "b"])
    assert recorder._registeredListeners["a"] == []
    recorder.fire(Events.SHUTDOWN)
    recorder.join(2)


@pytest.mark.parametrize(
    "name,expected",
    [
        ("PRINT_STARTED", "PRINT_STARTED"),
        ("PrintStarted", "PRINT_STARTED"),
        ("printStarted", "PRINT_STARTED"),
        ("PRINT-STARTED", "PRINT-STARTED"),
    ],
)
def test_to_identifier(name, expected):
    assert Events._to_identifier(name) == expected
