__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"

import logging

import pytest
import requests
import responses

import octoprint.plugin
import octoprint.settings
import octoprint.webcams as webcams_module
from octoprint.plugins.classicwebcam import ClassicWebcamPlugin
from octoprint.schema.webcam import (
    RatioEnum,
    Webcam,
    WebcamCompatibility,
)
from octoprint.webcams import (
    ProvidedWebcam,
    WebcamNotAbleToTakeSnapshotException,
    get_default_webcam,
    get_snapshot_webcam,
    get_webcams,
    get_webcams_as_dicts,
)

SNAPSHOT_URL = "http://example.invalid/snapshot.jpg"
STREAM_URL = "http://example.invalid/stream"


class FakePluginInfo:
    def __init__(self, implementation):
        self.implementation = implementation


class FakePluginManager:
    def __init__(self, plugins=(), plugin_infos=None):
        self.plugins = list(plugins)
        self.plugin_infos = plugin_infos or {}
        self.sorting_contexts = []

    def get_implementations(self, *types, sorting_context=None):
        self.sorting_contexts.append(sorting_context)
        return self.plugins

    def get_plugin_info(self, identifier):
        return self.plugin_infos.get(identifier)


class FakeWebcamProvider:
    def __init__(self, identifier, configurations=None, error=None):
        self._identifier = identifier
        self.configurations = configurations
        self.error = error
        self.calls = 0

    def get_webcam_configurations(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.configurations


def make_webcam(name="cam", can_snapshot=True, compat=True):
    return Webcam(
        name=name,
        displayName=name.title(),
        canSnapshot=can_snapshot,
        snapshotDisplay="",
        compat=WebcamCompatibility(stream=STREAM_URL, snapshot="") if compat else None,
    )


@pytest.mark.xfail(
    reason="Webcam.snapshotDisplay and WebcamCompatibility.snapshot are annotated "
    "as str but default to None, which pydantic v2 rejects",
    strict=True,
)
def test_webcam_schema_defaults_are_usable():
    WebcamCompatibility(stream=STREAM_URL)
    Webcam(name="cam", displayName="Cam")


@pytest.fixture
def manager(monkeypatch):
    def install(plugins=(), infos=None):
        fake = FakePluginManager(plugins, plugin_infos=infos)
        monkeypatch.setattr(webcams_module, "plugin_manager", lambda: fake)
        return fake

    return install


# -- get_webcams ------------------------------------------------------------


def test_get_webcams_wraps_plugin_configurations(manager):
    implementation = object()
    plugin = FakeWebcamProvider("fakewebcam", [make_webcam("front")])
    fake = manager([plugin], {"fakewebcam": FakePluginInfo(implementation)})

    result = get_webcams(plugin_manager=fake)

    assert list(result) == ["front"]
    webcam = result["front"]
    assert isinstance(webcam, ProvidedWebcam)
    assert webcam.providerIdentifier == "fakewebcam"
    assert webcam.providerPlugin is implementation
    assert plugin.calls == 1
    assert fake.sorting_contexts == ["WebcamProviderPlugin.get_webcam_configurations"]


def test_get_webcams_skips_a_result_that_is_not_a_list(manager, caplog):
    plugin = FakeWebcamProvider("fakewebcam", make_webcam("front"))
    fake = manager([plugin], {"fakewebcam": FakePluginInfo(object())})

    with caplog.at_level(logging.WARNING):
        result = get_webcams(plugin_manager=fake)

    assert result == {}
    assert "not a list" in caplog.text


def test_get_webcams_skips_entries_that_are_not_webcams(manager, caplog):
    plugin = FakeWebcamProvider("fakewebcam", ["not a webcam", make_webcam("front")])
    fake = manager([plugin], {"fakewebcam": FakePluginInfo(object())})

    result = get_webcams(plugin_manager=fake)

    assert list(result) == ["front"]
    assert "not an instance of Webcam" in caplog.text


def test_get_webcams_skips_duplicate_names(manager, caplog):
    first = FakeWebcamProvider("first", [make_webcam("front")])
    second = FakeWebcamProvider("second", [make_webcam("front")])
    fake = manager(
        [first, second],
        {
            "first": FakePluginInfo(object()),
            "second": FakePluginInfo(object()),
        },
    )

    result = get_webcams(plugin_manager=fake)

    assert list(result) == ["front"]
    assert result["front"].providerIdentifier == "first"
    assert "already in use" in caplog.text


def test_get_webcams_survives_a_failing_provider(manager, caplog):
    plugin = FakeWebcamProvider("fakewebcam", error=RuntimeError("provider exploded"))
    fake = manager([plugin], {"fakewebcam": FakePluginInfo(object())})

    with caplog.at_level(logging.INFO):
        result = get_webcams(plugin_manager=fake)

    assert result == {}
    assert "provider exploded" in caplog.text


def test_get_webcams_returns_nothing_without_implementations():
    assert get_webcams(plugin_manager=FakePluginManager()) == {}


def test_get_webcams_as_dicts(manager):
    plugin = FakeWebcamProvider("fakewebcam", [make_webcam("front")])
    fake = manager([plugin], {"fakewebcam": FakePluginInfo(object())})

    result = get_webcams_as_dicts(plugin_manager=fake)

    assert len(result) == 1
    assert result[0]["name"] == "front"
    assert result[0]["canSnapshot"] is True
    assert result[0]["provider"] == "fakewebcam"
    assert result[0]["compat"]["stream"] == STREAM_URL


# -- ProvidedWebcam ---------------------------------------------------------


def test_provided_webcam_requires_a_known_plugin(manager):
    manager([], {})

    with pytest.raises(Exception, match="Can't find plugin unknown"):
        ProvidedWebcam(config=make_webcam(), providerIdentifier="unknown")


def test_provided_webcam_requires_an_implementation(manager):
    infos = {"fakewebcam": FakePluginInfo(None)}
    manager([], infos)

    with pytest.raises(Exception, match="does not have an implementation"):
        ProvidedWebcam(config=make_webcam(), providerIdentifier="fakewebcam")


def test_provided_webcam_rejects_a_missing_configuration(manager):
    manager([], {"fakewebcam": FakePluginInfo(object())})

    with pytest.raises(Exception, match="None config"):
        ProvidedWebcam(config=None, providerIdentifier="fakewebcam")


def test_provided_webcam_rejects_a_missing_identifier(manager):
    manager([], {"fakewebcam": FakePluginInfo(object())})

    # A None identifier fails the plugin lookup before the explicit check.
    with pytest.raises(Exception):  # noqa: B017 - the source raises bare Exception
        ProvidedWebcam(config=make_webcam(), providerIdentifier=None)


def test_snapshot_exception_message():
    error = WebcamNotAbleToTakeSnapshotException("front")

    assert error.webcam_name == "front"
    assert str(error) == "Webcam front can't take snapshots"


# -- default/snapshot webcam selection --------------------------------------


class FakeSelectionSettings:
    def __init__(self, values):
        self.values = values

    def get(self, path):
        return self.values.get(tuple(path))


@pytest.fixture
def selection(manager, monkeypatch):
    def install(plugins, infos, settings_values=None):
        fake = manager(plugins, infos)
        monkeypatch.setattr(octoprint.plugin, "plugin_manager", lambda: fake)
        settings = FakeSelectionSettings(settings_values or {})
        monkeypatch.setattr(octoprint.settings, "settings", lambda: settings)
        return fake

    return install


def test_get_default_webcam_by_setting(selection):
    selection(
        [
            FakeWebcamProvider("dam", [make_webcam("back")]),
            FakeWebcamProvider("cam", [make_webcam("front")]),
        ],
        {"cam": FakePluginInfo(object()), "dam": FakePluginInfo(object())},
        {("webcam", "defaultWebcam"): "front"},
    )

    assert get_default_webcam().config.name == "front"


def test_get_default_webcam_falls_back_to_a_compatible_webcam(selection):
    selection(
        [
            FakeWebcamProvider("legacy", [make_webcam("legacy", compat=False)]),
            FakeWebcamProvider("cam", [make_webcam("front")]),
        ],
        {"legacy": FakePluginInfo(object()), "cam": FakePluginInfo(object())},
        {("webcam", "defaultWebcam"): "does-not-exist"},
    )

    assert get_default_webcam().config.name == "front"


def test_get_default_webcam_without_webcams(selection):
    selection([], {})

    assert get_default_webcam() is None


def test_get_snapshot_webcam_by_setting(selection):
    selection(
        [
            FakeWebcamProvider("cam", [make_webcam("front")]),
            FakeWebcamProvider("snapper", [make_webcam("snapshot-cam")]),
        ],
        {"cam": FakePluginInfo(object()), "snapper": FakePluginInfo(object())},
        {("webcam", "snapshotWebcam"): "snapshot-cam"},
    )

    assert get_snapshot_webcam().config.name == "snapshot-cam"


def test_get_snapshot_webcam_falls_back_to_a_snapshot_capable_webcam(selection):
    selection(
        [
            FakeWebcamProvider("cam", [make_webcam("no-snapshot", can_snapshot=False)]),
            FakeWebcamProvider("snapper", [make_webcam("front")]),
        ],
        {"cam": FakePluginInfo(object()), "snapper": FakePluginInfo(object())},
        {("webcam", "snapshotWebcam"): "does-not-exist"},
    )

    assert get_snapshot_webcam().config.name == "front"


@pytest.mark.xfail(
    reason="get_default_webcam/get_snapshot_webcam accept settings and "
    "plugin_manager arguments but do not forward them, so the injected "
    "doubles are ignored",
    strict=True,
)
def test_get_snapshot_webcam_honours_injected_arguments(manager):
    fake = manager(
        [FakeWebcamProvider("cam", [make_webcam("front")])],
        {"cam": FakePluginInfo(object())},
    )
    settings = FakeSelectionSettings({("webcam", "snapshotWebcam"): "front"})

    assert (
        get_snapshot_webcam(settings=settings, plugin_manager=fake).config.name == "front"
    )


# -- classic webcam: configuration and snapshot download --------------------


class FakeClassicSettings:
    def __init__(self, values):
        self.values = values
        self.calls = []

    def get(self, path, merged=False):
        self.calls.append(tuple(path))
        return self.values.get(tuple(path))

    def get_int(self, path):
        return int(self.values.get(tuple(path), 0))

    def get_boolean(self, path):
        return bool(self.values.get(tuple(path), False))


def classic_settings(overrides=None):
    values = {
        ("stream",): STREAM_URL,
        ("snapshot",): SNAPSHOT_URL,
        ("streamRatio",): "4:3",
        ("streamWebrtcIceServers",): ["stun:example.invalid"],
        ("streamTimeout",): 5,
        ("snapshotTimeout",): 7,
        ("cacheBuster",): True,
        ("flipH",): False,
        ("flipV",): True,
        ("rotate90",): False,
        ("snapshotSslValidation",): True,
        ("snapshotAuth",): "none",
        ("snapshotUsername",): "",
        ("snapshotPassword",): "",
        ("snapshotBearerToken",): "",
    }
    values.update(overrides or {})
    return FakeClassicSettings(values)


def make_classic_plugin(overrides=None):
    plugin = ClassicWebcamPlugin()
    plugin._settings = classic_settings(overrides)
    plugin._logger = logging.getLogger("test.classicwebcam")
    return plugin


def test_classic_webcam_configuration():
    plugin = make_classic_plugin()

    configurations = plugin.get_webcam_configurations()

    assert len(configurations) == 1
    webcam = configurations[0]
    assert webcam.name == "classic"
    assert webcam.displayName == "Classic Webcam"
    assert webcam.canSnapshot is True
    assert webcam.flipV is True
    assert webcam.compat.stream == STREAM_URL
    assert webcam.compat.snapshot == SNAPSHOT_URL
    assert webcam.compat.streamRatio == RatioEnum.four_three
    assert webcam.compat.cacheBuster is True
    assert webcam.extras["stream"] == STREAM_URL


def test_classic_webcam_cannot_snapshot_without_an_url():
    plugin = make_classic_plugin({("snapshot",): "   "})

    configurations = plugin.get_webcam_configurations()

    assert configurations[0].canSnapshot is False


def test_classic_webcam_uses_the_widescreen_ratio_for_other_values():
    plugin = make_classic_plugin({("streamRatio",): "21:9"})

    assert (
        plugin.get_webcam_configurations()[0].compat.streamRatio == RatioEnum.sixteen_nine
    )


@responses.activate
def test_take_webcam_snapshot_downloads_the_image():
    plugin = make_classic_plugin()
    responses.add(responses.GET, SNAPSHOT_URL, body=b"jpeg-bytes")

    chunks = list(plugin.take_webcam_snapshot("classic"))

    assert b"".join(chunks) == b"jpeg-bytes"
    assert responses.calls[0].request.url == SNAPSHOT_URL


def test_take_webcam_snapshot_requests_with_the_configured_timeout_and_ssl(
    monkeypatch,
):
    plugin = make_classic_plugin(
        {
            ("snapshotTimeout",): 12,
            ("snapshotSslValidation",): False,
        }
    )
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size=1024):
            assert chunk_size == 1024
            return iter([b"data"])

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr("octoprint.plugins.classicwebcam.requests.get", fake_get)

    assert b"".join(plugin.take_webcam_snapshot("classic")) == b"data"
    assert captured["url"] == SNAPSHOT_URL
    assert captured["stream"] is True
    assert captured["timeout"] == 12
    assert captured["verify"] is False


