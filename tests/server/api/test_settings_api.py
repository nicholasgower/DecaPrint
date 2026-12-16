"""Contract tests for the settings REST API.

The settings endpoint is the largest configuration surface of the application, so
these tests treat it as a contract rather than as a set of happy paths:

* every section of the pydantic ``Config`` model must have a read test and an
  invalid-write case, or an explicit allowlist entry with a reason (the guard at
  the end of the file fails when a section is added without one),
* a write is validated before the live settings tree is touched: schema-invalid
  values and the hand written folder/webcam checks answer 400 with the field path,
  while unknown request keys are still ignored,
* a read never writes, and a rejected write leaves ``config.yaml`` byte-identical
  and the live tree unchanged, so a follow-up save cannot persist it,
* two concurrent writes from different clients leave a parseable file,
* the save fires ``Events.SETTINGS_UPDATED`` with the documented payload.

The in-process fixture starts no SockJS connection and never fires
``Events.STARTUP``, so the event manager holds events back instead of dispatching
them. The broadcast test therefore asserts the queued ``SettingsUpdated`` event
and its payload; the SockJS ``event`` frame itself is not observable here.
"""

from __future__ import annotations

import json
import os
import queue
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from _fakes.app import ApiClient

import octoprint.diskspace as diskspace
import octoprint.plugin
from octoprint.access.permissions import Permissions
from octoprint.events import Events
from octoprint.plugin import PluginSettings, SettingsPlugin
from octoprint.schema.config import Config
from octoprint.server.api import settings as settings_api
from octoprint.settings.secrets import PLACEHOLDER

V2 = {"X-OctoPrint-Api-Version": "2.0.0"}

PRE_2_TOP_LEVEL = {
    "accessControl",
    "api",
    "appearance",
    "controls",
    "devel",
    "feature",
    "files",
    "folder",
    "gcodeAnalysis",
    "scripts",
    "serial",
    "server",
    "slicing",
    "system",
    "temperature",
    "terminalFilters",
    "terminal",
    "webcam",
}


# ~~ helpers


def _settings(client, headers=None, query=""):
    response = client.get(f"/api/settings{query}", headers=headers or {})
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _post(client, payload, headers=None, user="admin"):
    return client.post_json("/api/settings", payload, headers=headers or {}, user=user)


def _error(response):
    payload = response.get_json()
    assert set(payload) == {"error"}, payload
    assert payload["error"]
    return payload["error"]


def _dig(data, path):
    for key in path:
        data = data[key]
    return data


def _config_bytes(path):
    return path.read_bytes() if path.exists() else None


@pytest.fixture
def config_file(api_client):
    """Restore ``config.yaml`` and the in-memory settings after a write test."""
    path = Path(api_client.application.basedir) / "config.yaml"
    original = _config_bytes(path)

    yield path

    if original is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(original)
    api_client.application.settings.load()


class FakeSettingsPlugin(SettingsPlugin):
    """A SettingsPlugin with the identifier of the bundled serial connector.

    The identifier is deliberate: the legacy settings API forwards
    ``serial.log`` into ``plugins.serial_connector.log``, so this fake also
    exercises that forwarding path.
    """

    def __init__(self):
        super().__init__()
        self._identifier = "serial_connector"
        self._plugin_name = "Fake serial connector settings"
        self._plugin_version = "0.0.1"

    def get_settings_defaults(self):
        return {
            "count": 3,
            "log": False,
            "ignoreEmptyPorts": False,
            "nested": {"label": "default"},
            "additionalPorts": [],
            "additionalBaudrates": [],
            "blocklistedPorts": [],
            "errorHandling": "cancel",
            "sendChecksum": "print",
            "timeout": {"connection": 10.0},
            "useParityWorkaround": "detect",
        }


@pytest.fixture
def fake_settings_plugin(api_client):
    manager = api_client.application.plugin_manager
    settings = api_client.application.settings
    plugin = FakeSettingsPlugin()
    defaults = plugin.get_settings_defaults()
    plugin._settings = PluginSettings(settings, plugin._identifier, defaults=defaults)

    # The plugin manager registers a SettingsPlugin's defaults as a global
    # overlay, which is what makes writes to ``plugins.<id>`` paths valid.
    overlay_key = settings.add_overlay(
        {"plugins": {plugin._identifier: defaults}}, at_end=True
    )

    entry = (plugin._identifier, plugin)
    manager.plugin_implementations_by_type[SettingsPlugin].append(entry)
    manager.plugin_implementations[plugin._identifier] = plugin

    try:
        yield plugin
    finally:
        manager.plugin_implementations_by_type[SettingsPlugin].remove(entry)
        manager.plugin_implementations.pop(plugin._identifier, None)
        settings.remove_overlay(overlay_key)


# ~~ reads


def _read_access_control(client):
    section = _settings(client)["accessControl"]
    assert section["autologinLocal"] is False
    assert section["defaultReauthenticationTimeout"] == 5


def _read_api(client):
    assert _settings(client)["api"] == {"allowCrossOrigin": False}


def _read_appearance(client):
    section = _settings(client)["appearance"]
    assert section["name"] == ""
    assert section["color"] == "default"
    assert section["thumbnails"]["filelistScale"] == 25


def _read_controls(client):
    assert _settings(client)["controls"] == []


def _read_devel(client):
    assert _settings(client)["devel"] == {"pluginTimings": False}


def _read_events(client):
    assert _settings(client)["system"]["events"] == {
        "enabled": True,
        "subscriptions": [],
    }


def _read_feature(client):
    section = _settings(client)["feature"]
    assert section["temperatureGraph"] is True
    assert section["fanSpeed"] is False
    assert section["sdSupport"] is True


def _read_files(client):
    assert _settings(client)["files"] == {
        "completenessCheck": True,
        "endOfFileMarkers": ["M2", "M30", "M84"],
        "tailWindowBytes": 4096,
    }


def _read_folder(client):
    section = _settings(client)["folder"]
    assert set(section) == {"uploads", "timelapse", "watched"}
    assert all(Path(value).is_absolute() for value in section.values())


def _read_gcode_analysis(client):
    section = _settings(client)["gcodeAnalysis"]
    assert section["runAt"] == "idle"
    assert section["bedZ"] == 0.0


def _read_plugins(client):
    # No SettingsPlugin implementation is registered, so the API omits the key.
    assert "plugins" not in _settings(client)


def _read_printer_connection(client):
    assert _settings(client, headers=V2)["printerConnection"] == {"autoconnect": False}


def _read_printer_profiles(client):
    response = client.get("/api/printerprofiles")
    assert response.status_code == 200
    assert "_default" in response.get_json()["profiles"]


def _read_scripts(client):
    section = _settings(client)["scripts"]["gcode"]
    assert section["afterPrintCancelled"]
    assert section["snippets/disable_bed"]


def _read_serial(client):
    section = _settings(client)["serial"]
    assert section["port"] is None
    assert section["baudrate"] is None
    assert section["autoconnect"] is False


def _read_server(client):
    section = _settings(client)["server"]
    assert section["allowFraming"] is False
    assert section["diskspace"]["warning"] == 500 * 1024 * 1024
    assert section["diskspace"]["critical"] == 200 * 1024 * 1024
    assert section["diskspace"]["hysteresis"] == 50 * 1024 * 1024
    assert section["diskspace"]["checkInterval"] == 60
    assert section["onlineCheck"]["interval"] == 15


