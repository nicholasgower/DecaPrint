"""Safe mode selection during platform initialization.

:func:`octoprint.init_platform` is the only place that decides whether a start
is a safe-mode start. It combines the command line flag, the
``server.startOnceInSafeMode`` setting and the ``.incomplete_startup`` marker
left behind by a previous abort, in that order of precedence. The CLI then
turns the resulting value into the reason it logs.

The steps after the decision (logging, event manager, connectivity checker,
plugin manager and environment detector) are replaced by doubles: they need a
network, the real plugin discovery or global logging state, none of which is
relevant to the decision itself.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest import mock

import pytest
import yaml
from _fakes.events import RecordingEventManager
from _fakes.plugins import RecordingPluginManager

import octoprint
import octoprint.settings

INCOMPLETE_STARTUP = ".incomplete_startup"


@pytest.fixture
def platform(monkeypatch, basedir):
    """Run ``init_platform`` with every post-decision step replaced.

    The returned namespace records the values ``init_platform`` passed to the
    plugin system (the only consumer of the safe-mode value) and exposes the
    basedir the settings manager is built against.
    """
    monkeypatch.setattr(
        octoprint,
        "preinit_logging",
        lambda *args, **kwargs: (logging.getLogger("octoprint.test"), []),
    )
    monkeypatch.setattr(
        octoprint,
        "init_logging",
        lambda *args, **kwargs: logging.getLogger("octoprint.test"),
    )
    monkeypatch.setattr(
        octoprint, "init_event_manager", lambda settings: RecordingEventManager()
    )
    monkeypatch.setattr(
        octoprint, "init_connectivity_checker", lambda *args, **kwargs: object()
    )
    monkeypatch.setattr(octoprint, "init_environment_detector", lambda pm: object())

    plugin_manager = RecordingPluginManager()
    plugin_system_safe_modes = []

    def init_pluginsystem(settings, safe_mode=False, **kwargs):
        plugin_system_safe_modes.append(safe_mode)
        return plugin_manager

    monkeypatch.setattr(octoprint, "init_pluginsystem", init_pluginsystem)

    # the settings factory is a process wide singleton
    monkeypatch.setattr(octoprint.settings, "_instance", None)

    yield SimpleNamespace(
        basedir=basedir,
        plugin_manager=plugin_manager,
        plugin_system_safe_modes=plugin_system_safe_modes,
    )


def _write_config(basedir, config):
    with open(basedir / "config.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f)


def _init(platform, **kwargs):
    seen = {}

    def after_safe_mode(**values):
        seen.update(values)

    components = octoprint.init_platform(
        str(platform.basedir),
        None,
        after_safe_mode=after_safe_mode,
        **kwargs,
    )
    return components, seen


def test_clean_start_does_not_enable_safe_mode(platform):
    components, seen = _init(platform)

    assert components[2] is None
    assert not seen["safe_mode"]
    assert platform.plugin_system_safe_modes == [None]


def test_incomplete_startup_marker_enables_safe_mode(platform):
    (platform.basedir / INCOMPLETE_STARTUP).touch()

    components, seen = _init(platform)

    assert components[2] == "incomplete_startup"
    assert seen["safe_mode"] == "incomplete_startup"
    assert platform.plugin_system_safe_modes == ["incomplete_startup"]


def test_start_once_in_safe_mode_setting_enables_safe_mode(platform):
    _write_config(platform.basedir, {"server": {"startOnceInSafeMode": True}})

    components, seen = _init(platform)

    assert components[2] == "settings"
    assert seen["safe_mode"] == "settings"


def test_ignore_incomplete_startup_disables_the_marker(platform):
    (platform.basedir / INCOMPLETE_STARTUP).touch()
    _write_config(platform.basedir, {"server": {"ignoreIncompleteStartup": True}})

    components, _ = _init(platform)

    assert components[2] is None
    # the marker is only cleared after a successful start, never by the decision
    assert (platform.basedir / INCOMPLETE_STARTUP).exists()


def test_start_once_setting_wins_over_incomplete_startup(platform):
    (platform.basedir / INCOMPLETE_STARTUP).touch()
    _write_config(platform.basedir, {"server": {"startOnceInSafeMode": True}})

    components, _ = _init(platform)

    assert components[2] == "settings"


def test_command_line_flag_wins_over_every_other_reason(platform):
    (platform.basedir / INCOMPLETE_STARTUP).touch()
    _write_config(platform.basedir, {"server": {"startOnceInSafeMode": True}})

    components, _ = _init(platform, safe_mode="flag")

    assert components[2] == "flag"


@pytest.mark.parametrize(
    ("safe_mode", "reason"),
    [
        ("flag", "command line flag"),
        ("settings", "setting in config.yaml"),
        ("incomplete_startup", "problem during last startup"),
    ],
)
def test_cli_logs_the_reason_for_safe_mode(caplog, safe_mode, reason):
    """``run_server`` names why safe mode is active, per source."""
    from octoprint.cli.server import run_server

    caplog.set_level(logging.INFO, logger="octoprint.startup")

    def fake_init_platform(*args, **kwargs):
        kwargs["after_safe_mode"](recorder=None, safe_mode=safe_mode)
        return (
            mock.sentinel.settings,
            mock.sentinel.logger,
            safe_mode,
            mock.sentinel.event_manager,
            mock.sentinel.connectivity_checker,
            mock.sentinel.plugin_manager,
            mock.sentinel.environment_detector,
        )

    with (
        mock.patch("octoprint.init_platform", side_effect=fake_init_platform),
        mock.patch("octoprint.server.Server") as server,
    ):
        run_server(
            basedir=None,
            configfile=None,
            host="127.0.0.1",
            port=5000,
            v6_only=False,
            debug=False,
            allow_root=False,
            logging_config=None,
            verbosity=0,
            safe_mode=safe_mode,
            ignore_blocklist=True,
        )

    assert "Starting in SAFE MODE" in caplog.text
    assert f"Reason for safe mode: {reason}" in caplog.text
    server.return_value.run.assert_called_once()


def test_cli_does_not_log_safe_mode_for_a_clean_start(caplog):
    from octoprint.cli.server import run_server

    caplog.set_level(logging.INFO, logger="octoprint.startup")

    def fake_init_platform(*args, **kwargs):
        kwargs["after_safe_mode"](recorder=None, safe_mode=None)
        return (
            mock.sentinel.settings,
            mock.sentinel.logger,
            None,
            mock.sentinel.event_manager,
            mock.sentinel.connectivity_checker,
            mock.sentinel.plugin_manager,
            mock.sentinel.environment_detector,
        )

    with (
        mock.patch("octoprint.init_platform", side_effect=fake_init_platform),
        mock.patch("octoprint.server.Server"),
    ):
        run_server(
            basedir=None,
            configfile=None,
            host="127.0.0.1",
            port=5000,
            v6_only=False,
            debug=False,
            allow_root=False,
            logging_config=None,
            verbosity=0,
            safe_mode=None,
            ignore_blocklist=True,
        )

    assert "SAFE MODE" not in caplog.text
    assert "Reason for safe mode" not in caplog.text
