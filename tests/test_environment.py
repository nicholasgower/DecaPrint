"""Tests for :mod:`octoprint.environment`."""

import pytest

from octoprint.environment import EnvironmentDetector


class StubPluginManager:
    def __init__(self, plugins):
        self.plugins = list(plugins)

    def get_implementations(self, *types, **kwargs):
        return self.plugins


class FakeEnvironmentPlugin:
    def __init__(self, identifier="fake", additional=None, fail=False):
        self._identifier = identifier
        self._additional = additional
        self._fail = fail
        self.notified = []

    def get_additional_environment(self):
        if self._fail:
            raise RuntimeError("boom")
        return self._additional

    def on_environment_detected(self, environment):
        if self._fail:
            raise RuntimeError("boom")
        self.notified.append(environment)


def make_detector(*plugins):
    return EnvironmentDetector(StubPluginManager(plugins))


def test_detection_contains_expected_keys():
    detector = make_detector()

    environment = detector.run_detection(notify_plugins=False)

    assert set(environment) == {"os", "python", "hardware"}
    assert set(environment["os"]) == {"id", "platform", "bits"}
    assert environment["os"]["bits"] in (32, 64)
    assert "version" in environment["python"]
    assert "pip" in environment["python"]
    assert set(environment["hardware"]) == {"cores", "freq", "ram"}


def test_environment_is_cached(monkeypatch):
    detector = make_detector()
    calls = []
    monkeypatch.setattr(
        detector, "_detect_os", lambda: calls.append(1) or {"id": "linux"}
    )

    first = detector.environment
    second = detector.environment

    assert calls == [1]
    assert first == second


def test_environment_is_a_deep_copy(monkeypatch):
    detector = make_detector()
    monkeypatch.setattr(detector, "_detect_os", lambda: {"id": "linux"})
    environment = detector.environment

    environment["os"]["id"] = "changed"

    assert detector.environment["os"]["id"] == "linux"


def test_plugin_data_is_included():
    plugin = FakeEnvironmentPlugin("fancy", {"gpu": "yes"})
    detector = make_detector(plugin)

    environment = detector.run_detection(notify_plugins=False)

    assert environment["plugins"] == {"fancy": {"gpu": "yes"}}


@pytest.mark.parametrize("additional", [None, {}, "not-a-dict", [], 0])
def test_invalid_plugin_data_is_ignored(additional):
    plugin = FakeEnvironmentPlugin("fancy", additional)
    detector = make_detector(plugin)

    environment = detector.run_detection(notify_plugins=False)

    assert "plugins" not in environment


def test_failing_plugin_is_ignored(caplog):
    good = FakeEnvironmentPlugin("good", {"a": 1})
    bad = FakeEnvironmentPlugin("bad", {"b": 2}, fail=True)
    detector = make_detector(good, bad)

    environment = detector.run_detection(notify_plugins=False)

    assert environment["plugins"] == {"good": {"a": 1}}
    assert "bad" in caplog.text


def test_detection_error_results_in_empty_environment(monkeypatch):
    detector = make_detector()
    monkeypatch.setattr(
        detector, "_detect_os", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    )

    assert detector.run_detection(notify_plugins=False) == {}


def test_plugins_are_notified():
    plugin = FakeEnvironmentPlugin("fancy", {"gpu": "yes"})
    detector = make_detector(plugin)

    environment = detector.run_detection()

    assert plugin.notified == [environment]
    assert plugin.notified[0] is not environment


def test_notify_plugins_runs_detection_if_needed():
    plugin = FakeEnvironmentPlugin("fancy", {"gpu": "yes"})
    detector = make_detector(plugin)

    detector.notify_plugins()

    assert detector.environment["plugins"] == {"fancy": {"gpu": "yes"}}
    assert len(plugin.notified) == 1


def test_failing_notification_is_ignored():
    plugin = FakeEnvironmentPlugin("fancy", {"gpu": "yes"}, fail=True)
    detector = make_detector(plugin)

    detector.notify_plugins()

    assert plugin.notified == []


def test_format_reports_python_and_os(monkeypatch):
    detector = make_detector()
    monkeypatch.setattr(
        detector, "_detect_os", lambda: {"id": "linux", "platform": "Linux", "bits": 64}
    )

    formatted = detector._format()

    assert formatted.startswith("Detected environment is Python ")
    assert "under Linux (Linux)" in formatted
    assert "|" in formatted
