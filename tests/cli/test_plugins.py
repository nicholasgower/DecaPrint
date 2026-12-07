"""Tests for plugin management on the command line.

Covers the ``octoprint plugins`` command group that exposes commands provided
by plugins, and the validation done by the ``octoprint dev plugin:*`` helpers
that do not need network access.
"""

import pytest

from octoprint.cli.plugins import OctoPrintPluginCommands


def test_plugins_lists_bundled_commands(invoke):
    result = invoke(["plugins", "--help"])

    assert result.exit_code == 0
    assert "Initializing settings & plugin subsystem" in result.output
    assert "softwareupdate:check" in result.output


def test_plugins_runs_command_from_plugin_folder(invoke, dummy_plugin):
    result = invoke(["plugins", "dummy:greet", "Alice"])

    assert result.exit_code == 0
    assert result.output.splitlines()[-1] == "hi Alice"


def test_plugins_dummy_command_has_help(invoke, dummy_plugin):
    result = invoke(["plugins", "dummy:greet", "--help"])

    assert result.exit_code == 0
    assert "Greet someone." in result.output


def test_plugins_unknown_command_fails(invoke, dummy_plugin):
    result = invoke(["plugins", "dummy:nope"])

    assert result.exit_code == 2
    assert "No such command 'dummy:nope'" in result.output


def test_plugins_disabled_plugin_is_hidden(invoke, dummy_plugin, write_config):
    write_config({"plugins": {"_disabled": ["dummy"]}})

    result = invoke(["plugins", "--help"])

    assert result.exit_code == 0
    assert "dummy:greet" not in result.output


def test_plugins_disabled_plugin_command_fails(invoke, dummy_plugin, write_config):
    write_config({"plugins": {"_disabled": ["dummy"]}})

    result = invoke(["plugins", "dummy:greet"])

    assert result.exit_code == 2
    assert "No such command 'dummy:greet'" in result.output


def test_invalid_plugin_cli_command_is_ignored():
    group = OctoPrintPluginCommands(name="plugins")
    group.hooks = {"broken": lambda *args, **kwargs: ["not a click command"]}

    assert group._get_commands() == {}


def test_failing_plugin_cli_hook_does_not_break_other_commands():
    def failing(*args, **kwargs):
        raise RuntimeError("boom")

    group = OctoPrintPluginCommands(name="plugins")
    group.hooks = {"broken": failing}

    assert group._get_commands() == {}


@pytest.mark.parametrize(
    "args, expected",
    [
        (["dev", "plugin:uninstall", "someplugin"], "doesn't look like an OctoPrint"),
        (["dev", "plugin:install", "--path"], "requires an argument"),
    ],
)
def test_dev_plugin_commands_validate_their_input(invoke, args, expected):
    result = invoke(args)

    assert result.exit_code != 0
    assert expected in result.output


def test_dev_plugin_install_rejects_non_plugin_folder(invoke, tmp_path):
    folder = tmp_path / "not-a-plugin"
    folder.mkdir()

    result = invoke(["dev", "plugin:install", "--path", str(folder)])

    assert result.exit_code == 1
    assert "This doesn't look like an OctoPrint plugin folder" in result.output
