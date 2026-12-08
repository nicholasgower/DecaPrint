"""Tests for the bundled Action Command Prompt plugin."""

import logging

import flask
import pytest
from werkzeug.exceptions import BadRequest, Conflict, Forbidden

from octoprint.access.permissions import Permissions
from octoprint.plugins.action_command_prompt import (
    ActionCommandPromptPlugin,
    Prompt,
)


class FakeSettings:
    def __init__(self, data=None):
        self.data = {
            "enable": "detected",
            "command": "M876",
            "enable_emergency_sending": True,
            "enable_signal_support": True,
        }
        self.data.update(data or {})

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

    def get_boolean(self, path, default=False):
        return bool(self.get(path, default))


class FakePluginManager:
    def __init__(self):
        self.messages = []

    def send_plugin_message(self, plugin, data):
        self.messages.append((plugin, data))


class FakePrinter:
    def __init__(self):
        self.sent = []

    def commands(self, commands, force=False):
        self.sent.append((list(commands), force))


class FakeComm:
    def __init__(self):
        self.emergency = []

    def _emergency_force_send(self, cmd, reason, gcode=None):
        self.emergency.append((cmd, reason, gcode))
        return "sent"


class FakePermission:
    def __init__(self, allowed):
        self.allowed = allowed

    def can(self):
        return self.allowed


@pytest.fixture
def plugin():
    instance = ActionCommandPromptPlugin()
    instance._settings = FakeSettings()
    instance._plugin_manager = FakePluginManager()
    instance._printer = FakePrinter()
    instance._logger = logging.getLogger("tests.action_command_prompt")
    instance._identifier = "action_command_prompt"
    instance.initialize()
    return instance


@pytest.fixture
def allow_interact(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ACTION_COMMAND_PROMPT_INTERACT",
        FakePermission(True),
    )


@pytest.fixture
def deny_interact(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ACTION_COMMAND_PROMPT_INTERACT",
        FakePermission(False),
    )


def begin_prompt(plugin, text="Choose", choices=("Yes", "No")):
    plugin.action_command_handler(None, None, f"prompt_begin {text}")
    for choice in choices:
        plugin.action_command_handler(None, None, f"prompt_choice {choice}")
    plugin.action_command_handler(None, None, "prompt_show")


# ~~ Prompt value object


def test_prompt_value_object():
    prompt = Prompt("Pick")
    prompt.add_choice("A")
    prompt.add_choice("B")

    assert prompt.text == "Pick"
    assert prompt.choices == ["A", "B"]
    assert prompt.active is False
    assert prompt.validate_choice(0) is True
    assert prompt.validate_choice(1) is True
    assert prompt.validate_choice(2) is False
    assert prompt.validate_choice(-1) is False

    prompt.activate()
    assert prompt.active is True


# ~~ settings and plugin contracts


def test_settings_defaults(plugin):
    assert plugin.get_settings_defaults() == {
        "enable": "detected",
        "command": "M876",
        "enable_emergency_sending": True,
        "enable_signal_support": True,
    }
    assert plugin.get_api_commands() == {"select": ["choice"]}
    assert plugin.is_api_protected() is True


def test_initialize_loads_settings():
    plugin = ActionCommandPromptPlugin()
    plugin._settings = FakeSettings(
        {"enable": "always", "command": "M123", "enable_signal_support": False}
    )
    plugin._printer = FakePrinter()
    plugin._plugin_manager = FakePluginManager()

    plugin.initialize()

    assert plugin._enable == "always"
    assert plugin._command == "M123"
    assert plugin._enable_signal_support is False


def test_permission_definition(plugin):
    definitions = plugin.get_additional_permissions()

    assert len(definitions) == 1
    assert definitions[0]["key"] == "INTERACT"
    assert definitions[0]["roles"] == ["interact"]


def test_assets_and_templates(plugin):
    assert plugin.get_assets()["js"] == ["js/action_command_prompt.js"]
    assert plugin.get_template_configs()[0]["type"] == "settings"


