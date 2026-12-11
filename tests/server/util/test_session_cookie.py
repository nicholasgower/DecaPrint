"""Tests for the session cookie guard in ``OctoPrintSessionInterface``."""

from __future__ import annotations

import flask

from octoprint.server.util.flask import OctoPrintSessionInterface


def _app():
    app = flask.Flask(__name__, static_folder=None)
    app.secret_key = "test"
    app.session_interface = OctoPrintSessionInterface()

    @app.route("/read")
    def read():
        return str(flask.session.get("value"))

    @app.route("/write")
    def write():
        flask.session["value"] = 1
        return "write"

    @app.route("/static/<path:filename>", endpoint="static")
    def static(filename):
        return "static"

    return app


def test_unchanged_session_sends_no_cookie():
    response = _app().test_client().get("/read")

    assert "Set-Cookie" not in response.headers


def test_changed_session_sends_cookie():
    response = _app().test_client().get("/write")

    assert "Set-Cookie" in response.headers
    assert "session=" in response.headers["Set-Cookie"]


def test_session_value_survives_without_a_new_cookie():
    client = _app().test_client()
    client.get("/write")

    response = client.get("/read")

    assert response.get_data(as_text=True) == "1"
    assert "Set-Cookie" not in response.headers


def test_static_asset_sends_no_cookie():
    client = _app().test_client()
    client.get("/write")

    response = client.get("/static/app.css")

    assert "Set-Cookie" not in response.headers
