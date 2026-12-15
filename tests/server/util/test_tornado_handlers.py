"""
Tests for the Tornado request handlers in ``octoprint.server.util.tornado``.

These spin up a real Tornado ``Application`` on an ephemeral port via
``tornado.testing.AsyncHTTPTestCase`` so that body parsing, header handling,
ranges and ETags are exercised end to end without needing OctoPrint's server.
"""

import gzip
import io
import os
import shutil
import tempfile
import zipfile
from unittest import mock

import pytest
import tornado.websocket
from tornado.httputil import HTTPHeaders, ResponseStartLine
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, HTTPError

from octoprint.server.util.tornado import (
    CompressionTransform,
    CorsSupportMixin,
    DeprecatedEndpointHandler,
    GeneratingDataHandler,
    GlobalHeaderTransform,
    LargeResponseHandler,
    StaticDataHandler,
    StaticZipBundleHandler,
    StorageThumbnailDownloadHandler,
    UploadStorageFallbackHandler,
    UrlProxyHandler,
    WsgiInputContainer,
)

CRLF = "\r\n"
BOUNDARY = "TestMultiPartBoundary1234567890"


def make_multipart(parts):
    """Build a multipart/form-data body from (name, filename, ctype, data)."""
    body = ""
    for name, filename, content_type, payload in parts:
        body += f"--{BOUNDARY}{CRLF}"
        if filename:
            body += (
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{filename}"{CRLF}'
            )
        else:
            body += f'Content-Disposition: form-data; name="{name}"{CRLF}'
        if content_type:
            body += f"Content-Type: {content_type}{CRLF}"
        body += CRLF + payload + CRLF
    body += f"--{BOUNDARY}--{CRLF}"
    return body.encode("utf-8")


def body_field(body, name):
    """Extract the value of a rewritten form field from a multipart body."""
    marker = b'name="%s"' % name.encode()
    start = body.index(marker)
    start = body.index(b"\r\n\r\n", start) + 4
    end = body.index(b"\r\n", start)
    return body[start:end].decode()


class _FallbackResponse:
    """Fallback that records the request and writes a fixed response."""

    def __init__(self):
        self.requests = []
        self.response_body = b"fallback"

    def __call__(self, request, body):
        record = {
            "body": body,
            "content_type": request.headers.get("Content-Type"),
            "content_length": request.headers.get("Content-Length"),
        }
        if b'name="file.path"' in body:
            temp_path = body_field(body, "file.path")
            record["temp_path"] = temp_path
            record["temp_path_exists"] = os.path.exists(temp_path)
            if os.path.exists(temp_path):
                with open(temp_path, "rb") as handle:
                    record["temp_content"] = handle.read()
        self.requests.append(record)

        request.connection.write_headers(
            ResponseStartLine("HTTP/1.1", 200, "OK"),
            HTTPHeaders(
                {
                    "Content-Type": "text/plain",
                    "Content-Length": str(len(self.response_body)),
                }
            ),
            chunk=self.response_body,
        )
        request.connection.finish()


class _RaisingFallback:
    def __init__(self):
        self.calls = 0

    def __call__(self, request, body):
        self.calls += 1
        raise RuntimeError("fallback exploded")


class UploadStorageFallbackHandlerTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.fallback = _FallbackResponse()
        self.failing_fallback = _RaisingFallback()
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [
                (
                    r"/upload",
                    UploadStorageFallbackHandler,
                    {"fallback": self.fallback},
                ),
                (
                    r"/scoped",
                    UploadStorageFallbackHandler,
                    {"fallback": self.fallback, "path": self.tmpdir},
                ),
                (
                    r"/failing",
                    UploadStorageFallbackHandler,
                    {"fallback": self.failing_fallback, "path": self.tmpdir},
                ),
                (
                    r"/limited",
                    UploadStorageFallbackHandler,
                    {
                        "fallback": self.fallback,
                        "max_part_size": 100,
                        "max_part_header_size": 80,
                    },
                ),
                (
                    r"/cleanup",
                    UploadStorageFallbackHandler,
                    {
                        "fallback": self.fallback,
                        "file_prefix": "octoprint-usfh-cleanup-",
                    },
                ),
            ]
        )

    def post_multipart(self, path, parts):
        return self.fetch(
            path,
            method="POST",
            body=make_multipart(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"},
        )

    def test_get_without_body(self):
        response = self.fetch("/upload")

        assert response.code == 200
        assert response.body == b"fallback"
        assert len(self.fallback.requests) == 1
        assert self.fallback.requests[0]["body"] == b""

    def test_plain_post_body(self):
        response = self.fetch("/upload", method="POST", body=b"hello")

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert record["body"] == b"hello"
        assert record["content_length"] == "5"

    def test_multipart_file_is_rewritten(self):
        response = self.post_multipart(
            "/upload",
            [
                ("file", "test.gcode", "text/plain", "G28"),
                ("select", None, None, "true"),
            ],
        )

        assert response.code == 200
        assert response.body == b"fallback"

        record = self.fallback.requests[-1]
        body = record["body"]
        assert b'name="file.name"' in body
        assert b"test.gcode" in body
        assert b'name="file.path"' in body
        assert b'name="file.size"' in body
        assert b'name="file.content_type"' in body
        assert b'name="select"' in body
        assert b"\r\n\r\ntrue\r\n" in body
        assert record["content_type"].startswith("multipart/form-data; boundary=")
        assert "MultiPartBoundary-" in record["content_type"]
        assert record["content_length"] == str(len(body))

        assert record["temp_path_exists"] is True
        assert record["temp_content"] == b"G28"
        assert not os.path.exists(record["temp_path"])

    def test_multipart_file_without_content_type(self):
        response = self.post_multipart("/upload", [("file", "test.gcode", None, "G28")])

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert b'name="file.name"' in record["body"]
        assert b'name="file.content_type"' not in record["body"]

    def test_multipart_form_field_without_filename(self):
        response = self.post_multipart(
            "/upload", [("foldername", None, None, "myfolder")]
        )

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert b'name="foldername"' in record["body"]
        assert b"myfolder" in record["body"]
        assert b'name="foldername.name"' not in record["body"]

    def test_scoped_temp_folder_accepted(self):
        response = self.post_multipart(
            "/scoped", [("file", "test.gcode", "text/plain", "G28")]
        )

        assert response.code == 200
        record = self.fallback.requests[-1]
        assert record["temp_path"].startswith(self.tmpdir)

    def test_reserved_query_field_is_rejected(self):
        response = self.fetch(
            "/upload?file.path=/etc/passwd", method="POST", body=b"hello"
        )

        assert response.code == 400
        assert self.fallback.requests == []

    def test_reserved_multipart_field_is_rejected_and_cleaned_up(self):
        prefix = os.path.join(tempfile.gettempdir(), "octoprint-usfh-cleanup-")

        response = self.post_multipart(
            "/cleanup",
            [
                ("file", "test.gcode", "text/plain", "G28"),
                ("file.path", None, None, "/etc/passwd"),
            ],
        )

        assert response.code == 400
        assert not [
            entry
            for entry in os.listdir(tempfile.gettempdir())
            if entry.startswith(os.path.basename(prefix))
        ]

    def test_missing_boundary_is_rejected(self):
        response = self.fetch(
            "/upload",
            method="POST",
            body=b"hello",
            headers={"Content-Type": "multipart/form-data"},
        )

        assert response.code == 400
        assert self.fallback.requests == []

    def test_non_file_part_too_large(self):
        response = self.post_multipart("/limited", [("data", None, None, "x" * 101)])

        assert response.code == 400
        assert self.fallback.requests == []

    def test_part_header_too_large(self):
        response = self.post_multipart("/limited", [("x" * 100, None, None, "value")])

        assert response.code == 400
        assert self.fallback.requests == []

    def test_too_many_parts(self):
        parts = [
            (f"field{index}", None, None, "x")
            for index in range(UploadStorageFallbackHandler.MAX_PARTS + 1)
        ]
        response = self.post_multipart("/upload", parts)

        assert response.code == 400
        assert self.fallback.requests == []

    def test_fallback_exception_returns_500_and_cleans_up(self):
        response = self.post_multipart(
            "/failing", [("file", "test.gcode", "text/plain", "G28")]
        )

        assert response.code == 500
        assert self.failing_fallback.calls == 1
        assert os.listdir(self.tmpdir) == []


class LargeResponseHandlerTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

        with open(os.path.join(self.tmpdir, "test.txt"), "wb") as handle:
            handle.write(b"0123456789")

        original = b"0123456789" * 100
        with open(os.path.join(self.tmpdir, "pre.txt"), "wb") as handle:
            handle.write(original)
        with open(os.path.join(self.tmpdir, "pre.txt.gz"), "wb") as handle:
            handle.write(gzip.compress(original))
        self.original = original

        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [
                (
                    r"/files/(.*)",
                    LargeResponseHandler,
                    {"path": self.tmpdir},
                ),
                (
                    r"/attach/(.*)",
                    LargeResponseHandler,
                    {
                        "path": self.tmpdir,
                        "as_attachment": True,
                        "allow_client_caching": False,
                        "name_generator": lambda path: "download.bin",
                    },
                ),
                (
                    r"/custom/(.*)",
                    LargeResponseHandler,
                    {
                        "path": self.tmpdir,
                        "etag_generator": lambda handler: "custom",
                    },
                ),
                (
                    r"/none/(.*)",
                    LargeResponseHandler,
                    {
                        "path": self.tmpdir,
                        "etag_generator": lambda handler: None,
                    },
                ),
                (
                    r"/pre/(.*)",
                    LargeResponseHandler,
                    {"path": self.tmpdir, "is_pre_compressed": True},
                ),
                (
                    r"/stream/(.*)",
                    LargeResponseHandler,
                    {"path": self.tmpdir, "stream_body": True},
                ),
            ]
        )

    def test_get_sets_etag_and_original_size(self):
        response = self.fetch("/files/test.txt")

        assert response.code == 200
        assert response.body == b"0123456789"
        assert response.headers["Content-Type"].startswith("text/plain")
        assert response.headers["ETag"].startswith('"')
        assert response.headers["X-Original-Content-Length"] == "10"

    def test_range_request(self):
        response = self.fetch("/files/test.txt", headers={"Range": "bytes=2-4"})

        assert response.code == 206
        assert response.body == b"234"
        assert response.headers["Content-Range"] == "bytes 2-4/10"
        assert response.headers["Content-Length"] == "3"

    def test_if_none_match_returns_not_modified(self):
        first = self.fetch("/files/test.txt")
        response = self.fetch(
            "/files/test.txt", headers={"If-None-Match": first.headers["ETag"]}
        )

        assert response.code == 304

    def test_attachment_and_cache_headers(self):
        response = self.fetch("/attach/test.txt")

        assert response.code == 200
        assert 'filename="download.bin"' in response.headers["Content-Disposition"]
        assert response.headers["Cache-Control"] == (
            "max-age=0, must-revalidate, private"
        )
        assert response.headers["Expires"] == "-1"
        assert response.headers["X-Original-Content-Length"] == "10"

    def test_custom_etag_generator(self):
        response = self.fetch("/custom/test.txt")

        assert response.code == 200
        assert response.headers["ETag"] == '"custom"'

    def test_precompressed_asset(self):
        response = self.fetch("/pre/pre.txt", headers={"Accept-Encoding": "gzip"})

        assert response.code == 200
        assert response.body == self.original
        assert response.headers["Content-Type"].startswith("text/plain")
        assert response.headers["X-Consumed-Content-Encoding"] == "gzip"

    def test_precompressed_missing_falls_back_to_plain(self):
        response = self.fetch("/pre/test.txt", headers={"Accept-Encoding": "gzip"})

        assert response.code == 200
        assert response.body == b"0123456789"
        assert "X-Consumed-Content-Encoding" not in response.headers

    def test_stream_body_has_no_etag(self):
        response = self.fetch("/stream/test.txt")

        assert response.code == 200
        assert response.body == b"0123456789"
        assert "ETag" not in response.headers
        assert response.headers["X-Original-Content-Length"] == "10"

    def test_etag_generator_may_return_none(self):
        response = self.fetch("/none/test.txt")

        assert response.code == 200
        assert "ETag" not in response.headers


