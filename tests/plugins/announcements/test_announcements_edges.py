"""Edge cases for the Announcements plugin.

Covers feed fetch failures, malformed feeds, cache expiry and corruption,
settings migration, channel configuration handling and the HTTP channel/ETag
endpoints. All network access is mocked.
"""

import calendar
import os
import time
from types import SimpleNamespace
from unittest import mock

import feedparser
import flask
import pytest
import requests

from octoprint.access.permissions import Permissions
from octoprint.events import Events
from octoprint.plugin import PluginSettings
from octoprint.plugins import announcements as announcements_module
from octoprint.plugins.announcements import AnnouncementPlugin
from octoprint.util import serialize


class FakePermission:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


class FakeThread:
    instances = []

    def __init__(self, target=None, kwargs=None, daemon=None, args=()):
        self.target = target
        self.kwargs = kwargs or {}
        self.args = args
        self.daemon = daemon
        self.started = False
        FakeThread.instances.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def plugin(tmp_path, settings_manager):
    instance = AnnouncementPlugin()
    instance._identifier = "announcements"
    instance._basefolder = os.path.dirname(announcements_module.__file__)
    instance._settings = PluginSettings(
        settings_manager, "announcements", defaults=instance.get_settings_defaults()
    )
    instance._data_folder = str(tmp_path / "data")
    instance._logger = mock.MagicMock()
    instance._connectivity_checker = mock.MagicMock()
    return instance


@pytest.fixture
def app(plugin, monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ANNOUNCEMENTS_READ",
        FakePermission(True),
    )
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ANNOUNCEMENTS_MANAGE",
        FakePermission(True),
    )
    import octoprint.server

    monkeypatch.setattr(octoprint.server, "disable_login", True)
    application = flask.Flask(__name__)
    application.config["TESTING"] = True
    application.add_url_rule("/", "index", lambda: "")
    application.register_blueprint(
        plugin.get_blueprint(),
        url_prefix="/plugin/announcements",
        name_prefix="plugin",
    )
    return application


def test_settings_defaults_and_restricted_paths(plugin):
    defaults = plugin.get_settings_defaults()

    assert "_important" in defaults["channels"]
    assert defaults["enabled_channels"] == list(defaults["channels"].keys())
    assert defaults["forced_channels"] == ["_important"]
    assert defaults["ttl"] == 360
    assert plugin.get_settings_version() == 1
    restricted = plugin.get_settings_restricted_paths()["never"]
    assert ["channels"] in restricted
    assert ["enabled_channels"] in restricted
    assert ["ttl"] in restricted


def test_settings_migration_rewrites_legacy_channels(plugin):
    plugin._settings.set(
        ["channels"],
        {
            "_important": {
                "name": "Important",
                "url": "https://example.com/important.xml",
                "type": "rss",
            },
            "_blog": {
                "name": "Blog",
                "url": "https://example.com/blog.xml",
                "type": "rss",
            },
            "_news": {"name": "News", "url": "https://example.com/news.xml"},
            "_spotlight": {"name": "Spotlight", "url": "https://example.com/s.xml"},
        },
    )
    plugin._settings.set(["enabled_channels"], ["_important", "_news", "_spotlight"])

    plugin.on_settings_migrate(1, None)

    channels = plugin._settings.get(["channels"])
    enabled = plugin._settings.get(["enabled_channels"])
    assert "_news" not in channels
    assert "_spotlight" not in channels
    assert "_blog" in channels
    assert enabled == ["_important", "_blog"]


def test_settings_migration_handles_already_enabled_blog_and_current_version(plugin):
    plugin._settings.set(["channels"], {"_news": {"name": "News"}})
    plugin._settings.set(["enabled_channels"], ["_important", "_news", "_blog"])
    plugin.on_settings_migrate(1, None)
    assert plugin._settings.get(["enabled_channels"]) == ["_important", "_blog"]

    plugin._settings.set(["channels"], {"_news": {"name": "News"}})
    plugin._settings.set(["enabled_channels"], ["_news"])
    plugin.on_settings_migrate(1, 0)
    assert "_news" in plugin._settings.get(["channels"])
    assert plugin._settings.get(["enabled_channels"]) == ["_news"]


