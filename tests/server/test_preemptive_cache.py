"""Preemptive caching: startup execution and the request data that drives it.

``Server._execute_preemptive_flask_caching`` prunes stale or non-HTTP records
and then dispatches each remaining entry through the Flask application so the
normal UI caching decorators fill their caches.  These tests replace the
worker thread with a synchronous stand-in, so the dispatch order, the plugin
eligibility checks and every failure path are observed without sleeping or
leaving a background thread behind.  The second half covers the view-side
helpers that build the request data, cache keys and suppression rules.
"""

from __future__ import annotations

import logging
import threading
import time
from types import SimpleNamespace

import pytest
from _fakes.plugins import RecordingPluginManager
from flask import Flask, g, request

import octoprint.plugin
import octoprint.server
import octoprint.settings
from octoprint.plugin import UiPlugin
from octoprint.server import views
from octoprint.server.util.flask import PreemptiveCache


class SynchronousThread:
    """Thread double that runs the worker immediately and records its metadata."""

    instances = []

    def __init__(self, group=None, target=None, name=None, args=(), kwargs=None):
        self.target = target
        self.name = name
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = None
        self.started = False
        SynchronousThread.instances.append(self)

    def start(self):
        self.started = True
        if self.target is not None:
            self.target(*self.args, **self.kwargs)


@pytest.fixture(autouse=True)
def active_settings(monkeypatch, settings_manager):
    monkeypatch.setattr(octoprint.settings, "_instance", settings_manager)
    return settings_manager


@pytest.fixture
def sync_threads(monkeypatch):
    SynchronousThread.instances = []
    monkeypatch.setattr(threading, "Thread", SynchronousThread)
    return SynchronousThread


@pytest.fixture
def cache(tmp_path):
    return PreemptiveCache(str(tmp_path / "preemptive_cache_config.yaml"))


@pytest.fixture
def server():
    instance = object.__new__(octoprint.server.Server)
    instance._plugin_manager = RecordingPluginManager()
    instance._logger = logging.getLogger("octoprint.test.preemptive")
    return instance


def _entry(
    path,
    *,
    base_url="http://example.com/",
    timestamp=None,
    count=1,
    plugin=None,
    additional_request_data=None,
):
    data = {
        "path": path,
        "base_url": base_url,
        "query_string": "l10n=en",
        "_timestamp": time.time() if timestamp is None else timestamp,
        "_count": count,
    }
    if plugin is not None:
        data["plugin"] = plugin
    if additional_request_data is not None:
        data["_additional_request_data"] = additional_request_data
    return data


def _recording_app(paths, *, failing=()):
    app = Flask("preemptive-cache-test")
    calls = []

    def make_view(path):
        def view():
            if path in failing:
                raise RuntimeError(f"dispatch failed for {path}")
            calls.append(
                {
                    "path": request.path,
                    "query_string": request.query_string.decode("utf-8"),
                    "args": dict(request.args),
                    "headers": dict(request.headers),
                    "recording_active": g.get("preemptive_recording_active"),
                    "recording_view": g.get("preemptive_recording_view"),
                }
            )
            return "ok"

        return view

    for index, path in enumerate(paths):
        app.add_url_rule(
            path,
            endpoint=f"view_{index}",
            view_func=make_view(path),
            methods=["GET"],
        )
    return app, calls


class FakeUiPlugin(UiPlugin):
    def __init__(self, enabled=True):
        super().__init__()
        self.enabled = enabled

    def get_ui_preemptive_caching_enabled(self):
        if isinstance(self.enabled, Exception):
            raise self.enabled
        return self.enabled


class RaisingPluginManager:
    def __init__(self, infos):
        self.infos = infos
        self.queries = []

    def get_plugin_info(self, identifier, require_enabled=True):
        self.queries.append((identifier, require_enabled))
        value = self.infos.get(identifier)
        if isinstance(value, Exception):
            raise value
        return value