# ~~ action command handling


def test_prompt_begin_choices_and_show(plugin):
    plugin._cap_prompt_support = True
    plugin._enable = "always"

    begin_prompt(plugin, text="Really?", choices=("Yes", "No"))

    assert plugin._prompt.text == "Really?"
    assert plugin._prompt.choices == ["Yes", "No"]
    assert plugin._prompt.active is True
    assert plugin._plugin_manager.messages == [
        (
            "action_command_prompt",
            {"action": "show", "text": "Really?", "choices": ["Yes", "No"]},
        )
    ]


def test_prompt_show_is_ignored_while_detection_is_incomplete(plugin):
    plugin._enable = "detected"
    plugin._cap_prompt_support = False

    begin_prompt(plugin)

    assert plugin._prompt.active is False
    assert plugin._plugin_manager.messages == []


def test_prompt_show_is_ignored_when_disabled(plugin):
    plugin._enable = "never"

    begin_prompt(plugin)

    assert plugin._prompt.active is False
    assert plugin._plugin_manager.messages == []


def test_prompt_button_adds_choice(plugin):
    plugin.action_command_handler(None, None, "prompt_begin Pick")
    plugin.action_command_handler(None, None, "prompt_button Only")

    assert plugin._prompt.choices == ["Only"]


def test_choice_without_prompt_is_ignored(plugin):
    plugin.action_command_handler(None, None, "prompt_choice A")

    assert plugin._prompt is None


def test_begin_while_active_is_rejected(plugin, caplog):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin, text="First")

    with caplog.at_level(logging.WARNING):
        plugin.action_command_handler(None, None, "prompt_begin Second")

    assert plugin._prompt.text == "First"
    assert "Prompt is already defined" in caplog.text


def test_choices_after_show_are_rejected(plugin, caplog):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin, choices=("A",))

    with caplog.at_level(logging.WARNING):
        plugin.action_command_handler(None, None, "prompt_choice B")

    assert plugin._prompt.choices == ["A"]
    assert "Prompt is already active" in caplog.text


def test_prompt_end_closes_and_clears(plugin):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin)
    plugin._plugin_manager.messages.clear()

    plugin.action_command_handler(None, None, "prompt_end")

    assert plugin._prompt is None
    assert plugin._plugin_manager.messages == [
        ("action_command_prompt", {"action": "close"})
    ]


def test_prompt_end_without_prompt_is_ignored(plugin):
    plugin.action_command_handler(None, None, "prompt_end")

    assert plugin._prompt is None
    assert plugin._plugin_manager.messages == []


def test_non_prompt_action_is_ignored(plugin):
    plugin.action_command_handler(None, None, "notification hello")

    assert plugin._prompt is None
    assert plugin._plugin_manager.messages == []


# ~~ API


def test_api_get_returns_active_prompt(plugin, allow_interact):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin, text="Pick", choices=("A", "B"))
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/action_command_prompt"):
        data = plugin.on_api_get(flask.request).get_json()

    assert data == {"text": "Pick", "choices": ["A", "B"]}


def test_api_get_without_prompt(plugin, allow_interact):
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/action_command_prompt"):
        data = plugin.on_api_get(flask.request).get_json()

    assert data is None


def test_api_get_requires_permission(plugin, deny_interact):
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/action_command_prompt"):
        with pytest.raises(Forbidden):
            plugin.on_api_get(flask.request)


def test_select_without_prompt_conflicts(plugin, allow_interact):
    with pytest.raises(Conflict):
        plugin.on_api_command("select", {"choice": 0})


def test_select_requires_permission(plugin, deny_interact):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin)

    with pytest.raises(Forbidden):
        plugin.on_api_command("select", {"choice": 0})


@pytest.mark.parametrize("choice", [2, -1, "0", None])
def test_select_rejects_invalid_choice(plugin, allow_interact, choice):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin)

    with pytest.raises(BadRequest):
        plugin.on_api_command("select", {"choice": choice})

    assert plugin._prompt is not None


