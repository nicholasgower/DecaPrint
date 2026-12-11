"""Version check failure responses, concurrency and restart state."""

import datetime as dt

import pytest
import requests
import responses
from _doubles import FakeSettings

import octoprint.plugins.softwareupdate as softwareupdate_module
from octoprint.plugins.softwareupdate import exceptions
from octoprint.plugins.softwareupdate.version_checks import (
    forgejo_release,
    github_release,
)

GITHUB_URL = "https://api.github.com/repos/foo/bar/releases"
FORGEJO_URL = "https://codeberg.org/api/v1/repos/foo/bar/releases"


def release(name, **overrides):
    entry = {
        "name": name,
        "tag_name": name,
        "html_url": "https://example.invalid/release",
        "published_at": "2026-01-01T00:00:00Z",
        "prerelease": False,
        "draft": False,
        "target_commitish": "main",
    }
    entry.update(overrides)
    return entry


SOURCES = [
    pytest.param(
        github_release,
        GITHUB_URL,
        {"user": "foo", "repo": "bar", "current": "1.0.0"},
        id="github",
    ),
    pytest.param(
        forgejo_release,
        FORGEJO_URL,
        {"forge": "codeberg", "user": "foo", "repo": "bar", "current": "1.0.0"},
        id="forgejo",
    ),
]


@pytest.mark.parametrize(("checker", "url", "check"), SOURCES)
@responses.activate
def test_timeout_is_a_network_error(checker, url, check):
    responses.add(responses.GET, url, body=requests.Timeout("timed out"))

    with pytest.raises(exceptions.NetworkError):
        checker.get_latest("target", check)


@pytest.mark.parametrize(("checker", "url", "check"), SOURCES)
@responses.activate
def test_empty_release_list_is_current(checker, url, check):
    responses.add(responses.GET, url, json=[])

    information, is_current = checker.get_latest("target", check)

    assert is_current is True
    assert information["remote"] == {
        "name": "-",
        "value": None,
        "release_notes": None,
    }


@pytest.mark.parametrize(("checker", "url", "check"), SOURCES)
@responses.activate
def test_malformed_json_is_not_silenced(checker, url, check):
    responses.add(responses.GET, url, body="<html>not json</html>")

    with pytest.raises(ValueError):
        checker.get_latest("target", check)


@pytest.mark.parametrize(("checker", "url", "check"), SOURCES)
@responses.activate
def test_releases_without_required_fields_are_ignored(checker, url, check):
    responses.add(
        responses.GET,
        url,
        json=[{"name": "incomplete"}, release("2.0.0")],
    )

    information, is_current = checker.get_latest("target", check)

    assert information["remote"]["value"] == "2.0.0"
    assert is_current is False


@pytest.mark.parametrize(("checker", "url", "check"), SOURCES)
def test_http_error_is_an_api_error(checker, url, check):
    with responses.RequestsMock() as mocked:
        mocked.add(responses.GET, url, status=404, json={"message": "Not Found"})
        with pytest.raises(exceptions.ApiCheckError):
            checker.get_latest("target", check)


def test_concurrent_check_reuses_the_running_result(make_update_plugin):
    plugin = make_update_plugin()

    class Ready:
        def clear(self):
            pass

        def set(self):
            pass

        def wait(self, timeout=None):
            return True

    class LockedMutex:
        def acquire(self, blocking=True):
            return False

    plugin._get_versions_mutex = LockedMutex()
    plugin._get_versions_data_ready = Ready()
    plugin._get_versions_data = ({"myplugin": {"updateAvailable": False}}, False, False)
    plugin._get_configured_checks = lambda: {}

    information, available, possible = plugin.get_current_versions()

    assert information == {"myplugin": {"updateAvailable": False}}
    assert (available, possible) == (False, False)


def test_stale_update_log_does_not_keep_the_lock_after_restart(
    make_update_plugin, tmp_path
):
    first = make_update_plugin()
    first._settings.data["updatelog_cutoff"] = 30 * 24 * 60
    first._update_log = [
        {
            "datetime": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "target": "myplugin",
            "current_version": "1.0.0",
            "target_version": "2.0.0",
            "display_name": "My Plugin",
            "release_notes": "",
            "success": None,
            "text": "interrupted",
        }
    ]
    first._save_update_log()

    restarted = make_update_plugin()
    restarted._settings.data["updatelog_cutoff"] = 30 * 24 * 60
    restarted._load_update_log()

    assert restarted._update_in_progress is False
    assert restarted._update_log[-1]["text"] == "interrupted"
    with open(restarted._update_log_path, encoding="utf-8") as f:
        assert "interrupted" in f.read()