def test_cache_expiry_and_ttl_override(plugin):
    path = plugin._get_channel_cache_path("stable")
    serialize(path, {"entries": [{"title": "cached"}]})
    old = time.time() - 120
    os.utime(path, (old, old))

    assert plugin._get_channel_data_from_cache("stable", {"ttl": 1}) is None
    assert plugin._get_channel_data_from_cache("stable", {"ttl": 1000}) == {
        "entries": [{"title": "cached"}]
    }

    plugin._settings.set(["ttl"], 1)
    assert plugin._get_channel_data_from_cache("stable", {}) is None


def test_corrupt_cache_is_removed(plugin):
    path = plugin._get_channel_cache_path("stable")
    with open(path, "wb") as f:
        f.write(b"not valid cache data")

    result = plugin._get_channel_data_from_cache("stable", {"ttl": 1000})

    assert result is None
    assert not os.path.exists(path)


def test_missing_cache_returns_none(plugin):
    assert plugin._get_channel_data_from_cache("missing", {"ttl": 1000}) is None


def test_cache_path_sanitizes_channel_key(plugin):
    path = plugin._get_channel_cache_path("../../evil")
    folder = os.path.abspath(plugin.get_plugin_data_folder())
    assert os.path.commonpath([folder, os.path.abspath(path)]) == folder
    assert path.endswith(".cache")


def test_network_fetch_failure_returns_none_without_caching(plugin, monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        mock.Mock(side_effect=OSError("network down")),
    )

    result = plugin._get_channel_data_from_network(
        "stable", {"url": "https://example.com/feed.xml"}
    )

    assert result is None
    assert not os.path.exists(plugin._get_channel_cache_path("stable"))
    plugin._logger.exception.assert_called_once()


def test_network_fetch_http_error_returns_none_without_caching(plugin, monkeypatch):
    response = mock.Mock()
    response.raise_for_status.side_effect = RuntimeError("500")
    monkeypatch.setattr(requests, "get", mock.Mock(return_value=response))

    result = plugin._get_channel_data_from_network(
        "stable", {"url": "https://example.com/feed.xml"}
    )

    assert result is None
    assert not os.path.exists(plugin._get_channel_cache_path("stable"))


def test_network_fetch_malformed_feed_returns_empty_feed(plugin, monkeypatch):
    response = mock.Mock()
    response.text = "this is not xml"
    monkeypatch.setattr(requests, "get", mock.Mock(return_value=response))

    result = plugin._get_channel_data_from_network(
        "stable", {"url": "https://example.com/feed.xml"}
    )

    assert result is not None
    assert plugin._to_internal_feed(result) == []
    plugin._logger.exception.assert_called_once()
    assert "Failed to cache data for channel stable" in str(
        plugin._logger.exception.call_args
    )


def test_fetch_continues_after_one_channel_fails(plugin):
    plugin._settings.set(["enabled_channels"], ["bad", "good"])
    plugin._settings.set(["forced_channels"], [])
    plugin._get_channel_configs = mock.Mock(
        return_value={
            "bad": {"url": "https://example.com/bad.xml"},
            "good": {"url": "https://example.com/good.xml"},
        }
    )
    plugin._get_channel_data_from_cache = mock.Mock(return_value=None)
    plugin._get_channel_data_from_network = mock.Mock(
        side_effect=lambda key, config: None if key == "bad" else {"entries": []}
    )
    plugin._connectivity_checker.check_immediately.return_value = True

    result = plugin._fetch_all_channels()

    assert result == {"good": {"entries": []}}


def test_fetch_includes_forced_channels_and_passes_force(plugin):
    plugin._settings.set(["enabled_channels"], [])
    plugin._settings.set(["forced_channels"], ["forced"])
    configs = {"forced": {"url": "https://example.com/forced.xml"}}
    plugin._get_channel_configs = mock.Mock(return_value=configs)
    plugin._get_channel_data_from_cache = mock.Mock(return_value=None)
    plugin._get_channel_data_from_network = mock.Mock(return_value={"entries": []})
    plugin._connectivity_checker.check_immediately.return_value = True

    result = plugin._fetch_all_channels(force=True)

    assert result == {"forced": {"entries": []}}
    plugin._get_channel_configs.assert_called_once_with(force=True)
    plugin._get_channel_data_from_network.assert_called_once_with(
        "forced", configs["forced"]
    )


