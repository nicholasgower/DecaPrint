"""Edge cases for Anonymous Usage Tracking.

These cover the opt-in/store lifecycle, event routing, payload construction,
network failure handling and the shutdown path without opening real sockets or
spawning timers.
"""

import hashlib
from types import SimpleNamespace
from unittest import mock

from octoprint.access.permissions import Permissions
from octoprint.events import Events
from octoprint.plugins import tracking as tracking_module
from octoprint.plugins.tracking import TRACKING_URL


def _enable(plugin):
    plugin._settings.set(["enabled"], True)


def _with_id(plugin, unique_id="test-uuid"):
    plugin._settings.set(["unique_id"], unique_id)


class FakeTimer:
    instances = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval = interval
        self.function = function
        self.args = args or ()
        self.kwargs = kwargs or {}
        self.started = False
        self.cancelled = False
        FakeTimer.instances.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class FakeRepeatedTimer:
    instances = []

    def __init__(self, interval, function, run_first=False):
        self.interval = interval
        self.function = function
        self.run_first = run_first
        self.started = False
        self.cancelled = False
        FakeRepeatedTimer.instances.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


def test_disabled_plugin_never_touches_the_network(plugin, monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)
    plugin._startup_time = 0.0
    with mock.patch("requests.get") as get, mock.patch("requests.post") as post:
        plugin.on_after_startup()
        plugin.on_event(Events.PRINT_STARTED, {"path": "file.gcode"})
        plugin.on_event(Events.ERROR, {"reason": "timeout", "error": "boom"})
        plugin.on_event(Events.CONNECTED, {"connector": "serial"})
        plugin.on_event(
            Events.PLUGIN_PLUGINMANAGER_INSTALL_PLUGIN,
            {"id": "foo", "version": "1.0"},
        )
        plugin._track_ping()
        plugin._track_pong()
        plugin.on_shutdown()

    get.assert_not_called()
    post.assert_not_called()
    assert plugin._ping_worker is None
    assert plugin._pong_worker is None
    assert plugin._printer_connected_timer is None


def test_wizard_not_required_once_user_decided(plugin):
    plugin._settings.set(["enabled"], False)
    assert plugin.is_wizard_required() is False
    plugin._settings.set(["enabled"], True)
    assert plugin.is_wizard_required() is False


def test_settings_save_starts_tracking_on_first_opt_in(plugin):
    start = mock.Mock()
    plugin._start_tracking = start

    plugin.on_settings_save({"enabled": True})

    assert plugin._settings.get_boolean(["enabled"]) is True
    start.assert_called_once_with()

    # A second save while already enabled must not start a second set of workers.
    plugin.on_settings_save({"enabled": True})
    start.assert_called_once_with()


def test_settings_save_does_not_start_when_disabled(plugin):
    start = mock.Mock()
    plugin._start_tracking = start

    plugin.on_settings_save({"enabled": False})

    assert plugin._settings.get_boolean(["enabled"]) is False
    start.assert_not_called()


def test_settings_save_starts_tracking_after_wizard_opt_out(plugin):
    start = mock.Mock()
    plugin._start_tracking = start

    # Explicitly opting out during the wizard must not prevent a later opt-in
    # from starting tracking without a restart.
    plugin.on_settings_save({"enabled": False})
    start.assert_not_called()

    plugin.on_settings_save({"enabled": True})
    assert plugin._settings.get_boolean(["enabled"]) is True
    start.assert_called_once_with()


