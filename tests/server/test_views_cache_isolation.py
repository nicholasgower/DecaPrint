"""Caching, revalidation and invalidation of the HTML views.

The tests drive the real ``views.index`` and ``views.in_cache`` routes through
a small Flask application.  Rendering and the list of tracked files are
replaced by deterministic doubles so the cached response, its ETag and
Last-Modified headers, the 304 path and the cache keys can be observed without
starting the Tornado server.  The cache itself is the real
:class:`octoprint.server.util.flask.LessSimpleCache`.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from babel import Locale
from flask import Flask, g, make_response, redirect, request
from flask_babel import Babel
from werkzeug.http import http_date, parse_date

import octoprint.plugin
import octoprint.server
import octoprint.settings
from octoprint.access.permissions import Permissions
from octoprint.plugin import TemplatePlugin, UiPlugin
from octoprint.server import util, views
from octoprint.server.util.flask import PreemptiveCache


class CachePluginManager:
    """Plugin manager double for the two implementations index cares about."""

    def __init__(self, *, ui_plugins=None, template_plugins=None, hooks=None, infos=None):
        self.ui_plugins = list(ui_plugins or [])
        self.template_plugins = list(template_plugins or [])
        self.hooks = hooks or {}
        self.infos = infos or {}

    def get_implementations(self, *types, **kwargs):
        if octoprint.plugin.UiPlugin in types:
            return list(self.ui_plugins)
        if octoprint.plugin.TemplatePlugin in types:
            return list(self.template_plugins)
        return []

    def get_hooks(self, hook):
        return self.hooks.get(hook, {})

    def get_plugin_info(self, identifier, require_enabled=True):
        if identifier in self.infos:
            return self.infos[identifier]
        for plugin in self.ui_plugins:
            if plugin._identifier == identifier:
                return SimpleNamespace(
                    key=identifier,
                    name=identifier,
                    implementation=plugin,
                )
        return None


class CacheUiPlugin(UiPlugin):
    def __init__(self, identifier="cache_ui"):
        super().__init__()
        self._identifier = identifier
        self.key_data = ["alice"]
        self.render_count = 0
        self.will_handle = True
        self.response_status = 200
        self.response_headers = None
        self.etag_value = None
        self.lastmodified_value = None
        self.custom_files_value = None
        self.additional_files_value = None
        self.preemptive_data = None
        self.preemptive_enabled = True
        self.preemptive_additional_unless = False
        self.permissions = []
        self.fail_custom_files = False
        self.fail_additional_files = False
        self.fail_custom_etag = False
        self.fail_custom_lastmodified = False
        self.fail_will_handle = False
        self.fail_data = False
        self.fail_key_data = False
        self.fail_additional_unless = False
        self.will_handle_calls = 0

    def will_handle_ui(self, request):
        self.will_handle_calls += 1
        if self.fail_will_handle:
            raise RuntimeError("will_handle_ui exploded")
        return self.will_handle

    def on_ui_render(self, now, request, render_kwargs):
        self.render_count += 1
        key = self.key_data[0] if self.key_data else ""
        response = make_response(
            f"plugin-ui-{self.render_count}-{key}", self.response_status
        )
        if self.response_headers:
            response.headers.update(self.response_headers)
        return response

    def get_ui_permissions(self):
        return self.permissions

    def get_ui_additional_key_data_for_cache(self):
        if self.fail_key_data:
            raise RuntimeError("key data exploded")
        return self.key_data

    def get_ui_additional_tracked_files(self):
        if self.fail_additional_files:
            raise RuntimeError("additional files exploded")
        return self.additional_files_value

    def get_ui_custom_tracked_files(self):
        if self.fail_custom_files:
            raise RuntimeError("custom files exploded")
        return self.custom_files_value

    def get_ui_custom_etag(self):
        if self.fail_custom_etag:
            raise RuntimeError("custom etag exploded")
        return self.etag_value

    def get_ui_custom_lastmodified(self):
        if self.fail_custom_lastmodified:
            raise RuntimeError("custom lastmodified exploded")
        return self.lastmodified_value

    def get_ui_data_for_preemptive_caching(self):
        if self.fail_data:
            raise RuntimeError("preemptive data exploded")
        return self.preemptive_data

    def get_ui_additional_request_data_for_preemptive_caching(self):
        return None

    def get_ui_preemptive_caching_additional_unless(self):
        if self.fail_additional_unless:
            raise RuntimeError("additional unless exploded")
        return self.preemptive_additional_unless

    def get_ui_preemptive_caching_enabled(self):
        return self.preemptive_enabled


class DynamicTemplatePlugin(TemplatePlugin):
    def __init__(self):
        self._identifier = "dynamic"
        self._plugin_name = "Dynamic"
        self.value = "one"
        self.config_calls = 0

    def get_template_vars(self):
        return {"value": self.value}

    def get_template_configs(self):
        self.config_calls += 1
        return []


@pytest.fixture(autouse=True)
def clear_flask_cache():
    util.flask._cache.clear()
    util.flask._cache._bypassed.clear()
    try:
        yield
    finally:
        util.flask._cache.clear()
        util.flask._cache._bypassed.clear()


@pytest.fixture(autouse=True)
def active_settings(monkeypatch, settings_manager):
    monkeypatch.setattr(octoprint.settings, "_instance", settings_manager)
    settings_manager.set(["server", "firstRun"], False)
    settings_manager.setBoolean(["devel", "cache", "enabled"], True)
    settings_manager.setBoolean(["devel", "cache", "preemptive"], False)
    settings_manager.set(["server", "preemptiveCache", "exceptions"], [])
    settings_manager.setBoolean(["feature", "sdSupport"], True)
    return settings_manager


@pytest.fixture
def harness(monkeypatch, settings_manager, tmp_path):
    app = Flask("views-cache-isolation-test")
    app.secret_key = "test-secret"
    Babel(app)
    manager = CachePluginManager()
    preemptive_cache = PreemptiveCache(str(tmp_path / "preemptive_cache_config.yaml"))
    render_calls = []
    tracked = {"templates": [], "assets": [], "translations": []}
    state = {"printing": False, "online": True}
    auth = {"deny": False, "calls": []}

    monkeypatch.setattr(views, "pluginManager", manager)
    monkeypatch.setattr(octoprint.plugin, "_instance", manager)
    monkeypatch.setattr(
        views,
        "userManager",
        SimpleNamespace(has_been_customized=lambda: False),
    )
    monkeypatch.setattr(views, "LOCALES", [])
    monkeypatch.setattr(views, "preemptiveCache", preemptive_cache)
    monkeypatch.setattr(views, "_templates", {})
    monkeypatch.setattr(views, "_plugin_names", None)
    monkeypatch.setattr(views, "_plugin_vars", None)
    monkeypatch.setattr(
        octoprint.server,
        "printer",
        SimpleNamespace(is_printing=lambda: state["printing"]),
    )
    monkeypatch.setattr(
        octoprint.server,
        "connectivityChecker",
        SimpleNamespace(online=True),
    )

    def fake_render_template(template_name, **kwargs):
        render_calls.append(template_name)
        locale = str(getattr(g, "locale", "en"))
        extras = [
            f"{key}='{kwargs[key]}'"
            for key in sorted(kwargs)
            if key.startswith("plugin_")
        ]
        return (
            f"<html data-locale='{locale}' data-sd='{kwargs.get('enableSdSupport')}' "
            f"data-firstrun='{kwargs.get('firstRun')}' "
            f"data-render='{len(render_calls)}' {' '.join(extras)}>"
        )

    monkeypatch.setattr(views, "render_template", fake_render_template)
    monkeypatch.setattr(views, "_get_all_templates", lambda: list(tracked["templates"]))
    monkeypatch.setattr(views, "_get_all_assets", lambda: list(tracked["assets"]))
    monkeypatch.setattr(
        views,
        "_get_all_translationfiles",
        lambda locale, domain: list(tracked["translations"]),
    )

    def fake_require_login_with(permissions=None, user_id=None):
        auth["calls"].append((list(permissions or []), user_id))
        if auth["deny"]:
            return redirect("/login")
        return None

    monkeypatch.setattr(views, "require_login_with", fake_require_login_with)

    @app.before_request
    def set_locale():
        raw_locale = request.args.get("l10n")
        if raw_locale:
            try:
                g.locale = Locale.parse(raw_locale.replace("-", "_"))
            except Exception:
                g.locale = Locale.parse("en")
        else:
            g.locale = Locale.parse("en")

    app.add_url_rule("/", "index", views.index, methods=["GET"])
    app.add_url_rule("/cached.gif", "in_cache", views.in_cache, methods=["GET"])
    app.add_url_rule("/login", "login", lambda: "login", methods=["GET"])

    return SimpleNamespace(
        app=app,
        client=app.test_client(),
        manager=manager,
        preemptive_cache=preemptive_cache,
        render_calls=render_calls,
        tracked=tracked,
        state=state,
        auth=auth,
        settings=settings_manager,
        tmp_path=tmp_path,
    )


def _use_plugin(harness, plugin=None):
    plugin = plugin or CacheUiPlugin()
    harness.manager.ui_plugins = [plugin]
    return plugin


# ~~ the default view


def test_index_cache_serves_cached_response_and_304_for_matching_etag(harness):
    first = harness.client.get("/")
    assert first.status_code == 200
    assert "data-render='1'" in first.text
    assert first.headers["ETag"]
    assert first.headers["Last-Modified"]
    assert "no-cache" in first.headers["Cache-Control"]
    assert "must-revalidate" in first.headers["Cache-Control"]
    assert "X-From-Cache" not in first.headers
    first_etag = first.headers["ETag"]
    first_last_modified = first.headers["Last-Modified"]

    second = harness.client.get("/")
    assert second.status_code == 200
    assert second.text == first.text
    assert second.headers["X-From-Cache"] == "true"
    assert second.headers["ETag"] == first_etag
    assert len(harness.render_calls) == 1

    conditional = harness.client.get(
        "/",
        headers={
            "If-None-Match": first_etag,
            "If-Modified-Since": first_last_modified,
        },
    )
    assert conditional.status_code == 304
    assert conditional.headers["Cache-Control"] == ("private, max-age=0, must-revalidate")
    assert len(harness.render_calls) == 1

    wildcard = harness.client.get("/", headers={"If-None-Match": "*"})
    assert wildcard.status_code == 304
    assert len(harness.render_calls) == 1


def test_index_if_modified_since_alone_yields_304(harness):
    first = harness.client.get("/")
    assert first.status_code == 200
    assert first.headers["Last-Modified"]

    not_modified = harness.client.get(
        "/", headers={"If-Modified-Since": first.headers["Last-Modified"]}
    )
    assert not_modified.status_code == 304
    assert len(harness.render_calls) == 1

    stale_date = parse_date(first.headers["Last-Modified"]) - timedelta(days=1)
    stale = harness.client.get("/", headers={"If-Modified-Since": http_date(stale_date)})
    assert stale.status_code == 200
    assert stale.text == first.text
    assert stale.headers["X-From-Cache"] == "true"


def test_index_if_none_match_alone_yields_304(harness):
    first = harness.client.get("/")
    assert first.status_code == 200

    not_modified = harness.client.get(
        "/", headers={"If-None-Match": first.headers["ETag"]}
    )
    assert not_modified.status_code == 304
    assert len(harness.render_calls) == 1

    stale = harness.client.get("/", headers={"If-None-Match": '"stale-etag"'})
    assert stale.status_code == 200
    assert stale.text == first.text


def test_index_conditional_headers_matching_and_mismatching(harness):
    first = harness.client.get("/")
    assert first.status_code == 200
    stale_date = http_date(parse_date(first.headers["Last-Modified"]) - timedelta(days=1))

    both_matching = harness.client.get(
        "/",
        headers={
            "If-None-Match": first.headers["ETag"],
            "If-Modified-Since": first.headers["Last-Modified"],
        },
    )
    assert both_matching.status_code == 304

    both_mismatching = harness.client.get(
        "/",
        headers={
            "If-None-Match": '"stale-etag"',
            "If-Modified-Since": stale_date,
        },
    )
    assert both_mismatching.status_code == 200

    etag_overrides_stale_date = harness.client.get(
        "/",
        headers={
            "If-None-Match": first.headers["ETag"],
            "If-Modified-Since": stale_date,
        },
    )
    assert etag_overrides_stale_date.status_code == 304

    stale_etag_overrides_matching_date = harness.client.get(
        "/",
        headers={
            "If-None-Match": '"stale-etag"',
            "If-Modified-Since": first.headers["Last-Modified"],
        },
    )
    assert stale_etag_overrides_matching_date.status_code == 200
    assert len(harness.render_calls) == 1


def test_index_if_none_match_mismatch_takes_precedence_over_modified_since(harness):
    first = harness.client.get("/")
    assert first.status_code == 200

    stale_etag = harness.client.get(
        "/",
        headers={
            "If-None-Match": '"stale-etag"',
            "If-Modified-Since": first.headers["Last-Modified"],
        },
    )
    assert stale_etag.status_code == 200
    assert stale_etag.text == first.text
    assert stale_etag.headers["X-From-Cache"] == "true"


def test_index_cache_is_isolated_by_locale_and_host(harness):
    english = harness.client.get("/")
    assert english.status_code == 200
    assert "data-locale='en'" in english.text
    assert "data-render='1'" in english.text

    german = harness.client.get("/?l10n=de")
    assert german.status_code == 200
    assert "data-locale='de'" in german.text
    assert "data-render='2'" in german.text
    assert german.headers["ETag"] != english.headers["ETag"]

    english_again = harness.client.get("/")
    assert english_again.text == english.text
    assert english_again.headers["X-From-Cache"] == "true"

    german_again = harness.client.get("/?l10n=de")
    assert german_again.text == german.text
    assert german_again.headers["X-From-Cache"] == "true"

    other_host = harness.client.get("/", headers={"Host": "other.example"})
    assert other_host.status_code == 200
    assert "data-render='3'" in other_host.text
    assert other_host.headers["ETag"] not in (
        english.headers["ETag"],
        german.headers["ETag"],
    )
    other_host_again = harness.client.get("/", headers={"Host": "other.example"})
    assert other_host_again.headers["X-From-Cache"] == "true"
    assert other_host_again.text == other_host.text
    assert len(harness.render_calls) == 3


def test_index_cache_is_invalidated_when_a_setting_changes(harness):
    first = harness.client.get("/")
    assert first.status_code == 200
    assert "data-sd='True'" in first.text
    assert harness.client.get("/").headers["X-From-Cache"] == "true"

    harness.settings.setBoolean(["feature", "sdSupport"], False)
    changed = harness.client.get("/")
    assert changed.status_code == 200
    assert "data-sd='False'" in changed.text
    assert "data-render='2'" in changed.text
    assert changed.headers["ETag"] != first.headers["ETag"]
    assert "X-From-Cache" not in changed.headers

    cached = harness.client.get("/")
    assert cached.headers["X-From-Cache"] == "true"
    assert cached.text == changed.text
    assert len(harness.render_calls) == 2


def test_index_cache_is_invalidated_when_a_tracked_file_changes(harness):
    template = harness.tmp_path / "index.jinja2"
    template.write_text("template", encoding="utf-8")
    asset = harness.tmp_path / "style.css"
    asset.write_text("body {}", encoding="utf-8")
    base_time = 1_700_000_000
    os.utime(template, (base_time, base_time))
    os.utime(asset, (base_time, base_time))
    harness.tracked["templates"] = [str(template)]
    harness.tracked["assets"] = [str(asset)]

    first = harness.client.get("/")
    assert first.status_code == 200
    assert "data-render='1'" in first.text
    assert harness.client.get("/").headers["X-From-Cache"] == "true"

    os.utime(asset, (base_time + 60, base_time + 60))
    changed = harness.client.get("/")
    assert changed.status_code == 200
    assert "data-render='2'" in changed.text
    assert "X-From-Cache" not in changed.headers
    assert changed.headers["ETag"] != first.headers["ETag"]
    assert changed.headers["Last-Modified"] != first.headers["Last-Modified"]

    old_etag = harness.client.get("/", headers={"If-None-Match": first.headers["ETag"]})
    assert old_etag.status_code == 200
    assert old_etag.headers["ETag"] == changed.headers["ETag"]
    assert old_etag.headers["X-From-Cache"] == "true"
    assert "data-render='2'" in old_etag.text

    added = harness.tmp_path / "extra.css"
    added.write_text("body { color: red; }", encoding="utf-8")
    os.utime(added, (base_time + 120, base_time + 120))
    harness.tracked["assets"].append(str(added))
    added_response = harness.client.get("/")
    assert added_response.status_code == 200
    assert "data-render='3'" in added_response.text
    assert added_response.headers["ETag"] != changed.headers["ETag"]

    invalidated = harness.client.get(
        "/", headers={"If-None-Match": changed.headers["ETag"]}
    )
    assert invalidated.status_code == 200
    assert invalidated.headers["ETag"] == added_response.headers["ETag"]
    assert "data-render='3'" in invalidated.text


def test_index_cache_is_invalidated_after_plugin_template_var_refresh(harness):
    template_plugin = DynamicTemplatePlugin()
    harness.manager.template_plugins = [template_plugin]

    first = harness.client.get("/")
    assert first.status_code == 200
    assert "plugin_dynamic_value='one'" in first.text
    assert "data-render='1'" in first.text
    assert harness.client.get("/").headers["X-From-Cache"] == "true"

    template_plugin.value = "two"
    # Without a refresh the cached template data and response stay in place.
    still_cached = harness.client.get("/")
    assert still_cached.headers["X-From-Cache"] == "true"
    assert "plugin_dynamic_value='one'" in still_cached.text

    refreshed = harness.client.get("/?_refresh=true")
    assert refreshed.status_code == 200
    assert "plugin_dynamic_value='two'" in refreshed.text
    assert "data-render='2'" in refreshed.text
    assert refreshed.headers["ETag"] != first.headers["ETag"]
    assert "X-From-Cache" not in refreshed.headers

    cached = harness.client.get("/")
    assert cached.headers["X-From-Cache"] == "true"
    assert "plugin_dynamic_value='two'" in cached.text
    assert len(harness.render_calls) == 2


def test_index_cache_refresh_respects_client_headers_and_printing(harness, caplog):
    first = harness.client.get("/")
    assert "data-render='1'" in first.text
    assert harness.client.get("/").headers["X-From-Cache"] == "true"

    refreshed = harness.client.get("/?_refresh=true")
    assert refreshed.status_code == 200
    assert "data-render='2'" in refreshed.text
    assert "X-From-Cache" not in refreshed.headers

    client_refreshed = harness.client.get("/", headers={"Cache-Control": "no-cache"})
    assert client_refreshed.status_code == 200
    assert "data-render='3'" in client_refreshed.text
    assert "X-From-Cache" not in client_refreshed.headers

    harness.state["printing"] = True
    with caplog.at_level(logging.WARNING, logger="octoprint.server.views"):
        while_printing = harness.client.get("/", headers={"Cache-Control": "no-cache"})
    assert while_printing.status_code == 200
    assert while_printing.headers["X-From-Cache"] == "true"
    assert "data-render='3'" in while_printing.text
    assert "Client requested cache refresh via cache-control headers" in caplog.text
    assert "but we are printing" in caplog.text
    assert len(harness.render_calls) == 3


def test_index_cache_disabled_renders_every_time_and_marks_bypassed(harness):
    harness.settings.setBoolean(["devel", "cache", "enabled"], False)

    first = harness.client.get("/")
    second = harness.client.get("/")

    assert first.status_code == 200
    assert second.status_code == 200
    assert "data-render='1'" in first.text
    assert "data-render='2'" in second.text
    assert "X-From-Cache" not in second.headers
    key = views._cache_key("_default", url="http://localhost/", locale="en")
    assert util.flask.is_cache_bypassed(key) is True
    assert util.flask.is_in_cache(key) is False
    assert len(harness.render_calls) == 2


def test_index_wizard_response_uses_no_caching_headers_and_is_not_cached(harness):
    harness.settings.set(["server", "firstRun"], True)

    first = harness.client.get("/")
    second = harness.client.get("/")

    assert first.status_code == 200
    assert second.status_code == 200
    assert "data-render='1'" in first.text
    assert "data-render='2'" in second.text
    assert "X-From-Cache" not in first.headers
    assert "X-From-Cache" not in second.headers
    cache_control = second.headers["Cache-Control"]
    for directive in ("no-store", "no-cache", "must-revalidate", "max-age=0"):
        assert directive in cache_control
    assert second.headers["Pragma"] == "no-cache"
    assert second.headers["Expires"] == "-1"
    assert len(harness.render_calls) == 2


def test_fetch_template_data_caches_per_locale_and_refreshes(harness):
    template_plugin = DynamicTemplatePlugin()
    harness.manager.template_plugins = [template_plugin]

    with harness.app.test_request_context("/"):
        g.locale = Locale.parse("en")
        templates_en, names_en, vars_en = views.fetch_template_data()
        cached_en = views.fetch_template_data()
        assert cached_en[0] is templates_en
        assert cached_en[1] is names_en
        assert cached_en[2] is vars_en
        assert template_plugin.config_calls == 1

        g.locale = Locale.parse("de")
        templates_de, _, _ = views.fetch_template_data()
        assert templates_de is not templates_en
        assert set(views._templates) == {"en", "de"}
        assert template_plugin.config_calls == 2

        template_plugin.value = "refreshed"
        g.locale = Locale.parse("en")
        templates_refreshed, _, vars_refreshed = views.fetch_template_data(refresh=True)
        assert templates_refreshed is not templates_en
        assert vars_refreshed["plugin_dynamic_value"] == "refreshed"
        assert views._templates["de"] is templates_de
        assert template_plugin.config_calls == 3


# ~~ plugin views


def test_plugin_view_cache_isolated_by_key_data_and_permission_gate(harness):
    plugin = _use_plugin(harness)
    plugin.permissions = [Permissions.ADMIN]

    first = harness.client.get("/")
    assert first.status_code == 200
    assert first.text == "plugin-ui-1-alice"
    assert first.headers["ETag"]
    assert first.headers["Last-Modified"]
    assert harness.auth["calls"][-1] == ([Permissions.ADMIN], None)

    cached = harness.client.get("/")
    assert cached.headers["X-From-Cache"] == "true"
    assert cached.text == "plugin-ui-1-alice"
    assert plugin.render_count == 1

    plugin.key_data = ["bob"]
    bob = harness.client.get("/")
    assert bob.status_code == 200
    assert bob.text == "plugin-ui-2-bob"
    assert "X-From-Cache" not in bob.headers
    assert bob.headers["ETag"] != first.headers["ETag"]

    bob_cached = harness.client.get("/")
    assert bob_cached.headers["X-From-Cache"] == "true"
    assert bob_cached.text == "plugin-ui-2-bob"

    plugin.key_data = ["alice"]
    alice_cached = harness.client.get("/")
    assert alice_cached.headers["X-From-Cache"] == "true"
    assert alice_cached.text == "plugin-ui-1-alice"
    assert plugin.render_count == 2

    harness.auth["deny"] = True
    denied = harness.client.get("/")
    assert denied.status_code == 302
    assert denied.headers["Location"] == "/login"
    assert "plugin-ui" not in denied.text
    assert "X-From-Cache" not in denied.headers
    assert plugin.render_count == 2
    assert harness.auth["calls"][-2][0] == [Permissions.ADMIN]
    assert harness.auth["calls"][-1][0] == [
        Permissions.STATUS,
        Permissions.SETTINGS_READ,
    ]

    harness.auth["deny"] = False
    allowed_again = harness.client.get("/")
    assert allowed_again.status_code == 200
    assert allowed_again.headers["X-From-Cache"] == "true"
    assert allowed_again.text == "plugin-ui-1-alice"


def test_plugin_view_ignores_failing_custom_cache_callbacks(harness, caplog):
    tracked_file = harness.tmp_path / "tracked.txt"
    tracked_file.write_text("data", encoding="utf-8")
    os.utime(tracked_file, (1_700_000_000, 1_700_000_000))
    harness.tracked["templates"] = [str(tracked_file)]

    plugin = _use_plugin(harness)
    plugin.fail_custom_files = True
    plugin.fail_additional_files = True
    plugin.fail_custom_etag = True
    plugin.fail_custom_lastmodified = True

    with caplog.at_level(logging.ERROR, logger="octoprint.server.views"):
        response = harness.client.get("/")

    assert response.status_code == 200
    assert response.text == "plugin-ui-1-alice"
    assert response.headers["ETag"]
    assert response.headers["Last-Modified"] == http_date(1_700_000_000)
    assert (
        "Error while trying to retrieve tracked files for plugin cache_ui" in caplog.text
    )
    assert (
        "Error while trying to retrieve additional tracked files for plugin cache_ui"
        in caplog.text
    )
    assert "Error while trying to retrieve custom ETag value for plugin cache_ui" in (
        caplog.text
    )
    assert (
        "Error while trying to retrieve custom LastModified value for plugin cache_ui"
        in caplog.text
    )


def test_plugin_view_custom_validators_invalidate_and_answer_304(harness):
    tracked_file = harness.tmp_path / "custom.txt"
    tracked_file.write_text("custom", encoding="utf-8")
    plugin = _use_plugin(harness)
    plugin.custom_files_value = [str(tracked_file)]
    plugin.etag_value = "fixed-etag"
    plugin.lastmodified_value = 1_700_000_000

    first = harness.client.get("/")
    assert first.status_code == 200
    assert first.headers["ETag"] == '"fixed-etag"'
    assert first.headers["Last-Modified"] == http_date(1_700_000_000)
    assert first.text == "plugin-ui-1-alice"

    conditional = harness.client.get("/", headers={"If-None-Match": '"fixed-etag"'})
    assert conditional.status_code == 304
    assert plugin.render_count == 1

    plugin.etag_value = "changed-etag"
    changed = harness.client.get("/")
    assert changed.status_code == 200
    assert changed.headers["ETag"] == '"changed-etag"'
    assert changed.text == "plugin-ui-2-alice"
    assert "X-From-Cache" not in changed.headers


def test_plugin_view_does_not_cache_error_or_no_store_responses(harness):
    plugin = _use_plugin(harness)
    plugin.response_status = 500

    error_one = harness.client.get("/")
    error_two = harness.client.get("/")
    assert error_one.status_code == 500
    assert error_two.status_code == 500
    assert error_one.text == "plugin-ui-1-alice"
    assert error_two.text == "plugin-ui-2-alice"
    assert "X-From-Cache" not in error_two.headers

    plugin.response_status = 200
    good = harness.client.get("/")
    assert good.status_code == 200
    assert good.text == "plugin-ui-3-alice"
    assert harness.client.get("/").headers["X-From-Cache"] == "true"

    plugin.key_data = ["no-store"]
    plugin.response_headers = {"Cache-Control": "no-store"}
    uncached_one = harness.client.get("/")
    uncached_two = harness.client.get("/")
    assert uncached_one.text == "plugin-ui-4-no-store"
    assert uncached_two.text == "plugin-ui-5-no-store"
    assert "X-From-Cache" not in uncached_two.headers
    key = views._cache_key(
        "cache_ui",
        url="http://localhost/",
        locale="en",
        additional_key_data=lambda: "no-store",
    )
    assert util.flask.is_cache_bypassed(key) is True


# ~~ preemptive cache signaling


def test_in_cache_route_signals_404_until_view_is_cached_and_honours_exceptions(
    harness, active_settings
):
    active_settings.setBoolean(["devel", "cache", "preemptive"], True)
    data = {
        "path": "/",
        "base_url": "http://localhost/",
        "query_string": "l10n=en",
    }
    harness.preemptive_cache.record(data, root="/")

    missing = harness.client.get("/cached.gif")
    assert missing.status_code == 404

    assert harness.client.get("/").status_code == 200
    cached = harness.client.get("/cached.gif")
    assert cached.status_code == 200
    assert cached.content_type == "image/gif"
    assert cached.data.startswith(b"GIF89a")

    util.flask._cache.clear()
    active_settings.set(
        ["server", "preemptiveCache", "exceptions"], ["http://localhost/"]
    )
    excepted = harness.client.get("/cached.gif")
    assert excepted.status_code == 200
    assert excepted.data.startswith(b"GIF89a")

    active_settings.set(["server", "preemptiveCache", "exceptions"], [])
    util.flask._cache.clear()
    key = views._cache_key("_default", url="http://localhost/", locale="en")
    util.flask._cache.set_bypassed(key)
    bypassed = harness.client.get("/cached.gif")
    assert bypassed.status_code == 200
    assert bypassed.data.startswith(b"GIF89a")


def test_in_cache_route_uses_plugin_key_data_and_additional_unless(
    harness, active_settings
):
    active_settings.setBoolean(["devel", "cache", "preemptive"], True)
    plugin = _use_plugin(harness)
    plugin.preemptive_data = {"custom": "value"}

    assert harness.client.get("/").status_code == 200
    hit = harness.client.get("/cached.gif")
    assert hit.status_code == 200
    assert hit.data.startswith(b"GIF89a")

    plugin.key_data = ["bob"]
    miss = harness.client.get("/cached.gif")
    assert miss.status_code == 404

    plugin.key_data = ["alice"]
    plugin.preemptive_additional_unless = True
    suppressed = harness.client.get("/cached.gif")
    assert suppressed.status_code == 200
    assert suppressed.data.startswith(b"GIF89a")


def test_in_cache_route_falls_back_when_plugin_fails(harness, caplog):
    plugin = _use_plugin(harness)
    plugin.fail_will_handle = True

    with caplog.at_level(logging.ERROR, logger="octoprint.server.views"):
        response = harness.client.get("/cached.gif")

    assert response.status_code == 200
    assert response.data.startswith(b"GIF89a")
    assert "Error while calling plugin cache_ui, skipping it" in caplog.text
    assert "will_handle_ui exploded" in caplog.text
