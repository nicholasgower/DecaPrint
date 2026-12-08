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