def _plugin_info(implementation):
    return SimpleNamespace(implementation=implementation)


def test_execute_preemptive_caching_prunes_and_dispatches_recent_http_entries(
    server, cache, settings_manager, monkeypatch, sync_threads
):
    settings_manager.setInt(["server", "preemptiveCache", "until"], 7)
    now = time.time()
    old = now - 8 * 24 * 60 * 60
    cache.set_all_data(
        {
            "/": [
                _entry(
                    "/",
                    timestamp=now,
                    additional_request_data={
                        "query_string": "l10n=en&keep=1",
                        "headers": {"X-Test": "yes"},
                    },
                ),
                _entry(
                    "/old",
                    base_url="http://example.com/",
                    timestamp=old,
                ),
                _entry(
                    "/ftp",
                    base_url="ftp://example.com/",
                    timestamp=now,
                ),
                _entry("/empty", base_url="", timestamp=now),
            ]
        }
    )
    app, calls = _recording_app(["/"])
    monkeypatch.setattr(octoprint.server, "app", app)

    server._execute_preemptive_flask_caching(cache)

    remaining = cache.get_data("/")
    assert len(remaining) == 1
    assert remaining[0]["path"] == "/"
    assert len(calls) == 1
    assert calls[0]["path"] == "/"
    assert calls[0]["query_string"] == "l10n=en&keep=1"
    assert calls[0]["args"] == {"l10n": "en", "keep": "1"}
    assert calls[0]["recording_active"] is True
    assert calls[0]["recording_view"] == "_default"
    assert calls[0]["headers"]["X-Test"] == "yes"
    assert len(sync_threads.instances) == 1
    worker = sync_threads.instances[0]
    assert worker.name == "Preemptive Cache Worker"
    assert worker.daemon is True
    assert worker.started is True


def test_execute_preemptive_caching_returns_without_worker_when_cache_is_empty(
    server, cache, settings_manager, monkeypatch, sync_threads
):
    settings_manager.setInt(["server", "preemptiveCache", "until"], 1)
    cache.set_all_data(
        {
            "/": [
                _entry(
                    "/old",
                    timestamp=time.time() - 2 * 24 * 60 * 60,
                )
            ]
        }
    )
    monkeypatch.setattr(octoprint.server, "app", None)

    server._execute_preemptive_flask_caching(cache)

    assert cache.get_all_data() == {}
    assert sync_threads.instances == []


def test_execute_preemptive_caching_orders_deeper_routes_first(
    server, cache, settings_manager, monkeypatch, sync_threads
):
    cache.set_all_data(
        {
            "/a/b/": [_entry("/a/b/", count=0)],
            "/a/": [
                _entry(
                    "/a/",
                    count=2,
                    additional_request_data={"query_string": "n=low"},
                ),
                _entry(
                    "/a/",
                    count=9,
                    additional_request_data={"query_string": "n=high"},
                ),
            ],
            "/": [_entry("/", count=5)],
        }
    )
    app, calls = _recording_app(["/", "/a/", "/a/b/"])
    monkeypatch.setattr(octoprint.server, "app", app)

    server._execute_preemptive_flask_caching(cache)

    assert [(call["path"], call["query_string"]) for call in calls] == [
        ("/", "l10n=en"),
        ("/a/", "n=high"),
        ("/a/", "n=low"),
        ("/a/b/", "l10n=en"),
    ]