def test_large_response_original_path_strips_only_suffix():
    handler = object.__new__(LargeResponseHandler)
    handler._is_pre_compressed = True
    handler.absolute_path = os.path.join("some", "dir", "octoprint.org.gz")

    assert handler.original_absolute_path == os.path.join("some", "dir", "octoprint.org")


def test_should_use_precompressed():
    handler = object.__new__(LargeResponseHandler)
    handler._is_pre_compressed = True
    handler.request = mock.Mock(headers={"Accept-Encoding": "gzip, deflate"})
    assert handler.should_use_precompressed() is True

    handler.request = mock.Mock(headers={})
    assert handler.should_use_precompressed() is False

    handler._is_pre_compressed = False
    handler.request = mock.Mock(headers={"Accept-Encoding": "gzip"})
    assert handler.should_use_precompressed() is False


def test_compute_etag_defaults_to_content_version(tmp_path):
    path = tmp_path / "file.txt"
    path.write_text("data")

    handler = object.__new__(LargeResponseHandler)
    handler._etag_generator = None
    handler.absolute_path = str(path)

    assert handler.compute_etag() == f'"{int(os.stat(path).st_mtime)}"'


class CorsSupportMixinTest(AsyncHTTPTestCase):
    def get_app(self):
        class CorsHandler(CorsSupportMixin):
            ENABLE_CORS = True

            def get(self):
                self.write("ok")

        class NoCorsHandler(CorsSupportMixin):
            ENABLE_CORS = False

            def get(self):
                self.write("ok")

        return Application(
            [
                (r"/cors", CorsHandler),
                (r"/no-cors", NoCorsHandler),
            ]
        )

    def test_get_origin_is_echoed(self):
        response = self.fetch("/cors", headers={"Origin": "http://example.com"})

        assert response.code == 200
        assert response.headers["Access-Control-Allow-Origin"] == "http://example.com"

    def test_options_preflight(self):
        response = self.fetch(
            "/cors",
            method="OPTIONS",
            headers={
                "Origin": "http://example.com",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Api-Key",
            },
        )

        assert response.code == 204
        assert response.headers["Access-Control-Allow-Origin"] == "http://example.com"
        assert response.headers["Access-Control-Allow-Methods"] == "GET"
        assert response.headers["Access-Control-Max-Age"] == "10"
        assert response.headers["Access-Control-Allow-Headers"] == "X-Api-Key"

    def test_cors_disabled(self):
        response = self.fetch("/no-cors", headers={"Origin": "http://example.com"})

        assert response.code == 200
        assert "Access-Control-Allow-Origin" not in response.headers


