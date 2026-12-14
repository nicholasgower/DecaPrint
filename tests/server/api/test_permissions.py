"""Permission checks for every REST API route.

The table below is the contract: for each method and rule of the ``api``
blueprint it records the permission the endpoint requires (``None`` for public
routes) and whether that permission is enforced by a decorator. Two tests keep
the table honest:

* every route of the blueprint must have exactly one entry and vice versa, so a
  new endpoint cannot silently avoid a permission check, and
* the permission recorded for a decorated route must be the permission the
  decorator actually applies.

The behaviour tests then assert the three cases the table implies: anonymous
and permission-less users are refused (401/403), a user that holds only
``STATUS`` passes exactly the ``STATUS`` routes, and an administrator is never
refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pytest

from octoprint.access.permissions import Permissions, PluginIdentityContext
from octoprint.vendor.flask_principal import IdentityContext


class _PluginManagerPermission:
    """Stand-in for the pluginmanager plugin's dynamically registered permission.

    The fake application loads no plugins, so ``PLUGIN_PLUGINMANAGER_MANAGE``
    is not registered there and the decorator for ``GET /api/plugins/timings``
    would otherwise raise ``UnknownPermission`` instead of allowing or
    refusing. Administrators (the fake app's admin account) are allowed,
    everyone else is refused, mirroring the permission's default groups.
    """

    needs = set()
    excludes = set()
    key = "PLUGIN_PLUGINMANAGER_MANAGE"

    def can(self):
        try:
            from flask_login import current_user

            return bool(
                current_user is not None
                and current_user.is_authenticated
                and current_user.has_permission(Permissions.ADMIN)
            )
        except Exception:
            return False


@pytest.fixture(autouse=True)
def _pluginmanager_permission(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions,
        "PLUGIN_PLUGINMANAGER_MANAGE",
        _PluginManagerPermission(),
    )


@dataclass(frozen=True)
class Route:
    method: str
    rule: str
    permission: str | tuple[str, ...] | None
    decorated: bool = True


ROUTES = [
    Route("GET", "/api/access/groups", "ADMIN"),
    Route("POST", "/api/access/groups", "ADMIN"),
    Route("DELETE", "/api/access/groups/<key>", "ADMIN"),
    Route("GET", "/api/access/groups/<key>", "ADMIN"),
    Route("PUT", "/api/access/groups/<key>", "ADMIN"),
    Route("GET", "/api/access/permissions", None),
    Route("GET", "/api/access/users", "ADMIN"),
    Route("POST", "/api/access/users", "ADMIN"),
    Route("DELETE", "/api/access/users/<username>", "ADMIN"),
    Route("GET", "/api/access/users/<username>", "ADMIN", decorated=False),
    Route("PUT", "/api/access/users/<username>", "ADMIN"),
    Route("DELETE", "/api/access/users/<username>/apikey", "ADMIN", decorated=False),
    Route("POST", "/api/access/users/<username>/apikey", "ADMIN", decorated=False),
    Route("PUT", "/api/access/users/<username>/password", "ADMIN", decorated=False),
    Route("GET", "/api/access/users/<username>/settings", "ADMIN", decorated=False),
    Route("PATCH", "/api/access/users/<username>/settings", "ADMIN", decorated=False),
    Route("GET", "/api/connection", "STATUS"),
    Route("POST", "/api/connection", "CONNECTION"),
    Route("GET", "/api/currentuser", None),
    Route("GET", "/api/files", "FILES_LIST"),
    Route("GET", "/api/files/<string:origin>", "FILES_LIST"),
    Route("POST", "/api/files/<string:storage>/", "FILES_SELECT", decorated=False),
    Route(
        "POST",
        "/api/files/<string:storage>/<path:path>",
        "FILES_SELECT",
        decorated=False,
    ),
    Route("POST", "/api/files/<string:target>", "FILES_UPLOAD"),
    Route("DELETE", "/api/files/<string:target>/<path:filename>", "FILES_DELETE"),
    Route("GET", "/api/files/<string:target>/<path:filename>", "FILES_LIST"),
    Route("POST", "/api/files/test", "FILES_LIST"),
    Route("GET", "/api/job", "STATUS"),
    Route("POST", "/api/job", "PRINT", decorated=False),
    Route("GET", "/api/job/resume", "STATUS"),
    Route("POST", "/api/job/resume", ("CONTROL", "PRINT")),
    Route("GET", "/api/languages", "SETTINGS"),
    Route("POST", "/api/languages", "SETTINGS"),
    Route("DELETE", "/api/languages/<string:locale>/<string:pack>", "SETTINGS"),
    Route("POST", "/api/login", None),
    Route("POST", "/api/logout", None),
    Route("GET", "/api/plugin/<string:name>", None),
    Route("POST", "/api/plugin/<string:name>", None),
    Route("GET", "/api/plugins/timings", "PLUGIN_PLUGINMANAGER_MANAGE"),
    Route("GET", "/api/printer", "STATUS"),
    Route("GET", "/api/printer/bed", "STATUS"),
    Route("POST", "/api/printer/bed", "CONTROL"),
    Route("GET", "/api/printer/chamber", "STATUS"),
    Route("POST", "/api/printer/chamber", "CONTROL"),
    Route("POST", "/api/printer/command", "CONTROL"),
    Route("GET", "/api/printer/command/custom", "CONTROL"),
    Route("GET", "/api/printer/error", "STATUS"),
    Route("POST", "/api/printer/printhead", "CONTROL"),
    Route("GET", "/api/printer/sd", "STATUS"),
    Route("POST", "/api/printer/sd", "CONTROL"),
    Route("GET", "/api/printer/storage", "STATUS"),
    Route("POST", "/api/printer/storage", "CONTROL"),
    Route("GET", "/api/printer/tool", "STATUS"),
    Route("POST", "/api/printer/tool", "CONTROL"),
    Route("GET", "/api/printers", "STATUS"),
    Route("GET", "/api/printers/<printer_id>", "STATUS"),
    Route("GET", "/api/printerprofiles", "CONNECTION"),
    Route("POST", "/api/printerprofiles", "SETTINGS"),
    Route("DELETE", "/api/printerprofiles/<string:identifier>", "SETTINGS"),
    Route("GET", "/api/printerprofiles/<string:identifier>", "CONNECTION"),
    Route("PATCH", "/api/printerprofiles/<string:identifier>", "SETTINGS"),
    Route("GET", "/api/server", "STATUS"),
    Route("GET", "/api/settings", "SETTINGS_READ", decorated=False),
    Route("POST", "/api/settings", "SETTINGS"),
    Route("GET", "/api/settings/reauthReq", "SETTINGS"),
    Route("GET", "/api/settings/templates", "SETTINGS"),
    Route("GET", "/api/setup/wizard", "ADMIN", decorated=False),
    Route("POST", "/api/setup/wizard", "ADMIN", decorated=False),
    Route("GET", "/api/slicing", "SLICE"),
    Route("GET", "/api/slicing/<string:slicer>/profiles", "SLICE"),
    Route("DELETE", "/api/slicing/<string:slicer>/profiles/<string:name>", "SETTINGS"),
    Route("GET", "/api/slicing/<string:slicer>/profiles/<string:name>", "SLICE"),
    Route("PATCH", "/api/slicing/<string:slicer>/profiles/<string:name>", "SETTINGS"),
    Route("PUT", "/api/slicing/<string:slicer>/profiles/<string:name>", "SETTINGS"),
    Route("POST", "/api/system", "SYSTEM"),
    Route("GET", "/api/system/commands", "SYSTEM"),
    Route("GET", "/api/system/commands/<string:source>", "SYSTEM"),
    Route("POST", "/api/system/commands/<string:source>/<string:command>", "SYSTEM"),
    Route("GET", "/api/system/info", "SYSTEM"),
    Route("GET", "/api/system/startup", "SYSTEM"),
    Route("GET", "/api/system/usage", "SYSTEM"),
    Route("GET", "/api/timelapse", "TIMELAPSE_LIST"),
    Route("POST", "/api/timelapse", "TIMELAPSE_ADMIN"),
    Route("DELETE", "/api/timelapse/<filename>", "TIMELAPSE_DELETE"),
    Route("GET", "/api/timelapse/<filename>", "TIMELAPSE_DOWNLOAD"),
    Route("DELETE", "/api/timelapse/unrendered/<name>", "TIMELAPSE_MANAGE_UNRENDERED"),
    Route("POST", "/api/timelapse/unrendered/<name>", "TIMELAPSE_MANAGE_UNRENDERED"),
    Route("POST", "/api/util/test", "ADMIN"),
    Route("GET", "/api/version", "STATUS"),
]

_PATH_VALUES = {
    "<key>": "ghost",
    "<username>": "ghost",
    "<string:origin>": "local",
    "<string:storage>": "local",
    "<string:target>": "local",
    "<path:path>": "ghost.gcode",
    "<path:filename>": "ghost.gcode",
    "<string:locale>": "de",
    "<string:pack>": "_core",
    "<string:slicer>": "cura",
    "<string:name>": "ghost",
    "<string:identifier>": "ghost",
    "<string:source>": "core",
    "<string:command>": "shutdown",
    "<filename>": "ghost.mp4",
    "<name>": "ghost",
    "<printer_id>": "default",
}


def _concrete(rule):
    return re.sub(r"<[^<>]+>", lambda match: _PATH_VALUES[match.group(0)], rule)


def _body(route):
    if route.method not in ("POST", "PUT", "PATCH"):
        return None
    if route.rule == "/api/job":
        return {"command": "start"}
    if route.rule in (
        "/api/files/<string:storage>/",
        "/api/files/<string:storage>/<path:path>",
    ):
        # The permission depends on the command, so pick a representative one.
        return {"command": "select"}
    return {}


def _applied_permissions(view):
    """Permission keys found in the decorator closures of a view function."""
    found = []
    seen = set()
    func = view
    while func is not None and id(func) not in seen:
        seen.add(id(func))
        for cell in getattr(func, "__closure__", None) or ():
            try:
                value = cell.cell_contents
            except ValueError:
                continue
            if isinstance(value, (IdentityContext, PluginIdentityContext)):
                # vendor contexts carry ``permission``, plugin contexts carry
                # the key directly
                key = getattr(value, "key", None) or getattr(
                    getattr(value, "permission", None), "key", None
                )
                if key:
                    found.append(key)
        func = getattr(func, "__wrapped__", None)
    return found


def _blueprint_routes(app):
    result = set()
    for rule in app.url_map.iter_rules():
        if not str(rule).startswith("/api"):
            continue
        for method in rule.methods:
            if method not in ("HEAD", "OPTIONS"):
                result.add((method, str(rule)))
    return result


def _is_denied(response):
    return response.status_code in (401, 403)


def _connect_printer(api_client):
    """Connect the fake connector without going through the API.

    This keeps the state-dependent routes (``POST /api/job`` and friends) from
    answering 409 before the permission is evaluated for the administrator case.
    """
    printer = api_client.application.printer
    if not printer.is_operational():
        printer.connect(connector="fake", parameters={})
    assert printer.is_operational()


def test_table_covers_every_route(api_client):
    routes = _blueprint_routes(api_client.application.app)
    table = {(route.method, route.rule) for route in ROUTES}
    assert len(ROUTES) == len(table), "duplicate table entries"

    assert not routes - table, "routes without a permission table entry"
    assert not table - routes, "table entries for routes that no longer exist"


def test_table_matches_applied_decorators(api_client):
    app = api_client.application.app
    mismatches = []
    for route in ROUTES:
        methods = [route.method]
        endpoint = None
        for rule in app.url_map.iter_rules():
            if str(rule) == route.rule and set(methods) <= rule.methods:
                endpoint = rule.endpoint
                break
        assert endpoint is not None, route

        applied = _applied_permissions(app.view_functions[endpoint])
        expected = []
        if route.decorated and route.permission:
            if isinstance(route.permission, tuple):
                expected = list(route.permission)
            else:
                expected = [route.permission]
        if sorted(applied) != sorted(expected):
            mismatches.append((route.method, route.rule, expected, applied))

    assert not mismatches, f"permission table out of date: {mismatches}"


def _denied_routes(api_client, user):
    denied = []
    for route in ROUTES:
        kwargs = {}
        body = _body(route)
        if body is not None:
            kwargs["json"] = body
        response = api_client.request(
            route.method, _concrete(route.rule), user=user, **kwargs
        )
        if not _is_denied(response):
            denied.append(
                (route.method, route.rule, route.permission, response.status_code)
            )
    return denied


def test_anonymous_is_refused_on_protected_routes(api_client):
    _connect_printer(api_client)
    refused = _denied_routes(api_client, None)
    missing = [entry for entry in refused if entry[2] is not None]
    assert not missing, f"anonymous was not refused for {missing}"


def test_user_without_permissions_is_refused(api_client):
    _connect_printer(api_client)
    refused = _denied_routes(api_client, "nobody")
    missing = [entry for entry in refused if entry[2] is not None]
    assert not missing, f"user without permissions was not refused for {missing}"


def test_status_user_passes_only_status_routes(api_client):
    """
    The limited account holds ``STATUS`` and nothing else.

    Connect the fake connector so an operational-state 409 on ``POST /api/job``
    cannot mask the permission refusal being checked here.
    """
    _connect_printer(api_client)

    problems = []
    for route in ROUTES:
        kwargs = {}
        body = _body(route)
        if body is not None:
            kwargs["json"] = body
        response = api_client.request(
            route.method, _concrete(route.rule), user="limited", **kwargs
        )
        refused = _is_denied(response)

        if route.permission in (None, "STATUS"):
            if refused:
                problems.append(
                    ("refused", route.method, route.rule, response.status_code)
                )
        elif not refused:
            problems.append(("allowed", route.method, route.rule, response.status_code))

    assert not problems, f"permission table violated by STATUS user: {problems}"


def test_admin_is_never_refused(api_client):
    _connect_printer(api_client)

    refused = []
    for route in ROUTES:
        kwargs = {}
        body = _body(route)
        if body is not None:
            kwargs["json"] = body
        response = api_client.request(
            route.method, _concrete(route.rule), user="admin", **kwargs
        )
        if _is_denied(response):
            refused.append(
                (route.method, route.rule, route.permission, response.status_code)
            )

    assert not refused, f"admin was refused for {refused}"


def test_anonymous_job_command_is_refused_before_the_state_check(api_client):
    response = api_client.post_json("/api/job", {"command": "start"}, user=None)

    assert response.status_code == 403