def test_environment_check_records_versions(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()

    class Pip:
        version_string = "99.0"

    monkeypatch.setattr(
        softwareupdate_module, "create_pip_caller", lambda **kwargs: Pip()
    )
    monkeypatch.setattr(
        softwareupdate_module,
        "get_python_version_string",
        lambda: "3.15.2",
    )
    monkeypatch.setattr(
        "octoprint.util.version.safe_get_package_version",
        lambda package, default=None: "99.0",
    )
    plugin._check_environment()

    assert plugin._environment_supported is True
    assert plugin._environment_versions == {
        "python": "3.15.2",
        "setuptools": "99.0",
        "pip": "99.0",
    }
    assert plugin._environment_ready.is_set() is True


def test_storage_check_reports_insufficient(make_update_plugin, monkeypatch, tmp_path):
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    plugin = make_update_plugin()
    plugin._settings.data["minimum_free_storage"] = 150
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage(0, 0, 1024))

    plugin._check_storage()

    assert plugin._storage_sufficient is False
    assert set(plugin._storage_info) == {"python", "plugins", "temp"}


def test_storage_check_ignores_unreadable_paths(make_update_plugin, monkeypatch):
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    plugin = make_update_plugin()
    calls = []

    def disk_usage(path):
        calls.append(path)
        if len(calls) == 1:
            raise OSError("gone")
        return usage(0, 0, 10 * 1024**3)

    monkeypatch.setattr("shutil.disk_usage", disk_usage)

    plugin._check_storage()

    assert len(plugin._storage_info) == 2
    assert plugin._storage_sufficient is True


def test_check_overlay_is_fetched_and_merged(make_update_plugin):
    plugin = make_update_plugin()
    plugin._settings.data.update(
        {
            "check_overlay_url": "https://example.invalid/overlay.json",
            "checks": {"myplugin": {"type": "github_release"}},
        }
    )

    with responses.RequestsMock() as mocked:
        mocked.add(
            responses.GET,
            "https://example.invalid/overlay.json",
            json={"myplugin": {"displayName": "Overlay"}},
        )
        data = plugin._get_check_overlay(plugin._settings.get(["check_overlay_url"]))

    assert data == {"myplugin": {"displayName": "Overlay"}}


def test_check_overlay_failure_is_empty(make_update_plugin):
    plugin = make_update_plugin()

    with responses.RequestsMock() as mocked:
        mocked.add(
            responses.GET,
            "https://example.invalid/overlay.json",
            body=requests.ConnectionError("down"),
        )
        assert plugin._get_check_overlay("https://example.invalid/overlay.json") == {}

    assert plugin._get_check_overlay(None) == {}


def test_a_check_can_override_the_version_cache_ttl(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    plugin._version_cache_ttl = 3600
    calls = []

    class Checker:
        def get_latest(self, target, check, online=True, credentials=None):
            calls.append(target)
            return {
                "local": {"name": "1.0.0", "value": "1.0.0"},
                "remote": {"name": "1.0.0", "value": "1.0.0"},
            }, True

    class Updater:
        @staticmethod
        def can_perform_update(target, check, online=True):
            return True

    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: Checker())
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: Updater())

    # The default TTL would cache this for an hour.
    cached = {"type": "always_current", "current": "1.0.0", "cache_ttl": 30}
    plugin._get_current_version("cachedplugin", cached, online=True)
    plugin._get_current_version("cachedplugin", cached, online=True)
    assert calls == ["cachedplugin"]

    # Zero disables reuse, which is what the nightly profile needs.
    uncached = {"type": "always_current", "current": "1.0.0", "cache_ttl": 0}
    plugin._get_current_version("uncachedplugin", uncached, online=True)
    plugin._get_current_version("uncachedplugin", uncached, online=True)
    assert calls == ["cachedplugin", "uncachedplugin", "uncachedplugin"]


def test_after_startup_reconciles_source_and_starts_a_check(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    calls = []
    monkeypatch.setattr(plugin, "_check_environment", lambda: calls.append("env"))
    monkeypatch.setattr(plugin, "_check_storage", lambda: calls.append("storage"))
    monkeypatch.setattr(plugin, "_reconcile_source", lambda: calls.append("reconcile"))
    monkeypatch.setattr(plugin, "_ensure_switch_plugin", lambda: (True, "ok"))
    monkeypatch.setattr(plugin, "get_current_versions", lambda: calls.append("versions"))
    monkeypatch.setattr(
        softwareupdate_module.sources, "installed_source", lambda: "decaprint"
    )

    plugin.on_after_startup()

    assert calls == ["env", "storage", "reconcile", "versions"]


def test_an_overlay_cannot_change_the_core_source(make_update_plugin):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {
                "check_overlay_url": "https://example.invalid/overlay.json",
                "checks": {"octoprint": {"source": "decaprint"}},
            }
        )
    )
    plugin._get_check_overlay = lambda url: {
        "octoprint": {"source": "octoprint"},
        "someplugin": {"repo": "overlay"},
    }

    fetched = plugin._get_check_overlays(force=True)

    # The fetched data may contain the core key, but it must not become a
    # settings overlay that could pin the source back to OctoPrint.
    assert fetched["octoprint"]["source"] == "octoprint"
    assert plugin.CHECK_OVERLAY_KEY not in plugin._settings.overlays
    assert plugin._get_configured_checks()["octoprint"]["source"] == "decaprint"
