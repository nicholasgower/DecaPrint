"""Tests for ``octoprint client`` and its helper functions."""

import importlib
import json
from types import SimpleNamespace
from unittest import mock

import click
import pytest
import requests
from click.testing import CliRunner

from octoprint import FatalStartupError
from octoprint.cli.client import JsonStringParamType, cli, create_client, log_response

client_cli = importlib.import_module("octoprint.cli.client")


class FakeResponse:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


def _invoke(args, fake_client, obj=None, input=None):
    with mock.patch.object(client_cli.octoprint_client, "Client") as client_cls:
        client_cls.return_value = fake_client
        result = CliRunner().invoke(
            cli,
            [
                "--apikey",
                "test-key",
                "--host",
                "127.0.0.1",
                "--port",
                "5000",
                *args,
            ],
            obj=obj if obj is not None else SimpleNamespace(),
            input=input,
        )
    return result, client_cls


def test_json_string_param_type_converts_and_rejects_invalid():
    param = JsonStringParamType()

    assert param.name == "json"
    assert param.convert('{"a": [1, true]}', None, None) == {"a": [1, True]}
    with pytest.raises(click.BadParameter, match="is not a valid json string"):
        param.convert("{", None, None)


def test_create_client_explicit_options():
    with mock.patch.object(client_cli.octoprint_client, "Client") as client_cls:
        result = create_client(
            apikey="secret",
            host="printer.local",
            port=8443,
            httpuser="user",
            httppass="pass",
            https=True,
            prefix="/octo",
        )

    client_cls.assert_called_once_with(
        "https://user:pass@printer.local:8443/octo", "secret"
    )
    assert result is client_cls.return_value


@pytest.mark.parametrize(
    "settings_host, expected_host",
    [("0.0.0.0", "127.0.0.1"), ("printer.local", "printer.local")],
)
def test_create_client_falls_back_to_settings(settings_host, expected_host):
    settings = mock.Mock()
    settings.get.return_value = settings_host
    settings.getInt.return_value = 8123

    with mock.patch.object(client_cli.octoprint_client, "Client") as client_cls:
        create_client(settings=settings, apikey="secret")

    settings.get.assert_called_once_with(["server", "host"])
    settings.getInt.assert_called_once_with(["server", "port"])
    client_cls.assert_called_once_with(f"http://{expected_host}:8123", "secret")


def test_create_client_requires_apikey():
    with pytest.raises(AssertionError):
        create_client(apikey=None, host="127.0.0.1", port=5000)


def test_client_cli_without_apikey_fails():
    with mock.patch.object(client_cli.octoprint_client, "Client") as client_cls:
        result = CliRunner().invoke(cli, ["get", "/api"], obj=SimpleNamespace())

    assert result.exit_code == -1
    assert "No API key provided" in result.output
    assert "There was a fatal error initializing the client" in result.output
    client_cls.assert_not_called()


def test_client_cli_initializes_settings_when_host_or_port_missing():
    settings = mock.Mock()
    settings.get.return_value = "printer.local"
    settings.getInt.return_value = 8123
    fake_client = mock.Mock()
    fake_client.get.return_value = FakeResponse(text="{}")

    with (
        mock.patch.object(
            client_cli, "init_settings", return_value=settings
        ) as init_settings,
        mock.patch.object(client_cli.octoprint_client, "Client") as client_cls,
    ):
        client_cls.return_value = fake_client
        result = CliRunner().invoke(
            cli,
            ["--apikey", "secret", "get", "/api/status"],
            obj=SimpleNamespace(basedir="/tmp/basedir", configfile="/tmp/config.yaml"),
        )

    assert result.exit_code == 0
    init_settings.assert_called_once_with("/tmp/basedir", "/tmp/config.yaml")
    client_cls.assert_called_once_with("http://printer.local:8123", "secret")
    fake_client.get.assert_called_once_with("/api/status", timeout=None)
    assert result.output == "Status Code: 200\n{}\n"


def test_client_cli_reports_settings_initialization_failure():
    with (
        mock.patch.object(
            client_cli, "init_settings", side_effect=FatalStartupError("bad config")
        ) as init_settings,
        mock.patch.object(client_cli.octoprint_client, "Client") as client_cls,
    ):
        result = CliRunner().invoke(
            cli, ["--apikey", "secret", "get", "/api"], obj=SimpleNamespace()
        )

    assert result.exit_code == -1
    init_settings.assert_called_once_with(None, None)
    assert "There was a fatal error initializing the client: bad config" in result.output
    client_cls.assert_not_called()


