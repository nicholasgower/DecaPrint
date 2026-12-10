"""
Tests for the caching, revalidation and API versioning helpers in
``octoprint.server.util.flask``.

Every test builds its own tiny Flask app and uses ``app.test_client()``, so
none of this needs OctoPrint's server.
"""

import time
from datetime import UTC, datetime
from unittest import mock

import flask
import pytest

from octoprint.server.util import flask as flask_util


@pytest.fixture
def app():
    app = flask.Flask("testapp")
    app.config["SECRET_KEY"] = "secret"
    return app


@pytest.fixture(autouse=True)
def clear_cache():
    flask_util._cache.clear()
    flask_util._cache._bypassed.clear()
    yield
    flask_util._cache.clear()
    flask_util._cache._bypassed.clear()


@pytest.fixture
def cache_settings():
    with mock.patch("octoprint.server.util.flask.settings") as settings_mock:
        settings_mock.return_value.getBoolean.return_value = True
        yield settings_mock


##~~ cached


def test_cached_serves_from_cache(app, cache_settings):
    calls = []

    @app.route("/view")
    @flask_util.cached(timeout=60)
    def view():
        calls.append(1)
        return flask.make_response(f"value {len(calls)}")

    client = app.test_client()

    first = client.get("/view")
    assert first.text == "value 1"
    assert "X-From-Cache" not in first.headers
    assert not flask_util.is_cache_bypassed("view:/view")

    second = client.get("/view")
    assert second.text == "value 1"
    assert second.headers["X-From-Cache"] == "true"
    assert len(calls) == 1


def test_cached_refreshif_recomputes(app, cache_settings):
    calls = []

    def refresh(response):
        return response.get_data(as_text=True) == "value 1"

    @app.route("/view")
    @flask_util.cached(timeout=60, refreshif=refresh)
    def view():
        calls.append(1)
        return flask.make_response(f"value {len(calls)}")

    client = app.test_client()
    assert client.get("/view").text == "value 1"
    assert client.get("/view").text == "value 2"
    assert client.get("/view").text == "value 2"
    assert len(calls) == 2


def test_cached_unless_bypasses(app, cache_settings):
    calls = []

    @app.route("/view")
    @flask_util.cached(timeout=60, unless=lambda: True)
    def view():
        calls.append(1)
        return flask.make_response(f"value {len(calls)}")

    client = app.test_client()
    assert client.get("/view").text == "value 1"
    assert client.get("/view").text == "value 2"
    assert flask_util.is_cache_bypassed("view:/view")


def test_cached_disabled_by_settings(app, cache_settings):
    cache_settings.return_value.getBoolean.return_value = False
    calls = []

    @app.route("/view")
    @flask_util.cached(timeout=60)
    def view():
        calls.append(1)
        return flask.make_response(f"value {len(calls)}")

    client = app.test_client()
    assert client.get("/view").text == "value 1"
    assert client.get("/view").text == "value 2"
    assert flask_util.is_cache_bypassed("view:/view")


def test_cached_unless_response_skips_storing(app, cache_settings):
    calls = []

    @app.route("/view")
    @flask_util.cached(
        timeout=60,
        unless_response=lambda response: response.status_code == 500,
    )
    def view():
        calls.append(1)
        response = flask.make_response("failed")
        response.status_code = 500
        return response

    client = app.test_client()
    assert client.get("/view").status_code == 500
    assert client.get("/view").status_code == 500
    assert len(calls) == 2
    assert flask_util.is_cache_bypassed("view:/view")


def test_cached_timeout_expires(app, cache_settings):
    calls = []

    @app.route("/view")
    @flask_util.cached(timeout=0)
    def view():
        calls.append(1)
        return flask.make_response(f"value {len(calls)}")

    client = app.test_client()
    assert client.get("/view").text == "value 1"
    assert client.get("/view").text == "value 2"
    assert len(calls) == 2


def test_cached_custom_key(app, cache_settings):
    @app.route("/view")
    @flask_util.cached(timeout=60, key=lambda: "custom-key")
    def view():
        return flask.make_response("value")

    client = app.test_client()
    assert client.get("/view").text == "value"
    assert flask_util.is_in_cache("custom-key")
    assert not flask_util.is_in_cache("view:/view")


