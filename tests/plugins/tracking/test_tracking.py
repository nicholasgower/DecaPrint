"""Opt-in gate, event gating and payload shape of Anonymous Usage Tracking."""

import hashlib
from unittest import mock

import pytest
from responses import RequestsMock

from octoprint.events import Events
from octoprint.plugins.tracking import TRACKING_URL


def _enable(plugin):
    plugin._settings.set(["enabled"], True)


def _with_id(plugin, unique_id="test-uuid"):
    plugin._settings.set(["unique_id"], unique_id)


def test_disabled_by_default(plugin):
    assert plugin._settings.get_boolean(["enabled"]) is None
    assert plugin.is_wizard_required() is True


def test_nothing_tracked_while_disabled(plugin):
    submit = mock.Mock()
    plugin._executor.submit = submit

    plugin._track("startup")
    plugin.on_event(Events.PRINT_STARTED, {"path": "/tmp/file.gcode"})
    plugin.on_shutdown()

    submit.assert_not_called()


def test_opt_in_is_required_for_events(plugin):
    _enable(plugin)
    submit = mock.Mock()
    plugin._executor.submit = submit

    plugin._track("startup", version="1.0.0")

    submit.assert_called_once()
    args, kwargs = submit.call_args
    assert args[0] == plugin._do_track
    assert args[1] == "startup"
    assert kwargs["version"] == "1.0.0"


def test_do_track_sends_get_with_payload(plugin, monkeypatch):
    _enable(plugin)
    _with_id(plugin, "abc123")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)

    with RequestsMock() as responses:
        responses.add(responses.GET, TRACKING_URL.format(id="abc123", event="startup"))

        plugin._do_track("startup", version="1.0.0", os="linux")
        calls = list(responses.calls)

    assert len(calls) == 1
    request = calls[0].request
    assert "version=1.0.0" in request.url
    assert "os=linux" in request.url


def test_do_track_sends_post_for_body_events(plugin, monkeypatch):
    _enable(plugin)
    _with_id(plugin, "abc123")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)

    with RequestsMock() as responses:
        responses.add(responses.POST, TRACKING_URL.format(id="abc123", event="pong"))

        plugin._do_track("pong", body=True, plugins="foo:1.0")
        calls = list(responses.calls)

    assert len(calls) == 1
    request = calls[0].request
    assert request.method == "POST"
    assert "plugins=foo%3A1.0" in request.body


def test_do_track_does_not_send_when_disabled(plugin, monkeypatch):
    _with_id(plugin)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)

    with RequestsMock() as responses:
        plugin._do_track("startup")
        calls = list(responses.calls)

    assert len(calls) == 0


def test_do_track_does_not_send_when_offline(plugin, monkeypatch):
    _enable(plugin)
    _with_id(plugin)
    plugin._connectivity_checker.online = False
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)

    with RequestsMock() as responses:
        plugin._do_track("startup")
        calls = list(responses.calls)

    assert len(calls) == 0


def test_do_track_does_not_send_without_unique_id(plugin, monkeypatch):
    _enable(plugin)
    plugin._settings.set(["unique_id"], None)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)

    with RequestsMock() as responses:
        plugin._do_track("startup")
        calls = list(responses.calls)

    assert len(calls) == 0


@pytest.mark.parametrize("env_var", ["CI", "OCTOPRINT_DISABLE_TRACKING"])
def test_do_track_can_be_disabled_by_environment(plugin, monkeypatch, env_var):
    _enable(plugin)
    _with_id(plugin)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)
    monkeypatch.setenv(env_var, "1")

    with RequestsMock() as responses:
        plugin._do_track("startup")
        calls = list(responses.calls)

    assert len(calls) == 0


def test_environment_payload(plugin):
    plugin._environment = {
        "os": {"id": "linux", "platform": "Linux", "bits": 64},
        "python": {"version": "3.11.0", "pip": "23.0"},
        "hardware": {"cores": 4, "freq": 1.5, "ram": 2048},
        "plugins": {
            "pi_support": {
                "model": "Raspberry Pi 4",
                "octopi_version": "0.18.0",
                "octopiuptodate_build": "2020.01.01",
            }
        },
    }

    payload = plugin._get_environment_payload()

    assert payload["os"] == "linux"
    assert payload["platform"] == "Linux"
    assert payload["bits"] == 64
    assert payload["python"] == "3.11.0"
    assert payload["pip"] == "23.0"
    assert payload["cores"] == 4
    assert payload["freq"] == 1.5
    assert payload["ram"] == 2048
    assert payload["pi_model"] == "Raspberry Pi 4"
    assert payload["octopi_version"] == "0.18.0"
    assert payload["octopiuptodate_build"] == "2020.01.01"


def test_environment_payload_without_pi_support(plugin):
    payload = plugin._get_environment_payload()

    assert "pi_model" not in payload


