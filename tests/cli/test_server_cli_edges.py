"""Edge case tests for ``octoprint.cli.server`` without starting a server."""

import importlib.util
import logging
import pathlib
import sys
from unittest import mock

import click
import pytest
from click.testing import CliRunner

from octoprint import FatalStartupError, __display_version__
from octoprint.cli import server as server_cli
from octoprint.cli.server import _ensure_development_only, run_server
from octoprint.logging import get_divider_line
from octoprint.logging.handlers import (
    CombinedLogHandler,
    OctoPrintLogHandler,
    PluginTimingsLogHandler,
)


def _run_server_args(**overrides):
    kwargs = {
        "basedir": None,
        "configfile": None,
        "host": "127.0.0.1",
        "port": 5000,
        "v6_only": False,
        "debug": False,
        "allow_root": False,
        "logging_config": None,
        "verbosity": 0,
        "safe_mode": None,
        "ignore_blocklist": False,
    }
    kwargs.update(overrides)
    return kwargs


def _capture_run_server_callbacks(monkeypatch):
    captured = {}

    def fake_init_platform(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return (
            mock.sentinel.settings,
            mock.sentinel.logger,
            mock.sentinel.safe_mode,
            mock.sentinel.event_manager,
            mock.sentinel.connectivity_checker,
            mock.sentinel.plugin_manager,
            mock.sentinel.environment_detector,
        )

    monkeypatch.setattr("octoprint.init_platform", fake_init_platform)
    monkeypatch.setattr("octoprint.server.Server", mock.Mock())
    run_server(**_run_server_args())
    return captured


class _FakeRecorder:
    def __init__(self, length):
        self.length = length
        self.target = None
        self.flush_calls = 0

    def __len__(self):
        return self.length

    def setTarget(self, target):
        self.target = target

    def flush(self):
        self.flush_calls += 1


class _FakeDaemon:
    instances = []

    def __init__(self, pidfile):
        self.pidfile = pidfile
        self.calls = []
        _FakeDaemon.instances.append(self)

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def restart(self):
        self.calls.append("restart")

    def status(self):
        self.calls.append("status")


@pytest.fixture
def daemon_server_module():
    """Load ``server.py`` as if daemon mode were supported on this platform."""
    source = pathlib.Path(server_cli.__file__)
    spec = importlib.util.spec_from_file_location(
        "_octoprint_cli_server_daemon_test", source
    )
    module = importlib.util.module_from_spec(spec)
    original_platform = sys.platform
    sys.platform = "linux"
    try:
        spec.loader.exec_module(module)
    finally:
        sys.platform = original_platform
    return module


@pytest.fixture
def fake_daemon(monkeypatch):
    _FakeDaemon.instances = []
    monkeypatch.setattr("octoprint.daemon.Daemon", _FakeDaemon)
    return _FakeDaemon


def test_ensure_development_only_allows_development(monkeypatch):
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version", lambda: True
    )

    _ensure_development_only("--test-flag")


def test_ensure_development_only_rejects_release(monkeypatch):
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version", lambda: False
    )

    with pytest.raises(
        click.UsageError,
        match="--test-flag is only available in development environments",
    ):
        _ensure_development_only("--test-flag")


@pytest.mark.parametrize(
    "args, expected_level",
    [
        (["safemode"], logging.WARNING),
        (["safemode", "-v"], logging.DEBUG),
    ],
)
def test_safemode_configures_logging_level_and_saves_flag(
    monkeypatch, args, expected_level
):
    settings = mock.Mock()
    init_settings = mock.Mock(return_value=settings)
    monkeypatch.setattr("octoprint.init_settings", init_settings)

    with mock.patch.object(server_cli.logging, "basicConfig") as basic_config:
        result = CliRunner().invoke(server_cli.cli, args)

    assert result.exit_code == 0
    basic_config.assert_called_once_with(level=expected_level)
    init_settings.assert_called_once_with(None, None, overlays=None)
    settings.setBoolean.assert_called_once_with(["server", "startOnceInSafeMode"], True)
    settings.save.assert_called_once_with()
    assert "Safe mode flag set" in result.output