def test_execute_preemptive_caching_checks_plugin_eligibility_and_continues(
    server, cache, settings_manager, monkeypatch, sync_threads, caplog
):
    good = FakeUiPlugin(True)
    disabled = FakeUiPlugin(False)
    raising = FakeUiPlugin(RuntimeError("capability check exploded"))
    manager = RaisingPluginManager(
        {
            "not_ui": _plugin_info(object()),
            "disabled": _plugin_info(disabled),
            "raising": _plugin_info(raising),
            "good": _plugin_info(good),
            "missing_impl": _plugin_info(None),
            "lookup_error": RuntimeError("lookup exploded"),
        }
    )
    server._plugin_manager = manager
    cache.set_all_data(
        {
            path: [_entry(path, plugin=plugin)]
            for path, plugin in (
                ("/missing", "missing"),
                ("/not_ui", "not_ui"),
                ("/disabled", "disabled"),
                ("/raising", "raising"),
                ("/missing_impl", "missing_impl"),
                ("/lookup_error", "lookup_error"),
                ("/good", "good"),
            )
        }
    )
    app, calls = _recording_app(
        [
            "/missing",
            "/not_ui",
            "/disabled",
            "/raising",
            "/missing_impl",
            "/lookup_error",
            "/good",
        ]
    )
    monkeypatch.setattr(octoprint.server, "app", app)

    with caplog.at_level(logging.INFO, logger="octoprint.server"):
        server._execute_preemptive_flask_caching(cache)

    assert len(calls) == 1
    assert calls[0]["path"] == "/good"
    assert calls[0]["recording_active"] is True
    assert calls[0]["recording_view"] == "good"
    assert set(manager.queries) == {
        ("missing", True),
        ("not_ui", True),
        ("disabled", True),
        ("raising", True),
        ("missing_impl", True),
        ("lookup_error", True),
        ("good", True),
    }
    assert "plugin missing but it is not installed or enabled" in caplog.text
    assert "plugin not_ui but it is not a UiPlugin" in caplog.text
    assert "plugin disabled but it has disabled preemptive caching" in caplog.text
    assert "plugin missing_impl but it is not a UiPlugin" in caplog.text
    assert caplog.text.count("has preemptive caching enabled, skipping entry") == 2
    assert (
        "Error while trying to check if plugin raising has preemptive caching enabled, "
        "skipping entry" in caplog.text
    )
    assert (
        "Error while trying to check if plugin lookup_error has preemptive caching "
        "enabled, skipping entry" in caplog.text
    )
    assert "plugin {}" not in caplog.text
    assert "capability check exploded" in caplog.text
    assert "lookup exploded" in caplog.text
    assert "Preemptively caching /good (ui good)" in caplog.text


def test_execute_preemptive_caching_continues_after_dispatch_failure(
    server, cache, settings_manager, monkeypatch, sync_threads, caplog
):
    cache.set_all_data(
        {
            "/fail": [_entry("/fail")],
            "/ok": [_entry("/ok")],
        }
    )
    app, calls = _recording_app(["/fail", "/ok"], failing={"/fail"})
    monkeypatch.setattr(octoprint.server, "app", app)

    with caplog.at_level(logging.ERROR, logger="octoprint.server"):
        server._execute_preemptive_flask_caching(cache)

    assert [call["path"] for call in calls] == ["/ok"]
    assert "Error while trying to preemptively cache /fail" in caplog.text
    assert "dispatch failed for /fail" in caplog.text


# ~~ view-side data collection


@pytest.fixture
def flask_app():
    return Flask("preemptive-helper-test")


def test_preemptive_data_collects_default_and_plugin_fields(flask_app, caplog):
    with flask_app.test_request_context(
        "/plugin/path?x=1", base_url="https://example.com/"
    ):
        g.locale = "de"

        default = views._preemptive_data("_default")
        assert default == {
            "path": "/plugin/path",
            "base_url": "https://example.com/",
            "query_string": "l10n=de",
        }

        plugin = views._preemptive_data(
            "my_plugin",
            path="/other",
            base_url="http://host/",
            data=lambda: {
                "query_string": "foo=bar",
                "extra": "value",
            },
            additional_request_data=lambda: {"query_string": "l10n=de&foo=bar&baz=qux"},
        )
        assert plugin == {
            "path": "/other",
            "base_url": "http://host/",
            "query_string": "l10n=de&foo=bar",
            "plugin": "my_plugin",
            "extra": "value",
            "_additional_request_data": {"query_string": "l10n=de&foo=bar&baz=qux"},
        }

        def failing_data():
            raise RuntimeError("data exploded")

        def failing_additional():
            raise RuntimeError("additional exploded")

        with caplog.at_level(logging.ERROR, logger="octoprint.server.views"):
            broken = views._preemptive_data(
                "broken",
                path="/broken",
                base_url="http://host/",
                data=failing_data,
                additional_request_data=failing_additional,
            )
        assert broken == {
            "path": "/broken",
            "base_url": "http://host/",
            "query_string": "l10n=de",
            "plugin": "broken",
        }
        assert "Error collecting data for preemptive cache from plugin broken" in (
            caplog.text
        )
        assert (
            "Error retrieving additional data for preemptive cache from plugin broken"
            in (caplog.text)
        )


