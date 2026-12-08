"""Interrupted software update checks and updates.

A timed out version check must be reported as a network error and must not leave
the plugin thinking it is updating. An update whose pip subprocess dies must
release the update-in-progress flag and report the failure.
"""

import subprocess

import pytest
import requests
import responses
import sarge

import octoprint.util.pip as pip_util

RELEASES_URL = "https://api.github.com/repos/foo/bar/releases"

FAILED = "plugin_softwareupdate_update_failed"


def release(version):
    return {
        "name": version,
        "tag_name": version,
        "html_url": "https://example.com/release",
        "published_at": "2026-01-01T00:00:00Z",
        "prerelease": False,
        "draft": False,
        "target_commitish": "main",
    }


@pytest.fixture(autouse=True)
def plugin_events(monkeypatch):
    from octoprint.events import Events

    monkeypatch.setattr(
        Events, "PLUGIN_SOFTWAREUPDATE_UPDATE_FAILED", FAILED, raising=False
    )
    monkeypatch.setattr(
        Events, "PLUGIN_SOFTWAREUPDATE_UPDATE_SUCCEEDED", "succeeded", raising=False
    )


def messages(plugin, message_type):
    return [
        data
        for _, data in plugin._plugin_manager.messages
        if data.get("type") == message_type
    ]


# ~~ interrupted check


@responses.activate
def test_check_timeout_leaves_plugin_idle(make_update_plugin):
    plugin = make_update_plugin()
    check = {
        "type": "github_release",
        "user": "foo",
        "repo": "bar",
        "current": "1.0.0",
    }
    responses.add(
        responses.GET, RELEASES_URL, body=requests.Timeout("connection timed out")
    )

    information, available, possible, _, error = plugin._get_current_version(
        "myplugin", check, force=True
    )

    assert error is not None
    assert available is False
    assert possible is False
    assert plugin._update_in_progress is False
    assert messages(plugin, "updating") == []


@responses.activate
@pytest.mark.xfail(
    strict=True,
    reason="the HTTP version checks catch requests.ConnectionError but not its "
    "sibling requests.Timeout, so a timeout is reported as 'unknown' instead of "
    "the 'network' error a connection failure produces",
)
def test_check_timeout_is_classified_as_network_error(make_update_plugin):
    plugin = make_update_plugin()
    check = {
        "type": "github_release",
        "user": "foo",
        "repo": "bar",
        "current": "1.0.0",
    }
    responses.add(responses.GET, RELEASES_URL, body=requests.Timeout("timed out"))

    _, _, _, _, error = plugin._get_current_version("myplugin", check, force=True)

    assert error == "network"


@responses.activate
def test_check_after_a_timeout_still_works(make_update_plugin):
    plugin = make_update_plugin()
    check = {
        "type": "github_release",
        "user": "foo",
        "repo": "bar",
        "current": "1.0.0",
        # a method that resolves without reaching for pip
        "method": "sleep_a_bit",
    }
    responses.add(responses.GET, RELEASES_URL, body=requests.Timeout("timed out"))
    responses.add(responses.GET, RELEASES_URL, json=[release("1.2.0")])

    _, _, _, _, error = plugin._get_current_version("myplugin", check, force=True)
    assert error is not None

    information, available, possible, _, error = plugin._get_current_version(
        "myplugin", check, force=True
    )

    assert error is None
    assert available is True
    assert possible is True
    assert information["remote"]["value"] == "1.2.0"
    assert plugin._update_in_progress is False


# ~~ interrupted update


def test_killed_pip_subprocess_releases_update_lock(
    make_update_plugin, fake_process, monkeypatch, tmp_path
):
    """The real pip updater runs against a subprocess that dies mid-install."""
    plugin = make_update_plugin()
    monkeypatch.setattr(sarge, "Popen", subprocess.Popen)
    pip_util._cache["version"].clear()
    pip_util._cache["setup"].clear()

    fake_process.register_subprocess(
        ["fake-pip", "--version"], stdout=["pip 24.0 from /x"]
    )
    fake_process.register_subprocess(
        ["fake-pip", "install", "."],
        stdout=[
            "PIP_INSTALL_DIR=/tmp/site",
            "PIP_VIRTUAL_ENV=False",
            "PIP_WRITABLE=True",
        ],
    )
    # Simulate the subprocess being killed part-way through the install.
    fake_process.register_subprocess(
        ["fake-pip", "--disable-pip-version-check", "install", "target==1.2.3"],
        returncode=-9,
        stdout=["Killed"],
        stderr=["Killed"],
    )

    plugin._get_current_version = lambda target, check, **kwargs: (
        {
            "local": {"value": "1.0.0"},
            "remote": {"value": "1.2.3"},
        },
        True,
        True,
        True,
        None,
    )
    check = {
        "type": "github_release",
        "displayName": "My Plugin",
        "method": "pip",
        "pip": "target=={target_version}",
        "pip_command": "fake-pip",
        "current": "1.0.0",
    }

    plugin._update_worker({"myplugin": check}, ["myplugin"], False)

    assert plugin._update_in_progress is False
    assert messages(plugin, "updating")[0]["data"]["target"] == "myplugin"
    error = messages(plugin, "error")
    assert error
    result = error[0]["data"]["results"]["myplugin"]
    assert result[0] == "failed"
    assert "Killed" in result[1][0][0]
    assert plugin._event_bus.names() == [FAILED]
    assert (tmp_path / "updatelog.yaml").exists()