def test_safemode_forwards_basedir_configfile_and_overlays(monkeypatch, tmp_path):
    settings = mock.Mock()
    init_settings = mock.Mock(return_value=settings)
    monkeypatch.setattr("octoprint.init_settings", init_settings)
    basedir = tmp_path / "basedir"
    configfile = tmp_path / "config.yaml"
    overlay = tmp_path / "overlay.yaml"

    with mock.patch.object(server_cli.logging, "basicConfig"):
        result = CliRunner().invoke(
            server_cli.cli,
            [
                "safemode",
                "-b",
                str(basedir),
                "-c",
                str(configfile),
                "--overlay",
                str(overlay),
            ],
        )

    assert result.exit_code == 0
    init_settings.assert_called_once_with(
        str(basedir), str(configfile), overlays=(str(overlay),)
    )


def test_safemode_reports_init_settings_failure(monkeypatch):
    init_settings = mock.Mock(side_effect=FatalStartupError("cannot load settings"))
    monkeypatch.setattr("octoprint.init_settings", init_settings)

    with mock.patch.object(server_cli.logging, "basicConfig"):
        result = CliRunner().invoke(server_cli.cli, ["safemode"])

    assert result.exit_code == -1
    assert "Traceback (most recent call last)" in result.output
    assert (
        "There was a fatal error initializing the settings manager: "
        "cannot load settings" in result.output
    )
    init_settings.assert_called_once_with(None, None, overlays=None)


def test_serve_forwards_all_options(monkeypatch, tmp_path):
    run_server_mock = mock.Mock()
    monkeypatch.setattr(server_cli, "run_server", run_server_mock)
    basedir = tmp_path / "basedir"
    configfile = tmp_path / "config.yaml"
    overlay = tmp_path / "overlay.yaml"
    logging_config = tmp_path / "logging.yaml"

    result = CliRunner().invoke(
        server_cli.cli,
        [
            "serve",
            "-b",
            str(basedir),
            "-c",
            str(configfile),
            "--overlay",
            str(overlay),
            "-vv",
            "--safe",
            "--no-color",
            "--host",
            "127.0.0.1",
            "--port",
            "8123",
            "-6",
            "--logging",
            str(logging_config),
            "--debug",
            "--iknowwhatimdoing",
            "--ignore-blocklist",
        ],
    )

    assert result.exit_code == 0
    run_server_mock.assert_called_once_with(
        str(basedir),
        str(configfile),
        "127.0.0.1",
        8123,
        True,
        True,
        True,
        str(logging_config),
        2,
        "flag",
        True,
        overlays=(str(overlay),),
        disable_color=True,
        disable_login=False,
    )


def test_serve_ipv4_keeps_explicit_host(monkeypatch):
    run_server_mock = mock.Mock()
    monkeypatch.setattr(server_cli, "run_server", run_server_mock)

    result = CliRunner().invoke(server_cli.cli, ["serve", "-4", "--host", "10.0.0.2"])

    assert result.exit_code == 0
    assert run_server_mock.call_args.args[2] == "10.0.0.2"


