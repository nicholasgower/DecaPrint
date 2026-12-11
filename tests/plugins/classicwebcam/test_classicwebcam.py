"""Tests for the bundled Classic Webcam plugin."""

import base64

import pytest
import requests
import responses

import octoprint.plugins.classicwebcam as classicwebcam
from octoprint.plugins.classicwebcam import ClassicWebcamPlugin
from octoprint.schema.webcam import RatioEnum
from octoprint.webcams import WebcamNotAbleToTakeSnapshotException

SNAPSHOT_URL = "http://camera.invalid/snapshot.jpg"
STREAM_URL = "http://camera.invalid/stream"


class FakeSettings:
    def __init__(self, data=None, global_data=None):
        self.data = classicwebcam.ClassicWebcamPlugin().get_settings_defaults()
        self.data.update(data or {})
        self.global_data = global_data or {}
        self.calls = []
        self.removed = []

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def get_boolean(self, path, default=False):
        return bool(self.get(path, default))

    def get_int(self, path, default=0):
        value = self.get(path, default)
        return int(value) if value is not None else default

    def set(self, path, value):
        self.calls.append(("set", path, value))

    def set_boolean(self, path, value):
        self.calls.append(("set_boolean", path, value))

    def set_int(self, path, value):
        self.calls.append(("set_int", path, value))

    def global_get(self, path, defaults=None):
        value = self.global_data
        try:
            for key in path:
                value = value[key]
        except (KeyError, TypeError):
            return defaults
        return value

    def global_remove(self, path):
        self.removed.append(path)

    def save(self):
        self.calls.append(("save",))


@pytest.fixture
def plugin():
    instance = ClassicWebcamPlugin()
    instance._settings = FakeSettings({"stream": STREAM_URL, "snapshot": SNAPSHOT_URL})
    instance._logger = __import__("logging").getLogger("tests.classicwebcam")
    return instance


def test_settings_defaults(plugin):
    defaults = plugin.get_settings_defaults()

    assert defaults["streamRatio"] == "16:9"
    assert defaults["snapshotSslValidation"] is True
    assert defaults["snapshotAuth"] == "none"
    assert defaults["snapshotTimeout"] == 5
    assert defaults["streamWebrtcIceServers"] == ["stun:stun.l.google.com:19302"]


def test_assets_and_templates(plugin):
    assets = plugin.get_assets()
    assert "js/classicwebcam.js" in assets["js"]
    assert "less/classicwebcam.less" in assets["less"]

    templates = plugin.get_template_configs()
    assert {config["type"] for config in templates} == {"settings", "webcam", "wizard"}


def test_webcam_configuration_building(plugin):
    plugin._settings.data.update(
        {
            "flipH": True,
            "flipV": False,
            "rotate90": True,
            "streamRatio": "4:3",
            "cacheBuster": True,
            "streamTimeout": "7",
            "snapshotTimeout": "9",
            "snapshotSslValidation": False,
        }
    )

    webcams = plugin.get_webcam_configurations()

    assert len(webcams) == 1
    webcam = webcams[0]
    assert webcam.name == "classic"
    assert webcam.displayName == "Classic Webcam"
    assert webcam.flipH is True
    assert webcam.flipV is False
    assert webcam.rotate90 is True
    assert webcam.canSnapshot is True
    assert webcam.snapshotDisplay == SNAPSHOT_URL
    assert webcam.compat.stream == STREAM_URL
    assert webcam.compat.snapshot == SNAPSHOT_URL
    assert webcam.compat.streamRatio == RatioEnum.four_three
    assert webcam.compat.streamTimeout == 7
    assert webcam.compat.snapshotTimeout == 9
    assert webcam.compat.cacheBuster is True
    assert webcam.compat.snapshotSslValidation is False
    assert webcam.extras["stream"] == STREAM_URL
    assert webcam.extras["streamRatio"] == RatioEnum.four_three


def test_webcam_ratio_defaults_to_sixteen_nine(plugin):
    plugin._settings.data["streamRatio"] = "something else"

    webcam = plugin.get_webcam_configurations()[0]

    assert webcam.compat.streamRatio == RatioEnum.sixteen_nine


def test_invalid_timeouts_fall_back_to_five(plugin):
    plugin._settings.data["streamTimeout"] = "nope"
    plugin._settings.data["snapshotTimeout"] = None

    webcam = plugin.get_webcam_configurations()[0]

    assert webcam.compat.streamTimeout == 5
    assert webcam.compat.snapshotTimeout == 5


def test_can_snapshot_only_with_non_blank_url(plugin):
    assert plugin._can_snapshot() is True
    plugin._settings.data["snapshot"] = ""
    assert plugin._can_snapshot() is False
    plugin._settings.data["snapshot"] = "   "
    assert plugin._can_snapshot() is False
    plugin._settings.data["snapshot"] = None
    assert plugin._can_snapshot() is False


def test_snapshot_without_url_raises(plugin):
    plugin._settings.data["snapshot"] = ""

    with pytest.raises(WebcamNotAbleToTakeSnapshotException):
        plugin.take_webcam_snapshot(None)


@responses.activate
def test_snapshot_download(plugin):
    responses.add(responses.GET, SNAPSHOT_URL, body=b"jpeg-data", status=200)

    content = b"".join(plugin.take_webcam_snapshot(None))

    assert content == b"jpeg-data"
    assert len(responses.calls) == 1