def test_preemptive_unless_checks_settings_exceptions_scheme_and_callbacks(
    flask_app, settings_manager
):
    settings_manager.setBoolean(["devel", "cache", "preemptive"], True)
    settings_manager.set(["server", "preemptiveCache", "exceptions"], [])

    with flask_app.test_request_context("/", base_url="http://example.com/"):
        assert views._preemptive_unless() is False
        assert views._preemptive_unless(base_url="https://example.com/") is False
        assert views._preemptive_unless(base_url="ftp://example.com/") is True

        assert (
            views._preemptive_unless(
                additional_unless=lambda: True, base_url="http://example.com/"
            )
            is True
        )
        assert (
            views._preemptive_unless(
                additional_unless=lambda: False, base_url="http://example.com/"
            )
            is False
        )

        g.preemptive_recording_active = True
        assert views._preemptive_unless(base_url="http://example.com/") is True
        g.preemptive_recording_active = False

    settings_manager.set(
        ["server", "preemptiveCache", "exceptions"], ["http://example.com/"]
    )
    with flask_app.test_request_context("/", base_url="http://example.com/"):
        assert views._preemptive_unless() is True

    settings_manager.set(["server", "preemptiveCache", "exceptions"], [])
    settings_manager.setBoolean(["devel", "cache", "preemptive"], False)
    with flask_app.test_request_context("/", base_url="http://example.com/"):
        assert views._preemptive_unless() is True


def test_cache_key_includes_scope_url_locale_and_additional_data(flask_app, caplog):
    with flask_app.test_request_context("/some?x=1", base_url="https://example.com/"):
        g.locale = "de"
        assert views._cache_key("_default") == "ui:_default:https://example.com/some:de"
        assert (
            views._cache_key("plugin_ui", url="http://host/ui/", locale="en")
            == "ui:plugin_ui:http://host/ui/:en"
        )
        assert (
            views._cache_key(
                "plugin_ui",
                url="http://host/ui/",
                locale="en",
                additional_key_data=lambda: ["alice", "desktop"],
            )
            == "ui:plugin_ui:http://host/ui/:en:alice:desktop"
        )
        assert (
            views._cache_key(
                "plugin_ui",
                url="http://host/ui/",
                locale="en",
                additional_key_data=lambda: "single",
            )
            == "ui:plugin_ui:http://host/ui/:en:single"
        )
        assert (
            views._cache_key(
                "plugin_ui",
                url="http://host/ui/",
                locale="en",
                additional_key_data=lambda: None,
            )
            == "ui:plugin_ui:http://host/ui/:en"
        )

        def failing_key_data():
            raise RuntimeError("key data exploded")

        with caplog.at_level(logging.ERROR, logger="octoprint.server.views"):
            fallback = views._cache_key(
                "plugin_ui",
                url="http://host/ui/",
                locale="en",
                additional_key_data=failing_key_data,
            )
        assert fallback == "ui:plugin_ui:http://host/ui/:en"
        assert (
            "Error while trying to retrieve additional cache key parts for ui plugin_ui"
            in caplog.text
        )
