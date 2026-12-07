from unittest import mock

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