def test_cache_check_headers(app):
    with app.test_request_context(headers={"Cache-Control": "no-cache"}):
        assert flask_util.cache_check_headers() is True

    with app.test_request_context(headers={"Pragma": "no-cache"}):
        assert flask_util.cache_check_headers() is True

    with app.test_request_context():
        assert flask_util.cache_check_headers() is False


@pytest.mark.parametrize(
    "headers, expected",
    [
        pytest.param({"Cache-Control": "no-cache"}, True, id="cache-control"),
        pytest.param({"Cache-Control": "no-store"}, True, id="no-store"),
        pytest.param({"Pragma": "no-cache"}, True, id="pragma"),
        pytest.param({"Expires": "0"}, True, id="expires 0"),
        pytest.param({"Expires": "-1"}, True, id="expires -1"),
        pytest.param({"Cache-Control": "max-age=60"}, False, id="cacheable"),
        pytest.param({"Expires": "Thu, 01 Jan 1970 00:00:01 GMT"}, False, id="date"),
    ],
)
def test_cache_check_response_headers(headers, expected):
    response = flask.Response("data", headers=headers)

    assert flask_util.cache_check_response_headers(response) is expected


def test_cache_check_response_headers_non_response():
    assert flask_util.cache_check_response_headers("not a response") is False


def test_cache_check_status_code():
    response = flask.Response("data")
    response.status_code = 200

    assert flask_util.cache_check_status_code(response, [200]) is False
    assert flask_util.cache_check_status_code(response, [500]) is True
    assert flask_util.cache_check_status_code(response, lambda code: code == 200) is False
    assert flask_util.cache_check_status_code("not a response", [500]) is False


##~~ PreemptiveCache


@pytest.fixture
def preemptive_cache(tmp_path):
    return flask_util.PreemptiveCache(str(tmp_path / "preemptive.yaml"))


def test_preemptive_cache_record_and_has_record(preemptive_cache):
    preemptive_cache.record({"path": "/", "locale": "en"}, root="/view")

    assert preemptive_cache.has_record({"path": "/", "locale": "en"}, root="/view")
    assert not preemptive_cache.has_record({"path": "/", "locale": "de"}, root="/view")
    assert preemptive_cache.get_data("/view")[0]["_count"] == 1
    assert "_timestamp" in preemptive_cache.get_data("/view")[0]


def test_preemptive_cache_record_callable_and_unless(preemptive_cache):
    preemptive_cache.record(lambda: {"path": "/"}, root="/view")
    assert preemptive_cache.has_record({"path": "/"}, root="/view")

    preemptive_cache.record({"path": "/other"}, root="/view", unless=lambda: True)
    assert not preemptive_cache.has_record({"path": "/other"}, root="/view")

    preemptive_cache.record(lambda: None, root="/view")
    assert len(preemptive_cache.get_data("/view")) == 1


def test_preemptive_cache_record_uses_request_path(app, preemptive_cache):
    with app.test_request_context("/some/path"):
        preemptive_cache.record({"path": "/some/path"})

    assert preemptive_cache.has_record({"path": "/some/path"}, root="/some/path")


def test_preemptive_cache_deduplicates_and_updates(app, preemptive_cache):
    preemptive_cache.record({"path": "/"}, root="/view")

    preemptive_cache.record({"path": "/", "extra": "ignored?"}, root="/view")
    # different data means a second entry
    assert len(preemptive_cache.get_data("/view")) == 2

    preemptive_cache.record({"path": "/"}, root="/view")
    entries = preemptive_cache.get_data("/view")
    assert len(entries) == 2
    assert sorted(entry["_count"] for entry in entries) == [1, 2]


def test_preemptive_cache_ignores_underscore_keys(preemptive_cache):
    preemptive_cache.record({"_count": 1, "path": "/"}, root="/view")
    preemptive_cache.record({"path": "/", "_timestamp": 42}, root="/view")

    entries = preemptive_cache.get_data("/view")
    assert len(entries) == 1
    assert entries[0]["_count"] == 2


def test_preemptive_cache_invalid_data_is_ignored(preemptive_cache):
    with open(preemptive_cache.cachefile, "w") as handle:
        handle.write("root: not-a-list\n")

    assert preemptive_cache.get_all_data() == {}
    assert preemptive_cache.get_data("root") == []


def test_preemptive_cache_corrupt_file_is_ignored(preemptive_cache):
    with open(preemptive_cache.cachefile, "w") as handle:
        handle.write("[unclosed\n")

    assert preemptive_cache.get_all_data() == {}