def test_channel_configs_order_sanitization_and_cache(plugin):
    plugin._settings.set(["channel_order"], ["z", "_important"])
    plugin._settings.set(
        ["channels", "z"], {"name": "Z", "url": "https://e/z"}, force=True
    )
    plugin._settings.set(["channels", "bad"], {"name": "Bad"}, force=True)
    plugin._settings.set(["channels", "nourlname"], {"url": "https://e/n"}, force=True)
    plugin._settings.set(
        ["channels", "weird key!"],
        {"name": "Weird", "url": "https://e/w"},
        force=True,
    )

    configs = plugin._get_channel_configs(force=True)

    keys = list(configs.keys())
    assert keys[0] == "z"
    assert keys[1] == "_important"
    assert "bad" not in configs
    assert "nourlname" not in configs
    assert "weird-key" in configs

    # Cached until forced or invalidated.
    plugin._settings.set(
        ["channels", "new"], {"name": "New", "url": "https://e/n"}, force=True
    )
    assert "new" not in plugin._get_channel_configs()
    assert "new" in plugin._get_channel_configs(force=True)


def test_mark_read_until_and_toggle(plugin):
    plugin._get_channel_configs(force=True)
    plugin._mark_read_until("stable", 1234)

    assert plugin._settings.get(["channels", "stable", "read_until"]) == 1234
    assert plugin._cached_channel_configs is None

    plugin._settings.set(["enabled_channels"], ["stable"])
    plugin._toggle("stable")
    assert plugin._settings.get(["enabled_channels"]) == []
    plugin._toggle("stable")
    assert plugin._settings.get(["enabled_channels"]) == ["stable"]


def test_to_internal_feed_skips_bad_entries_and_handles_updated_timestamp(plugin):
    published = time.gmtime(1000)
    updated = time.gmtime(2000)
    feed = {
        "entries": [
            {"title": "Good", "summary": "<p>ok</p>", "link": "https://e/1"},
            {
                "title": "Updated",
                "summary": "<p>ok</p>",
                "link": "https://e/2",
                "updated_parsed": updated,
            },
            {
                "title": "Published",
                "summary": "<p>ok</p>",
                "link": "https://e/3",
                "published_parsed": published,
            },
            {
                "title": "Bad",
                "summary": "<p>ok</p>",
                "link": "https://e/4",
                "published_parsed": published,
            },
        ]
    }
    feed["entries"][3].pop("title")

    result = plugin._to_internal_feed(feed)

    assert [entry["title"] for entry in result] == ["Updated", "Published"]
    assert result[0]["published"] == calendar.timegm(updated)
    assert result[1]["published"] == calendar.timegm(published)


def test_to_internal_entry_read_until_and_javascript_link(plugin):
    entry = {
        "title": "Title",
        "summary": "Summary",
        "link": "javascript:alert(1)",
        "published_parsed": time.gmtime(1000),
    }

    unread = plugin._to_internal_entry(entry, read_until=999)
    read = plugin._to_internal_entry(entry, read_until=1000)

    assert unread["read"] is False
    assert read["read"] is True
    assert "javascript" not in unread["link"].lower()
    assert "utm_source=octoprint" in unread["link"]


def test_startup_and_connectivity_events_spawn_daemon_fetch(plugin, monkeypatch):
    FakeThread.instances = []
    monkeypatch.setattr(
        announcements_module, "threading", SimpleNamespace(Thread=FakeThread)
    )
    plugin._fetch_all_channels = mock.Mock()

    plugin.on_after_startup()

    assert len(FakeThread.instances) == 1
    thread = FakeThread.instances[0]
    assert thread.started is True
    assert thread.daemon is True
    thread.target(*thread.args, **thread.kwargs)
    plugin._fetch_all_channels.assert_called_once_with()

    FakeThread.instances.clear()
    plugin._fetch_all_channels.reset_mock()
    plugin._fetch_all_channels_async(force=True)
    assert len(FakeThread.instances) == 1
    thread = FakeThread.instances[0]
    assert thread.daemon is True
    assert thread.kwargs == {"force": True}
    thread.target(*thread.args, **thread.kwargs)
    plugin._fetch_all_channels.assert_called_once_with(force=True)