def test_run_server_forwards_arguments_and_callbacks(monkeypatch):
    captured = {}
    components = (
        mock.sentinel.settings,
        mock.sentinel.logger,
        mock.sentinel.returned_safe_mode,
        mock.sentinel.event_manager,
        mock.sentinel.connectivity_checker,
        mock.sentinel.plugin_manager,
        mock.sentinel.environment_detector,
    )

    def fake_init_platform(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return components

    monkeypatch.setattr("octoprint.init_platform", fake_init_platform)
    server_cls = mock.Mock()
    monkeypatch.setattr("octoprint.server.Server", server_cls)
    daemon = mock.sentinel.daemon

    run_server(
        basedir="/tmp/base",
        configfile="/tmp/config.yaml",
        host="127.0.0.1",
        port=8123,
        v6_only=True,
        debug=True,
        allow_root=True,
        logging_config="/tmp/logging.yaml",
        verbosity=2,
        safe_mode="flag",
        ignore_blocklist=True,
        octoprint_daemon=daemon,
        overlays=("overlay.yaml",),
        disable_color=True,
        disable_login=True,
    )

    assert captured["args"] == ("/tmp/base", "/tmp/config.yaml")
    init_kwargs = captured["kwargs"]
    assert init_kwargs["overlays"] == ("overlay.yaml",)
    assert init_kwargs["logging_file"] == "/tmp/logging.yaml"
    assert init_kwargs["debug"] is True
    assert init_kwargs["verbosity"] == 2
    assert init_kwargs["uncaught_logger"] == "octoprint.cli.server"
    assert init_kwargs["safe_mode"] == "flag"
    assert init_kwargs["ignore_blocklist"] is True
    assert init_kwargs["disable_color"] is True
    assert callable(init_kwargs["after_safe_mode"])
    assert callable(init_kwargs["after_environment_detector"])

    server_cls.assert_called_once_with(
        settings=mock.sentinel.settings,
        plugin_manager=mock.sentinel.plugin_manager,
        event_manager=mock.sentinel.event_manager,
        connectivity_checker=mock.sentinel.connectivity_checker,
        environment_detector=mock.sentinel.environment_detector,
        host="127.0.0.1",
        port=8123,
        v6_only=True,
        debug=True,
        safe_mode=mock.sentinel.returned_safe_mode,
        allow_root=True,
        octoprint_daemon=daemon,
        disable_login=True,
    )
    server_cls.return_value.run.assert_called_once_with()


@pytest.mark.parametrize(
    "safe_mode, reason",
    [
        ("flag", "command line flag"),
        ("settings", "setting in config.yaml"),
        ("incomplete_startup", "problem during last startup"),
        ("something_else", "unknown"),
    ],
)
def test_log_startup_reports_safe_mode_reason(monkeypatch, caplog, safe_mode, reason):
    callbacks = _capture_run_server_callbacks(monkeypatch)
    arm_rollover = mock.Mock()
    monkeypatch.setattr(PluginTimingsLogHandler, "arm_rollover", arm_rollover)
    caplog.set_level(logging.INFO, logger="octoprint.startup")

    callbacks["kwargs"]["after_safe_mode"](recorder=None, safe_mode=safe_mode)

    arm_rollover.assert_called_once_with()
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "octoprint.startup"
    ]
    assert get_divider_line("*") in messages
    assert any(message.startswith("Starting OctoPrint ") for message in messages)
    assert "Starting in SAFE MODE. Third party plugins will be disabled!" in messages
    assert f"Reason for safe mode: {reason}" in messages


def test_log_startup_clean_start_does_not_mention_safe_mode(monkeypatch, caplog):
    callbacks = _capture_run_server_callbacks(monkeypatch)
    monkeypatch.setattr(PluginTimingsLogHandler, "arm_rollover", mock.Mock())
    caplog.set_level(logging.INFO, logger="octoprint.startup")

    callbacks["kwargs"]["after_safe_mode"](recorder=None, safe_mode=None)

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "octoprint.startup"
    ]
    assert "Starting in SAFE MODE. Third party plugins will be disabled!" not in messages
    assert not any(message.startswith("Reason for safe mode:") for message in messages)


def test_log_startup_flushes_non_empty_recorder(monkeypatch, caplog):
    callbacks = _capture_run_server_callbacks(monkeypatch)
    monkeypatch.setattr(PluginTimingsLogHandler, "arm_rollover", mock.Mock())
    caplog.set_level(logging.INFO, logger="octoprint.startup")
    recorder = _FakeRecorder(2)

    callbacks["kwargs"]["after_safe_mode"](recorder=recorder, safe_mode=None)

    assert isinstance(recorder.target, CombinedLogHandler)
    assert recorder.flush_calls == 1
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "octoprint.startup"
    ]
    assert get_divider_line("-", "Logged during platform initialization:") in messages
    assert get_divider_line("-") in messages


def test_log_startup_ignores_empty_recorder(monkeypatch, caplog):
    callbacks = _capture_run_server_callbacks(monkeypatch)
    monkeypatch.setattr(PluginTimingsLogHandler, "arm_rollover", mock.Mock())
    caplog.set_level(logging.INFO, logger="octoprint.startup")
    recorder = _FakeRecorder(0)

    callbacks["kwargs"]["after_safe_mode"](recorder=recorder, safe_mode=None)

    assert recorder.target is None
    assert recorder.flush_calls == 0
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name == "octoprint.startup"
    ]
    assert not any(
        "Logged during platform initialization:" in message for message in messages
    )