class SimpleHandlersTest(AsyncHTTPTestCase):
    def get_app(self):
        def validate(request):
            raise HTTPError(403)

        return Application(
            [
                (
                    r"/static",
                    StaticDataHandler,
                    {"data": "hello", "content_type": "text/plain"},
                ),
                (
                    r"/generate",
                    GeneratingDataHandler,
                    {
                        "generator": lambda: [b"a", b"b"],
                        "content_type": "application/octet-stream",
                        "as_attachment": "file.bin",
                    },
                ),
                (
                    r"/generate-denied",
                    GeneratingDataHandler,
                    {
                        "generator": lambda: [b"a"],
                        "access_validation": validate,
                    },
                ),
                (
                    r"/old/(.*)",
                    DeprecatedEndpointHandler,
                    {"url": "/new/{0}"},
                ),
                (
                    r"/zip",
                    StaticZipBundleHandler,
                    {
                        "files": [
                            {"name": "a.txt", "content": b"aaa"},
                            {"name": "b.txt", "content": b"bbb"},
                        ],
                        "attachment_name": "bundle.zip",
                    },
                ),
            ]
        )

    def test_static_data_handler(self):
        response = self.fetch("/static")

        assert response.code == 200
        assert response.body == b"hello"
        assert response.headers["Content-Type"] == "text/plain"

    def test_generating_data_handler(self):
        response = self.fetch("/generate")

        assert response.code == 200
        assert response.body == b"ab"
        assert response.headers["Content-Type"] == "application/octet-stream"
        assert response.headers["Content-Disposition"] == (
            "attachment; filename=file.bin"
        )

    def test_generating_data_handler_access_validation(self):
        response = self.fetch("/generate-denied")

        assert response.code == 403

    def test_deprecated_endpoint_redirects_permanently(self):
        response = self.fetch("/old/some/path", follow_redirects=False)

        assert response.code == 301
        assert response.headers["Location"] == "/new/some/path"

    def test_static_zip_bundle(self):
        response = self.fetch("/zip")

        assert response.code == 200
        assert response.headers["Content-Type"] == "application/zip"
        assert response.headers["Content-Disposition"] == (
            'attachment; filename="bundle.zip"'
        )

        with zipfile.ZipFile(io.BytesIO(response.body)) as bundle:
            assert sorted(bundle.namelist()) == ["a.txt", "b.txt"]
            assert bundle.read("a.txt") == b"aaa"
            assert bundle.read("b.txt") == b"bbb"

    def test_static_zip_requires_attachment_name(self):
        handler = object.__new__(StaticZipBundleHandler)

        with pytest.raises(ValueError):
            handler.initialize(as_attachment=True)