def test_client_cli_builds_url_from_connection_options():
    fake_client = mock.Mock()
    fake_client.get.return_value = FakeResponse(text="ok")

    result, client_cls = _invoke(
        [
            "--https",
            "--httpuser",
            "user",
            "--httppass",
            "pass",
            "--prefix",
            "/octo",
            "get",
            "/api",
        ],
        fake_client,
    )

    assert result.exit_code == 0
    client_cls.assert_called_once_with(
        "https://user:pass@127.0.0.1:5000/octo", "test-key"
    )


def test_get_command_logs_response():
    fake_client = mock.Mock()
    fake_client.get.return_value = FakeResponse(status_code=201, text="hello")

    result, _ = _invoke(["get", "/api/status", "--timeout", "2.5"], fake_client)

    assert result.exit_code == 0
    fake_client.get.assert_called_once_with("/api/status", timeout=2.5)
    assert result.output == "Status Code: 201\nhello\n"


def test_post_json_command_parses_json_and_forwards_timeout():
    fake_client = mock.Mock()
    fake_client.post_json.return_value = FakeResponse(text="done")

    result, _ = _invoke(
        ["post_json", "/api/printer", '{"command": "start"}', "--timeout", "3"],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.post_json.assert_called_once_with(
        "/api/printer", {"command": "start"}, timeout=3.0
    )
    assert result.output == "Status Code: 200\ndone\n"


def test_post_json_command_rejects_invalid_json():
    fake_client = mock.Mock()

    result, _ = _invoke(["post_json", "/api/printer", "{"], fake_client)

    assert result.exit_code == 2
    assert "is not a valid json string" in result.output
    fake_client.post_json.assert_not_called()


def test_patch_json_command_uses_json_encoding():
    fake_client = mock.Mock()
    fake_client.patch.return_value = FakeResponse(text="patched")

    result, _ = _invoke(
        ["patch_json", "/api/settings", '{"temperature": 210}', "--timeout", "1"],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.patch.assert_called_once_with(
        "/api/settings", {"temperature": 210}, encoding="json", timeout=1.0
    )
    assert result.output == "Status Code: 200\npatched\n"


@pytest.mark.parametrize("flags", [[], ["--json"], ["--yaml"]])
def test_post_from_file_rejects_missing_file(tmp_path, flags):
    fake_client = mock.Mock()

    result, _ = _invoke(
        ["post_from_file", "/api/files", str(tmp_path / "missing.bin"), *flags],
        fake_client,
    )

    assert result.exit_code == 2
    assert "does not exist" in result.output
    fake_client.post.assert_not_called()
    fake_client.post_json.assert_not_called()


def test_post_from_file_raw_uploads_bytes(tmp_path):
    file_path = tmp_path / "payload.bin"
    file_path.write_bytes(b"\x00raw body\xff")
    fake_client = mock.Mock()
    fake_client.post.return_value = FakeResponse(text="raw posted")

    result, _ = _invoke(
        ["post_from_file", "/api/files", str(file_path), "--timeout", "8"],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.post.assert_called_once_with(
        "/api/files", b"\x00raw body\xff", timeout=8.0
    )
    fake_client.post_json.assert_not_called()
    assert result.output == "Status Code: 200\nraw posted\n"


def test_post_from_file_json_parses_and_posts_json(tmp_path):
    file_path = tmp_path / "payload.json"
    file_path.write_text('{"command": "start", "count": 2}', encoding="utf-8")
    fake_client = mock.Mock()
    fake_client.post_json.return_value = FakeResponse(text="json posted")

    result, _ = _invoke(
        ["post_from_file", "/api/printer", str(file_path), "--json"],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.post_json.assert_called_once_with(
        "/api/printer", {"command": "start", "count": 2}, timeout=None
    )
    fake_client.post.assert_not_called()
    assert result.output == "Status Code: 200\njson posted\n"


def test_post_from_file_yaml_parses_and_posts_json(tmp_path):
    file_path = tmp_path / "payload.yaml"
    file_path.write_text("command: pause\ncount: 3\n", encoding="utf-8")
    fake_client = mock.Mock()
    fake_client.post_json.return_value = FakeResponse(text="yaml posted")

    result, _ = _invoke(
        [
            "post_from_file",
            "/api/printer",
            str(file_path),
            "--yaml",
            "--timeout",
            "2.5",
        ],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.post_json.assert_called_once_with(
        "/api/printer", {"command": "pause", "count": 3}, timeout=2.5
    )
    fake_client.post.assert_not_called()
    assert result.output == "Status Code: 200\nyaml posted\n"


def test_post_from_file_help_keeps_json_yaml_options():
    fake_client = mock.Mock()

    result, _ = _invoke(["post_from_file", "--help"], fake_client)

    assert result.exit_code == 0
    assert "--json" in result.output
    assert "--yaml" in result.output
    assert "--timeout" in result.output


def test_command_merges_typed_parameters_without_body():
    fake_client = mock.Mock()
    fake_client.post_command.return_value = FakeResponse(
        status_code=204, text="body is hidden"
    )

    result, _ = _invoke(
        [
            "command",
            "/api/printer/command",
            "start",
            "--str",
            "alpha",
            "beta",
            "--int",
            "count",
            "3",
            "--float",
            "ratio",
            "1.25",
            "--bool",
            "enabled",
            "true",
            "--timeout",
            "4.5",
        ],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.post_command.assert_called_once_with(
        "/api/printer/command",
        "start",
        additional={
            "alpha": "beta",
            "count": 3,
            "ratio": 1.25,
            "enabled": True,
        },
        timeout=4.5,
    )
    assert result.output == "Status Code: 204\n"


def test_command_rejects_invalid_typed_parameter():
    fake_client = mock.Mock()

    result, _ = _invoke(
        ["command", "/api/printer", "start", "--int", "count", "not-an-int"],
        fake_client,
    )

    assert result.exit_code == 2
    assert "is not a valid integer" in result.output
    fake_client.post_command.assert_not_called()


def test_upload_command_forwards_options(tmp_path):
    file_path = tmp_path / "model.gcode"
    file_path.write_text("G28\n", encoding="utf-8")
    fake_client = mock.Mock()
    fake_client.upload.return_value = FakeResponse(text="uploaded")

    result, _ = _invoke(
        [
            "upload",
            "/api/files/local",
            str(file_path),
            "--parameter",
            "select",
            "true",
            "--parameter",
            "print",
            "false",
            "--file-name",
            "renamed.gcode",
            "--content-type",
            "text/x-gcode",
            "--timeout",
            "15",
        ],
        fake_client,
    )

    assert result.exit_code == 0
    fake_client.upload.assert_called_once_with(
        "/api/files/local",
        str(file_path.resolve()),
        additional={"select": "true", "print": "false"},
        file_name="renamed.gcode",
        content_type="text/x-gcode",
        timeout=15.0,
    )
    assert result.output == "Status Code: 200\nuploaded\n"


def test_upload_command_defaults(tmp_path):
    file_path = tmp_path / "model.gcode"
    file_path.write_text("G28\n", encoding="utf-8")
    fake_client = mock.Mock()
    fake_client.upload.return_value = FakeResponse(text="ok")

    result, _ = _invoke(["upload", "/api/files/local", str(file_path)], fake_client)

    assert result.exit_code == 0
    fake_client.upload.assert_called_once_with(
        "/api/files/local",
        str(file_path.resolve()),
        additional={},
        file_name=None,
        content_type=None,
        timeout=None,
    )


def test_upload_command_sends_multipart_body(tmp_path, monkeypatch):
    file_path = tmp_path / "cube.gcode"
    file_path.write_bytes(b"G28\n")
    response = FakeResponse(status_code=201, text="created")
    sent = {}

    def fake_send(session, request, **kwargs):
        sent["request"] = request
        sent["kwargs"] = kwargs
        return response

    monkeypatch.setattr("requests.Session.send", fake_send)

    result = CliRunner().invoke(
        cli,
        [
            "--apikey",
            "test-key",
            "--host",
            "127.0.0.1",
            "--port",
            "5000",
            "upload",
            "/api/files/local",
            str(file_path),
            "-P",
            "select",
            "true",
            "--file-name",
            "renamed.gcode",
            "--content-type",
            "text/x-gcode",
            "--timeout",
            "7",
        ],
        obj=SimpleNamespace(),
    )

    assert result.exit_code == 0
    request = sent["request"]
    assert request.method == "POST"
    assert request.url == "http://127.0.0.1:5000/api/files/local"
    assert request.headers["X-Api-Key"] == "test-key"
    assert request.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    body = request.body
    if isinstance(body, str):
        body = body.encode()
    assert b'filename="renamed.gcode"' in body
    assert b"Content-Type: text/x-gcode" in body
    assert b'name="select"' in body
    assert b"G28" in body
    assert sent["kwargs"]["timeout"] == 7
    assert result.output == "Status Code: 201\ncreated\n"


def test_upload_command_rejects_missing_file(tmp_path):
    fake_client = mock.Mock()

    result, _ = _invoke(
        ["upload", "/api/files/local", str(tmp_path / "missing.gcode")],
        fake_client,
    )

    assert result.exit_code == 2
    assert "does not exist" in result.output
    fake_client.upload.assert_not_called()


def test_upload_command_rejects_directory(tmp_path):
    directory = tmp_path / "folder"
    directory.mkdir()
    fake_client = mock.Mock()

    result, _ = _invoke(["upload", "/api/files/local", str(directory)], fake_client)

    assert result.exit_code == 2
    assert "is a directory" in result.output.lower()
    fake_client.upload.assert_not_called()


def test_delete_command_forwards_timeout():
    fake_client = mock.Mock()
    fake_client.delete.return_value = FakeResponse(status_code=204, text="")

    result, _ = _invoke(
        ["delete", "/api/files/local/a.gcode", "--timeout", "6"], fake_client
    )

    assert result.exit_code == 0
    fake_client.delete.assert_called_once_with("/api/files/local/a.gcode", timeout=6.0)
    assert result.output == "Status Code: 204\n\n"


@pytest.mark.parametrize(
    "args, method",
    [
        (["get", "/api"], "get"),
        (["post_json", "/api", '{"a": 1}'], "post_json"),
        (["patch_json", "/api", '{"a": 1}'], "patch"),
        (["command", "/api", "start"], "post_command"),
        (["delete", "/api"], "delete"),
    ],
)
def test_client_commands_propagate_connection_failures(args, method):
    fake_client = mock.Mock()
    getattr(fake_client, method).side_effect = requests.ConnectionError("refused")

    result, _ = _invoke(args, fake_client)

    assert result.exit_code == 1
    assert isinstance(result.exception, requests.ConnectionError)


def test_upload_propagates_connection_failure(tmp_path):
    file_path = tmp_path / "model.gcode"
    file_path.write_text("G28\n", encoding="utf-8")
    fake_client = mock.Mock()
    fake_client.upload.side_effect = requests.Timeout("timed out")

    result, _ = _invoke(["upload", "/api/files/local", str(file_path)], fake_client)

    assert result.exit_code == 1
    assert isinstance(result.exception, requests.Timeout)


def test_listen_invokes_all_socket_callbacks():
    fake_socket = mock.Mock()
    callbacks = {}

    def create_socket(**kwargs):
        callbacks.update(kwargs)

        def wait():
            kwargs["on_connect"](None)
            kwargs["on_close"](None)
            kwargs["on_error"](None, "connection lost")
            kwargs["on_sent"](None, {"command": "start"})
            kwargs["on_heartbeat"](None)
            kwargs["on_message"](None, "event", {"type": "PrintStarted"})

        fake_socket.wait.side_effect = wait
        return fake_socket

    fake_client = mock.Mock()
    fake_client.create_socket.side_effect = create_socket

    result, _ = _invoke(["listen"], fake_client)

    assert result.exit_code == 0
    assert set(callbacks) == {
        "on_connect",
        "on_close",
        "on_error",
        "on_sent",
        "on_heartbeat",
        "on_message",
    }
    assert all(callable(callback) for callback in callbacks.values())
    fake_socket.wait.assert_called_once_with()
    assert result.output.splitlines() == [
        "--- Waiting for client to exit",
        "--- Connected!",
        "--- Connection closed!",
        "!!! Error: connection lost",
        ">>> " + json.dumps({"command": "start"}),
        "<3",
        "<<< event, Payload: " + json.dumps({"type": "PrintStarted"}),
        "--- Goodbye...",
    ]


def test_listen_prints_goodbye_when_socket_wait_fails():
    fake_socket = mock.Mock()
    fake_socket.wait.side_effect = RuntimeError("socket died")
    fake_client = mock.Mock()
    fake_client.create_socket.return_value = fake_socket

    result, _ = _invoke(["listen"], fake_client)

    assert result.exit_code == 1
    assert isinstance(result.exception, RuntimeError)
    assert "--- Waiting for client to exit" in result.output
    assert "--- Goodbye..." in result.output


def test_log_response_defaults_to_status_and_body(capsys):
    response = FakeResponse(status_code=202, text="payload", headers={"X-Test": "value"})

    log_response(response)

    assert capsys.readouterr().out == "Status Code: 202\npayload\n"


def test_log_response_headers_only(capsys):
    response = FakeResponse(
        status_code=500,
        text="ignored",
        headers={"A": "1", "B": "2"},
    )

    log_response(response, status_code=False, body=False, headers=True)

    assert capsys.readouterr().out == "A: 1\nB: 2\n\n"
