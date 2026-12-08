"""Tests for :mod:`octoprint.systemcommands`.

The manager hands the configured string to a shell unchanged; it performs no
quoting, escaping or placeholder substitution itself.  These tests pin that
contract and the error handling around the underlying command line caller.
"""

from unittest import mock

import pytest

import octoprint.systemcommands
from octoprint.systemcommands import SystemCommandManager, system_command_manager
from octoprint.util.commandline import CommandlineError


class FakeCapture:
    def __init__(self, text):
        self.text = text


class FakeProcess:
    def __init__(self, returncode=None, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = FakeCapture(stdout) if stdout is not None else None
        self.stderr = FakeCapture(stderr) if stderr is not None else None


@pytest.fixture
def manager():
    manager = SystemCommandManager()
    manager._caller = mock.MagicMock()
    return manager


@pytest.fixture
def configured_commands(monkeypatch):
    values = {}

    fake_settings = mock.MagicMock()
    fake_settings.get.side_effect = lambda path: values.get(tuple(path))
    monkeypatch.setattr(octoprint.systemcommands, "settings", lambda: fake_settings)
    return values


@pytest.mark.parametrize("command", [None, ""])
def test_execute_empty_command_returns_false(manager, command):
    assert manager.execute(command) is False
    manager._caller.non_blocking_call.assert_not_called()


def test_execute_passes_command_through_unchanged(manager):
    command = 'echo "{name}" %s && echo done'
    manager._caller.non_blocking_call.return_value = FakeProcess()

    assert manager.execute(command) is True
    manager._caller.non_blocking_call.assert_called_once_with(command, shell=True)


def test_execute_raises_on_nonzero_return_code(manager):
    manager._caller.non_blocking_call.return_value = FakeProcess(
        returncode=3, stdout="out", stderr="err"
    )

    with pytest.raises(CommandlineError) as exc_info:
        manager.execute("false")

    assert exc_info.value.returncode == 3
    assert exc_info.value.stdout == "out"
    assert exc_info.value.stderr == "err"


def test_execute_handles_missing_output_streams(manager):
    manager._caller.non_blocking_call.return_value = FakeProcess(
        returncode=1, stdout=None, stderr=None
    )

    with pytest.raises(CommandlineError) as exc_info:
        manager.execute("false")

    assert exc_info.value.returncode == 1
    assert exc_info.value.stdout == ""
    assert exc_info.value.stderr == ""


def test_execute_raises_when_process_cannot_be_started(manager):
    manager._caller.non_blocking_call.return_value = None

    with pytest.raises(CommandlineError) as exc_info:
        manager.execute("false")

    assert exc_info.value.returncode is None
    assert exc_info.value.stdout == ""
    assert exc_info.value.stderr == ""


def test_execute_wraps_unexpected_exceptions(manager):
    manager._caller.non_blocking_call.side_effect = OSError("boom")

    with pytest.raises(CommandlineError) as exc_info:
        manager.execute("false")

    assert exc_info.value.returncode is None


def test_execute_returns_true_while_process_is_running(manager):
    # non_blocking_call starts the command asynchronously, so returncode is
    # still None when execute() returns.  A command that fails later is
    # therefore reported as success.
    manager._caller.non_blocking_call.return_value = FakeProcess(returncode=None)

    assert manager.execute("false") is True


def test_get_command_reads_server_commands_path(manager, configured_commands):
    configured_commands[("server", "commands", "serverRestartCommand")] = "restart-me"

    assert manager.get_command("serverRestartCommand") == "restart-me"
    assert manager.get_server_restart_command() == "restart-me"
    assert manager.has_server_restart_command() is True


def test_commands_are_disabled_when_not_configured(manager, configured_commands):
    assert manager.has_server_restart_command() is False
    assert manager.has_system_restart_command() is False
    assert manager.has_system_shutdown_command() is False

    assert manager.perform_server_restart() is False
    assert manager.perform_system_restart() is False
    assert manager.perform_system_shutdown() is False
    manager._caller.non_blocking_call.assert_not_called()


def test_perform_commands_use_configured_strings(manager, configured_commands):
    configured_commands[("server", "commands", "serverRestartCommand")] = "restart"
    configured_commands[("server", "commands", "systemRestartCommand")] = "reboot"
    configured_commands[("server", "commands", "systemShutdownCommand")] = "halt"
    manager._caller.non_blocking_call.return_value = FakeProcess()

    assert manager.perform_server_restart() is True
    assert manager.perform_system_restart() is True
    assert manager.perform_system_shutdown() is True

    assert manager._caller.non_blocking_call.call_args_list == [
        mock.call("restart", shell=True),
        mock.call("reboot", shell=True),
        mock.call("halt", shell=True),
    ]


def test_system_command_manager_is_a_singleton(monkeypatch):
    monkeypatch.setattr(octoprint.systemcommands, "_instance", None)

    first = system_command_manager()
    second = system_command_manager()

    assert isinstance(first, SystemCommandManager)
    assert first is second