def test_connectivity_event_only_refreshes_when_newly_online(plugin):
    plugin._fetch_all_channels_async = mock.Mock()

    plugin.on_event(Events.CONNECTIVITY_CHANGED, {"new": False})
    plugin.on_event(Events.CONNECTIVITY_CHANGED, {})
    plugin.on_event(Events.CONNECTIVITY_CHANGED, None)
    plugin.on_event(Events.STARTUP, {"new": True})
    plugin._fetch_all_channels_async.assert_not_called()

    plugin.on_event(Events.CONNECTIVITY_CHANGED, {"new": True})
    plugin._fetch_all_channels_async.assert_called_once_with()


def test_channel_data_response_and_etag(plugin, app):
    plugin._settings.set(["enabled_channels"], ["stable"])
    plugin._settings.set(["forced_channels"], [])
    plugin._settings.set(
        ["channels", "stable"],
        {
            "name": "Stable",
            "description": "Stable feed",
            "priority": 1,
            "url": "https://example.com/stable.xml",
            "read_until": 1,
        },
        force=True,
    )
    published = time.gmtime(1000)
    feed = {
        "entries": [
            {
                "title": "Hello <strong>world</strong>",
                "summary": "<p>Body</p>",
                "link": "https://example.com/post",
                "published_parsed": published,
            }
        ]
    }
    plugin._fetch_all_channels = mock.Mock(return_value={"stable": feed})
    plugin._get_channel_data_from_cache = mock.Mock(return_value=None)

    with app.test_client() as client:
        first = client.get("/plugin/announcements/channels")
        etag = first.headers.get("ETag")
        second = client.get(
            "/plugin/announcements/channels", headers={"If-None-Match": etag}
        )
        forced = client.get(
            "/plugin/announcements/channels?force=true",
            headers={"If-None-Match": etag},
        )

    assert first.status_code == 200
    assert etag
    channels = {c["key"]: c for c in first.get_json()["channels"]}
    stable = channels["stable"]
    assert stable["channel"] == "Stable"
    assert stable["url"] == "https://example.com/stable.xml"
    assert stable["description"] == "Stable feed"
    assert stable["priority"] == 1
    assert stable["enabled"] is True
    assert stable["forced"] is False
    assert stable["unread"] == 1
    entry = stable["data"][0]
    assert entry["title"] == "Hello <strong>world</strong>"
    assert entry["title_without_tags"] == "Hello world"
    assert entry["published"] == calendar.timegm(published)
    assert entry["read"] is False
    assert "utm_source=octoprint" in entry["link"]

    assert second.status_code == 304
    assert forced.status_code == 200
    assert plugin._fetch_all_channels.call_args == mock.call(force=True)


