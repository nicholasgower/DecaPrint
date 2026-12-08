"""
Tests for the double cookie CSRF implementation in
``octoprint.server.util.csrf``.
"""

from http.cookies import SimpleCookie

import flask
import pytest

from octoprint.server.util import csrf


@pytest.fixture(autouse=True)
def clear_exempt_views():
    csrf.exempt_views.clear()
    yield
    csrf.exempt_views.clear()


@pytest.fixture
def app():
    app = flask.Flask("csrfapp")
    app.config["SECRET_KEY"] = "secret"

    @app.before_request
    def before_request():
        csrf.validate_csrf_request(flask.request)

    @app.route("/csrf", methods=["GET", "POST"])
    def view():
        return "ok"

    @app.route("/exempt", methods=["POST"], endpoint="test.csrf.exempt")
    def exempt():
        return "exempt"

    csrf.add_exempt_view("test.csrf.exempt")

    return app


def generate_token(app):
    with app.app_context():
        return csrf.generate_csrf_token()


##~~ token generation and validation


def test_generate_and_validate_token(app):
    token = generate_token(app)

    assert token
    with app.app_context():
        assert csrf.validate_csrf_tokens(token, token) is True
        assert csrf.validate_csrf_tokens(token, token + "x") is False
        assert csrf.validate_csrf_tokens(None, token) is False
        assert csrf.validate_csrf_tokens(token, None) is False
        assert csrf.validate_csrf_tokens(None, None) is False


def test_validate_token_rejects_garbage(app):
    token = generate_token(app)

    with app.app_context():
        assert csrf.validate_csrf_tokens("garbage", token) is False
        assert csrf.validate_csrf_tokens(token, "garbage") is False


def test_tokens_are_not_portable_between_secrets():
    first = flask.Flask("first")
    first.config["SECRET_KEY"] = "secret-one"
    second = flask.Flask("second")
    second.config["SECRET_KEY"] = "secret-two"

    token = generate_token(first)

    with second.app_context():
        assert csrf.validate_csrf_tokens(token, token) is False


##~~ request validation


def test_safe_methods_bypass_validation(app):
    client = app.test_client()

    assert client.get("/csrf").status_code == 200
    assert client.head("/csrf").status_code == 200
    assert client.options("/csrf").status_code == 200


def test_post_without_tokens_is_rejected(app):
    response = app.test_client().post("/csrf")

    assert response.status_code == 400
    assert b"CSRF validation failed" in response.data


def test_post_with_valid_tokens_is_accepted(app):
    token = generate_token(app)
    client = app.test_client()
    client.set_cookie("csrf_token", token)

    response = client.post("/csrf", headers={"X-CSRF-Token": token})

    assert response.status_code == 200
    assert response.text == "ok"


def test_post_with_cookie_only_is_rejected(app):
    token = generate_token(app)
    client = app.test_client()
    client.set_cookie("csrf_token", token)

    assert client.post("/csrf").status_code == 400


def test_post_with_header_only_is_rejected(app):
    token = generate_token(app)

    response = app.test_client().post("/csrf", headers={"X-CSRF-Token": token})

    assert response.status_code == 400


def test_post_with_mismatched_tokens_is_rejected(app):
    cookie_token = generate_token(app)
    header_token = generate_token(app)
    client = app.test_client()
    client.set_cookie("csrf_token", cookie_token)

    response = client.post("/csrf", headers={"X-CSRF-Token": header_token})

    assert response.status_code == 400


def test_exempt_view_bypasses_validation(app):
    response = app.test_client().post("/exempt")

    assert response.status_code == 200
    assert response.text == "exempt"


def test_apikey_session_bypasses_validation(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["login_mechanism"] = "apikey"

    response = client.post("/csrf")

    assert response.status_code == 200


def test_non_apikey_session_does_not_bypass_validation(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["login_mechanism"] = "basic"

    assert client.post("/csrf").status_code == 400


##~~ exemptions


def test_csrf_exempt_registers_view():
    def some_view():
        return "ok"

    assert csrf.csrf_exempt(some_view) is some_view
    assert csrf.is_exempt(some_view) is True
    assert csrf.is_exempt(f"{some_view.__module__}.some_view") is True
    assert csrf.is_exempt("some.other.view") is False
    assert csrf.is_exempt(None) is False
    assert csrf.is_exempt("") is False


def test_add_exempt_view_with_string():
    csrf.add_exempt_view("some.view")

    assert csrf.is_exempt("some.view") is True
    assert csrf.is_exempt("another.view") is False


##~~ response cookie


def test_add_csrf_cookie(app):
    with app.test_request_context():
        response = csrf.add_csrf_cookie(flask.make_response("ok"))

    assert isinstance(response, flask.Response)
    assert response.get_data(as_text=True) == "ok"

    set_cookie = response.headers["Set-Cookie"]
    parsed = SimpleCookie()
    parsed.load(set_cookie)
    assert "csrf_token" in parsed
    assert "httponly" not in set_cookie.lower()

    token = parsed["csrf_token"].value
    with app.app_context():
        assert csrf.validate_csrf_tokens(token, token) is True


def test_add_csrf_cookie_wraps_plain_values(app):
    with app.test_request_context():
        response = csrf.add_csrf_cookie("plain")

    assert isinstance(response, flask.Response)
    assert response.get_data(as_text=True) == "plain"
    assert "csrf_token=" in response.headers["Set-Cookie"]
