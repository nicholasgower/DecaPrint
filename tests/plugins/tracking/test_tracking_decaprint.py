"""DecaPrint must never contact OctoPrint's tracking service."""

from unittest import mock

import octoprint
from octoprint.events import Events
from octoprint.plugins import tracking as tracking_module


def _enable(plugin):
    plugin._settings.set(["enabled"], True)
    plugin._settings.set(["unique_id"], "test-uuid")


def test_decaprint_rejects_plugin(monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)

    assert tracking_module.__plugin_check__() is False


def test_decaprint_plugin_surfaces_are_empty(plugin, monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)

    assert plugin.get_template_configs() == []
    assert plugin.get_assets() == {}
    assert plugin.get_api_commands() == {}
    assert plugin.is_wizard_required() is False


def test_decaprint_never_sends_even_when_enabled(plugin, monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("OCTOPRINT_DISABLE_TRACKING", raising=False)
    _enable(plugin)

    with (
        mock.patch.object(tracking_module.requests, "get") as get,
        mock.patch.object(tracking_module.requests, "post") as post,
    ):
        plugin.initialize()
        plugin._start_tracking()
        plugin.on_event(Events.PRINT_STARTED, {"path": "file.gcode"})
        plugin.on_event(Events.CONNECTED, {"connector": "serial"})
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
        plugin._track("startup")
        plugin._do_track("startup")
        plugin.on_shutdown()

    get.assert_not_called()
    post.assert_not_called()
    assert plugin._settings.get(["unique_id"]) == "test-uuid"
    assert plugin._ping_worker is None
    assert plugin._pong_worker is None
    assert plugin._printer_connected_timer is None


def test_decaprint_does_not_generate_an_instance_id(plugin, monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)

    plugin.initialize()

    assert plugin._settings.get(["unique_id"]) is None