def test_channel_command_validation_and_permissions(plugin, app, monkeypatch):
    plugin._mark_read_until = mock.Mock()
    plugin._toggle = mock.Mock()
    with app.test_client() as client:
        response = client.post(
            "/plugin/announcements/channels/stable",
            json={"command": "read", "until": 1234},
        )
        assert response.status_code == 204
        plugin._mark_read_until.assert_called_once_with("stable", 1234)

        assert (
            client.post(
                "/plugin/announcements/channels/stable",
                json={"command": "read"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/plugin/announcements/channels/stable",
                json={"command": "bogus"},
            ).status_code
            == 400
        )

        monkeypatch.setitem(
            Permissions.permissions,
            "PLUGIN_ANNOUNCEMENTS_MANAGE",
            FakePermission(False),
        )
        assert (
            client.post(
                "/plugin/announcements/channels/stable",
                json={"command": "toggle"},
            ).status_code
            == 403
        )
        plugin._toggle.assert_not_called()

        monkeypatch.setitem(
            Permissions.permissions,
            "PLUGIN_ANNOUNCEMENTS_MANAGE",
            FakePermission(True),
        )
        assert (
            client.post(
                "/plugin/announcements/channels/stable",
                json={"command": "toggle"},
            ).status_code
            == 204
        )
        plugin._toggle.assert_called_once_with("stable")


def test_channels_command_marks_latest_entry_read(plugin, app):
    published = time.gmtime(5000)
    plugin._fetch_all_channels = mock.Mock(
        return_value={
            "stable": {
                "entries": [
                    {
                        "title": "Older",
                        "summary": "",
                        "link": "https://e/old",
                        "published_parsed": time.gmtime(1000),
                    },
                    {
                        "title": "Newer",
                        "summary": "",
                        "link": "https://e/new",
                        "published_parsed": published,
                    },
                ]
            }
        }
    )
    plugin._mark_read_until = mock.Mock()
    with app.test_client() as client:
        response = client.post("/plugin/announcements/channels", json={"command": "read"})

    assert response.status_code == 204
    plugin._mark_read_until.assert_called_once_with("stable", calendar.timegm(published))


def test_channels_command_skips_empty_and_invalid_feeds(plugin, app):
    published = time.gmtime(5000)
    plugin._fetch_all_channels = mock.Mock(
        return_value={
            "empty": {"entries": []},
            "missing": {},
            "invalid": {
                "entries": [
                    {
                        "title": "No timestamp",
                        "summary": "",
                        "link": "https://e/invalid",
                    }
                ]
            },
            "valid": {
                "entries": [
                    {
                        "title": "Newer",
                        "summary": "",
                        "link": "https://e/new",
                        "published_parsed": published,
                    }
                ]
            },
        }
    )
    plugin._mark_read_until = mock.Mock()
    with app.test_client() as client:
        response = client.post("/plugin/announcements/channels", json={"command": "read"})

    assert response.status_code == 204
    plugin._mark_read_until.assert_called_once_with("valid", calendar.timegm(published))


def test_channels_command_all_feeds_empty_is_noop(plugin, app):
    plugin._fetch_all_channels = mock.Mock(return_value={"empty": {"entries": []}})
    plugin._mark_read_until = mock.Mock()
    with app.test_client() as client:
        response = client.post("/plugin/announcements/channels", json={"command": "read"})

    assert response.status_code == 204
    plugin._mark_read_until.assert_not_called()


def test_channels_endpoints_reject_missing_read_permission(plugin, app, monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_ANNOUNCEMENTS_READ",
        FakePermission(False),
    )
    with app.test_client() as client:
        assert client.get("/plugin/announcements/channels").status_code == 403
        assert (
            client.post(
                "/plugin/announcements/channels/stable",
                json={"command": "read", "until": 1},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/plugin/announcements/channels", json={"command": "read"}
            ).status_code
            == 403
        )


def test_blueprint_flags_and_additional_permissions(plugin):
    assert plugin.is_blueprint_protected() is False
    assert plugin.is_blueprint_csrf_protected() is True
    permissions = {p["key"]: p for p in plugin.get_additional_permissions()}
    assert set(permissions) == {"READ", "MANAGE"}
    assert permissions["MANAGE"]["permissions"] == ["PLUGIN_ANNOUNCEMENTS_READ"]


def test_template_configs_and_assets(plugin):
    templates = plugin.get_template_configs()
    assert {t["type"] for t in templates} == {"settings", "navbar"}
    assets = plugin.get_assets()
    assert "js/announcements.js" in assets["js"]
    assert "css/announcements.css" in assets["css"]


def test_feed_parser_parse_used_for_valid_feed(plugin, monkeypatch):
    response = mock.Mock()
    response.text = """<?xml version="1.0"?>
    <rss version="2.0"><channel><title>T</title>
    <item><title>Entry</title><description>Body</description>
    <link>https://example.com/e</link>
    <pubDate>Sun, 06 Sep 2009 16:20:00 +0000</pubDate></item>
    </channel></rss>"""
    monkeypatch.setattr(requests, "get", mock.Mock(return_value=response))

    result = plugin._get_channel_data_from_network(
        "stable", {"url": "https://example.com/feed.xml"}
    )

    assert isinstance(result, feedparser.FeedParserDict) or hasattr(result, "entries")
    internal = plugin._to_internal_feed(result)
    assert len(internal) == 1
    assert internal[0]["title"] == "Entry"
