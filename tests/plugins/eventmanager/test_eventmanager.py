"""Tests for the bundled Event Manager plugin."""

import copy

import pytest

import octoprint.events
from octoprint.access.permissions import Permissions
from octoprint.events import (
    CommandTrigger,
    GcodeEventSubscription,
    SystemEventSubscription,
)
from octoprint.plugins.eventmanager import EventManagerPlugin


class FakeSettings:
    def __init__(self, data=None):
        self.data = data or {}
        self.global_sets = []

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def getBoolean(self, path, defaults=None):
        return bool(self.get(path, defaults))

    def global_get(self, path, defaults=None):
        value = self.data
        try:
            for key in path:
                value = value[key]
        except (KeyError, TypeError):
            return defaults
        return value

    def global_set(self, path, value):
        self.global_sets.append((path, value))


class FakePrinter:
    def __init__(self):
        self.commands_sent = []
        self.current_data = {}

    def get_current_data(self):
        return self.current_data

    def commands(self, commands, **kwargs):
        self.commands_sent.append(list(commands))


@pytest.fixture
def plugin():
    instance = EventManagerPlugin()
    instance._settings = FakeSettings()
    return instance


@pytest.fixture
def allow_settings(monkeypatch):
    monkeypatch.setattr(Permissions.SETTINGS, "can", lambda: True)


@pytest.fixture
def deny_settings(monkeypatch):
    monkeypatch.setattr(Permissions.SETTINGS, "can", lambda: False)


def test_settings_load_requires_settings_permission(plugin, deny_settings):
    plugin._settings.data["events"] = {"subscriptions": [{"event": "PrintStarted"}]}

    assert plugin.on_settings_load() == {"availableEvents": [], "subscriptions": []}


def test_settings_load_lists_available_events(plugin, allow_settings):
    loaded = plugin.on_settings_load()

    assert loaded["availableEvents"] == octoprint.events.all_events()
    assert loaded["subscriptions"] == []


def test_subscriptions_are_normalized_and_sorted(plugin, allow_settings):
    plugin._settings.data["events"] = {
        "subscriptions": [
            {"event": "PrintStarted", "command": "echo started"},
            {
                "event": ["PrintDone", "PrintFailed"],
                "command": "echo done",
                "name": "Done",
                "type": "system",
                "enabled": False,
            },
            {"event": "PrintPaused", "command": "echo paused"},
        ]
    }

    loaded = plugin.on_settings_load()

    subscriptions = loaded["subscriptions"]
    assert [sub["name"] for sub in subscriptions] == [
        "Done",
        "echo paused",
        "echo started",
    ]
    started = next(sub for sub in subscriptions if sub["name"] == "echo started")
    assert started["event"] == ["PrintStarted"]
    done = next(sub for sub in subscriptions if sub["name"] == "Done")
    assert done["event"] == ["PrintDone", "PrintFailed"]
    assert done["type"] == "system"
    assert done["enabled"] is False


def test_subscriptions_are_deep_copied(plugin, allow_settings):
    original = {"event": "PrintStarted", "command": "echo hi"}
    plugin._settings.data["events"] = {"subscriptions": [original]}
    before = copy.deepcopy(plugin._settings.data["events"])

    loaded = plugin.on_settings_load()
    loaded["subscriptions"][0]["name"] = "changed"

    assert plugin._settings.data["events"] == before
    assert original == {"event": "PrintStarted", "command": "echo hi"}


def test_settings_save_persists_subscription_list(plugin):
    subscriptions = [{"event": ["PrintStarted"], "command": "echo hi", "name": "hi"}]

    plugin.on_settings_save({"subscriptions": subscriptions})

    assert plugin._settings.global_sets == [(["events", "subscriptions"], subscriptions)]


def test_settings_save_ignores_missing_or_invalid_subscriptions(plugin):
    plugin.on_settings_save({})
    plugin.on_settings_save({"subscriptions": "not a list"})
    plugin.on_settings_save({"subscriptions": None})

    assert plugin._settings.global_sets == []


def test_reauth_requirements(plugin):
    assert plugin.get_settings_reauth_requirements() == {"subscriptions": True}


def test_assets_and_templates(plugin):
    assert plugin.get_assets() == {"js": ["js/events.js"]}
    templates = plugin.get_template_configs()
    assert len(templates) == 1
    assert templates[0]["type"] == "settings"
    assert templates[0]["custom_bindings"] is True


# ~~ command trigger parsing from the events settings


@pytest.fixture
def make_trigger(monkeypatch):
    def factory(subscriptions, enabled=True):
        settings = FakeSettings(
            {"events": {"enabled": enabled, "subscriptions": subscriptions}}
        )
        monkeypatch.setattr(octoprint.events, "settings", lambda: settings)
        subscribed = []
        monkeypatch.setattr(
            CommandTrigger, "subscribe", lambda self, events: subscribed.extend(events)
        )
        trigger = CommandTrigger(FakePrinter())
        return trigger, subscribed, trigger._printer

    return factory