@responses.activate
def test_take_webcam_snapshot_with_basic_auth():
    plugin = make_classic_plugin(
        {
            ("snapshotAuth",): "basic",
            ("snapshotUsername",): "user",
            ("snapshotPassword",): "secret",
        }
    )
    responses.add(responses.GET, SNAPSHOT_URL, body=b"jpeg")

    list(plugin.take_webcam_snapshot("classic"))

    assert responses.calls[0].request.headers["Authorization"].startswith("Basic ")


@responses.activate
def test_take_webcam_snapshot_with_bearer_token():
    plugin = make_classic_plugin(
        {
            ("snapshotAuth",): "bearer",
            ("snapshotBearerToken",): "token-value",
        }
    )
    responses.add(responses.GET, SNAPSHOT_URL, body=b"jpeg")

    list(plugin.take_webcam_snapshot("classic"))

    assert responses.calls[0].request.headers["Authorization"] == "Bearer token-value"


@responses.activate
def test_take_webcam_snapshot_reports_http_errors():
    plugin = make_classic_plugin()
    responses.add(responses.GET, SNAPSHOT_URL, status=404)

    with pytest.raises(requests.HTTPError):
        plugin.take_webcam_snapshot("classic")


@responses.activate
def test_take_webcam_snapshot_propagates_timeouts():
    plugin = make_classic_plugin()

    def timeout(request):
        raise requests.exceptions.Timeout("too slow")

    responses.add_callback(responses.GET, SNAPSHOT_URL, callback=timeout)

    with pytest.raises(requests.exceptions.Timeout):
        plugin.take_webcam_snapshot("classic")


def test_take_webcam_snapshot_rejects_a_webcam_without_snapshot_url():
    plugin = make_classic_plugin({("snapshot",): ""})

    with pytest.raises(WebcamNotAbleToTakeSnapshotException):
        plugin.take_webcam_snapshot("classic")
