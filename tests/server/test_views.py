"""The HTML side of the server: routes, permissions, sessions and rendering.

Everything here runs against a real :class:`octoprint.server.Server` on
``127.0.0.1`` (see ``tests/_fakes/views.py``), because the template registry,
the session cookie and the flask-login identity are process wide and a Flask
test client is not enough. The tables below are the contract:

* every non-API rule in the Flask URL map has exactly one entry, so a new view
  cannot quietly avoid this module, and
* each entry records the status an anonymous, an under-privileged and a
  privileged client must get.

The under-privileged account holds only ``STATUS``; the index view wants
``STATUS`` and ``SETTINGS_READ``, the recovery view ``ADMIN``. A refusal on the
HTML side is a redirect to ``/login`` - not the API's 401/403 - so the table
records 302 there and the refusal test also asserts that the page content did
not leak into the redirect body.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from _fakes.views import (
    STUB_PLUGIN_STYLESHEET,
    ViewsClient,
    ViewsHarness,
    prepare_basedir,
)

import octoprint.server
from octoprint.access.permissions import Permissions


@dataclass(frozen=True)
class Route:
    """One HTML rule: the path pattern and the expected status per audience."""

    rule: str
    anonymous: int
    underprivileged: int
    privileged: int
    permission: str | None = None
    concrete: str | None = None


#: The 14 spellings of the reverse proxy test redirect plus the page itself.
_REVERSE_PROXY_ALIASES = (
    "/reverse_proxy_test",
    "/reverse_proxy_check",
    "/reverse_proxy_check/",
    "/reverse-proxy-test",
    "/reverse-proxy-test/",
    "/reverse-proxy-check",
    "/reverse-proxy-check/",
    "/proxy_test",
    "/proxy_test/",
    "/proxy_check",
    "/proxy_check/",
    "/proxy-test",
    "/proxy-test/",
    "/proxy-check",
    "/proxy-check/",
)

ROUTES = [
    Route("/", 302, 302, 200, permission="STATUS+SETTINGS_READ"),
    Route("/login", 200, 200, 302),
    Route("/login/", 200, 200, 302),
    Route("/recovery", 302, 302, 302),
    Route("/recovery/", 302, 302, 200, permission="ADMIN"),
    Route("/rescue", 302, 302, 302),
    Route("/rescue/", 302, 302, 302),
    Route("/cached.gif", 200, 200, 200),
    Route("/robots.txt", 200, 200, 200),
    Route(
        "/i18n/<string:locale>/<string:domain>.js",
        200,
        200,
        200,
        concrete="/i18n/en/messages.js",
    ),
    Route(
        "/plugin_assets/<string:name>/<path:filename>",
        302,
        302,
        302,
        concrete=STUB_PLUGIN_STYLESHEET,
    ),
    Route(
        "/plugin/views_stub/static/<path:filename>",
        200,
        200,
        200,
        concrete="/plugin/views_stub/static/style.css",
    ),
    Route(
        "/static/<path:filename>",
        200,
        200,
        200,
        concrete="/static/robots.txt",
    ),
    Route("/reverse_proxy_test/", 200, 200, 200),
    *[Route(rule, 302, 302, 302) for rule in _REVERSE_PROXY_ALIASES],
]


# -- fixtures ---------------------------------------------------------------


def _add_underprivileged_users():
    """Create the two accounts the status table needs.

    The accounts cannot be created before the server starts (the user manager
    only exists then) and the module cannot restart it (one start per process),
    so they are added through the real access layer and re-read from
    ``users.yaml`` afterwards, the way a restart would see them.
    """
    manager = octoprint.server.userManager
    manager.add_user(
        "limited",
        "limited-password",
        True,
        permissions=[Permissions.STATUS],
        groups=[],
    )
    manager.add_user(
        "nobody",
        "nobody-password",
        True,
        permissions=[],
        groups=[],
    )
    manager._load()


@pytest.fixture(scope="module")
def views_server(tmp_path_factory):
    """The one real server this module may start."""
    basedir = prepare_basedir(tmp_path_factory.mktemp("octoprint-views"))
    harness = ViewsHarness(basedir)
    harness.start()
    try:
        _add_underprivileged_users()
        yield harness
    finally:
        harness.close()


@pytest.fixture
def client(views_server):
    """An anonymous client with its own cookie jar."""
    return ViewsClient(views_server.port)


@pytest.fixture
def limited_client(views_server):
    """A logged in client that holds only ``STATUS``."""
    client = ViewsClient(views_server.port)
    assert client.login("limited", "limited-password").status == 200
    return client


@pytest.fixture
def admin_client(views_server):
    """A logged in administrator."""
    client = ViewsClient(views_server.port)
    assert client.login("admin", "test").status == 200
    return client


# -- route table ------------------------------------------------------------


def _non_api_rules(app):
    return {
        (str(rule), method)
        for rule in app.url_map.iter_rules()
        if not str(rule).startswith("/api")
        for method in rule.methods
        if method not in ("HEAD", "OPTIONS")
    }


def test_table_covers_every_non_api_rule(views_server):
    rules = _non_api_rules(views_server.flask_app)
    table = {(route.rule, "GET") for route in ROUTES}

    assert len(ROUTES) == len(table), "duplicate table entries"
    assert not rules - table, f"routes without a table entry: {sorted(rules - table)}"
    assert not table - rules, f"table entries for missing routes: {sorted(table - rules)}"


def test_guard_detects_an_unlisted_rule():
    """A new GET rule that the table does not know about is reported."""
    from flask import Flask

    probe = Flask("views-guard-probe")
    probe.add_url_rule("/a-new-page", "a_new_page", lambda: "")

    table = {(route.rule, "GET") for route in ROUTES}

    assert _non_api_rules(probe) - table == {("/a-new-page", "GET")}


def _mismatches(client, audience):
    found = []
    for route in ROUTES:
        response = client.get(route.concrete or route.rule)
        expected = getattr(route, audience)
        if response.status != expected:
            found.append((route.rule, expected, response.status, response.location or ""))
    return found


def test_anonymous_statuses(client):
    mismatches = _mismatches(client, "anonymous")
    assert not mismatches, f"anonymous status table violated: {mismatches}"


def test_underprivileged_statuses(limited_client):
    mismatches = _mismatches(limited_client, "underprivileged")
    assert not mismatches, f"under-privileged status table violated: {mismatches}"


def test_privileged_statuses(admin_client):
    mismatches = _mismatches(admin_client, "privileged")
    assert not mismatches, f"privileged status table violated: {mismatches}"


def test_refusals_redirect_and_do_not_leak_the_page(client, limited_client):
    for refused in (client, limited_client):
        response = refused.get("/")

        assert response.status == 302
        assert response.location.startswith("/login"), response.location
        assert 'id="tabs"' not in response.text
        assert "OctoPrint" not in response.text


def test_authenticated_reverse_proxy_test_requires_admin(
    client, limited_client, admin_client
):
    for refused in (client, limited_client):
        response = refused.get("/reverse_proxy_test/?authenticated=true")

        assert response.status == 302
        assert response.location.startswith("/login"), response.location

    assert admin_client.get("/reverse_proxy_test/?authenticated=true").status == 200


# -- sessions and redirects -------------------------------------------------


def test_login_sets_a_session_and_grants_the_index(client):
    assert client.get("/").status == 302

    response = client.login()

    assert response.status == 200
    assert any(cookie.name.startswith("session") for cookie in client.cookies)
    assert client.get("/").status == 200


def test_login_redirects_to_the_index_when_already_authenticated(admin_client):
    response = admin_client.get("/login")

    assert response.status == 302
    assert response.location == "/"


def test_login_honours_a_local_redirect_target(admin_client):
    response = admin_client.get("/login?redirect=/recovery/")

    assert response.status == 302
    assert response.location == "/recovery/"


@pytest.mark.parametrize(
    "target", ["https://evil.example.com/", "//evil.example.com/", "/not-allowed"]
)
def test_login_refuses_a_non_local_redirect(client, target):
    response = client.get(f"/login?redirect={target}")

    assert response.status == 200
    assert 'var REDIRECT_URL = "/";' in response.text
    assert "evil.example.com" not in response.text


def test_logout_clears_the_session(admin_client):
    assert admin_client.get("/").status == 200

    assert admin_client.logout().status == 200

    assert admin_client.get("/").status == 302
    assert admin_client.get("/login").status == 200


def test_wrong_password_returns_the_login_form_with_an_error(client):
    response = client.login(password="definitely-not-the-password")

    # the form itself is submitted by the front end through the JSON API, so
    # the server side of "wrong password" is the 403 plus the error markup the
    # login page ships for the client to reveal
    assert response.status == 403
    form = client.get("/login")
    assert form.status == 200
    assert 'data-test-id="login-error"' in form.text
    assert "Incorrect username or password" in form.text
    assert client.get("/").status == 302


def test_login_page_lang_follows_the_locale(client):
    assert '<html lang="en">' in client.get("/login").text
    assert '<html lang="de">' in client.get("/login?l10n=de").text


def test_login_view_accepts_get_only(client):
    response = client.post_form("/login", {"user": "admin", "pass": "test"})

    assert response.status == 405


# -- rendering and errors ---------------------------------------------------


def test_index_renders_the_tab_bar_and_template_markers(admin_client):
    response = admin_client.get("/")

    assert response.status == 200
    for marker in (
        'id="tabs"',
        'id="tabs_content"',
        'id="temp"',
        'id="control"',
        'id="term"',
        'id="connection"',
        "navbar_login",
    ):
        assert marker in response.text, f"index is missing {marker}"


def test_index_reflects_the_first_run_wizard(admin_client):
    from octoprint.server import views
    from octoprint.settings import settings

    views._templates.clear()
    settings().set(["server", "firstRun"], True)
    try:
        response = admin_client.get("/")
    finally:
        settings().set(["server", "firstRun"], False)
        views._templates.clear()

    assert response.status == 200
    assert "wizard_firstrun_start" in response.text
    assert "wizard_firstrun_end" in response.text


def test_known_plugin_asset_redirects_and_a_missing_one_is_404(admin_client):
    response = admin_client.get(STUB_PLUGIN_STYLESHEET)

    assert response.status == 302
    assert response.location == "/plugin/views_stub/static/style.css"
    asset = admin_client.follow(response)
    assert asset.status == 200
    assert "color: red" in asset.text

    missing = admin_client.get("/plugin_assets/views_stub/missing.css")
    assert missing.status == 302
    assert admin_client.follow(missing).status == 404


def test_missing_plugin_asset_is_404(admin_client):
    response = admin_client.get("/plugin_assets/ghost/style.css")

    assert response.status == 404


def test_hidden_files_are_refused(admin_client, client):
    assert admin_client.get("/downloads/timelapse/.hidden.mp4").status == 404
    assert client.get("/downloads/timelapse/.hidden.mp4").status == 403


def test_unknown_path_is_404(admin_client):
    assert admin_client.get("/no-such-page").status == 404


@pytest.mark.parametrize(
    "path",
    [
        "/?l10n=%FF%FE",
        "/?l10n=%%%",
        "/?l10n=de-DE&redirect=%00",
        "/login?permissions=%00,%FF",
        "/login?redirect=//evil.example.com/",
        "/i18n/%FF/messages.js",
        "/i18n/de/%00.js",
    ],
)
def test_malformed_input_does_not_produce_a_server_error(client, path):
    response = client.get(path)

    assert response.status < 500, (path, response.status)
    assert "Traceback (most recent call last)" not in response.text


@pytest.mark.parametrize(
    "path",
    [
        "/i18n/./messages.js",
        "/i18n/../messages.js",
        "/i18n/de/..js",
        "/i18n/de/plugin..js",
    ],
)
def test_i18n_route_rejects_path_segments(client, path):
    assert client.get(path).status == 404


@pytest.mark.parametrize(
    ("locale", "domain"),
    [
        ("de", "messages"),
        ("de_DE", "messages"),
        ("pt_BR", "plugin.my_plugin"),
    ],
)
def test_i18n_args_accept_real_values(locale, domain):
    from octoprint.server.views import _valid_i18n_args

    assert _valid_i18n_args(locale, domain)


@pytest.mark.parametrize(
    ("locale", "domain"),
    [
        (".", "messages"),
        ("..", "messages"),
        ("de", "."),
        ("de", ".."),
        ("de", ""),
        ("de", "plugin..x"),
        ("de/x", "messages"),
        (None, "messages"),
    ],
)
def test_i18n_args_reject_path_segments(locale, domain):
    from octoprint.server.views import _valid_i18n_args

    assert not _valid_i18n_args(locale, domain)


# -- caching ----------------------------------------------------------------


def test_cached_gif_is_a_gif(admin_client):
    response = admin_client.get("/cached.gif")

    assert response.status == 200
    assert response.content_type == "image/gif"
    assert response.body.startswith(b"GIF89a")


def test_i18n_javascript_is_conditional(admin_client):
    response = admin_client.get("/i18n/de/messages.js")

    assert response.status == 200
    assert response.etag
    assert response.last_modified

    conditional = admin_client.get(
        "/i18n/de/messages.js",
        headers={
            "If-None-Match": response.etag,
            "If-Modified-Since": response.last_modified,
        },
    )
    assert conditional.status == 304

    modified_since_only = admin_client.get(
        "/i18n/de/messages.js",
        headers={"If-Modified-Since": response.last_modified},
    )
    assert modified_since_only.status == 304

    etag_only = admin_client.get(
        "/i18n/de/messages.js",
        headers={"If-None-Match": response.etag},
    )
    assert etag_only.status == 304


def test_index_is_conditional(admin_client):
    response = admin_client.get("/")

    assert response.etag
    assert response.last_modified

    conditional = admin_client.get(
        "/",
        headers={
            "If-None-Match": response.etag,
            "If-Modified-Since": response.last_modified,
        },
    )
    assert conditional.status == 304