def _read_slicing(client):
    assert _settings(client)["slicing"] == {"defaultSlicer": None}


def _read_system(client):
    section = _settings(client)["system"]
    assert section["actions"] == []
    assert section["events"]["enabled"] is True


def _read_temperature(client):
    section = _settings(client)["temperature"]
    assert section["cutoff"] == 30
    assert section["sendAutomatically"] is False
    assert section["sendAutomaticallyAfter"] == 1
    assert [profile["name"] for profile in section["profiles"]] == ["ABS", "PLA"]


def _read_terminal_filters(client):
    section = _settings(client)["terminalFilters"]
    assert len(section) == 5
    assert all(set(entry) == {"name", "regex"} for entry in section)


def _read_terminal(client):
    section = _settings(client)["terminal"]
    assert section["showTimestamps"] is False


def _invalid_terminal(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"terminal": {"showTimestamps": "sometimes"}},
        "showTimestamps",
    )


def _read_webcam(client):
    section = _settings(client)["webcam"]
    assert section["webcamEnabled"] is True
    assert section["timelapseEnabled"] is True
    assert section["bitrate"] == "10000k"
    assert section["ffmpegThreads"] == 1
    assert section["webcams"] == []


# ~~ invalid writes


def _expect_unchanged(client, config_path, payload, path, expected, headers=None):
    """An invalid write that Settings ignores or coerces to the current value."""
    before = _config_bytes(config_path)
    response = _post(client, payload, headers=headers)
    assert response.status_code == 200, response.get_json()
    assert _config_bytes(config_path) == before
    assert _dig(_settings(client, headers=headers), path) == expected


def _expect_changed(client, config_path, payload, path, expected, headers=None):
    """An invalid write that Settings coerces, as documented by its setters."""
    before = _config_bytes(config_path)
    response = _post(client, payload, headers=headers)
    assert response.status_code == 200, response.get_json()
    assert _config_bytes(config_path) != before
    assert _dig(_settings(client, headers=headers), path) == expected


def _expect_rejected(client, config_path, payload, field):
    before = _config_bytes(config_path)
    response = _post(client, payload)
    assert response.status_code == 400, (response.status_code, response.get_json())
    error = _error(response)
    assert field.lower() in error.lower(), error
    assert _config_bytes(config_path) == before


def _invalid_access_control(client, config_path):
    # The schema validation pass rejects the non-integer before setInt sees it.
    _expect_rejected(
        client,
        config_path,
        {"accessControl": {"defaultReauthenticationTimeout": "not-a-number"}},
        "defaultReauthenticationTimeout",
    )


def _invalid_api(client, config_path):
    # The schema validation pass rejects the non-boolean before setBoolean sees it.
    _expect_rejected(
        client,
        config_path,
        {"api": {"allowCrossOrigin": "not-a-boolean"}},
        "allowCrossOrigin",
    )


def _invalid_appearance(client, config_path):
    # Leniency decided: an unknown alignment is now a 400, not silently ignored.
    _expect_rejected(
        client,
        config_path,
        {"appearance": {"thumbnails": {"filelistAlignment": "diagonal"}}},
        "filelistAlignment",
    )


def _invalid_controls(client, config_path):
    # Leniency decided: an invalid control is now a 400, not logged and skipped.
    _expect_rejected(
        client,
        config_path,
        {"controls": [{"bogus": "control"}]},
        "controls",
    )


def _invalid_devel(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"devel": {"pluginTimings": "maybe"}},
        "pluginTimings",
    )


def _invalid_feature(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"feature": {"temperatureGraph": "maybe"}},
        "temperatureGraph",
    )
    _expect_rejected(
        client,
        config_path,
        {"feature": {"fanSpeed": "maybe"}},
        "fanSpeed",
    )


def _invalid_files(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"files": {"tailWindowBytes": "not-a-number"}},
        "tailWindowBytes",
    )
    _expect_rejected(
        client,
        config_path,
        {"files": {"tailWindowBytes": 0}},
        "tailWindowBytes",
    )
    _expect_rejected(
        client,
        config_path,
        {"files": {"tailWindowBytes": 1048577}},
        "tailWindowBytes",
    )


def _invalid_folder(client, config_path):
    folders = _settings(client)["folder"]
    _expect_rejected(
        client,
        config_path,
        {"folder": {"uploads": folders["timelapse"]}},
        "folder",
    )


def _invalid_gcode_analysis(client, config_path):
    # An unknown key under a known section is ignored.
    _expect_unchanged(
        client,
        config_path,
        {"gcodeAnalysis": {"unknown": 1}},
        ["gcodeAnalysis", "runAt"],
        "idle",
    )


def _invalid_printer_connection(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"printerConnection": {"autoconnect": "maybe"}},
        "autoconnect",
    )


def _invalid_printer_profiles(client, config_path):
    before = _config_bytes(config_path)
    response = client.post_json("/api/printerprofiles", {})
    assert response.status_code == 400
    assert "profile" in _error(response).lower()
    assert _config_bytes(config_path) == before


def _invalid_scripts(client, config_path):
    before = _config_bytes(config_path)
    response = _post(
        client,
        {"scripts": {"gcode": {"unknownScript": 123}}},
    )
    assert response.status_code == 200
    assert _config_bytes(config_path) == before
    assert "unknownScript" not in _settings(client)["scripts"]["gcode"]


def _invalid_server(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"server": {"onlineCheck": {"interval": "not-a-number"}}},
        "interval",
    )


def _invalid_slicing(client, config_path):
    _expect_unchanged(
        client,
        config_path,
        {"slicing": {"unknown": 1}},
        ["slicing", "defaultSlicer"],
        None,
    )


def _invalid_system(client, config_path):
    _expect_unchanged(
        client,
        config_path,
        {"system": {"unknown": 1}},
        ["system", "actions"],
        [],
    )


def _invalid_temperature(client, config_path):
    # setInt clamps to the documented maximum of 30 seconds
    # (settings/__init__.py:2386-2389, server/api/settings.py:840-846).
    _expect_changed(
        client,
        config_path,
        {"temperature": {"sendAutomaticallyAfter": 999}},
        ["temperature", "sendAutomaticallyAfter"],
        30,
    )


def _invalid_webcam(client, config_path):
    _expect_rejected(
        client,
        config_path,
        {"webcam": {"bitrate": "not-a-bitrate"}},
        "bitrate",
    )


# ~~ the section guard


@dataclass(frozen=True)
class SectionCase:
    read: Callable[[object], None]
    invalid: Callable[[object, Path], None] | None = None


SECTION_CASES = {
    "accessControl": SectionCase(_read_access_control, _invalid_access_control),
    "api": SectionCase(_read_api, _invalid_api),
    "appearance": SectionCase(_read_appearance, _invalid_appearance),
    "controls": SectionCase(_read_controls, _invalid_controls),
    "devel": SectionCase(_read_devel, _invalid_devel),
    "events": SectionCase(_read_events),
    "feature": SectionCase(_read_feature, _invalid_feature),
    "files": SectionCase(_read_files, _invalid_files),
    "folder": SectionCase(_read_folder, _invalid_folder),
    "gcodeAnalysis": SectionCase(_read_gcode_analysis, _invalid_gcode_analysis),
    "plugins": SectionCase(_read_plugins),
    "printerConnection": SectionCase(
        _read_printer_connection, _invalid_printer_connection
    ),
    "printerProfiles": SectionCase(_read_printer_profiles, _invalid_printer_profiles),
    "scripts": SectionCase(_read_scripts, _invalid_scripts),
    "server": SectionCase(_read_server, _invalid_server),
    "slicing": SectionCase(_read_slicing, _invalid_slicing),
    "system": SectionCase(_read_system, _invalid_system),
    "temperature": SectionCase(_read_temperature, _invalid_temperature),
    "terminal": SectionCase(_read_terminal, _invalid_terminal),
    "terminalFilters": SectionCase(_read_terminal_filters),
    "webcam": SectionCase(_read_webcam, _invalid_webcam),
}