@pytest.mark.parametrize(
    "safe_mode, expects_safe_line",
    [("flag", True), (None, False)],
)
def test_log_register_rollover_callback_logs_restart(
    monkeypatch, safe_mode, expects_safe_line
):
    callbacks = _capture_run_server_callbacks(monkeypatch)
    registered = []
    monkeypatch.setattr(
        OctoPrintLogHandler,
        "registerRolloverCallback",
        lambda callback, *args, **kwargs: registered.append(callback),
    )
    plugin_manager = mock.Mock()
    environment_detector = mock.Mock()
    handler = mock.sentinel.file_handler
    requested_handlers = []

    def fake_get_handler(name):
        requested_handlers.append(name)
        return handler

    log_calls = []

    def fake_log_to_handler(logger, target_handler, level, message):
        log_calls.append((logger.name, target_handler, level, message))

    monkeypatch.setattr("octoprint.logging.get_handler", fake_get_handler)
    monkeypatch.setattr("octoprint.logging.log_to_handler", fake_log_to_handler)

    callbacks["kwargs"]["after_environment_detector"](
        safe_mode=safe_mode,
        plugin_manager=plugin_manager,
        environment_detector=environment_detector,
    )

    assert len(registered) == 1
    registered[0]()

    assert requested_handlers == ["file"]
    expected_messages = [
        get_divider_line("-", "Log roll over detected"),
        f"OctoPrint {__display_version__}",
    ]
    if expects_safe_line:
        expected_messages.append("SAFE MODE is active. Third party plugins are disabled!")
    expected_messages.append(get_divider_line("-"))
    assert [call[3] for call in log_calls] == expected_messages
    assert all(
        call[0] == "octoprint.server" and call[1] is handler and call[2] == logging.INFO
        for call in log_calls
    )
    plugin_manager.log_all_plugins.assert_called_once_with(only_to_handler=handler)
    environment_detector.log_detected_environment.assert_called_once_with(
        only_to_handler=handler
    )


def test_log_register_rollover_callback_without_file_handler(monkeypatch):
    callbacks = _capture_run_server_callbacks(monkeypatch)
    registered = []
    monkeypatch.setattr(
        OctoPrintLogHandler,
        "registerRolloverCallback",
        lambda callback, *args, **kwargs: registered.append(callback),
    )
    plugin_manager = mock.Mock()
    environment_detector = mock.Mock()
    log_to_handler = mock.Mock()
    monkeypatch.setattr("octoprint.logging.get_handler", lambda name: None)
    monkeypatch.setattr("octoprint.logging.log_to_handler", log_to_handler)
    callbacks["kwargs"]["after_environment_detector"](
        safe_mode=None,
        plugin_manager=plugin_manager,
        environment_detector=environment_detector,
    )

    registered[0]()

    log_to_handler.assert_not_called()
    plugin_manager.log_all_plugins.assert_not_called()
    environment_detector.log_detected_environment.assert_not_called()


def test_run_server_reports_init_platform_fatal_error(monkeypatch, capsys, caplog):
    def fail_init_platform(*args, **kwargs):
        raise FatalStartupError("config broke", cause=ValueError("bad value"))

    monkeypatch.setattr("octoprint.init_platform", fail_init_platform)
    server_cls = mock.Mock()
    monkeypatch.setattr("octoprint.server.Server", server_cls)
    caplog.set_level(logging.CRITICAL, logger="octoprint.startup")

    assert run_server(**_run_server_args()) is False

    stderr = capsys.readouterr().err
    server_cls.assert_not_called()
    assert (
        "There was a fatal error initializing OctoPrint: config broke: bad value"
        in stderr
    )
    assert "Traceback (most recent call last)" in stderr
    assert "There was a fatal error initializing OctoPrint:" in caplog.text