def test_settings_save_disable_stops_workers_and_reenable_restarts(plugin, monkeypatch):
    plugin._settings.set(["ping"], 11)
    plugin._settings.set(["pong"], 22)
    FakeRepeatedTimer.instances = []
    monkeypatch.setattr(tracking_module, "RepeatedTimer", FakeRepeatedTimer)
    plugin._track_startup = mock.Mock()

    # Disabling before any workers exist is a no-op.
    plugin._settings.set(["enabled"], True)
    plugin.on_settings_save({"enabled": False})
    assert plugin._ping_worker is None
    assert plugin._pong_worker is None

    plugin.on_settings_save({"enabled": True})
    assert len(FakeRepeatedTimer.instances) == 2
    ping, pong = plugin._ping_worker, plugin._pong_worker
    assert ping is not None and pong is not None
    timer = mock.Mock()
    plugin._printer_connected_timer = timer

    plugin.on_settings_save({"enabled": False})
    assert plugin._ping_worker is None
    assert plugin._pong_worker is None
    assert ping.cancelled is True
    assert pong.cancelled is True
    timer.cancel.assert_called_once_with()
    assert plugin._printer_connected_timer is None

    plugin.on_settings_save({"enabled": True})
    assert len(FakeRepeatedTimer.instances) == 4
    assert plugin._ping_worker is not ping
    assert plugin._pong_worker is not pong
    assert plugin._ping_worker.started is True
    assert plugin._pong_worker.started is True
    assert plugin._track_startup.call_count == 2

    # Saving while already enabled must not start yet another set of workers.
    plugin.on_settings_save({"enabled": True})
    assert len(FakeRepeatedTimer.instances) == 4
    assert plugin._track_startup.call_count == 2


def test_restricted_settings_paths(plugin):
    restricted = plugin.get_settings_restricted_paths()

    for path in (["enabled"], ["unique_id"], ["events"]):
        assert path in restricted[Permissions.SETTINGS]
    for path in (["server"], ["ping"], ["pong"]):
        assert path in restricted["never"]


def test_environment_detection_is_stored(plugin):
    environment = {"os": {"id": "linux"}}

    plugin.on_environment_detected(environment, extra="ignored")

    assert plugin._environment is environment