READ_ALLOWLIST = {
    "estimation": "no /api/settings or dedicated REST surface",
    "printerParameters": "only printer.defaultExtrusionLength is writable, no read surface",
    "secrets": "resolved only from config.yaml, not exposed via /api/settings",
}

INVALID_WRITE_ALLOWLIST = {
    "plugins": "plugin-scoped data is owned by the plugin; the core does not validate it",
}

# These sections are also covered by the consolidated schema-violation test.
SCHEMA_VIOLATION_SECTIONS = {
    "appearance",
    "events",
    "gcodeAnalysis",
    "slicing",
    "system",
    "terminalFilters",
}


def test_section_guard_covers_the_config_model():
    sections = set(Config.model_fields)

    assert set(SECTION_CASES) | set(READ_ALLOWLIST) == sections
    assert not set(SECTION_CASES) & set(READ_ALLOWLIST)
    assert set(SCHEMA_VIOLATION_SECTIONS) <= set(SECTION_CASES)

    for section in sections:
        if section in READ_ALLOWLIST:
            assert READ_ALLOWLIST[section]
            continue

        case = SECTION_CASES[section]
        if section in INVALID_WRITE_ALLOWLIST:
            assert case.invalid is None
            assert INVALID_WRITE_ALLOWLIST[section]
        elif section in SCHEMA_VIOLATION_SECTIONS:
            # covered by test_schema_invalid_value_is_rejected
            continue
        else:
            assert case.invalid is not None, f"{section} has no invalid-write case"


@pytest.mark.parametrize("section", sorted(SECTION_CASES))
def test_every_config_section_can_be_read(api_client, section):
    SECTION_CASES[section].read(api_client)


@pytest.mark.parametrize(
    "section",
    sorted(section for section, case in SECTION_CASES.items() if case.invalid),
)
def test_every_config_section_handles_an_invalid_write(api_client, config_file, section):
    SECTION_CASES[section].invalid(api_client, config_file)


# ~~ payload shape and defaults


def test_pre_2_payload_shape(api_client):
    payload = _settings(api_client)

    assert set(payload) == PRE_2_TOP_LEVEL
    assert "serial" in payload
    assert "autoUppercaseBlacklist" in payload["feature"]
    assert "pluginBlacklist" in payload["server"]
    assert "events" in payload["system"]


def test_2_0_payload_shape(api_client):
    payload = _settings(api_client, headers=V2)

    assert set(payload) == (PRE_2_TOP_LEVEL - {"serial"}) | {"printerConnection"}
    assert "printerConnection" not in _settings(api_client)
    assert payload["printerConnection"] == {"autoconnect": False}
    assert "autoUppercaseBlocklist" in payload["feature"]
    assert "autoUppercaseBlacklist" not in payload["feature"]
    assert "pluginBlocklist" in payload["server"]
    assert "pluginBlacklist" not in payload["server"]
    assert "events" not in payload["system"]


SECTION_SHAPES = {
    "accessControl": {
        "autologinLocal",
        "autologinHeadsupAcknowledged",
        "defaultReauthenticationTimeout",
    },
    "api": {"allowCrossOrigin"},
    "appearance": {
        "name",
        "color",
        "colorTransparent",
        "colorIcon",
        "defaultLanguage",
        "showFahrenheitAlso",
        "fuzzyTimes",
        "closeModalsWithClick",
        "showInternalFilename",
        "desktopNotifications",
        "thumbnails",
    },
    "devel": {"pluginTimings"},
    "feature": {
        "temperatureGraph",
        "fanSpeed",
        "sdSupport",
        "keyboardControl",
        "pollWatched",
        "modelSizeDetection",
        "rememberFileFolder",
        "printStartConfirmation",
        "printCancelConfirmation",
        "printCancelConfirmationAfterMinutes",
        "printCancelConfirmationAfterLayers",
        "uploadOverwriteConfirmation",
        "fileDeleteConfirmation",
        "g90InfluencesExtruder",
        "autoUppercaseBlacklist",
        "enableDragDropUpload",
        "notifySuppressedCommands",
    },
    "folder": {"uploads", "timelapse", "watched"},
    "gcodeAnalysis": {"runAt", "bedZ"},
    "files": {"completenessCheck", "endOfFileMarkers", "tailWindowBytes"},
    "scripts": {"gcode", "failOnBrokenBeforePrintStarted", "validation"},
    "server": {"commands", "diskspace", "onlineCheck", "pluginBlacklist", "allowFraming"},
    "slicing": {"defaultSlicer"},
    "system": {"actions", "events"},
    "terminal": {"showTimestamps"},
    "temperature": {
        "profiles",
        "cutoff",
        "sendAutomatically",
        "sendAutomaticallyAfter",
    },
    "webcam": {
        "webcamEnabled",
        "timelapseEnabled",
        "ffmpegPath",
        "ffmpegPathConfigured",
        "ffmpegCommandline",
        "bitrate",
        "ffmpegThreads",
        "ffmpegVideoCodec",
        "watermark",
        "renderAfterPrintDelay",
        "webcams",
        "defaultWebcam",
        "snapshotWebcam",
        "flipH",
        "flipV",
        "rotate90",
        "streamUrl",
        "streamRatio",
        "streamTimeout",
        "streamWebrtcIceServers",
        "snapshotUrl",
        "snapshotTimeout",
        "snapshotSslValidation",
        "cacheBuster",
    },
}


def test_section_payload_shapes(api_client):
    payload = _settings(api_client)

    for section, keys in SECTION_SHAPES.items():
        assert set(payload[section]) == keys, section


DEFAULTS = [
    (["accessControl", "autologinHeadsupAcknowledged"], False),
    (["api", "allowCrossOrigin"], False),
    (["appearance", "color"], "default"),
    (["appearance", "desktopNotifications"], False),
    (["appearance", "thumbnails", "filelistScale"], 25),
    (["controls"], []),
    (["devel", "pluginTimings"], False),
    (["feature", "temperatureGraph"], True),
    (["feature", "fanSpeed"], False),
    (["feature", "sdSupport"], True),
    (["gcodeAnalysis", "runAt"], "idle"),
    (["gcodeAnalysis", "bedZ"], 0.0),
    (["serial", "autoconnect"], False),
    (["serial", "port"], None),
    (["server", "diskspace", "warning"], 500 * 1024 * 1024),
    (["server", "diskspace", "critical"], 200 * 1024 * 1024),
    (["server", "diskspace", "hysteresis"], 50 * 1024 * 1024),
    (["server", "diskspace", "checkInterval"], 60),
    (["server", "onlineCheck", "enabled"], False),
    (["server", "onlineCheck", "interval"], 15),
    (["server", "onlineCheck", "port"], 53),
    (["server", "allowFraming"], False),
    (["slicing", "defaultSlicer"], None),
    (["system", "actions"], []),
    (["system", "events", "enabled"], True),
    (["terminal", "showTimestamps"], False),
    (["temperature", "cutoff"], 30),
    (["temperature", "sendAutomaticallyAfter"], 1),
    (["webcam", "webcamEnabled"], True),
    (["webcam", "bitrate"], "10000k"),
    (["webcam", "ffmpegThreads"], 1),
    (["webcam", "watermark"], True),
]