def test_preemptive_cache_clean_all_data(preemptive_cache):
    preemptive_cache.record({"path": "/a"}, root="/a")
    preemptive_cache.record({"path": "/b"}, root="/b")

    def cleanup(root, entries):
        return [] if root == "/a" else entries

    remaining = preemptive_cache.clean_all_data(cleanup)

    assert "/a" not in remaining
    assert "/b" in remaining
    assert preemptive_cache.get_data("/a") == []
    assert preemptive_cache.get_data("/b")


def test_preemptively_cached(app):
    cache = mock.MagicMock()

    @app.route("/view")
    @flask_util.preemptively_cached(cache, {"path": "/view"})
    def view():
        return "ok"

    response = app.test_client().get("/view")

    assert response.status_code == 200
    cache.record.assert_called_once_with({"path": "/view"}, unless=None)


def test_preemptively_cached_swallows_errors(app):
    cache = mock.MagicMock()
    cache.record.side_effect = RuntimeError("boom")

    @app.route("/view")
    @flask_util.preemptively_cached(cache, {"path": "/view"})
    def view():
        return "ok"

    response = app.test_client().get("/view")

    assert response.status_code == 200
    assert response.text == "ok"


##~~ etagged / lastmodified / conditional


def test_etagged_constant(app):
    @app.route("/view")
    @flask_util.etagged("abc")
    def view():
        return flask.make_response("ok")

    response = app.test_client().get("/view")
    assert response.headers["ETag"] == '"abc"'


def test_etagged_callable(app):
    @app.route("/view")
    @flask_util.etagged(lambda response: "from-response")
    def view():
        return flask.make_response("ok")

    response = app.test_client().get("/view")
    assert response.headers["ETag"] == '"from-response"'


def test_etagged_skips_empty_values(app):
    @app.route("/none")
    @flask_util.etagged(None)
    def none():
        return flask.make_response("ok")

    @app.route("/false")
    @flask_util.etagged(lambda response: None)
    def false():
        return flask.make_response("ok")

    client = app.test_client()
    assert "ETag" not in client.get("/none").headers
    assert "ETag" not in client.get("/false").headers


def test_etagged_error_is_swallowed(app):
    def broken(response):
        raise RuntimeError("boom")

    @app.route("/view")
    @flask_util.etagged(broken)
    def view():
        return flask.make_response("ok")

    response = app.test_client().get("/view")
    assert response.status_code == 200
    assert "ETag" not in response.headers


def test_etagged_passes_through_non_responses(app):
    @app.route("/view")
    @flask_util.etagged("abc")
    def view():
        return "plain"

    response = app.test_client().get("/view")
    assert response.status_code == 200
    assert response.text == "plain"
    assert "ETag" not in response.headers


def test_lastmodified_int(app):
    @app.route("/view")
    @flask_util.lastmodified(1234567890)
    def view():
        return flask.make_response("ok")

    response = app.test_client().get("/view")
    assert response.headers["Last-Modified"] == "Fri, 13 Feb 2009 23:31:30 GMT"


def test_lastmodified_callable_and_string(app):
    @app.route("/callable")
    @flask_util.lastmodified(lambda response: datetime(2020, 1, 2, tzinfo=UTC))
    def callable_view():
        return flask.make_response("ok")

    @app.route("/string")
    @flask_util.lastmodified("Wed, 01 Jan 2020 00:00:00 GMT")
    def string_view():
        return flask.make_response("ok")

    client = app.test_client()
    assert client.get("/callable").headers["Last-Modified"] == (
        "Thu, 02 Jan 2020 00:00:00 GMT"
    )
    assert client.get("/string").headers["Last-Modified"] == (
        "Wed, 01 Jan 2020 00:00:00 GMT"
    )


def test_lastmodified_keeps_existing_header(app):
    @app.route("/view")
    @flask_util.lastmodified(1234567890)
    def view():
        response = flask.make_response("ok")
        response.headers["Last-Modified"] = "custom"
        return response

    response = app.test_client().get("/view")
    assert response.headers["Last-Modified"] == "custom"


def test_lastmodified_error_is_swallowed(app):
    def broken(response):
        raise RuntimeError("boom")

    @app.route("/view")
    @flask_util.lastmodified(broken)
    def view():
        return flask.make_response("ok")

    response = app.test_client().get("/view")
    assert response.status_code == 200
    assert "Last-Modified" not in response.headers