def test_track_startup_honours_event_switch(plugin):
    _enable(plugin)
    plugin._settings.set(["events", "startup"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_startup()

    track.assert_not_called()


def test_track_pong_payload(plugin):
    _enable(plugin)
    track = mock.Mock()
    plugin._track = track
    bundled = mock.Mock(key="bundled", version="1.0", bundled=True)
    thirdparty = mock.Mock(key="MyPlugin", version="2.0", bundled=False)
    plugin._plugin_manager.enabled_plugins = {
        "bundled": bundled,
        "myplugin": thirdparty,
    }
    plugin._helpers_get_unlocked_achievements = lambda: [
        mock.Mock(key="FIRST_PRINT"),
        mock.Mock(key="NIGHT_OWL"),
    ]

    plugin._track_pong()

    track.assert_called_once()
    args, kwargs = track.call_args
    assert args == ("pong",)
    assert kwargs["body"] is True
    assert kwargs["plugins"] == "myplugin:2.0"
    assert kwargs["achievements"] == "first_print,night_owl"
    assert kwargs["cores"] == 4


def test_track_pong_honours_event_switch(plugin):
    _enable(plugin)
    plugin._settings.set(["events", "pong"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_pong()

    track.assert_not_called()


def test_track_webui_load_payload(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin._track_webui_load("Firefox", "100.0", "Linux", "6.0")

    track.assert_called_once_with(
        "webui_load",
        browser_name="Firefox",
        browser_version="100.0",
        os_name="Linux",
        os_version="6.0",
    )


def test_track_webui_load_honours_event_switch(plugin):
    plugin._settings.set(["events", "webui_load"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_webui_load("Firefox", "100.0", "Linux", "6.0")

    track.assert_not_called()


def test_track_printjob_started_hashes_path(plugin):
    _with_id(plugin, "uuid")
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(
        Events.PRINT_STARTED,
        {"path": "/tmp/some file.gcode", "origin": "local", "connector": "serial"},
    )

    digest = hashlib.sha1(b"/tmp/some file.gcodeuuid").hexdigest()
    track.assert_called_once_with(
        "print_started",
        origin="local",
        file=digest,
        printer_connector="serial",
    )
    assert "/tmp/some file.gcode" not in repr(track.call_args)


def test_track_printjob_done_and_cancelled(plugin):
    _with_id(plugin, "uuid")
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(Events.PRINT_DONE, {"path": "file.gcode", "time": "120"})
    plugin._track_printjob_event(
        Events.PRINT_CANCELLED, {"path": "file.gcode", "time": "bad"}
    )

    assert track.call_count == 2
    done_args = track.call_args_list[0]
    assert done_args[0][0] == "print_done"
    assert done_args[1]["elapsed"] == 120
    cancelled_args = track.call_args_list[1]
    assert cancelled_args[0][0] == "print_cancelled"
    assert "elapsed" not in cancelled_args[1]


def test_track_printjob_failed_includes_reason_and_error(plugin):
    _with_id(plugin, "uuid")
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(
        Events.PRINT_FAILED,
        {"path": "file.gcode", "time": 10, "reason": "error", "error": "thermal"},
    )

    assert track.call_args[0][0] == "print_failed"
    assert track.call_args[1]["reason"] == "error"
    assert track.call_args[1]["commerror_text"] == "thermal"


def test_track_printjob_honours_event_switch(plugin):
    _with_id(plugin, "uuid")
    plugin._settings.set(["events", "printjob"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(Events.PRINT_STARTED, {"path": "file.gcode"})

    track.assert_not_called()


def test_track_printjob_requires_unique_id(plugin):
    plugin._settings.set(["unique_id"], None)
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(Events.PRINT_STARTED, {"path": "file.gcode"})

    track.assert_not_called()


def test_track_commerror_event(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin._track_commerror_event(
        Events.ERROR, {"reason": "timeout", "error": "connection lost"}
    )

    track.assert_called_once_with("commerror_timeout", commerror_text="connection lost")


def test_track_commerror_event_requires_reason_and_error(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin._track_commerror_event(Events.ERROR, {"reason": "timeout"})
    plugin._track_commerror_event(Events.ERROR, {"error": "connection lost"})

    track.assert_not_called()


def test_track_plugin_event_mapping(plugin):
    track = mock.Mock()
    plugin._track = track
    payload = {"id": "foo", "version": "1.0.0"}

    plugin._track_plugin_event(Events.PLUGIN_PLUGINMANAGER_INSTALL_PLUGIN, payload)
    plugin._track_plugin_event(Events.PLUGIN_PLUGINMANAGER_ENABLE_PLUGIN, payload)

    track.assert_any_call("install_plugin", plugin="foo", plugin_version="1.0.0")
    track.assert_any_call("enable_plugin", plugin="foo", plugin_version="1.0.0")


def test_track_plugin_event_honours_event_switch(plugin):
    plugin._settings.set(["events", "plugin"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_plugin_event(Events.PLUGIN_PLUGINMANAGER_INSTALL_PLUGIN, {})

    track.assert_not_called()


def test_on_api_command_webui_load(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin.on_api_command(
        "track",
        {
            "event": "webui_load",
            "payload": {
                "browser_name": "Firefox",
                "browser_version": "100.0",
                "os_name": "Linux",
                "os_version": "6.0",
            },
        },
    )

    track.assert_called_once()
    assert track.call_args[0][0] == "webui_load"


def test_on_api_command_webui_load_incomplete(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin.on_api_command(
        "track",
        {
            "event": "webui_load",
            "payload": {
                "browser_name": "Firefox",
                "browser_version": "",
                "os_name": "Linux",
                "os_version": "6.0",
            },
        },
    )

    track.assert_not_called()


def test_unknown_api_command_is_ignored(plugin):
    plugin.on_api_command("unknown", {})


def test_init_id_generates_and_persists_uuid(plugin):
    assert plugin._settings.get(["unique_id"]) is None

    plugin.initialize()

    unique_id = plugin._settings.get(["unique_id"])
    assert unique_id
    assert plugin._settings.get(["unique_id"]) == unique_id


def test_settings_defaults(plugin):
    defaults = plugin.get_settings_defaults()

    assert defaults["enabled"] is None
    assert defaults["unique_id"] is None
    assert defaults["events"]["printjob"] is True
    assert plugin.is_wizard_required() is True