@responses.activate
def test_snapshot_uses_basic_auth(plugin):
    plugin._settings.data.update(
        {"snapshotAuth": "basic", "snapshotUsername": "user", "snapshotPassword": "pass"}
    )
    responses.add(responses.GET, SNAPSHOT_URL, body=b"x", status=200)

    list(plugin.take_webcam_snapshot(None))

    expected = base64.b64encode(b"user:pass").decode()
    assert responses.calls[0].request.headers["Authorization"] == f"Basic {expected}"


@responses.activate
def test_snapshot_uses_bearer_token(plugin):
    plugin._settings.data.update({"snapshotAuth": "bearer", "snapshotBearerToken": "tok"})
    responses.add(responses.GET, SNAPSHOT_URL, body=b"x", status=200)

    list(plugin.take_webcam_snapshot(None))

    assert responses.calls[0].request.headers["Authorization"] == "Bearer tok"


@responses.activate
def test_snapshot_raises_on_http_error(plugin):
    responses.add(responses.GET, SNAPSHOT_URL, status=500)

    with pytest.raises(requests.HTTPError):
        list(plugin.take_webcam_snapshot(None))


def test_snapshot_request_options(plugin, monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size=1024):
            yield b"data"

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr(classicwebcam.requests, "get", fake_get)
    plugin._settings.data.update(
        {"snapshotAuth": "none", "snapshotTimeout": 11, "snapshotSslValidation": False}
    )

    list(plugin.take_webcam_snapshot(None))

    assert captured["url"] == SNAPSHOT_URL
    assert captured["stream"] is True
    assert captured["timeout"] == 11
    assert captured["verify"] is False
    assert "auth" not in captured
    assert "headers" not in captured


def test_migrates_legacy_webcam_settings(plugin):
    plugin._settings.global_data["webcam"] = {
        "flipH": True,
        "flipV": True,
        "rotate90": True,
        "stream": "http://legacy/stream",
        "streamTimeout": 8,
        "streamRatio": "4:3",
        "streamWebrtcIceServers": ["stun:legacy"],
        "snapshot": "http://legacy/snapshot",
        "cacheBuster": True,
        "snapshotTimeout": 9,
        "snapshotSslValidation": False,
    }

    plugin.on_settings_migrate(1, None)

    calls = {(kind, tuple(path)): value for kind, path, value in plugin._settings.calls}
    assert calls[("set_boolean", ("flipH",))] is True
    assert calls[("set_boolean", ("flipV",))] is True
    assert calls[("set_boolean", ("rotate90",))] is True
    assert calls[("set", ("stream",))] == "http://legacy/stream"
    assert calls[("set_int", ("streamTimeout",))] == 8
    assert calls[("set", ("streamRatio",))] == "4:3"
    assert calls[("set", ("snapshot",))] == "http://legacy/snapshot"
    assert calls[("set_boolean", ("cacheBuster",))] is True
    assert calls[("set_int", ("snapshotTimeout",))] == 9
    assert calls[("set_boolean", ("snapshotSslValidation",))] is False
    assert ["webcam", "flipH"] in plugin._settings.removed
    assert ["webcam", "snapshot"] in plugin._settings.removed


def test_migration_is_skipped_for_newer_settings(plugin):
    plugin._settings.global_data["webcam"] = {"stream": "http://legacy/stream"}

    plugin.on_settings_migrate(1, 1)

    assert plugin._settings.calls == []
    assert plugin._settings.removed == []


def test_wizard_required_logic(plugin):
    plugin._settings.global_data = {"server": {"firstRun": True}}
    plugin._settings.data.update({"stream": "", "snapshot": ""})

    assert plugin.is_wizard_required() is True

    plugin._settings.data.update({"stream": STREAM_URL, "snapshot": SNAPSHOT_URL})
    plugin._settings.global_data["webcam"] = {"ffmpegPath": None}
    assert plugin.is_wizard_required() is True

    plugin._settings.global_data["webcam"] = {"ffmpegPath": "/usr/bin/ffmpeg"}
    assert plugin.is_wizard_required() is False

    plugin._settings.global_data["server"]["firstRun"] = False
    plugin._settings.data["stream"] = ""
    assert plugin.is_wizard_required() is False


def _configure_printer_overlay(plugin):
    plugin._settings.global_data["printers"] = {
        "prusa-1": {
            "name": "Prusa",
            "plugins": {
                "classicwebcam": {
                    "stream": "http://cam2/stream",
                    "snapshot": "http://cam2/snap.jpg",
                }
            },
        }
    }


def test_per_printer_webcam_configuration(plugin):
    _configure_printer_overlay(plugin)

    webcams = {webcam.name: webcam for webcam in plugin.get_webcam_configurations()}

    assert set(webcams) == {"classic", "classic_prusa-1"}
    assert webcams["classic"].compat.stream == STREAM_URL
    assert webcams["classic_prusa-1"].displayName == "Classic Webcam (Prusa)"
    assert webcams["classic_prusa-1"].compat.stream == "http://cam2/stream"
    assert webcams["classic_prusa-1"].compat.snapshot == "http://cam2/snap.jpg"
    assert webcams["classic_prusa-1"].canSnapshot is True


@responses.activate
def test_snapshot_uses_per_printer_overlay(plugin):
    _configure_printer_overlay(plugin)
    responses.add(responses.GET, "http://cam2/snap.jpg", body=b"cam2", status=200)

    class FakeWebcam:
        name = "classic_prusa-1"

    content = b"".join(plugin.take_webcam_snapshot(FakeWebcam()))

    assert content == b"cam2"
    assert responses.calls[0].request.url == "http://cam2/snap.jpg"