def test_conditional(app):
    @app.route("/met")
    @flask_util.conditional(lambda: True, ("met", 200))
    def met():
        return "view"

    @app.route("/met-callable")
    @flask_util.conditional(lambda: True, lambda: flask.Response("met"))
    def met_callable():
        return "view"

    @app.route("/unmet")
    @flask_util.conditional(lambda: False, flask.Response("met"))
    def unmet():
        return "view"

    @app.route("/broken")
    @flask_util.conditional(lambda: 1 / 0, flask.Response("met"))
    def broken():
        return "view"

    client = app.test_client()
    assert client.get("/met").text == "met"
    assert client.get("/met-callable").text == "met"
    assert client.get("/unmet").text == "view"
    assert client.get("/broken").text == "view"


def test_conditional_response_constant(app):
    @app.route("/view")
    @flask_util.conditional(lambda: True, flask.Response("met"))
    def view():
        return "view"

    assert app.test_client().get("/view").text == "met"


##~~ revalidation


def test_with_client_revalidation(app):
    @app.route("/view")
    @flask_util.with_client_revalidation
    def view():
        response = flask.make_response("ok")
        response.headers["Cache-Control"] = "max-age=60"
        return response

    response = app.test_client().get("/view")

    cache_control = response.headers["Cache-Control"]
    assert "no-cache" in cache_control
    assert "must-revalidate" in cache_control
    assert "max-age=60" in cache_control


def test_with_client_revalidation_non_response(app):
    @app.route("/view")
    @flask_util.with_client_revalidation
    def view():
        return "plain"

    response = app.test_client().get("/view")
    assert response.status_code == 200
    assert response.text == "plain"


def test_with_revalidation_checking_sets_headers(app):
    lastmodified = datetime(2020, 1, 1, tzinfo=UTC)

    @app.route("/view")
    @flask_util.with_revalidation_checking(
        etag_factory=lambda lm=None: "abc",
        lastmodified_factory=lambda: lastmodified,
    )
    def view():
        return flask.make_response("content")

    response = app.test_client().get("/view")

    assert response.status_code == 200
    assert response.text == "content"
    assert response.headers["ETag"] == '"abc"'
    assert response.headers["Last-Modified"] == "Wed, 01 Jan 2020 00:00:00 GMT"
    assert response.headers["Cache-Control"] == "max-age=0"


def test_with_revalidation_checking_not_modified_by_etag(app):
    @app.route("/view")
    @flask_util.with_revalidation_checking(etag_factory=lambda lm=None: "abc")
    def view():
        return flask.make_response("content")

    client = app.test_client()
    first = client.get("/view")
    second = client.get("/view", headers={"If-None-Match": first.headers["ETag"]})

    assert second.status_code == 304
    assert second.headers["ETag"] == '"abc"'
    assert "Last-Modified" not in second.headers


def test_with_revalidation_checking_not_modified_by_lastmodified(app):
    lastmodified = datetime(2020, 1, 1, tzinfo=UTC)

    @app.route("/view")
    @flask_util.with_revalidation_checking(lastmodified_factory=lambda: lastmodified)
    def view():
        return flask.make_response("content")

    client = app.test_client()
    first = client.get("/view")
    second = client.get(
        "/view", headers={"If-Modified-Since": first.headers["Last-Modified"]}
    )

    assert second.status_code == 304


def test_with_revalidation_checking_prefers_etag_over_lastmodified(app):
    """When both headers are present, the entity tag alone decides.

    RFC 9110 section 13.2.2 says a recipient must ignore ``If-Modified-Since``
    when the request also carries ``If-None-Match``.
    """

    lastmodified = datetime(2020, 1, 1, tzinfo=UTC)

    @app.route("/view")
    @flask_util.with_revalidation_checking(
        etag_factory=lambda lm=None: "abc",
        lastmodified_factory=lambda: lastmodified,
    )
    def view():
        return flask.make_response("content")

    client = app.test_client()
    first = client.get("/view")

    # stale etag, current Last-Modified -> not fresh
    response = client.get(
        "/view",
        headers={
            "If-None-Match": '"other"',
            "If-Modified-Since": first.headers["Last-Modified"],
        },
    )
    assert response.status_code == 200

    # current etag, stale Last-Modified -> fresh, the etag wins
    response = client.get(
        "/view",
        headers={
            "If-None-Match": first.headers["ETag"],
            "If-Modified-Since": "Wed, 01 Jan 2019 00:00:00 GMT",
        },
    )
    assert response.status_code == 304

    # both current -> not modified
    response = client.get(
        "/view",
        headers={
            "If-None-Match": first.headers["ETag"],
            "If-Modified-Since": first.headers["Last-Modified"],
        },
    )
    assert response.status_code == 304