def test_select_sends_answer_and_closes(plugin, allow_interact):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin, choices=("A", "B"))
    plugin._plugin_manager.messages.clear()

    plugin.on_api_command("select", {"choice": 1})

    assert plugin._prompt is None
    assert plugin._printer.sent == [(["M876 S1"], True)]
    assert plugin._plugin_manager.messages == [
        ("action_command_prompt", {"action": "close"})
    ]


def test_select_uses_command_template(plugin, allow_interact):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    plugin._command = "M876 S{choice} P1"
    begin_prompt(plugin, choices=("A", "B"))

    plugin.on_api_command("select", {"choice": 1})

    assert plugin._printer.sent == [(["M876 S1 P1"], True)]


# ~~ gcode queuing and firmware capability


def test_queuing_handler_force_sends_prompt_command(plugin):
    plugin._enable = "always"
    plugin._cap_prompt_support = True
    comm = FakeComm()

    result = plugin.gcode_queuing_handler(comm, "queuing", "M876 S0", "M876", "M876")

    assert result == "sent"
    assert comm.emergency == [("M876 S0", "Force-sending M876 to the printer", "M876")]


@pytest.mark.parametrize(
    "enable,cap,emergency",
    [("never", True, True), ("detected", False, True), ("always", True, False)],
)
def test_queuing_handler_skips_when_disabled(plugin, enable, cap, emergency):
    plugin._enable = enable
    plugin._cap_prompt_support = cap
    plugin._enable_emergency_sending = emergency
    comm = FakeComm()

    result = plugin.gcode_queuing_handler(comm, "queuing", "M876 S0", "M876", "M876")

    assert result is None
    assert comm.emergency == []


def test_queuing_handler_requires_s_parameter(plugin):
    plugin._enable = "always"
    plugin._cap_prompt_support = True
    plugin._enable_emergency_sending = True
    comm = FakeComm()

    assert plugin.gcode_queuing_handler(comm, "queuing", "M876", "M876", "M876") is None
    assert comm.emergency == []


def test_queuing_handler_ignores_other_gcode(plugin):
    plugin._enable = "always"
    plugin._cap_prompt_support = True
    comm = FakeComm()

    assert plugin.gcode_queuing_handler(comm, "queuing", "M105", "M105", "M105") is None
    assert comm.emergency == []


def test_firmware_capability_enables_prompt_support(plugin):
    plugin._enable = "detected"
    plugin._cap_prompt_support = False
    plugin._enable_signal_support = True

    plugin.firmware_capability_handler(None, "PROMPT_SUPPORT", True, False)

    assert plugin._cap_prompt_support is True
    assert plugin._printer.sent == [(["M876 P1"], False)]


def test_firmware_capability_without_signal_support(plugin):
    plugin._enable = "detected"
    plugin._enable_signal_support = False

    plugin.firmware_capability_handler(None, "PROMPT_SUPPORT", True, False)

    assert plugin._cap_prompt_support is True
    assert plugin._printer.sent == []


def test_unrelated_firmware_capability_is_ignored(plugin):
    plugin.firmware_capability_handler(None, "OTHER", True, False)

    assert plugin._cap_prompt_support is False


def test_connected_event_sends_signal_when_always(plugin):
    plugin._enable = "always"
    plugin._enable_signal_support = True

    plugin.on_event("Connected", {})

    assert plugin._printer.sent == [(["M876 P1"], False)]


def test_connected_event_does_not_signal_when_detected(plugin):
    plugin._enable = "detected"
    plugin._enable_signal_support = True

    plugin.on_event("Connected", {})

    assert plugin._printer.sent == []


def test_disconnected_event_closes_prompt(plugin):
    plugin._cap_prompt_support = True
    plugin._enable = "always"
    begin_prompt(plugin)
    plugin._plugin_manager.messages.clear()

    plugin.on_event("Disconnected", {})

    assert plugin._prompt is None
    assert plugin._plugin_manager.messages == [
        ("action_command_prompt", {"action": "close"})
    ]
