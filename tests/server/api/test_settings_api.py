"""Contract tests for the settings REST API.

The settings endpoint is the largest configuration surface of the application, so
these tests treat it as a contract rather than as a set of happy paths:

* every section of the pydantic ``Config`` model must have a read test and a
  rejected-write case, or an explicit allowlist entry with a reason (the guard at
  the end of the file fails when a section is added without one),
* a read never writes, and a rejected write leaves ``config.yaml`` byte-identical,
* two concurrent writes from different clients leave a parseable file,
* the save fires ``Events.SETTINGS_UPDATED`` with the documented payload.

The in-process fixture starts no SockJS connection and never fires
``Events.STARTUP``, so the event manager holds events back instead of dispatching
them. The broadcast test therefore asserts the queued ``SettingsUpdated`` event
and its payload; the SockJS ``event`` frame itself is not observable here.
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pytest
import yaml
from _fakes.app import ApiClient

from octoprint.events import Events
from octoprint.plugin import PluginSettings, SettingsPlugin
from octoprint.schema.config import Config

V2 = {"X-OctoPrint-Api-Version": "2.0.0"}

PRE_2_TOP_LEVEL = {
    "accessControl",
    "api",
    "appearance",
    "controls",
    "devel",
    "feature",
    "folder",
    "gcodeAnalysis",
    "scripts",
    "serial",
    "server",
    "slicing",
    "system",
    "temperature",
    "terminalFilters",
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
    assert section["sdSupport"] is True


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


def _read_webcam(client):
    section = _settings(client)["webcam"]
    assert section["webcamEnabled"] is True
    assert section["timelapseEnabled"] is True
    assert section["bitrate"] == "10000k"
    assert section["ffmpegThreads"] == 1
    assert section["webcams"] == []


# ~~ rejected writes


def _reject(client, config_path, payload, field):
    before = _config_bytes(config_path)
    response = _post(client, payload)
    assert response.status_code == 400, (response.status_code, response.get_json())
    error = _error(response)
    assert field.lower() in error.lower(), error
    assert _config_bytes(config_path) == before


def _reject_access_control(client, config_path):
    _reject(
        client,
        config_path,
        {"accessControl": {"defaultReauthenticationTimeout": "not-a-number"}},
        "defaultReauthenticationTimeout",
    )


def _reject_api(client, config_path):
    _reject(
        client,
        config_path,
        {"api": {"allowCrossOrigin": "not-a-boolean"}},
        "allowCrossOrigin",
    )


def _reject_appearance(client, config_path):
    _reject(
        client,
        config_path,
        {"appearance": {"thumbnails": {"filelistAlignment": "diagonal"}}},
        "filelistAlignment",
    )


def _reject_controls(client, config_path):
    _reject(client, config_path, {"controls": [{"bogus": "control"}]}, "controls")


def _reject_devel(client, config_path):
    _reject(
        client,
        config_path,
        {"devel": {"pluginTimings": "maybe"}},
        "pluginTimings",
    )


def _reject_events(client, config_path):
    _reject(
        client,
        config_path,
        {"system": {"events": {"enabled": "maybe", "subscriptions": []}}},
        "events",
    )


def _reject_feature(client, config_path):
    _reject(
        client,
        config_path,
        {"feature": {"temperatureGraph": "maybe"}},
        "temperatureGraph",
    )


def _reject_folder(client, config_path):
    folders = _settings(client)["folder"]
    _reject(
        client,
        config_path,
        {"folder": {"uploads": folders["timelapse"]}},
        "folder",
    )


def _reject_gcode_analysis(client, config_path):
    _reject(
        client,
        config_path,
        {"gcodeAnalysis": {"runAt": "sometimes"}},
        "runAt",
    )


def _reject_printer_connection(client, config_path):
    _reject(
        client,
        config_path,
        {"printerConnection": {"autoconnect": "maybe"}},
        "autoconnect",
    )


def _reject_printer_profiles(client, config_path):
    before = _config_bytes(config_path)
    response = client.post_json("/api/printerprofiles", {})
    assert response.status_code == 400
    assert "profile" in _error(response).lower()
    assert _config_bytes(config_path) == before


def _reject_scripts(client, config_path):
    _reject(
        client,
        config_path,
        {"scripts": {"gcode": {"afterPrintDone": 123}}},
        "afterPrintDone",
    )


def _reject_server(client, config_path):
    _reject(
        client,
        config_path,
        {"server": {"onlineCheck": {"interval": "not-a-number"}}},
        "interval",
    )


def _reject_slicing(client, config_path):
    _reject(
        client,
        config_path,
        {"slicing": {"defaultSlicer": 123}},
        "defaultSlicer",
    )


def _reject_system(client, config_path):
    _reject(
        client,
        config_path,
        {"system": {"actions": [{"bogus": True}]}},
        "actions",
    )


def _reject_temperature(client, config_path):
    _reject(
        client,
        config_path,
        {"temperature": {"sendAutomaticallyAfter": 999}},
        "sendAutomaticallyAfter",
    )


def _reject_terminal_filters(client, config_path):
    _reject(
        client,
        config_path,
        {"terminalFilters": [{"name": 1, "regex": 2}]},
        "terminalFilters",
    )


def _reject_webcam(client, config_path):
    _reject(
        client,
        config_path,
        {"webcam": {"bitrate": "not-a-bitrate"}},
        "bitrate",
    )


# ~~ the section guard


@dataclass(frozen=True)
class SectionCase:
    read: Callable[[object], None]
    reject: Callable[[object, Path], None] | None = None
    reject_xfail: str | None = None


VALIDATION_MISSING = (
    "the settings API has no schema validation; src/octoprint/server/api/settings.py "
    "either ignores the key or coerces the value and still answers 200"
)

SECTION_CASES = {
    "accessControl": SectionCase(
        _read_access_control, _reject_access_control, VALIDATION_MISSING
    ),
    "api": SectionCase(_read_api, _reject_api, VALIDATION_MISSING),
    "appearance": SectionCase(_read_appearance, _reject_appearance, VALIDATION_MISSING),
    "controls": SectionCase(_read_controls, _reject_controls, VALIDATION_MISSING),
    "devel": SectionCase(_read_devel, _reject_devel, VALIDATION_MISSING),
    "events": SectionCase(_read_events, _reject_events, VALIDATION_MISSING),
    "feature": SectionCase(_read_feature, _reject_feature, VALIDATION_MISSING),
    "folder": SectionCase(_read_folder, _reject_folder),
    "gcodeAnalysis": SectionCase(
        _read_gcode_analysis, _reject_gcode_analysis, VALIDATION_MISSING
    ),
    "plugins": SectionCase(_read_plugins),
    "printerConnection": SectionCase(
        _read_printer_connection, _reject_printer_connection, VALIDATION_MISSING
    ),
    "printerProfiles": SectionCase(_read_printer_profiles, _reject_printer_profiles),
    "scripts": SectionCase(_read_scripts, _reject_scripts, VALIDATION_MISSING),
    "server": SectionCase(_read_server, _reject_server, VALIDATION_MISSING),
    "slicing": SectionCase(_read_slicing, _reject_slicing, VALIDATION_MISSING),
    "system": SectionCase(_read_system, _reject_system, VALIDATION_MISSING),
    "temperature": SectionCase(
        _read_temperature, _reject_temperature, VALIDATION_MISSING
    ),
    "terminalFilters": SectionCase(
        _read_terminal_filters, _reject_terminal_filters, VALIDATION_MISSING
    ),
    "webcam": SectionCase(_read_webcam, _reject_webcam),
}

READ_ALLOWLIST = {
    "estimation": "no /api/settings or dedicated REST surface",
    "printerParameters": "only printer.defaultExtrusionLength is writable, no read surface",
}

REJECT_ALLOWLIST = {
    "plugins": "plugin-scoped data is opaque to the core; the plugin validates its own data",
}


def test_section_guard_covers_the_config_model():
    sections = set(Config.model_fields)

    assert set(SECTION_CASES) | set(READ_ALLOWLIST) == sections
    assert not set(SECTION_CASES) & set(READ_ALLOWLIST)
    assert set(READ_ALLOWLIST) <= sections
    assert set(REJECT_ALLOWLIST) <= set(SECTION_CASES)

    for section in sections:
        if section in READ_ALLOWLIST:
            assert READ_ALLOWLIST[section]
            continue
        case = SECTION_CASES[section]
        if section in REJECT_ALLOWLIST:
            assert case.reject is None
            assert REJECT_ALLOWLIST[section]
        else:
            assert case.reject is not None, f"{section} has no rejected-write case"


@pytest.mark.parametrize("section", sorted(SECTION_CASES))
def test_every_config_section_can_be_read(api_client, section):
    SECTION_CASES[section].read(api_client)


def _reject_params():
    params = []
    for section in sorted(SECTION_CASES):
        case = SECTION_CASES[section]
        if case.reject is None:
            continue
        marks = ()
        if case.reject_xfail:
            marks = pytest.mark.xfail(strict=True, reason=case.reject_xfail)
        params.append(pytest.param(section, marks=marks, id=section))
    return params


@pytest.mark.parametrize("section", _reject_params())
def test_every_config_section_rejects_an_invalid_write(api_client, config_file, section):
    SECTION_CASES[section].reject(api_client, config_file)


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
        "thumbnails",
    },
    "devel": {"pluginTimings"},
    "feature": {
        "temperatureGraph",
        "sdSupport",
        "keyboardControl",
        "pollWatched",
        "modelSizeDetection",
        "rememberFileFolder",
        "printStartConfirmation",
        "printCancelConfirmation",
        "uploadOverwriteConfirmation",
        "fileDeleteConfirmation",
        "g90InfluencesExtruder",
        "autoUppercaseBlacklist",
        "enableDragDropUpload",
        "notifySuppressedCommands",
    },
    "folder": {"uploads", "timelapse", "watched"},
    "gcodeAnalysis": {"runAt", "bedZ"},
    "scripts": {"gcode"},
    "server": {"commands", "diskspace", "onlineCheck", "pluginBlacklist", "allowFraming"},
    "slicing": {"defaultSlicer"},
    "system": {"actions", "events"},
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
    (["appearance", "thumbnails", "filelistScale"], 25),
    (["controls"], []),
    (["devel", "pluginTimings"], False),
    (["feature", "temperatureGraph"], True),
    (["feature", "sdSupport"], True),
    (["gcodeAnalysis", "runAt"], "idle"),
    (["gcodeAnalysis", "bedZ"], 0.0),
    (["serial", "autoconnect"], False),
    (["serial", "port"], None),
    (["server", "diskspace", "warning"], 500 * 1024 * 1024),
    (["server", "diskspace", "critical"], 200 * 1024 * 1024),
    (["server", "onlineCheck", "enabled"], False),
    (["server", "onlineCheck", "interval"], 15),
    (["server", "onlineCheck", "port"], 53),
    (["server", "allowFraming"], False),
    (["slicing", "defaultSlicer"], None),
    (["system", "actions"], []),
    (["system", "events", "enabled"], True),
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
                "diskspace": {"warning": 600000000, "critical": 300000000},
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
        {"feature": {"temperatureGraph": False, "keyboardControl": False}},
        [
            (["feature", "temperatureGraph"], False),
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


# ~~ validation


@pytest.mark.xfail(strict=True, reason=VALIDATION_MISSING)
def test_unknown_top_level_key_is_rejected(api_client, config_file):
    before = _config_bytes(config_file)
    response = _post(api_client, {"doesNotExist": {"value": 1}})

    assert response.status_code == 400
    assert "doesNotExist" in _error(response)
    assert _config_bytes(config_file) == before


@pytest.mark.xfail(strict=True, reason=VALIDATION_MISSING)
def test_unknown_nested_key_is_rejected(api_client, config_file):
    response = _post(api_client, {"server": {"doesNotExist": 1}})

    assert response.status_code == 400
    assert "doesNotExist" in _error(response)


@pytest.mark.xfail(strict=True, reason=VALIDATION_MISSING)
def test_wrong_type_is_rejected(api_client, config_file):
    response = _post(api_client, {"appearance": {"name": 42}})

    assert response.status_code == 400
    assert "name" in _error(response)


@pytest.mark.xfail(
    strict=True,
    reason="setInt clamps out-of-range values (settings/__init__.py:2386) instead of "
    "rejecting them, so temperature.sendAutomaticallyAfter=999 is stored as 30",
)
def test_out_of_range_value_is_rejected(api_client, config_file):
    response = _post(api_client, {"temperature": {"sendAutomaticallyAfter": 999}})

    assert response.status_code == 400
    assert "sendAutomaticallyAfter" in _error(response)


@pytest.mark.xfail(
    strict=True,
    reason="the temperature.profiles loop (server/api/settings.py:817) only catches "
    "ValueError; a None entry raises TypeError and the endpoint answers 500",
)
def test_none_in_temperature_profiles_is_rejected(api_client, config_file):
    response = _post(api_client, {"temperature": {"profiles": [None]}})

    assert response.status_code == 400
    assert "profiles" in _error(response)


@pytest.mark.xfail(
    strict=True,
    reason="invalid custom controls are logged and skipped (server/api/settings.py:869) "
    "but the request still answers 200",
)
def test_none_in_controls_is_rejected(api_client, config_file):
    response = _post(api_client, {"controls": [None]})

    assert response.status_code == 400
    assert "controls" in _error(response)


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


def test_rejected_write_leaves_the_file_byte_identical(api_client, config_file):
    before = _config_bytes(config_file)

    response = _post(api_client, {"webcam": {"bitrate": "not-a-bitrate"}})

    assert response.status_code == 400
    assert "bitrate" in _error(response)
    assert _config_bytes(config_file) == before
    assert isinstance(yaml.safe_load(config_file.read_text(encoding="utf-8")), dict)


@pytest.mark.xfail(
    strict=True,
    reason="a rejected multi-section write is not atomic in memory: _saveSettings "
    "applies sections as it walks the payload (server/api/settings.py:506) and only "
    "saves at the end, so api.allowCrossOrigin from the same body is visible to a "
    "subsequent GET even though config.yaml is unchanged",
)
def test_rejected_multi_section_write_does_not_partially_apply(api_client, config_file):
    before = _config_bytes(config_file)

    response = _post(
        api_client,
        {
            "api": {"allowCrossOrigin": True},
            "webcam": {"bitrate": "not-a-bitrate"},
        },
    )

    assert response.status_code == 400
    assert _config_bytes(config_file) == before
    assert _dig(_settings(api_client), ["api", "allowCrossOrigin"]) is False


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
