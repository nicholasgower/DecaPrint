import os
import sys
from unittest import mock

import pytest
import yaml
from click.testing import CliRunner


def test_serve_disable_login_rejected_on_release():
    from octoprint.cli.server import cli

    with mock.patch(
        "octoprint.util.version.is_development_octoprint_version", return_value=False
    ):
        result = CliRunner().invoke(cli, ["serve", "--disable-login"])

    assert result.exit_code != 0
    assert "--disable-login" in result.output
    assert "development" in result.output


def test_serve_disable_login_allowed_in_development():
    from octoprint.cli.server import cli

    with (
        mock.patch(
            "octoprint.util.version.is_development_octoprint_version", return_value=True
        ),
        mock.patch("octoprint.cli.server.run_server") as run_server,
    ):
        result = CliRunner().invoke(cli, ["serve", "--disable-login"])

    assert result.exit_code == 0
    assert run_server.call_args.kwargs["disable_login"] is True


def test_serve_does_not_check_development_without_disable_login():
    from octoprint.cli.server import cli

    with (
        mock.patch(
            "octoprint.util.version.is_development_octoprint_version", return_value=False
        ) as is_development,
        mock.patch("octoprint.cli.server.run_server") as run_server,
    ):
        result = CliRunner().invoke(cli, ["serve"])

    assert result.exit_code == 0
    is_development.assert_not_called()
    assert run_server.call_args.kwargs["disable_login"] is False


def test_serve_creates_basedir_and_forwards_options(invoke, cli_basedir):
    assert not os.path.exists(cli_basedir)

    with mock.patch("octoprint.server.Server") as server:
        result = invoke(["serve", "--host", "127.0.0.1", "--port", "1234"])

    assert result.exit_code == 0
    assert os.path.isdir(cli_basedir)

    kwargs = server.call_args.kwargs
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 1234
    server.return_value.run.assert_called_once()


def test_serve_rejects_non_integer_port(invoke):
    with mock.patch("octoprint.cli.server.run_server") as run_server:
        result = invoke(["serve", "--port", "not-a-port"])

    assert result.exit_code == 2
    assert "is not a valid integer" in result.output
    run_server.assert_not_called()


def test_serve_forwards_unvalidated_host(invoke):
    with mock.patch("octoprint.cli.server.run_server") as run_server:
        result = invoke(["serve", "--host", "not a host"])

    assert result.exit_code == 0
    assert run_server.call_args.args[2] == "not a host"


def test_serve_ipv4_defaults_to_all_interfaces(invoke):
    with mock.patch("octoprint.cli.server.run_server") as run_server:
        result = invoke(["serve", "-4"])

    assert result.exit_code == 0
    assert run_server.call_args.args[2] == "0.0.0.0"


def test_safemode_sets_flag_for_next_start(invoke, cli_basedir):
    result = invoke(["safemode"])

    assert result.exit_code == 0
    assert "Safe mode flag set" in result.output

    with open(os.path.join(cli_basedir, "config.yaml"), encoding="utf-8") as f:
        config = yaml.safe_load(f)
    assert config["server"]["startOnceInSafeMode"] is True


@pytest.mark.skipif(
    sys.platform in ("win32", "darwin"),
    reason="daemon mode is not supported on Windows or macOS",
)
def test_daemon_status(invoke, cli_basedir):
    result = invoke(["daemon", "status"])

    assert result.exit_code in (0, 1)
    output = result.output.lower()
    assert "daemon is not running" in output or "pid" in output


@pytest.mark.skipif(
    sys.platform not in ("win32", "darwin"),
    reason="daemon mode is available on this platform",
)
def test_daemon_is_not_registered_on_unsupported_platforms(invoke):
    result = invoke(["daemon", "status"])

    assert result.exit_code == 2
    assert "No such command 'daemon'" in result.output