def test_command_trigger_gcode_subscription(make_trigger):
    trigger, subscribed, printer = make_trigger(
        [
            {
                "event": "PrintStarted",
                "command": "M117 {__eventname}",
                "type": "gcode",
            }
        ]
    )

    assert subscribed == ["PrintStarted"]
    subscriptions = trigger._subscriptions["PrintStarted"]
    assert len(subscriptions) == 1
    assert isinstance(subscriptions[0], GcodeEventSubscription)
    assert subscriptions[0].commands == ("M117 {__eventname}",)

    trigger.eventCallback("PrintStarted", {})
    assert printer.commands_sent == [["M117 PrintStarted"]]


def test_command_trigger_system_subscription_for_multiple_events(make_trigger):
    trigger, subscribed, _ = make_trigger(
        [
            {
                "event": ["PrintDone", "PrintFailed"],
                "command": "echo done",
                "type": "system",
                "debug": True,
            }
        ]
    )

    assert subscribed == ["PrintDone", "PrintFailed"]
    for event in ("PrintDone", "PrintFailed"):
        subscriptions = trigger._subscriptions[event]
        assert len(subscriptions) == 1
        assert isinstance(subscriptions[0], SystemEventSubscription)
        assert subscriptions[0].commands == ("echo done",)
        assert subscriptions[0].debug is True


def test_command_trigger_globally_disabled(make_trigger):
    trigger, subscribed, _ = make_trigger(
        [{"event": "PrintStarted", "command": "M117 hi", "type": "gcode"}],
        enabled=False,
    )

    assert subscribed == []
    assert dict(trigger._subscriptions) == {}


def test_command_trigger_requires_events_settings(monkeypatch):
    monkeypatch.setattr(octoprint.events, "settings", lambda: FakeSettings({}))
    monkeypatch.setattr(CommandTrigger, "subscribe", lambda self, events: None)

    trigger = CommandTrigger(FakePrinter())

    assert dict(trigger._subscriptions) == {}


@pytest.mark.parametrize(
    "subscription",
    [
        "not a dictionary",
        {"event": "PrintStarted", "type": "gcode"},
        {"command": "M117 hi", "type": "gcode"},
        {"event": "PrintStarted", "command": "M117 hi"},
        {"event": "PrintStarted", "command": "M117 hi", "type": "invalid"},
    ],
)
def test_command_trigger_ignores_invalid_subscriptions(make_trigger, subscription):
    trigger, subscribed, _ = make_trigger([subscription])

    assert subscribed == []
    assert dict(trigger._subscriptions) == {}


def test_command_trigger_routes_events_by_printer_id(monkeypatch):
    class RoutingSettings(FakeSettings):
        def get(self, path, defaults=None):
            return copy.deepcopy(super().get(path, defaults))

    settings = RoutingSettings(
        {
            "events": {
                "enabled": True,
                "subscriptions": [
                    {
                        "event": "Connected",
                        "command": "M117 default",
                        "type": "gcode",
                        "printer_id": "default",
                    },
                    {
                        "event": "Connected",
                        "command": "M117 prusa",
                        "type": "gcode",
                        "printer_id": "prusa-1",
                    },
                    {
                        "event": "Connected",
                        "command": "echo system",
                        "type": "system",
                    },
                ],
            }
        }
    )
    monkeypatch.setattr(octoprint.events, "settings", lambda: settings)
    monkeypatch.setattr(CommandTrigger, "subscribe", lambda self, events: None)

    system_calls = []
    monkeypatch.setattr(
        SystemEventSubscription,
        "_execute",
        lambda self, event, commands: system_calls.append(
            (self.printer.printer_id, list(commands))
        ),
    )

    class Printer(FakePrinter):
        def __init__(self, printer_id):
            super().__init__()
            self.printer_id = printer_id

    default_printer = Printer("default")
    prusa_printer = Printer("prusa-1")
    default_trigger = CommandTrigger(default_printer)
    prusa_trigger = CommandTrigger(prusa_printer)

    prusa_payload = {"connector": "serial", "printer_id": "prusa-1"}
    default_trigger.eventCallback("Connected", prusa_payload)
    prusa_trigger.eventCallback("Connected", prusa_payload)

    assert prusa_printer.commands_sent == [["M117 prusa"]]
    assert default_printer.commands_sent == []
    assert system_calls == []

    default_payload = {"connector": "serial"}
    default_trigger.eventCallback("Connected", default_payload)
    prusa_trigger.eventCallback("Connected", default_payload)

    assert default_printer.commands_sent == [["M117 default"]]
    assert prusa_printer.commands_sent == [["M117 prusa"]]
    assert system_calls == [("default", ["echo system"])]


def test_command_trigger_skips_disabled_subscriptions(make_trigger):
    trigger, subscribed, _ = make_trigger(
        [
            {
                "event": "PrintStarted",
                "command": "M117 hi",
                "type": "gcode",
                "enabled": False,
            }
        ]
    )

    assert subscribed == []
    assert dict(trigger._subscriptions) == {}
