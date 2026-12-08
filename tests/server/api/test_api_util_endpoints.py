"""Tests for the ``/api/util/test`` diagnostics helpers.

The four commands exist so the first run wizard and the settings dialog can
probe a path, a URL, a host and an address. They only run for administrators,
and none of them may reach the network in a test: the URL probe is answered by
a stub response and host resolution is patched.
"""

from __future__ import annotations

import os
from unittest import mock

import netaddr
import pytest

PATH = "/api/util/test"


def _command(api_client, **payload):
    response = api_client.post_json(PATH, payload)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


class _Response:
    def __init__(self, status=200, headers=None, content=b"hello", json=None):
        self.status_code = status
        self.headers = headers or {"content-type": "text/plain"}
        self.content = content
        self._json = json

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def json(self):
        return self._json


def test_util_requires_admin(api_client):
    response = api_client.post_json(
        PATH, {"command": "path", "path": "."}, user="limited"
    )

    assert response.status_code == 403


def test_path_reports_missing_path(api_client, tmp_path):
    missing = tmp_path / "nope"
    payload = _command(api_client, command="path", path=str(missing))

    assert payload["exists"] is False
    assert payload["typeok"] is False
    assert payload["access"] is False
    assert payload["result"] is False
    assert payload["broken_symlink"] is False


def test_path_creates_a_missing_directory_when_allowed(api_client, tmp_path):
    created = tmp_path / "created"
    payload = _command(
        api_client,
        command="path",
        path=str(created),
        check_type="dir",
        allow_create_dir=True,
    )

    assert created.is_dir()
    assert payload["exists"] is True
    assert payload["typeok"] is True
    assert payload["result"] is True


def test_path_checks_type_and_access(api_client, tmp_path):
    target = tmp_path / "print.gcode"
    target.write_text("G28\n")

    payload = _command(
        api_client,
        command="path",
        path=str(target),
        check_type="file",
        check_access=["r"],
    )

    assert payload["exists"] is True
    assert payload["typeok"] is True
    assert payload["access"] is True
    assert payload["result"] is True

    wrong_type = _command(api_client, command="path", path=str(target), check_type="dir")
    assert wrong_type["typeok"] is False
    assert wrong_type["result"] is False


def test_path_writable_dir_probe(api_client, tmp_path):
    payload = _command(
        api_client,
        command="path",
        path=str(tmp_path),
        check_type="dir",
        check_writable_dir=True,
    )

    assert payload["result"] is True
    assert not (tmp_path / ".testballoon.txt").exists()


def test_path_reports_broken_symlink(api_client, tmp_path):
    link = tmp_path / "broken"
    try:
        os.symlink(tmp_path / "nowhere", link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    payload = _command(api_client, command="path", path=str(link))

    assert payload["exists"] is False
    assert payload["broken_symlink"] is True
    assert payload["result"] is False


def test_url_command_reports_allowed_response(api_client):
    with mock.patch("requests.request", return_value=_Response()) as request:
        payload = _command(api_client, command="url", url="http://example.invalid/")

    assert request.called
    assert payload["url"] == "http://example.invalid/"
    assert payload["status"] == 200
    assert payload["result"] is True
    assert payload["response"]["assumed_content_type"] == "text/plain"


def test_url_command_blocks_content_type(api_client):
    response = _Response(headers={"content-type": "image/png"})
    with mock.patch("requests.request", return_value=response):
        payload = _command(
            api_client,
            command="url",
            url="http://example.invalid/",
            content_type_blocklist=["image/*"],
        )

    assert payload["result"] is False


def test_url_command_returns_json_body(api_client):
    response = _Response(headers={"content-type": "application/json"}, json={"ok": True})
    with mock.patch("requests.request", return_value=response):
        payload = _command(
            api_client,
            command="url",
            url="http://example.invalid/",
            response="json",
        )

    assert payload["result"] is True
    assert payload["response"]["content"] == {"ok": True}


def test_url_command_rejects_invalid_timeout(api_client):
    response = api_client.post_json(
        PATH, {"command": "url", "url": "http://example.invalid/", "timeout": "soon"}
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "timeout is invalid"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {"command": "url", "url": "x", "basicAuth": "nope"},
            "basicAuth must be a dictionary",
        ),
        (
            {"command": "url", "url": "x", "basicAuth": {"username": "u"}},
            "basicAuth must contain username and password",
        ),
        (
            {"command": "url", "url": "x", "digestAuth": "nope"},
            "digestAuth must be a dictionary",
        ),
        (
            {"command": "url", "url": "x", "digestAuth": {"password": "p"}},
            "digestAuth must contain username and password",
        ),
        ({"command": "url", "url": "x", "bearerAuth": 42}, "bearerAuth must be a string"),
        (
            {
                "command": "url",
                "url": "x",
                "content_type_allowlist": "text/plain",
            },
            "content_type_allowlist must be a list of mime types",
        ),
    ],
)
def test_url_command_validation(api_client, payload, message):
    response = api_client.post_json(PATH, payload)

    assert response.status_code == 400
    assert response.get_json()["error"] == message


def test_server_command(api_client):
    with mock.patch("octoprint.util.server_reachable", return_value=True) as reachable:
        payload = _command(
            api_client, command="server", host="example.invalid", port="80"
        )

    assert reachable.called
    assert payload == {
        "host": "example.invalid",
        "port": 80,
        "protocol": "tcp",
        "result": True,
    }


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"command": "server", "host": "h", "port": "eighty"}, "Invalid value for port"),
        (
            {"command": "server", "host": "h", "port": 80, "timeout": "soon"},
            "Invalid value for timeout",
        ),
        (
            {"command": "server", "host": "h", "port": 80, "protocol": "sctp"},
            "Invalid value for protocol",
        ),
    ],
)
def test_server_command_validation(api_client, payload, message):
    response = api_client.post_json(PATH, payload)

    assert response.status_code == 400
    assert response.get_json()["error"] == message


def test_resolution_command(api_client):
    with mock.patch(
        "octoprint.util.net.resolve_host", return_value=["127.0.0.1"]
    ) as resolve:
        payload = _command(api_client, command="resolution", name="example.invalid")

    resolve.assert_called_once_with("example.invalid")
    assert payload == {"name": "example.invalid", "result": True}


def test_address_command_uses_the_request_address(api_client):
    payload = _command(api_client, command="address")

    assert payload["address"] == "127.0.0.1"
    assert payload["is_lan_address"] is True
    assert "subnet" in payload


def test_address_command_outside_lan(api_client):
    with mock.patch(
        "octoprint.util.net.get_lan_ranges",
        return_value={netaddr.IPNetwork("192.168.1.0/24")},
    ):
        payload = _command(api_client, command="address", address="8.8.8.8")

    assert payload == {"address": "8.8.8.8", "is_lan_address": False}


def test_unknown_command_is_rejected(api_client):
    response = api_client.post_json(PATH, {"command": "ghost"})

    assert response.status_code == 400
    assert response.get_json()["error"] == "command is invalid"