class TestHelperHandlers:
    def test_url_proxy_get_filename(self):
        handler = object.__new__(UrlProxyHandler)
        handler._basename = None
        assert handler.get_filename("image/png") is None

        handler._basename = "download"
        assert handler.get_filename("image/png") == "download.png"
        assert handler.get_filename("image/png; charset=binary") == "download.png"
        assert handler.get_filename("application/x-doesnotexist") is None

    @pytest.mark.parametrize(
        "value, expected",
        [
            pytest.param("100x200", True, id="valid"),
            pytest.param("1x1", True, id="minimal"),
            pytest.param("100X200", False, id="uppercase x"),
            pytest.param("100200", False, id="no separator"),
            pytest.param("100x200x300", False, id="too many parts"),
            pytest.param("x200", False, id="missing width"),
            pytest.param("", False, id="empty"),
        ],
    )
    def test_thumbnail_size_pattern(self, value, expected):
        pattern = StorageThumbnailDownloadHandler.SIZEHINT_PATTERN

        assert bool(pattern.fullmatch(value)) is expected


def build_wsgi_request(headers=None):
    request = mock.MagicMock()
    request.method = "POST"
    request.path = "/upload/a%20b"
    request.query = "x=1"
    request.remote_ip = "127.0.0.1"
    request.version = "HTTP/1.1"
    request.protocol = "https"
    request.host = "example.com:8443"
    request.body = b"body"
    request.connection.context._orig_remote_ip = "10.0.0.1"
    request.headers = HTTPHeaders(headers or {})
    return request