def test_api_command_webui_load_ignores_non_webui_events(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin.on_api_command("track", {"event": "other", "payload": {}})
    plugin.on_api_command("track", {"event": "webui_load"})

    track.assert_not_called()
    assert plugin.is_api_protected() is True


def test_start_tracking_respects_disabled_intervals(plugin, monkeypatch):
    _enable(plugin)
    plugin._settings.set(["ping"], 0)
    plugin._settings.set(["pong"], 0)
    FakeRepeatedTimer.instances = []
    monkeypatch.setattr(tracking_module, "RepeatedTimer", FakeRepeatedTimer)
    plugin._track_startup = mock.Mock()

    plugin._start_tracking()

    plugin._track_startup.assert_called_once_with()
    assert FakeRepeatedTimer.instances == []
    assert plugin._ping_worker is None
    assert plugin._pong_worker is None


def test_start_tracking_creates_workers_and_resolves_helpers(plugin, monkeypatch):
    _enable(plugin)
    plugin._settings.set(["ping"], 11)
    plugin._settings.set(["pong"], 22)
    FakeRepeatedTimer.instances = []
    monkeypatch.setattr(tracking_module, "RepeatedTimer", FakeRepeatedTimer)
    throttle = mock.Mock()
    achievements = mock.Mock()

    def get_helpers(name, *args):
        if name == "pi_support":
            return {"get_throttled": throttle}
        if name == "achievements":
            return {"get_unlocked_achievements": achievements}
        return None

    plugin._plugin_manager.get_helpers.side_effect = get_helpers
    plugin._track_startup = mock.Mock()

    plugin._start_tracking()

    assert [w.interval for w in FakeRepeatedTimer.instances] == [11, 22]
    assert all(w.started for w in FakeRepeatedTimer.instances)
    assert all(w.run_first is True for w in FakeRepeatedTimer.instances)
    assert [w.function for w in FakeRepeatedTimer.instances] == [
        plugin._track_ping,
        plugin._track_pong,
    ]
    assert plugin._helpers_get_throttle_state is throttle
    assert plugin._helpers_get_unlocked_achievements is achievements
    plugin._track_startup.assert_called_once_with()

    # A second call reuses the already created workers instead of starting more.
    plugin._start_tracking()
    assert len(FakeRepeatedTimer.instances) == 2


def test_track_ping_payload(plugin, monkeypatch):
    _enable(plugin)
    track = mock.Mock()
    plugin._track = track
    plugin._startup_time = 1000.0
    plugin._printer.get_state_id.return_value = "PRINTING"
    monkeypatch.setattr(
        tracking_module, "time", SimpleNamespace(monotonic=lambda: 1060.5)
    )

    plugin._track_ping()

    track.assert_called_once_with("ping", octoprint_uptime=60, printer_state="PRINTING")


def test_track_ping_skips_when_disabled(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin._track_ping()

    track.assert_not_called()


def test_track_pong_without_achievements_and_unknown_version(plugin):
    _enable(plugin)
    track = mock.Mock()
    plugin._track = track
    bundled = mock.Mock(key="bundled", version="1.0", bundled=True)
    thirdparty = mock.Mock(key="MyPlugin", version=None, bundled=False)
    plugin._plugin_manager.enabled_plugins = {
        "bundled": bundled,
        "myplugin": thirdparty,
    }
    plugin._helpers_get_unlocked_achievements = None

    plugin._track_pong()

    track.assert_called_once()
    args, kwargs = track.call_args
    assert args == ("pong",)
    assert kwargs["plugins"] == "myplugin:?"
    assert "achievements" not in kwargs


def test_track_pong_omits_achievements_when_switch_is_off(plugin):
    _enable(plugin)
    plugin._settings.set(["events", "achievements"], False)
    track = mock.Mock()
    plugin._track = track
    plugin._helpers_get_unlocked_achievements = mock.Mock(
        return_value=[mock.Mock(key="FIRST_PRINT")]
    )

    plugin._track_pong()

    assert "achievements" not in track.call_args.kwargs


def test_track_shutdown_gating(plugin):
    track = mock.Mock()
    plugin._track = track

    _enable(plugin)
    plugin._track_shutdown()
    args = track.call_args
    assert args == mock.call("shutdown")

    track.reset_mock()
    plugin._settings.set(["events", "startup"], False)
    plugin._track_shutdown()
    track.assert_not_called()

    plugin._settings.set(["events", "startup"], True)
    plugin._settings.set(["enabled"], False)
    plugin._track_shutdown()
    track.assert_not_called()


def test_on_shutdown_tracks_and_waits_for_executor(plugin):
    _enable(plugin)
    track_shutdown = mock.Mock()
    plugin._track_shutdown = track_shutdown
    plugin._executor = mock.Mock()

    plugin.on_shutdown()

    track_shutdown.assert_called_once_with()
    plugin._executor.shutdown.assert_called_once_with(wait=True)


def test_on_shutdown_does_nothing_when_disabled(plugin):
    track_shutdown = mock.Mock()
    plugin._track_shutdown = track_shutdown
    plugin._executor = mock.Mock()

    plugin.on_shutdown()

    track_shutdown.assert_not_called()
    plugin._executor.shutdown.assert_not_called()


def test_update_event_mapping(plugin):
    track = mock.Mock()
    plugin._track = track
    payload = {"target": "octoprint", "from_version": "1.0", "to_version": "1.1"}

    plugin._track_update_event("plugin_softwareupdate_update_succeeded", payload)
    plugin._track_update_event("plugin_softwareupdate_update_failed", payload)

    track.assert_any_call(
        "update_successful",
        target="octoprint",
        from_version="1.0",
        to_version="1.1",
    )
    track.assert_any_call(
        "update_failed",
        target="octoprint",
        from_version="1.0",
        to_version="1.1",
    )


def test_update_event_honours_switch(plugin):
    plugin._settings.set(["events", "update"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_update_event("plugin_softwareupdate_update_succeeded", {})

    track.assert_not_called()


def test_throttle_event_reports_issue_and_clear_state(plugin):
    track = mock.Mock()
    plugin._track = track
    throttled = {
        "current_issue": True,
        "past_issue": False,
        "raw_value": 1,
        "current_undervoltage": True,
        "past_undervoltage": False,
        "current_overheat": False,
        "past_overheat": False,
    }
    cleared = dict(
        throttled,
        current_issue=False,
        current_undervoltage=False,
        raw_value=0,
    )

    plugin._track_throttle_event("throttle", throttled)
    plugin._track_throttle_event("throttle", cleared)

    track.assert_any_call(
        "system_throttled",
        throttled_now=True,
        throttled_past=False,
        throttled_mask=1,
        throttled_voltage_now=True,
        throttled_voltage_past=False,
        throttled_overheat_now=False,
        throttled_overheat_past=False,
    )
    unthrottled = track.call_args_list[1]
    assert unthrottled.args[0] == "system_unthrottled"
    assert unthrottled.kwargs["throttled_mask"] == 0


def test_throttle_event_honours_switch(plugin):
    plugin._settings.set(["events", "throttled"], False)
    track = mock.Mock()
    plugin._track = track

    plugin._track_throttle_event("throttle", {})

    track.assert_not_called()


def test_commerror_event_includes_throttle_state(plugin):
    track = mock.Mock()
    plugin._track = track
    plugin._helpers_get_throttle_state = mock.Mock(
        return_value={
            "current_issue": True,
            "past_issue": True,
            "raw_value": 3,
        }
    )

    plugin._track_commerror_event(
        Events.ERROR, {"reason": "timeout", "error": "connection lost"}
    )

    track.assert_called_once_with(
        "commerror_timeout",
        commerror_text="connection lost",
        throttled_now=True,
        throttled_past=True,
        throttled_mask=3,
    )


def test_commerror_ignores_throttle_helper_errors_and_honours_switch(plugin):
    track = mock.Mock()
    plugin._track = track
    plugin._helpers_get_throttle_state = mock.Mock(side_effect=RuntimeError("no pi"))

    plugin._track_commerror_event(
        Events.ERROR, {"reason": "timeout", "error": "connection lost"}
    )
    track.assert_called_once_with("commerror_timeout", commerror_text="connection lost")

    track.reset_mock()
    plugin._settings.set(["events", "commerror"], False)
    plugin._track_commerror_event(
        Events.ERROR, {"reason": "timeout", "error": "connection lost"}
    )
    track.assert_not_called()


def test_printjob_failed_without_commerror_and_with_throttle_state(plugin):
    _with_id(plugin, "uuid")
    plugin._settings.set(["events", "commerror"], False)
    plugin._helpers_get_throttle_state = mock.Mock(
        return_value={
            "current_issue": False,
            "past_issue": True,
            "raw_value": 2,
        }
    )
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(
        Events.PRINT_FAILED,
        {"path": "file.gcode", "time": "42", "reason": "error", "error": "boom"},
    )

    track.assert_called_once()
    assert track.call_args.args[0] == "print_failed"
    kwargs = track.call_args.kwargs
    assert kwargs["elapsed"] == 42
    assert kwargs["reason"] == "error"
    assert "commerror_text" not in kwargs
    assert kwargs["throttled_now"] is False
    assert kwargs["throttled_past"] is True
    assert kwargs["throttled_mask"] == 2


def test_printjob_uses_default_path_and_filename_is_hashed(plugin):
    _with_id(plugin, "uuid")
    track = mock.Mock()
    plugin._track = track

    plugin._track_printjob_event(Events.PRINT_STARTED, {"origin": "local"})

    digest = hashlib.sha1(b"n/auuid").hexdigest()
    assert track.call_args.kwargs["file"] == digest
    assert "n/a" not in str(track.call_args.kwargs)


def test_printer_event_payload_and_switch(plugin):
    track = mock.Mock()
    plugin._track = track
    plugin._printer_connector = "serial"

    plugin._track_printer_event(Events.FIRMWARE_DATA, {"name": "Marlin"})
    track.assert_called_once_with(
        "printer_connected", printer_connector="serial", firmware_name="Marlin"
    )

    track.reset_mock()
    plugin._settings.set(["events", "printer"], False)
    plugin._track_printer_event(Events.CONNECTED, {})
    track.assert_not_called()

    track.reset_mock()
    plugin._settings.set(["events", "printer"], True)
    plugin._track_printer_event("other", {})
    track.assert_not_called()


def test_connected_starts_timer_and_firmware_data_replaces_it(plugin, monkeypatch):
    _enable(plugin)
    FakeTimer.instances = []
    monkeypatch.setattr(tracking_module, "threading", SimpleNamespace(Timer=FakeTimer))
    track = mock.Mock()
    plugin._track = track

    plugin.on_event(Events.CONNECTED, {"connector": "usb"})

    assert plugin._printer_connector == "usb"
    assert len(FakeTimer.instances) == 1
    timer = FakeTimer.instances[0]
    assert timer.interval == tracking_module.FIRMWARE_INFO_TIMEOUT
    assert timer.started is True

    plugin.on_event(Events.FIRMWARE_DATA, {"name": "Marlin"})

    assert timer.cancelled is True
    assert plugin._printer_connected_timer is None
    track.assert_called_once_with(
        "printer_connected", printer_connector="usb", firmware_name="Marlin"
    )

    # Firmware data without a pending connection timer is ignored.
    plugin.on_event(Events.FIRMWARE_DATA, {"name": "Marlin"})
    track.assert_called_once()


def test_connected_timer_tracks_printer_without_firmware_data(plugin, monkeypatch):
    _enable(plugin)
    FakeTimer.instances = []
    monkeypatch.setattr(tracking_module, "threading", SimpleNamespace(Timer=FakeTimer))
    track = mock.Mock()
    plugin._track = track

    plugin.on_event(Events.CONNECTED, {"connector": "serial"})
    timer = FakeTimer.instances[0]
    timer.function(*timer.args, **timer.kwargs)

    track.assert_called_once_with("printer_connected", printer_connector="serial")


def test_printer_safety_and_achievement_and_slicing_events(plugin):
    track = mock.Mock()
    plugin._track = track

    plugin._track_printer_safety_event("safety", {})
    plugin._track_printer_safety_event(
        "safety", {"warning_type": "heater", "check_name": "hotend"}
    )
    plugin._track_achievement_unlocked_event("unlocked", {})
    plugin._track_achievement_unlocked_event("unlocked", {"key": "FIRST_PRINT"})
    plugin._track_slicing_event("slicing", {})

    assert track.call_args_list == [
        mock.call(
            "printer_safety_warning",
            printer_safety_warning_type="unknown",
            printer_safety_check_name="unknown",
        ),
        mock.call(
            "printer_safety_warning",
            printer_safety_warning_type="heater",
            printer_safety_check_name="hotend",
        ),
        mock.call("achievement_unlocked", achievement="unknown"),
        mock.call("achievement_unlocked", achievement="FIRST_PRINT"),
        mock.call("slicing_started", slicer="unknown"),
    ]


def test_safety_achievement_and_slicing_switches(plugin):
    track = mock.Mock()
    plugin._track = track
    plugin._settings.set(["events", "printer_safety_check"], False)
    plugin._settings.set(["events", "achievements"], False)
    plugin._settings.set(["events", "slicing"], False)

    plugin._track_printer_safety_event("safety", {})
    plugin._track_achievement_unlocked_event("unlocked", {})
    plugin._track_slicing_event("slicing", {})

    track.assert_not_called()


def test_on_event_routes_update_throttle_safety_achievement_and_plugin_events(
    plugin, monkeypatch
):
    _enable(plugin)
    monkeypatch.setattr(
        Events,
        "PLUGIN_SOFTWAREUPDATE_UPDATE_SUCCEEDED",
        "plugin_softwareupdate_update_succeeded",
        raising=False,
    )
    monkeypatch.setattr(
        Events,
        "PLUGIN_SOFTWAREUPDATE_UPDATE_FAILED",
        "plugin_softwareupdate_update_failed",
        raising=False,
    )
    monkeypatch.setattr(
        Events,
        "PLUGIN_PI_SUPPORT_THROTTLE_STATE",
        "plugin_pi_support_throttle_state",
        raising=False,
    )
    monkeypatch.setattr(
        Events,
        "PLUGIN_PRINTER_SAFETY_CHECK_WARNING",
        "plugin_printer_safety_check_warning",
        raising=False,
    )
    monkeypatch.setattr(
        Events,
        "PLUGIN_ACHIEVEMENTS_ACHIEVEMENT_UNLOCKED",
        "plugin_achievements_achievement_unlocked",
        raising=False,
    )
    track = mock.Mock()
    plugin._track = track

    plugin.on_event(
        Events.PLUGIN_SOFTWAREUPDATE_UPDATE_SUCCEEDED,
        {"target": "octoprint", "from_version": "1.0", "to_version": "1.1"},
    )
    plugin.on_event(
        Events.PLUGIN_SOFTWAREUPDATE_UPDATE_FAILED,
        {"target": "plugin", "from_version": "1.0", "to_version": "1.1"},
    )
    throttle_payload = {
        "current_issue": True,
        "past_issue": False,
        "raw_value": 1,
        "current_undervoltage": False,
        "past_undervoltage": False,
        "current_overheat": True,
        "past_overheat": False,
    }
    plugin.on_event(Events.PLUGIN_PI_SUPPORT_THROTTLE_STATE, throttle_payload)
    plugin.on_event(
        Events.PLUGIN_PRINTER_SAFETY_CHECK_WARNING,
        {"warning_type": "thermal", "check_name": "firmware"},
    )
    plugin.on_event(
        Events.PLUGIN_ACHIEVEMENTS_ACHIEVEMENT_UNLOCKED, {"key": "FIRST_PRINT"}
    )
    plugin.on_event(
        Events.PLUGIN_PLUGINMANAGER_UNINSTALL_PLUGIN,
        {"id": "foo", "version": "2.0"},
    )
    plugin.on_event(Events.SLICING_STARTED, {"slicer": "cura"})

    assert plugin._throttle_state == throttle_payload
    track.assert_any_call(
        "update_successful",
        target="octoprint",
        from_version="1.0",
        to_version="1.1",
    )
    track.assert_any_call(
        "update_failed", target="plugin", from_version="1.0", to_version="1.1"
    )
    track.assert_any_call(
        "system_throttled",
        throttled_now=True,
        throttled_past=False,
        throttled_mask=1,
        throttled_voltage_now=False,
        throttled_voltage_past=False,
        throttled_overheat_now=True,
        throttled_overheat_past=False,
    )
    track.assert_any_call(
        "printer_safety_warning",
        printer_safety_warning_type="thermal",
        printer_safety_check_name="firmware",
    )
    track.assert_any_call("achievement_unlocked", achievement="FIRST_PRINT")
    track.assert_any_call("uninstall_plugin", plugin="foo", plugin_version="2.0")
    track.assert_any_call("slicing_started", slicer="cura")


def test_on_event_covers_print_started_and_error_events(plugin):
    _enable(plugin)
    _with_id(plugin, "uuid")
    track = mock.Mock()
    plugin._track = track

    plugin.on_event(
        Events.PRINT_STARTED,
        {"path": "file.gcode", "origin": "local", "connector": "serial"},
    )
    plugin.on_event(Events.ERROR, {"reason": "timeout", "error": "lost"})

    events = [call.args[0] for call in track.call_args_list]
    assert events == ["print_started", "commerror_timeout"]


def test_do_track_network_errors_are_swallowed(plugin, monkeypatch):
    _enable(plugin)
    _with_id(plugin)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)
    monkeypatch.setattr(
        tracking_module.requests, "get", mock.Mock(side_effect=RuntimeError("down"))
    )
    plugin._logger.isEnabledFor.return_value = True

    plugin._do_track("startup", version="1.0.0")

    plugin._logger.exception.assert_called_once_with(
        "Error while sending event to anonymous usage tracking"
    )


def test_do_track_logs_payload_without_identifier_or_url(plugin, monkeypatch):
    _enable(plugin)
    _with_id(plugin, "secret-uuid")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)
    fake_response = mock.Mock()
    monkeypatch.setattr(
        tracking_module.requests, "get", mock.Mock(return_value=fake_response)
    )

    plugin._do_track("print_started", origin="local", file="hashed-file")

    log_text = str(plugin._logger.info.call_args)
    assert "secret-uuid" not in log_text
    assert TRACKING_URL.split("{")[0] not in log_text
    assert "print_started" in log_text


def test_init_id_keeps_existing_identifier(plugin):
    _with_id(plugin, "existing-id")

    plugin.initialize()

    assert plugin._settings.get(["unique_id"]) == "existing-id"