def test_read_returns_the_schema_defaults(api_client):
    payload = _settings(api_client)

    for path, expected in DEFAULTS:
        assert _dig(payload, path) == expected, path


def test_read_needs_no_write_and_does_not_touch_the_file(api_client, config_file):
    before = _config_bytes(config_file)

    first = _settings(api_client)
    second = _settings(api_client, query="?force=true")

    assert _config_bytes(config_file) == before
    assert first == second


def test_read_and_write_need_the_settings_permission(api_client):
    assert api_client.get("/api/settings", user="limited").status_code == 403
    assert (
        _post(api_client, {"api": {"allowCrossOrigin": True}}, user="limited").status_code
        == 403
    )


# ~~ valid writes


def test_write_server_section(api_client, config_file):
    response = _post(
        api_client,
        {
            "server": {
                "diskspace": {
                    "warning": 600000000,
                    "critical": 300000000,
                    "hysteresis": 123456789,
                    "checkInterval": 120,
                },
                "onlineCheck": {
                    "enabled": True,
                    "interval": 30,
                    "host": "example.invalid",
                    "port": 5353,
                    "name": "example.invalid",
                },
                "allowFraming": True,
            }
        },
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["server"]["diskspace"] == {
        "warning": 600000000,
        "critical": 300000000,
        "hysteresis": 123456789,
        "checkInterval": 120,
    }
    assert payload["server"]["onlineCheck"]["interval"] == 30
    assert payload["server"]["onlineCheck"]["port"] == 5353
    assert payload["server"]["allowFraming"] is True
    assert _dig(_settings(api_client), ["server", "allowFraming"]) is True


def test_write_webcam_section(api_client, config_file):
    response = _post(
        api_client,
        {
            "webcam": {
                "webcamEnabled": False,
                "timelapseEnabled": False,
                "bitrate": "5000k",
                "ffmpegThreads": 2,
                "ffmpegVideoCodec": "mpeg2video",
                "watermark": False,
                "renderAfterPrintDelay": 5,
            }
        },
    )

    assert response.status_code == 200
    webcam = response.get_json()["webcam"]
    assert webcam["webcamEnabled"] is False
    assert webcam["timelapseEnabled"] is False
    assert webcam["bitrate"] == "5000k"
    assert webcam["ffmpegThreads"] == 2
    assert webcam["ffmpegVideoCodec"] == "mpeg2video"
    assert webcam["watermark"] is False
    assert webcam["renderAfterPrintDelay"] == 5


def test_write_serial_section(api_client, config_file, fake_settings_plugin):
    response = _post(
        api_client,
        {
            "serial": {
                "autoconnect": True,
                "port": "FAKE",
                "baudrate": 250000,
                "timeoutConnection": 2.5,
                "additionalPorts": ["/dev/fake"],
                "additionalBaudrates": [250000],
                "blacklistedPorts": ["/dev/bad"],
                "useParityWorkaround": "detect",
                "disconnectOnErrors": True,
                "alwaysSendChecksum": True,
                "ignoreEmptyPorts": True,
            }
        },
    )

    assert response.status_code == 200
    serial = response.get_json()["serial"]
    assert serial["autoconnect"] is True
    assert serial["port"] == "FAKE"
    assert serial["baudrate"] == 250000
    assert serial["timeoutConnection"] == 2.5
    assert serial["additionalPorts"] == ["/dev/fake"]
    assert serial["additionalBaudrates"] == [250000]
    assert serial["blacklistedPorts"] == ["/dev/bad"]
    assert serial["useParityWorkaround"] == "detect"
    assert serial["disconnectOnErrors"] is True
    assert serial["alwaysSendChecksum"] is True
    assert serial["ignoreEmptyPorts"] is True


def test_serial_log_toggle_is_forwarded_to_the_plugin(
    api_client, config_file, fake_settings_plugin
):
    response = _post(api_client, {"serial": {"log": True}})

    assert response.status_code == 200
    assert response.get_json()["serial"]["log"] is True
    assert response.get_json()["plugins"]["serial_connector"]["log"] is True
    assert _dig(_settings(api_client), ["serial", "log"]) is True


def test_write_plugin_scoped_settings(api_client, config_file, fake_settings_plugin):
    response = _post(
        api_client,
        {"plugins": {"serial_connector": {"count": 7, "nested": {"label": "written"}}}},
    )

    assert response.status_code == 200
    plugins = response.get_json()["plugins"]["serial_connector"]
    assert plugins["count"] == 7
    assert plugins["nested"]["label"] == "written"
    assert plugins["log"] is False

    persisted = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert persisted["plugins"]["serial_connector"]["count"] == 7
    assert persisted["plugins"]["serial_connector"]["nested"]["label"] == "written"


def test_write_folder_section(api_client, config_file, tmp_path):
    target = tmp_path / "moved-uploads"
    response = _post(api_client, {"folder": {"uploads": str(target)}})

    assert response.status_code == 200
    assert response.get_json()["folder"]["uploads"] == str(target)
    assert target.is_dir()
    assert _dig(_settings(api_client), ["folder", "uploads"]) == str(target)


@pytest.fixture
def gcode_scripts_dir(api_client):
    directory = Path(api_client.application.settings.getBaseFolder("scripts")) / "gcode"
    existing = (
        {entry.name for entry in directory.iterdir()} if directory.exists() else set()
    )

    yield directory

    if directory.exists():
        for entry in directory.iterdir():
            if entry.name not in existing:
                entry.unlink()


def test_write_scripts_section(api_client, config_file, gcode_scripts_dir):
    script = "G28\nM84"

    response = _post(
        api_client,
        {"scripts": {"gcode": {"afterPrintDone": script}}},
    )

    assert response.status_code == 200
    assert response.get_json()["scripts"]["gcode"]["afterPrintDone"] == script
    assert (gcode_scripts_dir / "afterPrintDone").read_text(encoding="utf-8") == script


def test_broken_gcode_script_is_rejected_with_name_and_line(
    api_client, config_file, gcode_scripts_dir
):
    script = "G28\n{{ plugins.gone.value }}\n"

    response = _post(
        api_client,
        {"scripts": {"gcode": {"beforePrintStarted": script}}},
    )

    assert response.status_code == 400
    error = _error(response)
    assert "scripts.gcode.beforePrintStarted" in error
    assert "line 2" in error
    assert not (gcode_scripts_dir / "beforePrintStarted").exists()


def test_gcode_script_with_unknown_but_runtime_variable_is_accepted(
    api_client, config_file, gcode_scripts_dir
):
    script = "M117 {{ some_runtime_variable }}"

    response = _post(
        api_client,
        {"scripts": {"gcode": {"afterPrintDone": script}}},
    )

    assert response.status_code == 200
    assert response.get_json()["scripts"]["gcode"]["afterPrintDone"] == script
    assert (gcode_scripts_dir / "afterPrintDone").read_text(encoding="utf-8") == script


def test_existing_broken_script_does_not_block_an_unrelated_save(
    api_client, config_file, gcode_scripts_dir
):
    broken = "G28\n{{ plugins.gone.value }}"
    api_client.application.settings.saveScript("gcode", "beforePrintStarted", broken)

    response = _post(
        api_client,
        {
            "scripts": {
                "gcode": {
                    "beforePrintStarted": broken,
                    "afterPrintDone": "M84",
                }
            }
        },
    )

    assert response.status_code == 200
    assert response.get_json()["scripts"]["gcode"]["afterPrintDone"] == "M84"


def test_gcode_script_validation_is_reported_on_read(
    api_client, config_file, gcode_scripts_dir
):
    valid = "G28"
    response = _post(api_client, {"scripts": {"gcode": {"afterPrintDone": valid}}})
    assert response.status_code == 200

    api_client.application.settings.saveScript(
        "gcode", "beforePrintStarted", "G28\n{{ plugins.gone.value }}"
    )

    scripts = _settings(api_client)["scripts"]
    validation = scripts["validation"]["gcode"]
    assert validation["afterPrintDone"] == {
        "valid": True,
        "error": None,
        "line": None,
        "script_type": "gcode",
        "name": "afterPrintDone",
    }
    assert validation["beforePrintStarted"]["valid"] is False
    assert validation["beforePrintStarted"]["line"] == 2


def test_fail_on_broken_before_print_started_setting_round_trips(api_client, config_file):
    response = _post(
        api_client,
        {"scripts": {"failOnBrokenBeforePrintStarted": True}},
    )

    assert response.status_code == 200
    assert response.get_json()["scripts"]["failOnBrokenBeforePrintStarted"] is True
    assert _settings(api_client)["scripts"]["failOnBrokenBeforePrintStarted"] is True


def test_write_appearance_details(api_client, config_file):
    response = _post(
        api_client,
        {
            "appearance": {
                "color": "blue",
                "colorTransparent": True,
                "colorIcon": False,
                "defaultLanguage": "de",
                "showFahrenheitAlso": True,
                "closeModalsWithClick": False,
                "showInternalFilename": False,
                "desktopNotifications": True,
                "thumbnails": {
                    "filelistEnabled": False,
                    "filelistScale": 40,
                    "filelistAlignment": "center",
                    "filelistPreview": True,
                    "stateEnabled": False,
                    "stateScale": 60,
                },
            }
        },
    )

    assert response.status_code == 200
    appearance = response.get_json()["appearance"]
    assert appearance["color"] == "blue"
    assert appearance["desktopNotifications"] is True
    assert _dig(_settings(api_client), ["appearance", "desktopNotifications"]) is True
    assert appearance["thumbnails"]["filelistAlignment"] == "center"
    assert appearance["thumbnails"]["stateScale"] == 60


def test_write_server_commands_and_blocklist(api_client, config_file):
    response = _post(
        api_client,
        {
            "server": {
                "commands": {
                    "systemShutdownCommand": "shutdown now",
                    "systemRestartCommand": "reboot",
                    "serverRestartCommand": "service octoprint restart",
                },
                "pluginBlocklist": {
                    "enabled": True,
                    "url": "https://example.invalid/blocklist.json",
                    "ttl": 30,
                },
            }
        },
        headers=V2,
    )

    assert response.status_code == 200
    server = response.get_json()["server"]
    assert server["commands"]["systemShutdownCommand"] == "shutdown now"
    assert server["pluginBlocklist"]["enabled"] is True
    assert server["pluginBlocklist"]["ttl"] == 30


def test_write_printer_extrusion_length(api_client, config_file):
    # printerParameters is a deprecated write path, so the legacy field is
    # accepted and then ignored by Settings. Pin that instead of the value.
    before = _config_bytes(config_file)
    response = _post(api_client, {"printer": {"defaultExtrusionLength": 7}})

    assert response.status_code == 200
    assert _config_bytes(config_file) == before


def test_write_webcam_commandline(api_client, config_file):
    commandline = (
        '{ffmpeg} -framerate {fps} -i "{input}" -vcodec {videocodec} '
        "-threads {threads} -b:v {bitrate} -f {containerformat} -y {filters} "
        '"{output}"'
    )

    response = _post(
        api_client,
        {
            "webcam": {
                "ffmpegCommandline": commandline,
                # Deprecated keys are warned about and ignored.
                "streamUrl": "http://example.invalid/stream",
            }
        },
    )

    assert response.status_code == 200
    assert response.get_json()["webcam"]["ffmpegCommandline"] == commandline


def test_invalid_webcam_commandline_is_rejected(api_client, config_file):
    _expect_rejected(
        api_client,
        config_file,
        {"webcam": {"ffmpegCommandline": "{ffmpeg} {input}"}},
        "ffmpegCommandline",
    )
    _expect_rejected(
        api_client,
        config_file,
        {"webcam": {"ffmpegCommandline": "{ffmpeg} {input} {output} {missing}"}},
        "ffmpegCommandline",
    )


def test_write_devel_plugin_timings(api_client, config_file):
    assert _post(api_client, {"devel": {"pluginTimings": True}}).status_code == 200
    assert _post(api_client, {"devel": {"pluginTimings": False}}).status_code == 200


def test_write_temperature_profiles(api_client, config_file):
    response = _post(
        api_client,
        {"temperature": {"profiles": [{"name": "PETG", "extruder": "240", "bed": "80"}]}},
    )

    assert response.status_code == 200
    profile = response.get_json()["temperature"]["profiles"][0]
    assert profile == {"name": "PETG", "extruder": 240, "bed": 80}


def test_write_script_snippets_are_ignored(api_client, config_file):
    response = _post(
        api_client,
        {"scripts": {"gcode": {"snippets": {"custom": "M117 hi"}}}},
    )

    assert response.status_code == 200
    assert "custom" not in _settings(api_client)["scripts"]["gcode"].get("snippets", {})


def test_sections_must_be_objects_or_lists(api_client, config_file):
    _expect_rejected(api_client, config_file, {"appearance": []}, "appearance")
    _expect_rejected(api_client, config_file, {"controls": "not-a-list"}, "controls")


def test_write_printer_profiles_section(api_client, config_file):
    try:
        response = api_client.post_json(
            "/api/printerprofiles",
            {"profile": {"id": "settings-api-test", "name": "Settings API Test"}},
        )
        assert response.status_code == 200
        assert response.get_json()["profile"]["id"] == "settings-api-test"

        stored = api_client.get("/api/printerprofiles/settings-api-test")
        assert stored.status_code == 200
        assert stored.get_json()["name"] == "Settings API Test"
    finally:
        api_client.delete("/api/printerprofiles/settings-api-test")


VALID_WRITES = [
    pytest.param(
        "accessControl",
        {"accessControl": {"defaultReauthenticationTimeout": 10}},
        [(["accessControl", "defaultReauthenticationTimeout"], 10)],
        None,
        id="accessControl",
    ),
    pytest.param(
        "api",
        {"api": {"allowCrossOrigin": True}},
        [(["api", "allowCrossOrigin"], True)],
        None,
        id="api",
    ),
    pytest.param(
        "appearance",
        {"appearance": {"name": "DecaPrint Test", "fuzzyTimes": False}},
        [
            (["appearance", "name"], "DecaPrint Test"),
            (["appearance", "fuzzyTimes"], False),
        ],
        None,
        id="appearance",
    ),
    pytest.param(
        "controls",
        {"controls": [{"name": "Fan off", "command": "M106 S0"}]},
        [(["controls"], [{"name": "Fan off", "command": "M106 S0"}])],
        None,
        id="controls",
    ),
    pytest.param(
        "events",
        {"system": {"events": {"enabled": False, "subscriptions": []}}},
        [(["system", "events", "enabled"], False)],
        None,
        id="events",
    ),
    pytest.param(
        "feature",
        {
            "feature": {
                "temperatureGraph": False,
                "fanSpeed": True,
                "keyboardControl": False,
            }
        },
        [
            (["feature", "temperatureGraph"], False),
            (["feature", "fanSpeed"], True),
            (["feature", "keyboardControl"], False),
        ],
        None,
        id="feature",
    ),
    pytest.param(
        "gcodeAnalysis",
        {"gcodeAnalysis": {"runAt": "always", "bedZ": 1.5}},
        [(["gcodeAnalysis", "runAt"], "always"), (["gcodeAnalysis", "bedZ"], 1.5)],
        None,
        id="gcodeAnalysis",
    ),
    pytest.param(
        "printerConnection",
        {"printerConnection": {"autoconnect": True}},
        [(["printerConnection", "autoconnect"], True)],
        V2,
        id="printerConnection",
    ),
    pytest.param(
        "slicing",
        {"slicing": {"defaultSlicer": "cura"}},
        [(["slicing", "defaultSlicer"], "cura")],
        None,
        id="slicing",
    ),
    pytest.param(
        "temperature",
        {"temperature": {"cutoff": 45, "sendAutomaticallyAfter": 10}},
        [
            (["temperature", "cutoff"], 45),
            (["temperature", "sendAutomaticallyAfter"], 10),
        ],
        None,
        id="temperature",
    ),
    pytest.param(
        "terminalFilters",
        {"terminalFilters": [{"name": "Only ok", "regex": "^ok$"}]},
        [(["terminalFilters"], [{"name": "Only ok", "regex": "^ok$"}])],
        None,
        id="terminalFilters",
    ),
    pytest.param(
        "terminal",
        {"terminal": {"showTimestamps": True}},
        [(["terminal", "showTimestamps"], True)],
        None,
        id="terminal",
    ),
]


@pytest.mark.parametrize(("section", "payload", "checks", "headers"), VALID_WRITES)
def test_valid_write_per_section(
    api_client, config_file, section, payload, checks, headers
):
    response = _post(api_client, payload, headers=headers)

    assert response.status_code == 200, (section, response.get_json())
    echoed = response.get_json()
    reread = _settings(api_client, headers=headers)

    for path, expected in checks:
        assert _dig(echoed, path) == expected, (section, path)
        assert _dig(reread, path) == expected, (section, path)

    assert isinstance(yaml.safe_load(config_file.read_text(encoding="utf-8")), dict)


# ~~ documented tolerant behaviour and remaining defects


SCHEMA_VIOLATIONS = [
    pytest.param({"appearance": {"name": 42}}, "name", id="appearance.name"),
    pytest.param(
        {"system": {"events": {"enabled": "maybe", "subscriptions": []}}},
        "events",
        id="events.enabled",
    ),
    pytest.param(
        {"gcodeAnalysis": {"runAt": "sometimes"}},
        "runAt",
        id="gcodeAnalysis.runAt",
    ),
    pytest.param(
        {"slicing": {"defaultSlicer": 123}},
        "defaultSlicer",
        id="slicing.defaultSlicer",
    ),
    pytest.param(
        {"system": {"actions": [{"bogus": True}]}},
        "actions",
        id="system.actions",
    ),
    pytest.param(
        {"terminalFilters": [{"name": 1, "regex": 2}]},
        "terminalFilters",
        id="terminalFilters",
    ),
    pytest.param(
        {"server": {"diskspace": {"checkInterval": 0}}},
        "checkInterval",
        id="server.diskspace.checkInterval",
    ),
    pytest.param(
        {"server": {"diskspace": {"hysteresis": -1}}},
        "hysteresis",
        id="server.diskspace.hysteresis",
    ),
]


@pytest.mark.parametrize(("payload", "field"), SCHEMA_VIOLATIONS)
def test_schema_invalid_value_is_rejected(api_client, config_file, payload, field):
    _expect_rejected(api_client, config_file, payload, field)


def test_unknown_request_keys_are_ignored(api_client, config_file):
    """Unknown request keys are ignored; config.yaml keeps whatever it had.

    Unknown keys already present in config.yaml are a different matter and are
    preserved across writes, see below and tests/settings/test_migrations.py.
    """
    before = _config_bytes(config_file)
    response = _post(
        api_client,
        {"doesNotExist": {"value": 1}, "server": {"doesNotExist": 1}},
    )

    assert response.status_code == 200
    assert _config_bytes(config_file) == before
    payload = _settings(api_client)
    assert "doesNotExist" not in payload
    assert "doesNotExist" not in payload["server"]


def test_unknown_config_keys_survive_an_api_write(api_client, config_file):
    """Unknown config.yaml keys are preserved, as documented by the migration tests."""
    stored = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
    stored["customSection"] = {"foo": "bar", "list": [1, 2, 3]}
    stored.setdefault("server", {})["unknownServerKey"] = 1
    config_file.write_text(yaml.safe_dump(stored), encoding="utf-8")
    api_client.application.settings.load()

    response = _post(api_client, {"server": {"diskspace": {"warning": 222222222}}})

    assert response.status_code == 200
    saved = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert saved["customSection"] == {"foo": "bar", "list": [1, 2, 3]}
    assert saved["server"]["unknownServerKey"] == 1
    assert saved["server"]["diskspace"]["warning"] == 222222222


def test_none_in_temperature_profiles_is_rejected(api_client, config_file):
    response = _post(api_client, {"temperature": {"profiles": [None]}})

    assert response.status_code == 400
    assert "profiles" in _error(response)


def test_non_string_gcode_script_is_rejected(api_client, config_file):
    # Leniency decided: a known script with a non-string value is a 400 instead
    # of being skipped.
    _expect_rejected(
        api_client,
        config_file,
        {"scripts": {"gcode": {"afterPrintDone": 123}}},
        "afterPrintDone",
    )


def test_temperature_cutoff_below_two_is_ignored(api_client, config_file):
    """Pinned leniency: a cutoff below 2 is ignored rather than rejected.

    The temperature graph needs at least two minutes of data to be meaningful,
    so the API keeps admitting the request and leaves the stored value alone.
    """
    _expect_unchanged(
        api_client,
        config_file,
        {"temperature": {"cutoff": 1}},
        ["temperature", "cutoff"],
        30,
    )


# ~~ atomicity and the broadcast


def test_concurrent_writes_leave_a_parseable_file(api_client, config_file):
    application = api_client.application
    barrier = threading.Barrier(2)
    payloads = [
        {"server": {"diskspace": {"warning": 444444444}}},
        {"temperature": {"cutoff": 45}},
    ]

    def write(payload):
        client = ApiClient(client=application.app.test_client(), application=application)
        barrier.wait(timeout=10)
        return client.post_json("/api/settings", payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(write, payload) for payload in payloads]
        responses = [future.result(timeout=20) for future in futures]

    assert [response.status_code for response in responses] == [200, 200]

    payload = _settings(api_client)
    assert payload["server"]["diskspace"]["warning"] == 444444444
    assert payload["temperature"]["cutoff"] == 45

    stored = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert stored["server"]["diskspace"]["warning"] == 444444444
    assert stored["temperature"]["cutoff"] == 45


def test_apply_failure_rolls_back_the_whole_write(api_client, config_file, monkeypatch):
    """A fault in the last apply handler cannot leave an earlier section applied."""

    original = settings_api._apply_slicing_settings

    def fail(s, data):
        if "slicing" in data:
            raise RuntimeError("injected apply failure")
        return original(s, data)

    monkeypatch.setattr(settings_api, "_apply_slicing_settings", fail)

    response = _post(
        api_client,
        {
            "api": {"allowCrossOrigin": True},
            "slicing": {"defaultSlicer": "cura"},
        },
    )
    assert response.status_code == 500

    assert _dig(_settings(api_client), ["api", "allowCrossOrigin"]) is False

    # A later save writes the rolled back tree, not the rejected body.
    response = _post(api_client, {"server": {"diskspace": {"warning": 111111111}}})
    assert response.status_code == 200

    stored = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert stored["server"]["diskspace"]["warning"] == 111111111
    assert stored.get("api", {}).get("allowCrossOrigin", False) is False


def test_rejected_write_leaves_the_file_byte_identical(api_client, config_file):
    before = _config_bytes(config_file)

    response = _post(api_client, {"webcam": {"bitrate": "not-a-bitrate"}})

    assert response.status_code == 400
    assert "bitrate" in _error(response)
    assert _config_bytes(config_file) == before
    assert isinstance(yaml.safe_load(config_file.read_text(encoding="utf-8")), dict)


def test_rejected_multi_section_write_does_not_corrupt_a_later_save(
    api_client, config_file
):
    response = _post(
        api_client,
        {
            "api": {"allowCrossOrigin": True},
            "webcam": {"bitrate": "not-a-bitrate"},
        },
    )
    assert response.status_code == 400

    # config.yaml is untouched right after the rejection ...
    stored = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert stored.get("api", {}).get("allowCrossOrigin", False) is False

    # ... and the rejected body was never applied, so a later write cannot persist it.
    response = _post(api_client, {"server": {"diskspace": {"warning": 111111111}}})
    assert response.status_code == 200

    stored = yaml.safe_load(config_file.read_text(encoding="utf-8"))
    assert stored["server"]["diskspace"]["warning"] == 111111111
    assert stored.get("api", {}).get("allowCrossOrigin", False) is False


def test_save_refuses_with_actionable_message_when_disk_is_critical(
    api_client, config_file, monkeypatch
):
    before = _config_bytes(config_file)
    diskspace.reset_monitor()
    monkeypatch.setattr(
        diskspace.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=10000, used=9999, free=1),
    )
    try:
        response = _post(api_client, {"api": {"allowCrossOrigin": True}})
    finally:
        diskspace.reset_monitor()

    assert response.status_code == 507
    message = _error(response)
    assert "Not enough free disk space to save the configuration" in message
    assert "Free up disk space and try again" in message
    assert _dig(_settings(api_client), ["api", "allowCrossOrigin"]) is False
    assert _config_bytes(config_file) == before


