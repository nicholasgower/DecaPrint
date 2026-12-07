"""Fixtures shared by the CLI tests.

Every CLI invocation initializes the process wide settings and plugin manager
singletons.  They have to be reset between calls, otherwise the next command
fails with ``Settings Manager already initialized``.  The plugin command group
caches its state on the click group instance for the same reason, and some
commands reconfigure logging, so both are restored around each test.
"""

import logging
import os

import pytest
import yaml
from click.testing import CliRunner

import octoprint.cli.plugins
import octoprint.plugin
import octoprint.settings
from octoprint.cli import octo


def reset_singletons():
    """Drop the cached settings and plugin manager instances."""
    octoprint.settings._instance = None
    octoprint.plugin._instance = None

    group = octoprint.cli.plugins.cli
    group._initialized = False
    group.settings = None
    group.plugin_manager = None
    group.hooks = {}


@pytest.fixture(autouse=True)
def restore_process_state():
    """Undo global state changes made by a CLI invocation."""
    root = logging.getLogger()
    handlers = root.handlers[:]
    level = root.level
    disabled = logging.root.manager.disable
    logger_state = {
        name: (logger.disabled, logger.level, logger.handlers[:])
        for name, logger in logging.root.manager.loggerDict.items()
        if isinstance(logger, logging.Logger)
    }
    known_handlers = {id(handler) for handler in handlers}
    for _, _, logger_handlers in logger_state.values():
        known_handlers.update(id(handler) for handler in logger_handlers)

    reset_singletons()
    try:
        yield
    finally:
        reset_singletons()

        # init_platform installs file handlers for the basedir logs; close the
        # ones created during the test before dropping them again
        live_loggers = [
            logger
            for logger in logging.root.manager.loggerDict.values()
            if isinstance(logger, logging.Logger)
        ]
        for logger in [root, *live_loggers]:
            for handler in logger.handlers:
                if id(handler) not in known_handlers:
                    handler.close()

        root.handlers[:] = handlers
        root.setLevel(level)
        logging.disable(disabled)
        for name, (
            logger_disabled,
            logger_level,
            logger_handlers,
        ) in logger_state.items():
            logger = logging.root.manager.loggerDict.get(name)
            if isinstance(logger, logging.Logger):
                logger.disabled = logger_disabled
                logger.level = logger_level
                logger.handlers[:] = logger_handlers


@pytest.fixture
def cli_basedir(tmp_path):
    """A path below ``tmp_path`` used as ``--basedir`` by the CLI."""
    return str(tmp_path / "basedir")


@pytest.fixture
def invoke(cli_basedir):
    """Invoke the ``octoprint`` command with a throwaway basedir."""

    def _invoke(args, input=None, basedir=None, configfile=None):
        reset_singletons()
        command = ["-b", basedir or cli_basedir]
        if configfile is not None:
            command += ["-c", str(configfile)]
        return CliRunner().invoke(octo, [*command, *args], input=input)

    return _invoke


@pytest.fixture
def write_config(cli_basedir):
    """Write a ``config.yaml`` into the temporary basedir."""

    def _write(config):
        os.makedirs(cli_basedir, exist_ok=True)
        path = os.path.join(cli_basedir, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(config, f)
        return path

    return _write


DUMMY_PLUGIN = """
import click

__plugin_name__ = "Dummy"
__plugin_version__ = "1.0.0"
__plugin_pythoncompat__ = ">=3.7,<4"


def dummy_commands(*args, **kwargs):
    @click.command("greet")
    @click.argument("name", default="World")
    def greet(name):
        '''Greet someone.'''
        click.echo(f"hi {name}")

    return [greet]


__plugin_hooks__ = {"octoprint.cli.commands": dummy_commands}
"""


@pytest.fixture
def dummy_plugin(cli_basedir):
    """Install a minimal plugin providing a ``dummy:greet`` CLI command."""
    plugins_folder = os.path.join(cli_basedir, "plugins")
    os.makedirs(plugins_folder, exist_ok=True)
    path = os.path.join(plugins_folder, "dummy.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(DUMMY_PLUGIN)
    return path