def test_wsgi_environ():
    request = build_wsgi_request(
        {
            "Content-Type": "text/plain",
            "Content-Length": "4",
            "Transfer-Encoding": "chunked",
            "X-Test": "test",
        }
    )

    environ = WsgiInputContainer.environ(request)

    assert environ["REQUEST_METHOD"] == "POST"
    assert environ["PATH_INFO"] == "/upload/a b"
    assert environ["QUERY_STRING"] == "x=1"
    assert environ["REMOTE_ADDR"] == "127.0.0.1"
    assert environ["ORIG_REMOTE_ADDR"] == "10.0.0.1"
    assert environ["SERVER_NAME"] == "example.com"
    assert environ["SERVER_PORT"] == "8443"
    assert environ["wsgi.url_scheme"] == "https"
    assert environ["CONTENT_TYPE"] == "text/plain"
    assert environ["CONTENT_LENGTH"] == "4"
    assert environ["HTTP_X_TEST"] == "test"
    assert "HTTP_TRANSFER_ENCODING" not in environ
    assert environ["wsgi.input"].read() == b"body"

    # these headers are moved into the WSGI environment and removed
    assert "Content-Type" not in request.headers
    assert "Content-Length" not in request.headers
    assert "Transfer-Encoding" not in request.headers


def test_wsgi_environ_body_override():
    request = build_wsgi_request()
    request.headers = HTTPHeaders()

    environ = WsgiInputContainer.environ(request, body=b"override")

    assert environ["wsgi.input"].read() == b"override"
    assert environ["SERVER_PORT"] == "8443"


def test_wsgi_environ_default_ports():
    request = build_wsgi_request()
    request.host = "example.com"
    request.protocol = "http"
    request.headers = HTTPHeaders()

    environ = WsgiInputContainer.environ(request)

    assert environ["SERVER_NAME"] == "example.com"
    assert environ["SERVER_PORT"] == "80"


##~~ response compression


HTML_BODY = b"<html><body>" + b"compress me " * 400 + b"</body></html>"
JSON_BODY = b'{"items":[' + b'"abcdef",' * 300 + b'"end"]}'
SMALL_BODY = b"<html><body>small</body></html>"
PNG_BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 4096


def _wsgi_app(body, content_type="text/html; charset=utf-8", headers=None, etag=None):
    """Build a WSGI app answering every request with a fixed response."""

    def app(environ, start_response):
        if etag is not None and environ.get("HTTP_IF_NONE_MATCH") == etag:
            start_response("304 Not Modified", [("ETag", etag)])
            return [b""]

        response_headers = [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
        ]
        response_headers.extend(headers or [])
        if etag is not None:
            response_headers.append(("ETag", etag))
        start_response("200 OK", response_headers)
        return [body]

    return app


class _StreamingHandler(tornado.web.RequestHandler):
    """Writes and flushes in several chunks, like a download handler."""

    async def get(self):
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        for chunk in (b"a" * 2048, b"b" * 2048):
            self.write(chunk)
            await self.flush()
        self.finish()


class _EtagHandler(tornado.web.RequestHandler):
    def get(self):
        if self.request.headers.get("If-None-Match") == '"v1"':
            self.set_status(304)
            self.set_header("ETag", '"v1"')
            return

        self.set_header("ETag", '"v1"')
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.finish(HTML_BODY)


class _EchoWebSocket(tornado.websocket.WebSocketHandler):
    def check_origin(self, origin):
        return True

    def open(self):
        self.write_message("hello")

    def on_message(self, message):
        self.write_message("echo:" + message)


def _compression_app(wsgi_responses, compress=True):
    def wsgi_app(environ, start_response):
        return wsgi_responses[environ["PATH_INFO"]](environ, start_response)

    transforms = []
    if compress:
        transforms.append(CompressionTransform)
    transforms.append(
        GlobalHeaderTransform.for_headers("TestGlobalHeaderTransform", headers={})
    )

    return Application(
        [
            (r"/stream", _StreamingHandler),
            (r"/tornado-etag", _EtagHandler),
            (r"/ws", _EchoWebSocket),
            (
                r".*",
                UploadStorageFallbackHandler,
                {"fallback": WsgiInputContainer(wsgi_app, compress_responses=compress)},
            ),
        ],
        transforms=transforms,
    )