def test_save_fires_the_settings_updated_event(api_client, config_file):
    event_manager = api_client.application.event_manager

    # The fixture never signals startup, so events are held back rather than
    # dispatched. Drain leftovers to isolate this write's event.
    while True:
        try:
            event_manager._held_back.get_nowait()
        except queue.Empty:
            break

    response = _post(api_client, {"server": {"diskspace": {"warning": 12345678}}})

    assert response.status_code == 200

    queued = []
    while True:
        try:
            queued.append(event_manager._held_back.get_nowait())
        except queue.Empty:
            break

    assert len(queued) == 1, queued
    event, payload = queued[0]
    assert event == Events.SETTINGS_UPDATED
    assert set(payload) == {"config_hash", "effective_hash"}
    assert all(isinstance(value, str) and value for value in payload.values())


# ~~ reauth isolation


class _ReauthPlugin(SettingsPlugin):
    def __init__(self, identifier, requirements=None, raises=False):
        super().__init__()
        self._identifier = identifier
        self._plugin_name = identifier
        self._plugin_version = "0.0.1"
        self._requirements = requirements or {}
        self._raises = raises

    def get_settings_reauth_requirements(self):
        if self._raises:
            raise RuntimeError("injected reauth failure")
        return self._requirements

    def on_settings_save(self, data):
        pass


