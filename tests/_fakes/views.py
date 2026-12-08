"""A real server plus an HTTP client with a cookie jar, for the HTML views.

The API tests drive Flask's test client, which is enough there because a
JSON response does not depend on the template loader, the session cookie or
the flask-login identity. None of that holds for the HTML side: ``views``
renders templates through ``app.jinja_loader``, the session cookie name is
derived from the request port, and every permission check goes through the
``identity_loaded`` signal. So the tests under ``tests/server/test_views.py``
talk HTTP to a real :class:`octoprint.server.Server` on ``127.0.0.1``.

:class:`ViewsHarness` builds on :class:`tests._fakes.server.ServerHarness` and
adds the three things ``Server.run`` needs for the views to work:

* the Flask application is recreated with the ``octoprint`` import name, so
  its ``root_path`` - and with it the template and static folders - is the
  package directory instead of the current working directory;
* the basedir plugin folder is discovered and loaded, because ``views`` builds
  the template registry from the ``TemplatePlugin`` implementations and fails
  on a completely empty plugin manager;
* ``views`` is imported again once the server is up, which registers its
  routes on the recreated application and binds the module level singletons
  (``pluginManager``, ``userManager``, ``LOCALES``, ...) to the live values.

The ``identity_loaded`` and flask-login receivers in ``octoprint.server`` are
connected to the process wide application at import time, so they are
connected to the recreated application again. Without that every
``has_permissions`` check answers ``False`` while ``current_user`` is set.

One server can be started per process: the Tornado handlers and the Flask
blueprints are process wide. The fixture in ``test_views.py`` is therefore
module scoped and every test gets its own :class:`ViewsClient` (its own
cookie jar), so a session never leaks from one test into the next.
"""

from __future__ import annotations

import http.cookiejar
import importlib
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from flask import Flask

import octoprint.plugin
import octoprint.server
from _fakes.server import ServerHarness

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E_CONFIG = REPO_ROOT / ".github" / "ci" / "e2econfig"

#: A plugin that only registers the template machinery.
#:
#: ``views.fetch_template_data`` initialises its alias table while iterating
#: the ``TemplatePlugin`` implementations. With no template plugin at all the
#: table stays empty and the index raises ``KeyError`` per template type, so a
#: server without plugins cannot render ``/`` regardless of this fixture. The
#: plugin also provides an asset folder, which gives ``/plugin_assets`` a real
#: target to redirect to.
_STUB_PLUGIN = '''\
import octoprint.plugin


class ViewsStubPlugin(octoprint.plugin.AssetPlugin, octoprint.plugin.TemplatePlugin):
    """The smallest plugin that gives the views a template and an asset root."""

    def get_assets(self):
        return {"js": [], "css": [], "less": []}

    def get_template_configs(self):
        return []

    def get_template_vars(self):
        return {}


__plugin_implementation__ = ViewsStubPlugin()
__plugin_name__ = "Views Stub"
__plugin_version__ = "1.0.0"
__plugin_pythoncompat__ = ">=3.11,<4"
'''

STUB_PLUGIN_IDENTIFIER = "views_stub"
STUB_PLUGIN_STYLESHEET = "/plugin_assets/views_stub/style.css"

#: ``identity_loaded`` and the flask-login receivers in ``octoprint.server``
#: are connected via the import time application, which the harness replaces.
_RECONNECTED_RECEIVERS = (
    ("identity_loaded", "on_identity_loaded"),
    ("session_protected", "on_session_protected"),
    ("user_logged_out", "on_user_logged_out"),
    ("user_loaded_from_cookie", "on_user_loaded_from_cookie"),
)


def prepare_basedir(basedir):
    """Copy the e2e configuration and install the stub plugin into ``basedir``."""
    basedir = Path(basedir)
    basedir.mkdir(parents=True, exist_ok=True)

    for name in ("config.yaml", "users.yaml"):
        shutil.copyfile(E2E_CONFIG / name, basedir / name)
    for name in ("uploads", "virtualSd"):
        shutil.copytree(E2E_CONFIG / name, basedir / name, dirs_exist_ok=True)

    plugin = basedir / "plugins" / STUB_PLUGIN_IDENTIFIER
    (plugin / "static").mkdir(parents=True, exist_ok=True)
    (plugin / "__init__.py").write_text(_STUB_PLUGIN, encoding="utf-8")
    (plugin / "static" / "style.css").write_text(
        "body { color: red; }\n", encoding="utf-8"
    )
    return basedir


class ViewsHarness(ServerHarness):
    """A ``ServerHarness`` that serves the HTML views on its Flask app."""

    def _plugin_manager_kwargs(self):
        kwargs = super()._plugin_manager_kwargs()
        kwargs["plugin_folders"] = [str(self.basedir / "plugins")]
        kwargs["plugin_bases"] = [octoprint.plugin.OctoPrintPlugin]
        return kwargs

    def _build(self):
        super()._build()

        # the harness creates ``Flask("octoprint-harness")``, whose root path is
        # the current working directory, so templates and /static would 404
        octoprint.server.app = Flask("octoprint")
        self.flask_app = octoprint.server.app

        # the harness constructs the plugin manager but never discovers plugins
        self.server._plugin_manager.reload_plugins(
            startup=True, initialize_implementations=False
        )

    def start(self, timeout=30.0):
        result = super().start(timeout=timeout)

        for signal_name, receiver_name in _RECONNECTED_RECEIVERS:
            signal = getattr(octoprint.server, signal_name)
            signal.connect_via(self.flask_app)(getattr(octoprint.server, receiver_name))

        # register the views routes on the recreated application and rebind the
        # module level singletons the views imported at import time
        importlib.reload(importlib.import_module("octoprint.server.views"))
        return result


class ViewsResponse:
    """A status, the headers and the body of one HTTP response."""

    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def location(self):
        return self.headers.get("Location")

    @property
    def etag(self):
        return self.headers.get("ETag")

    @property
    def last_modified(self):
        return self.headers.get("Last-Modified")

    @property
    def content_type(self):
        return self.headers.get("Content-Type")

    @property
    def text(self):
        return self.body.decode("utf-8", errors="replace")

    def __repr__(self):
        return f"<ViewsResponse {self.status} {self.location or ''!r}>"


class ViewsClient:
    """An HTTP client for one session, identified by its cookie jar.

    Redirects are not followed: the tests assert on the status and the
    ``Location`` header, and following a redirect to ``/login`` would hide the
    refusal they are checking.
    """

    def __init__(self, port, timeout=10.0):
        self.port = port
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.cookies),
            _NoRedirect,
        )

    def request(self, method, path, *, data=None, headers=None):
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=body,
            method=method,
            headers=dict(headers or {}),
        )
        try:
            response = self._opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            try:
                return ViewsResponse(error.code, error.headers, error.read())
            finally:
                error.close()
        try:
            return ViewsResponse(response.status, response.headers, response.read())
        finally:
            response.close()

    def get(self, path, *, headers=None):
        return self.request("GET", path, headers=headers)

    def post_form(self, path, data, *, headers=None):
        return self.request("POST", path, data=data, headers=headers)

    def login(self, user="admin", password="test", remember=False):
        """Log in through the real ``/api/login`` endpoint."""
        return self.post_form(
            "/api/login",
            {"user": user, "pass": password, "remember": str(remember).lower()},
        )

    def logout(self):
        return self.post_form("/api/logout", {})

    def follow(self, response):
        """Follow one redirect and return the response at its target."""
        if response.location is None:
            raise AssertionError(f"{response!r} has no Location header")
        return self.get(response.location)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