def _wsgi_responses():
    return {
        "/html": _wsgi_app(HTML_BODY),
        "/json": _wsgi_app(JSON_BODY, "application/json"),
        "/small": _wsgi_app(SMALL_BODY),
        "/png": _wsgi_app(PNG_BODY, "image/png"),
        "/cookie": _wsgi_app(
            HTML_BODY, headers=[("Set-Cookie", "csrf_token=csrf-secret; Path=/")]
        ),
        "/cookie-echo": _wsgi_app(
            HTML_BODY + b"csrf-secret",
            headers=[("Set-Cookie", "csrf_token=csrf-secret; Path=/")],
        ),
        "/cookie-json": _wsgi_app(
            JSON_BODY,
            "application/json",
            headers=[("Set-Cookie", "session=a-session-token; Path=/")],
        ),
        "/cookie-json-echo": _wsgi_app(
            JSON_BODY + b"a-session-token",
            "application/json",
            headers=[("Set-Cookie", "session=a-session-token; Path=/")],
        ),
        "/download": _wsgi_app(
            HTML_BODY,
            headers=[("Content-Disposition", 'attachment; filename="test.html"')],
        ),
        "/no-transform": _wsgi_app(
            HTML_BODY, headers=[("Cache-Control", "private, no-transform")]
        ),
        "/pre": _wsgi_app(
            gzip.compress(HTML_BODY),
            headers=[("Content-Encoding", "gzip")],
        ),
        "/etag": _wsgi_app(HTML_BODY, etag='"v1"'),
    }


class CompressionTest(AsyncHTTPTestCase):
    def get_app(self):
        return _compression_app(_wsgi_responses())

    def fetch_raw(self, path, headers=None):
        return self.fetch(
            path,
            headers={"Accept-Encoding": "gzip", **(headers or {})},
            decompress_response=False,
        )

    def test_html_is_gzipped(self):
        response = self.fetch_raw("/html")

        assert response.code == 200
        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == HTML_BODY
        assert response.headers["Content-Length"] == str(len(response.body))
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_html_is_not_gzipped_without_gzip_support(self):
        response = self.fetch_raw("/html", {"Accept-Encoding": "identity"})

        assert response.code == 200
        assert "Content-Encoding" not in response.headers
        assert response.body == HTML_BODY
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_json_is_gzipped(self):
        response = self.fetch_raw("/json")

        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == JSON_BODY

    def test_short_response_is_not_gzipped(self):
        response = self.fetch_raw("/small")

        assert "Content-Encoding" not in response.headers
        assert response.body == SMALL_BODY
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_incompressible_type_is_not_gzipped(self):
        response = self.fetch_raw("/png")

        assert "Content-Encoding" not in response.headers
        assert response.body == PNG_BODY
        assert "Vary" not in response.headers

    def test_ui_document_that_sets_a_cookie_is_gzipped(self):
        response = self.fetch_raw("/cookie")

        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == HTML_BODY
        assert response.headers["Set-Cookie"] == "csrf_token=csrf-secret; Path=/"

    def test_document_that_contains_its_cookie_is_not_gzipped(self):
        response = self.fetch_raw("/cookie-echo")

        assert "Content-Encoding" not in response.headers
        assert response.body == HTML_BODY + b"csrf-secret"

    def test_json_that_sets_a_cookie_is_gzipped(self):
        response = self.fetch_raw("/cookie-json")

        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == JSON_BODY

    def test_json_that_contains_its_cookie_is_not_gzipped(self):
        response = self.fetch_raw("/cookie-json-echo")

        assert "Content-Encoding" not in response.headers
        assert response.body == JSON_BODY + b"a-session-token"

    def test_download_is_not_gzipped(self):
        response = self.fetch_raw("/download")

        assert "Content-Encoding" not in response.headers
        assert response.body == HTML_BODY

    def test_no_transform_is_respected(self):
        response = self.fetch_raw("/no-transform")

        assert "Content-Encoding" not in response.headers
        assert response.body == HTML_BODY

    def test_pre_encoded_body_is_not_gzipped_twice(self):
        response = self.fetch_raw("/pre")

        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == HTML_BODY
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_not_modified_keeps_validator_and_vary(self):
        first = self.fetch_raw("/etag")
        etag = first.headers["ETag"]
        response = self.fetch_raw("/etag", {"If-None-Match": etag})

        assert response.code == 304
        assert response.body == b""
        assert response.headers["ETag"] == etag
        assert "Accept-Encoding" in response.headers["Vary"]
        assert "Content-Encoding" not in response.headers

    def test_tornado_handler_response_is_gzipped(self):
        response = self.fetch_raw("/tornado-etag")

        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == HTML_BODY
        assert response.headers["ETag"] == '"v1"'

    def test_tornado_not_modified_keeps_vary(self):
        response = self.fetch_raw("/tornado-etag", {"If-None-Match": '"v1"'})

        assert response.code == 304
        assert response.headers["ETag"] == '"v1"'
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_streamed_response_is_not_gzipped(self):
        response = self.fetch_raw("/stream")

        assert response.code == 200
        assert "Content-Encoding" not in response.headers
        assert response.body == b"a" * 2048 + b"b" * 2048
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_websocket_traffic_is_unaffected(self):
        async def run():
            connection = await tornado.websocket.websocket_connect(
                self.get_url("/ws").replace("http://", "ws://")
            )
            try:
                first = await connection.read_message()
                connection.write_message("ping")
                second = await connection.read_message()
            finally:
                connection.close()
            return first, second

        first, second = self.io_loop.run_sync(run, timeout=5)

        assert first == "hello"
        assert second == "echo:ping"