class _FakePluginManager:
    def __init__(self, plugins):
        self._plugins = plugins

    def get_implementations(self, mixin):
        return list(self._plugins)


@pytest.fixture
def reauth_plugins(api_client, monkeypatch):
    raising = _ReauthPlugin("raising_reauth", raises=True)
    good = _ReauthPlugin("good_reauth", requirements={"count": True})
    manager = _FakePluginManager([raising, good])
    monkeypatch.setattr(octoprint.plugin, "plugin_manager", lambda: manager)
    return raising, good


def test_reauth_requirements_skips_a_raising_plugin(api_client, reauth_plugins):
    requirements = settings_api._reauth_requirements()

    assert requirements["plugins"] == {"good_reauth": {"count": True}}
    assert "raising_reauth" not in requirements["plugins"]


def test_reauth_endpoint_survives_a_raising_plugin(api_client, reauth_plugins):
    response = api_client.get("/api/settings/reauthReq")

    assert response.status_code == 200
    requirements = response.get_json()["requirements"]
    assert requirements["plugins"] == {"good_reauth": {"count": True}}


def test_save_checks_reauth_for_a_different_plugin(
    api_client, reauth_plugins, monkeypatch
):
    calls = []
    monkeypatch.setattr(
        settings_api,
        "ensure_credentials_checked_recently",
        lambda: calls.append(True),
    )

    with api_client.application.app.app_context():
        settings_api._saveSettings({"plugins": {"good_reauth": {"count": 2}}})

    assert calls == [True]


