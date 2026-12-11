"""The shell event handler check of the Health Check plugin.

The check reports event handlers that run a shell command. A handler without an
explicit ``shell`` setting runs through a shell because that is the historical
default; one that asks for it explicitly is only informational.
"""

from unittest import mock

from octoprint.plugins.health_check.checks import Result
from octoprint.plugins.health_check.checks.event_handlers_shell import (
    EventHandlersShellCheck,
)


def run_check(events):
    with mock.patch("octoprint.settings.settings") as settings:
        settings.return_value.get.return_value = events
        return EventHandlersShellCheck().perform_check()


def result_of(events):
    # the pydantic model hands the value back, so map it to the enum again
    return Result(run_check(events).result)


def test_no_event_handlers_is_ok():
    assert result_of({}) is Result.OK
    assert result_of(None) is Result.OK


def test_implicit_shell_is_an_issue():
    events = {
        "subscriptions": [
            {"type": "system", "event": "PrintStarted", "command": "a"},
            {"type": "system", "event": "PrintDone", "command": "b"},
        ]
    }

    assert result_of(events) is Result.ISSUE
    assert run_check(events).context == {"implicit": 2, "explicit": 0}


def test_explicit_shell_is_only_information():
    events = {
        "subscriptions": [
            {"type": "system", "shell": True, "command": "a"},
        ]
    }

    assert result_of(events) is Result.INFO
    assert run_check(events).context == {"implicit": 0, "explicit": 1}


def test_implicit_shell_wins_over_explicit():
    events = {
        "subscriptions": [
            {"type": "system", "shell": True, "command": "a"},
            {"type": "system", "shell": False, "command": "b"},
            {"type": "system", "command": "c"},
        ]
    }

    assert result_of(events) is Result.ISSUE
    assert run_check(events).context == {"implicit": 1, "explicit": 1}


def test_non_system_subscriptions_are_ignored():
    events = {
        "subscriptions": [
            {"type": "plugin", "command": "a"},
            {"type": "system", "shell": False, "command": "b"},
        ]
    }

    assert result_of(events) is Result.OK