def test_run_server_reports_cannot_start_server(monkeypatch, capsys, caplog):
    from octoprint.server import CannotStartServerException

    components = (
        mock.sentinel.settings,
        mock.sentinel.logger,
        None,
        mock.sentinel.event_manager,
        mock.sentinel.connectivity_checker,
        mock.sentinel.plugin_manager,
        mock.sentinel.environment_detector,
    )

    def fake_init_platform(*args, **kwargs):
        return components

    constructor_kwargs = {}

    class FakeServer:
        def __init__(self, **kwargs):
            constructor_kwargs.update(kwargs)

        def run(self):
            raise CannotStartServerException("port 5000 is in use")

    monkeypatch.setattr("octoprint.init_platform", fake_init_platform)
    monkeypatch.setattr("octoprint.server.Server", FakeServer)
    caplog.set_level(logging.CRITICAL, logger="octoprint.startup")

    assert run_server(**_run_server_args()) is False

    stderr = capsys.readouterr().err
    assert constructor_kwargs["host"] == "127.0.0.1"
    assert constructor_kwargs["port"] == 5000
    assert "port 5000 is in use" in stderr
    assert "There was a fatal error starting up OctoPrint." in stderr
    assert "There was a fatal error starting up OctoPrint." in caplog.text


def test_serve_cli_exits_nonzero_on_init_platform_fatal_error(monkeypatch, caplog):
    def fail_init_platform(*args, **kwargs):
        raise FatalStartupError("config broke", cause=ValueError("bad value"))

    monkeypatch.setattr("octoprint.init_platform", fail_init_platform)
    caplog.set_level(logging.CRITICAL, logger="octoprint.startup")

    result = CliRunner().invoke(server_cli.cli, ["serve"])

    assert result.exit_code == 1
    assert (
        "There was a fatal error initializing OctoPrint: config broke: bad value"
        in result.output
    )
    assert "Traceback (most recent call last)" in result.output
    assert "There was a fatal error initializing OctoPrint:" in caplog.text


def test_serve_cli_exits_nonzero_when_server_cannot_start(monkeypatch, caplog):
    from octoprint.server import CannotStartServerException

    components = (
        mock.sentinel.settings,
        mock.sentinel.logger,
        None,
        mock.sentinel.event_manager,
        mock.sentinel.connectivity_checker,
        mock.sentinel.plugin_manager,
        mock.sentinel.environment_detector,
    )

    def fake_init_platform(*args, **kwargs):
        return components

    class FakeServer:
        def __init__(self, **kwargs):
            pass

        def run(self):
            raise CannotStartServerException("port 5000 is in use")

    monkeypatch.setattr("octoprint.init_platform", fake_init_platform)
    monkeypatch.setattr("octoprint.server.Server", FakeServer)
    caplog.set_level(logging.CRITICAL, logger="octoprint.startup")

    result = CliRunner().invoke(server_cli.cli, ["serve"])

    assert result.exit_code == 1
    assert "port 5000 is in use" in result.output
    assert "There was a fatal error starting up OctoPrint." in result.output
    assert "There was a fatal error starting up OctoPrint." in caplog.text


@pytest.mark.parametrize("command", ["start", "stop", "restart", "status"])
def test_daemon_dispatches_command(daemon_server_module, fake_daemon, command, tmp_path):
    pidfile = tmp_path / "octoprint.pid"

    result = CliRunner().invoke(
        daemon_server_module.cli,
        ["daemon", command, "--pid", str(pidfile)],
    )

    assert result.exit_code == 0
    assert len(fake_daemon.instances) == 1
    daemon = fake_daemon.instances[0]
    assert daemon.pidfile == str(pidfile)
    assert daemon.calls == [command]


def test_daemon_uses_default_pidfile(daemon_server_module, fake_daemon):
    result = CliRunner().invoke(daemon_server_module.cli, ["daemon", "status"])

    assert result.exit_code == 0
    assert len(fake_daemon.instances) == 1
    daemon = fake_daemon.instances[0]
    assert daemon.pidfile == "/tmp/octoprint.pid"
    assert daemon.calls == ["status"]


def test_daemon_preserves_explicit_pidfile(daemon_server_module, fake_daemon, tmp_path):
    pidfile = tmp_path / "custom.pid"

    result = CliRunner().invoke(
        daemon_server_module.cli,
        ["daemon", "status", "--pid", str(pidfile)],
    )

    assert result.exit_code == 0
    assert len(fake_daemon.instances) == 1
    daemon = fake_daemon.instances[0]
    assert daemon.pidfile == str(pidfile)
    assert daemon.calls == ["status"]