# ~~ settings payload cache
#
# The serialized GET /api/settings payload is cached per settings
# generation and request variant. These tests pin the invalidation and
# isolation rules: a hit must never serve a payload built for different
# settings, a different API shape, different script files or a user with
# different permissions.


class CountingSettingsPlugin(SettingsPlugin):
    """Counts how often the API rebuilds the payload through this plugin."""

    def __init__(self):
        super().__init__()
        self._identifier = "counting_settings"
        self._plugin_name = "Counting settings"
        self._plugin_version = "0.0.1"
        self.loads = 0

    def get_settings_defaults(self):
        return {}

    def on_settings_load(self):
        self.loads += 1
        return {"loads": self.loads}


@pytest.fixture
def counting_settings_plugin(api_client):
    manager = api_client.application.plugin_manager
    plugin = CountingSettingsPlugin()
    entry = (plugin._identifier, plugin)
    manager.plugin_implementations_by_type[SettingsPlugin].append(entry)
    manager.plugin_implementations[plugin._identifier] = plugin

    try:
        yield plugin
    finally:
        manager.plugin_implementations_by_type[SettingsPlugin].remove(entry)
        manager.plugin_implementations.pop(plugin._identifier, None)


def test_settings_payload_is_cached_until_settings_change(
    api_client, config_file, counting_settings_plugin
):
    first = api_client.get("/api/settings")
    assert first.status_code == 200
    assert counting_settings_plugin.loads == 1

    second = api_client.get("/api/settings")
    assert second.status_code == 200
    assert second.get_json() == first.get_json()
    assert counting_settings_plugin.loads == 1

    # a conditional request must be answered from the cache as well: the
    # ETag factory used to rebuild the plugin settings on every request
    etag = first.get_etag()[0]
    conditional = api_client.get("/api/settings", headers={"If-None-Match": f'"{etag}"'})
    assert conditional.status_code == 304
    assert counting_settings_plugin.loads == 1

    # a settings change invalidates the cached payload
    saved = _post(api_client, {"appearance": {"name": "Cached settings"}})
    assert saved.status_code == 200
    assert counting_settings_plugin.loads == 2

    third = _settings(api_client)
    assert third["appearance"]["name"] == "Cached settings"
    assert third["plugins"]["counting_settings"]["loads"] == 2
    assert counting_settings_plugin.loads == 2