def test_with_revalidation_checking_not_modified_by_weak_etag(app):
    @app.route("/view")
    @flask_util.with_revalidation_checking(etag_factory=lambda lm=None: "abc")
    def view():
        response = flask.make_response("content")
        response.set_etag("abc", weak=True)
        return response

    client = app.test_client()
    first = client.get("/view")

    assert first.headers["ETag"] == 'W/"abc"'

    second = client.get("/view", headers={"If-None-Match": first.headers["ETag"]})

    assert second.status_code == 304
    assert second.headers["Cache-Control"] == "private, max-age=0, must-revalidate"


def test_with_revalidation_checking_skips_etag_factory_for_lastmodified(app):
    lastmodified = datetime(2020, 1, 1, tzinfo=UTC)
    calls = []

    def etag_factory(lm=None):
        calls.append(lm)
        return "abc"

    @app.route("/view")
    @flask_util.with_revalidation_checking(
        etag_factory=etag_factory, lastmodified_factory=lambda: lastmodified
    )
    def view():
        return flask.make_response("content")

    client = app.test_client()
    first = client.get("/view")
    assert len(calls) == 1

    second = client.get(
        "/view", headers={"If-Modified-Since": first.headers["Last-Modified"]}
    )

    assert second.status_code == 304
    assert len(calls) == 1
    # the etag factory was skipped, so the 304 cannot repeat an etag
    assert "ETag" not in second.headers
    assert second.headers["Cache-Control"] == "private, max-age=0, must-revalidate"


def test_with_revalidation_checking_unless_forces_response(app):
    @app.route("/view")
    @flask_util.with_revalidation_checking(
        etag_factory=lambda lm=None: "abc",
        unless=lambda: True,
    )
    def view():
        return flask.make_response("content")

    client = app.test_client()
    first = client.get("/view")
    second = client.get("/view", headers={"If-None-Match": first.headers["ETag"]})

    assert second.status_code == 200
    assert second.text == "content"


def test_with_revalidation_checking_custom_condition(app):
    calls = []

    def condition(lm, etag):
        calls.append((lm, etag))
        return False

    @app.route("/view")
    @flask_util.with_revalidation_checking(
        etag_factory=lambda lm=None: "abc",
        lastmodified_factory=lambda: 1234567890,
        condition=condition,
    )
    def view():
        return flask.make_response("content")

    response = app.test_client().get("/view")

    assert response.status_code == 200
    assert calls == [(1234567890, "abc")]


def test_with_revalidation_checking_keeps_existing_headers(app):
    @app.route("/view")
    @flask_util.with_revalidation_checking(
        etag_factory=lambda lm=None: "abc",
        lastmodified_factory=lambda: 1234567890,
    )
    def view():
        response = flask.make_response("content")
        response.set_etag("existing")
        response.headers["Last-Modified"] = "custom"
        return response

    response = app.test_client().get("/view")

    assert response.headers["ETag"] == '"existing"'
    assert response.headers["Last-Modified"] == "custom"


def test_check_etag(app):
    with app.test_request_context(headers={"If-None-Match": '"abc"'}):
        assert flask_util.check_etag("abc") is True
        assert flask_util.check_etag('"abc"') is True
        assert flask_util.check_etag("other") is False
        assert flask_util.check_etag(None) is False

    # a validator that was handed out as weak must still match: RFC 9110
    # requires the weak comparison function for If-None-Match
    with app.test_request_context(headers={"If-None-Match": 'W/"abc"'}):
        assert flask_util.check_etag("abc") is True
        assert flask_util.check_etag("other") is False

    with app.test_request_context(headers={"If-None-Match": '"other", W/"abc"'}):
        assert flask_util.check_etag("abc") is True

    with app.test_request_context(headers={"If-None-Match": "*"}):
        assert flask_util.check_etag("abc") is True

    with app.test_request_context():
        assert flask_util.check_etag("abc") is False

    with app.test_request_context(method="POST", headers={"If-None-Match": '"abc"'}):
        assert flask_util.check_etag("abc") is False