def test_daemon_ipv4_defaults_to_all_interfaces(
    daemon_server_module, fake_daemon, tmp_path
):
    result = CliRunner().invoke(
        daemon_server_module.cli,
        ["daemon", "status", "--pid", str(tmp_path / "octoprint.pid"), "-4"],
    )

    assert result.exit_code == 0
    assert fake_daemon.instances[0]._host == "0.0.0.0"


def test_daemon_ipv4_keeps_explicit_host(daemon_server_module, fake_daemon, tmp_path):
    result = CliRunner().invoke(
        daemon_server_module.cli,
        [
            "daemon",
            "status",
            "--pid",
            str(tmp_path / "octoprint.pid"),
            "-4",
            "--host",
            "10.0.0.5",
        ],
    )

    assert result.exit_code == 0
    assert fake_daemon.instances[0]._host == "10.0.0.5"


def test_daemon_run_forwards_parsed_options(
    daemon_server_module, fake_daemon, monkeypatch, tmp_path
):
    captured = {}

    def fake_run_server(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs

    monkeypatch.setattr(daemon_server_module, "run_server", fake_run_server)
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version", lambda: True
    )
    basedir = tmp_path / "basedir"
    configfile = tmp_path / "config.yaml"
    overlay = tmp_path / "overlay.yaml"
    logging_config = tmp_path / "logging.yaml"
    pidfile = tmp_path / "octoprint.pid"

    result = CliRunner().invoke(
        daemon_server_module.cli,
        [
            "daemon",
            "start",
            "--pid",
            str(pidfile),
            "-b",
            str(basedir),
            "-c",
            str(configfile),
            "--overlay",
            str(overlay),
            "--host",
            "127.0.0.1",
            "--port",
            "8123",
            "-6",
            "--logging",
            str(logging_config),
            "--debug",
            "--iknowwhatimdoing",
            "--ignore-blocklist",
            "--disable-login",
            "--safe",
            "-vv",
        ],
    )

    assert result.exit_code == 0
    daemon = fake_daemon.instances[0]
    assert daemon.calls == ["start"]

    daemon.run()

    assert captured["args"] == (
        str(basedir),
        str(configfile),
        "127.0.0.1",
        8123,
        True,
        True,
        True,
        str(logging_config),
        2,
        "flag",
        True,
    )
    assert captured["kwargs"] == {
        "octoprint_daemon": daemon,
        "overlays": (str(overlay),),
        "disable_login": True,
    }


def test_daemon_run_exits_nonzero_on_fatal_startup(
    daemon_server_module, fake_daemon, monkeypatch, tmp_path
):
    monkeypatch.setattr(daemon_server_module, "run_server", lambda *args, **kwargs: False)

    result = CliRunner().invoke(
        daemon_server_module.cli,
        ["daemon", "start", "--pid", str(tmp_path / "octoprint.pid")],
    )

    assert result.exit_code == 0
    daemon = fake_daemon.instances[0]
    with pytest.raises(SystemExit) as exc_info:
        daemon.run()
    assert exc_info.value.code == 1


def test_daemon_rejects_missing_pidfile(daemon_server_module, fake_daemon, monkeypatch):
    daemon_command = daemon_server_module.cli.commands["daemon"]
    pid_option = next(param for param in daemon_command.params if param.name == "pid")
    monkeypatch.setattr(pid_option, "default", None)

    result = CliRunner().invoke(daemon_server_module.cli, ["daemon", "status"])

    assert result.exit_code == 1
    assert "No path to a pidfile set" in result.output
    assert fake_daemon.instances == []


def test_daemon_disable_login_rejected_on_release(
    daemon_server_module, fake_daemon, monkeypatch
):
    monkeypatch.setattr(
        "octoprint.util.version.is_development_octoprint_version", lambda: False
    )

    result = CliRunner().invoke(
        daemon_server_module.cli, ["daemon", "status", "--disable-login"]
    )

    assert result.exit_code != 0
    assert "--disable-login" in result.output
    assert "development" in result.output
    assert fake_daemon.instances == []


def test_daemon_rejects_unknown_command(daemon_server_module):
    result = CliRunner().invoke(daemon_server_module.cli, ["daemon", "bogus"])

    assert result.exit_code == 2
    assert "bogus" in result.output