def test_settings_cache_separates_api_shapes(api_client, config_file):
    legacy = _settings(api_client)
    assert "serial" in legacy
    assert "printerConnection" not in legacy

    current = _settings(api_client, headers=V2)
    assert current["printerConnection"] == {"autoconnect": False}
    assert "serial" not in current

    # and the legacy shape is still intact afterwards
    assert _settings(api_client)["serial"] == legacy["serial"]


def test_settings_cache_does_not_bypass_the_permission_gate(api_client):
    assert api_client.get("/api/settings").status_code == 200

    # the payload is cached now; a user without SETTINGS_READ still gets 403
    assert api_client.get("/api/settings", user="limited").status_code == 403
    assert api_client.get("/api/settings", user="nobody").status_code == 403
    assert api_client.get("/api/settings", user=None).status_code == 403


def test_settings_cache_separates_permission_variants(api_client):
    admin = _settings(api_client)
    assert isinstance(admin["server"]["diskspace"]["warning"], int)
    assert admin["webcam"]["webcamEnabled"] is True

    # a user with only SETTINGS_READ: restricted leaves are redacted and
    # the webcam section is omitted, exactly as without the cache
    api_client.application.user_manager.add_user(
        "settings-reader",
        "secret-password",
        True,
        permissions=[Permissions.SETTINGS_READ],
        groups=[],
        apikey="settings-reader-key",
    )
    try:
        reader = api_client.get(
            "/api/settings", user=None, headers={"X-Api-Key": "settings-reader-key"}
        )
        assert reader.status_code == 200
        data = reader.get_json()
        assert data["server"]["diskspace"]["warning"] is None
        assert data["webcam"] == {}

        # the admin payload is unaffected by the reader variant
        assert _settings(api_client)["server"] == admin["server"]
    finally:
        api_client.delete("/api/access/users/settings-reader")


def test_settings_cache_picks_up_script_file_changes(
    api_client, config_file, gcode_scripts_dir
):
    _settings(api_client)  # prime the cache

    gcode_scripts_dir.mkdir(parents=True, exist_ok=True)
    target = gcode_scripts_dir / "cacheprobe"
    target.write_text("M84\n", encoding="utf-8")
    try:
        assert _settings(api_client)["scripts"]["gcode"]["cacheprobe"] == "M84\n"

        # same size, newer mtime: the signature must still notice
        target.write_text("M105", encoding="utf-8")
        assert _settings(api_client)["scripts"]["gcode"]["cacheprobe"] == "M105"
    finally:
        target.unlink(missing_ok=True)


def test_settings_post_with_only_scripts_returns_fresh_payload(
    api_client, config_file, gcode_scripts_dir
):
    _settings(api_client)  # prime the cache

    # a scripts-only POST does not mutate the settings map, so only the
    # script file signature can invalidate the cached payload
    response = _post(
        api_client,
        {"scripts": {"gcode": {"cacheprobe": "M84\n"}}},
    )
    assert response.status_code == 200
    assert response.get_json()["scripts"]["gcode"]["cacheprobe"] == "M84\n"
    assert _settings(api_client)["scripts"]["gcode"]["cacheprobe"] == "M84\n"


# ~~ secret references


@pytest.fixture
def secrets_file(api_client, config_file):
    """A secrets file next to ``config.yaml``, removed again after the test."""
    path = Path(api_client.application.basedir) / "secrets.yaml"

    yield path

    path.unlink(missing_ok=True)
    api_client.application.settings._secrets.invalidate()


def _write_secrets_file(path, data):
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    if os.name == "posix":
        os.chmod(path, 0o600)


def test_secret_references_are_redacted_and_not_inlined(
    api_client, config_file, secrets_file, monkeypatch
):
    monkeypatch.setenv("OCTOPRINT_TEST_NAME", "My Printer")
    s = api_client.application.settings
    s.set(["appearance", "name"], "${secret:OCTOPRINT_TEST_NAME}")
    s.set(["server", "onlineCheck", "host"], "${secret:check_host}")
    s.save()

    _write_secrets_file(secrets_file, {"check_host": "check.example.com"})
    s.load()

    data = _settings(api_client)
    assert data["appearance"]["name"] == PLACEHOLDER
    assert data["server"]["onlineCheck"]["host"] == PLACEHOLDER
    body = json.dumps(data)
    assert "My Printer" not in body
    assert "check.example.com" not in body

    # the settings dialog sends the redacted view back unchanged
    response = _post(
        api_client,
        {
            "appearance": {"name": PLACEHOLDER},
            "server": {"onlineCheck": {"host": PLACEHOLDER}},
        },
    )
    assert response.status_code == 200, response.get_json()

    written = config_file.read_text(encoding="utf-8")
    assert "${secret:OCTOPRINT_TEST_NAME}" in written
    assert "${secret:check_host}" in written
    assert "My Printer" not in written
    assert "check.example.com" not in written

    payload = response.get_json()
    assert payload["appearance"]["name"] == PLACEHOLDER
    assert payload["server"]["onlineCheck"]["host"] == PLACEHOLDER


def test_plugin_secret_reference_is_redacted_and_kept(
    api_client, config_file, secrets_file, fake_settings_plugin
):
    s = api_client.application.settings
    s.set(
        ["plugins", fake_settings_plugin._identifier, "nested", "label"],
        "${secret:plugin_label}",
    )
    s.save()

    _write_secrets_file(secrets_file, {"plugin_label": "plugin-2b7c"})
    s.load()

    data = _settings(api_client)
    plugin_settings = data["plugins"][fake_settings_plugin._identifier]
    assert plugin_settings["nested"]["label"] == PLACEHOLDER
    assert "plugin-2b7c" not in json.dumps(data)

    response = _post(
        api_client,
        {
            "plugins": {
                fake_settings_plugin._identifier: {"nested": {"label": PLACEHOLDER}}
            }
        },
    )
    assert response.status_code == 200, response.get_json()

    written = config_file.read_text(encoding="utf-8")
    assert "${secret:plugin_label}" in written
    assert "plugin-2b7c" not in written

    plugin_settings = _settings(api_client)["plugins"][fake_settings_plugin._identifier]
    assert plugin_settings["nested"]["label"] == PLACEHOLDER