def test_check_lastmodified(app):
    timestamp = datetime(2020, 1, 1, tzinfo=UTC).timestamp()
    header = {"If-Modified-Since": "Wed, 01 Jan 2020 00:00:00 GMT"}

    with app.test_request_context(headers=header):
        assert flask_util.check_lastmodified(int(timestamp)) is True
        assert flask_util.check_lastmodified(int(timestamp) + 3600) is False
        assert flask_util.check_lastmodified(timestamp) is True
        assert flask_util.check_lastmodified(datetime(2020, 1, 1, tzinfo=UTC)) is True
        assert flask_util.check_lastmodified(datetime(2021, 1, 1, tzinfo=UTC)) is False
        assert flask_util.check_lastmodified(None) is False

        with pytest.raises(ValueError):
            flask_util.check_lastmodified("2020-01-01")

    with app.test_request_context():
        assert flask_util.check_lastmodified(int(timestamp)) is False

    with app.test_request_context(method="POST", headers=header):
        assert flask_util.check_lastmodified(int(timestamp)) is False

    # naive datetimes cannot be compared and must yield False
    with app.test_request_context(headers=header):
        assert flask_util.check_lastmodified(datetime(2020, 1, 1)) is False


def test_add_revalidation_response_headers():
    response = flask.Response("data", headers={"Cache-Control": "max-age=60"})
    result = flask_util.add_revalidation_response_headers(response)

    assert result is response
    assert "no-cache" in response.headers["Cache-Control"]
    assert "must-revalidate" in response.headers["Cache-Control"]
    assert "max-age=60" in response.headers["Cache-Control"]


def test_add_no_max_age_response_headers():
    response = flask_util.add_no_max_age_response_headers(flask.Response("data"))

    assert response.headers["Cache-Control"] == "max-age=0"


def test_add_non_caching_response_headers():
    response = flask_util.add_non_caching_response_headers(flask.Response("data"))

    cache_control = response.headers["Cache-Control"]
    for part in ("no-store", "no-cache", "must-revalidate"):
        assert part in cache_control
    assert "max-age=0" in cache_control
    assert response.headers["Pragma"] == "no-cache"
    assert response.headers["Expires"] == "-1"


##~~ API versioning


@pytest.fixture
def versioned_app(app):
    @app.route("/versioned")
    @flask_util.api_versioned
    def view():
        return "default"

    @view.version(">=1.0,<2.0")
    def v1():
        return "v1"

    @view.version(">=2.0,<3.0")
    def v2():
        return "v2"

    return app


@pytest.mark.parametrize(
    "url, headers, expected",
    [
        pytest.param("/versioned", {}, "default", id="no version"),
        pytest.param(
            "/versioned",
            {"X-OctoPrint-Api-Version": "1.5"},
            "v1",
            id="header v1",
        ),
        pytest.param(
            "/versioned",
            {"X-OctoPrint-Api-Version": "2.5"},
            "v2",
            id="header v2",
        ),
        pytest.param(
            "/versioned",
            {"X-OctoPrint-Api-Version": "3.0"},
            "default",
            id="unmatched version",
        ),
        pytest.param("/versioned?api_version=1.5", {}, "v1", id="query v1"),
        pytest.param(
            "/versioned?api_version=1.5",
            {"X-OctoPrint-Api-Version": "2.5"},
            "v2",
            id="header wins over query",
        ),
    ],
)
def test_api_versioned(versioned_app, url, headers, expected):
    response = versioned_app.test_client().get(url, headers=headers)

    assert response.status_code == 200
    assert response.text == expected


def test_api_versioned_invalid_version_falls_back(versioned_app):
    response = versioned_app.test_client().get(
        "/versioned", headers={"X-OctoPrint-Api-Version": "garbage"}
    )

    assert response.status_code == 200
    assert response.text == "default"


def test_get_api_version_from_request(app):
    with app.test_request_context("/x", headers={"X-OctoPrint-Api-Version": "2.0"}):
        assert flask_util.get_api_version_from_request() == "2.0"

    with app.test_request_context("/x?api_version=1.0"):
        assert flask_util.get_api_version_from_request() == "1.0"

    with app.test_request_context(
        "/x?api_version=1.0", headers={"X-OctoPrint-Api-Version": "2.0"}
    ):
        assert flask_util.get_api_version_from_request() == "2.0"

    with app.test_request_context("/x"):
        assert flask_util.get_api_version_from_request() is None