class CompressionDisabledTest(AsyncHTTPTestCase):
    def get_app(self):
        return _compression_app(_wsgi_responses(), compress=False)

    def test_setting_off_sends_everything_identity_encoded(self):
        response = self.fetch(
            "/html",
            headers={"Accept-Encoding": "gzip"},
            decompress_response=False,
        )

        assert "Content-Encoding" not in response.headers
        assert response.body == HTML_BODY
        assert "Vary" not in response.headers

    def test_setting_off_keeps_tornado_handler_uncompressed(self):
        response = self.fetch(
            "/tornado-etag",
            headers={"Accept-Encoding": "gzip"},
            decompress_response=False,
        )

        assert "Content-Encoding" not in response.headers
        assert response.body == HTML_BODY


class CompressionStaticAssetTest(AsyncHTTPTestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.original = b"/* javascript */\n" + b"var x = 'y';\n" * 20000
        with open(os.path.join(self.tmpdir, "app.js"), "wb") as handle:
            handle.write(self.original)
        with open(os.path.join(self.tmpdir, "app.js.gz"), "wb") as handle:
            handle.write(gzip.compress(self.original))
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def get_app(self):
        return Application(
            [
                (
                    r"/pre/(.*)",
                    LargeResponseHandler,
                    {"path": self.tmpdir, "is_pre_compressed": True},
                ),
                (
                    r"/stream/(.*)",
                    LargeResponseHandler,
                    {"path": self.tmpdir, "stream_body": True},
                ),
            ],
            transforms=[CompressionTransform],
        )

    def test_precompressed_asset_is_not_double_encoded(self):
        response = self.fetch(
            "/pre/app.js",
            headers={"Accept-Encoding": "gzip"},
            decompress_response=False,
        )

        assert response.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(response.body) == self.original
        assert "Accept-Encoding" in response.headers["Vary"]

    def test_streamed_static_file_is_not_gzipped(self):
        response = self.fetch(
            "/stream/app.js",
            headers={"Accept-Encoding": "gzip"},
            decompress_response=False,
        )

        assert "Content-Encoding" not in response.headers
        assert response.body == self.original