def test_api_version_matches(app):
    with app.test_request_context("/x", headers={"X-OctoPrint-Api-Version": "2.5"}):
        assert flask_util.api_version_matches(">=2.0") is True
        assert flask_util.api_version_matches(">=3.0") is False

    with app.test_request_context("/x"):
        assert flask_util.api_version_matches(">=2.0") is False


##~~ asset collection


def test_collect_core_assets():
    default = flask_util.collect_core_assets()
    assert default["css"] == ["css/octoprint.css"]
    assert default["less"] == []
    assert "js/app/client/base.js" in default["clientjs"]
    assert "js/app/viewmodels/appearance.js" in default["js"]

    less = flask_util.collect_core_assets(preferred_stylesheet="less")
    assert less["less"] == ["less/octoprint.less"]
    assert less["css"] == []

    other = flask_util.collect_core_assets(preferred_stylesheet="sass")
    assert other["css"] == []
    assert other["less"] == []


def test_collect_plugin_assets(tmp_path):
    (tmp_path / "js").mkdir()
    (tmp_path / "js" / "a.js").write_text("js")
    (tmp_path / "css").mkdir()
    (tmp_path / "css" / "a.css").write_text("css")
    (tmp_path / "less").mkdir()
    (tmp_path / "less" / "a.less").write_text("less")

    bundled = mock.MagicMock()
    bundled._identifier = "bundled"
    bundled._plugin_info.bundled = True
    bundled.get_assets.return_value = {
        "js": ["js/a.js", "js/missing.js"],
        "css": ["css/a.css"],
        "less": ["less/a.less"],
    }
    bundled.get_asset_folder.return_value = str(tmp_path)

    external = mock.MagicMock()
    external._identifier = "external"
    external._plugin_info.bundled = False
    external.get_assets.side_effect = RuntimeError("broken")
    external.get_asset_folder.return_value = str(tmp_path)

    with mock.patch("octoprint.plugin.plugin_manager") as plugin_manager:
        plugin_manager.return_value.get_implementations.return_value = [
            bundled,
            external,
        ]

        assets = flask_util.collect_plugin_assets()

    assert dict(assets["bundled"]["js"]) == {"bundled": ["plugin/bundled/js/a.js"]}
    assert dict(assets["bundled"]["css"]) == {"bundled": ["plugin/bundled/css/a.css"]}
    assert dict(assets["bundled"]["less"]) == {}
    assert dict(assets["external"]["js"]) == {}

    with mock.patch("octoprint.plugin.plugin_manager") as plugin_manager:
        plugin_manager.return_value.get_implementations.return_value = [bundled]

        less_assets = flask_util.collect_plugin_assets(preferred_stylesheet="less")

    assert dict(less_assets["bundled"]["less"]) == {
        "bundled": ["plugin/bundled/less/a.less"]
    }
    assert dict(less_assets["bundled"]["css"]) == {}


def test_collect_plugin_assets_prefers_available_stylesheet(tmp_path):
    (tmp_path / "less").mkdir()
    (tmp_path / "less" / "a.less").write_text("less")

    plugin = mock.MagicMock()
    plugin._identifier = "plugin"
    plugin._plugin_info.bundled = True
    plugin.get_assets.return_value = {"less": ["less/a.less"]}
    plugin.get_asset_folder.return_value = str(tmp_path)

    with mock.patch("octoprint.plugin.plugin_manager") as plugin_manager:
        plugin_manager.return_value.get_implementations.return_value = [plugin]
        assets = flask_util.collect_plugin_assets(preferred_stylesheet="css")

    assert dict(assets["bundled"]["less"]) == {"plugin": ["plugin/plugin/less/a.less"]}


##~~ outbound request timing


def test_measure_outbound_request_accumulates(app):
    with app.test_request_context():
        with flask_util.measure_outbound_request():
            time.sleep(0.01)
        with flask_util.measure_outbound_request():
            time.sleep(0.01)

        assert flask.g.outbound_request_ms >= 20


def test_measure_outbound_request_without_request_context():
    # a background thread has no g, the helper must not raise
    with flask_util.measure_outbound_request():
        time.sleep(0.001)
