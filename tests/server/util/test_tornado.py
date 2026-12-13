"""
Unit tests for ``octoprint.server.util.tornado``.
"""

__author__ = "Gina Häußge <osd@foosel.net>"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2016 The OctoPrint Project - Released under terms of the AGPLv3 License"


import unittest

from ddt import data, ddt, unpack

##~~ _parse_header


@ddt
class ParseHeaderTest(unittest.TestCase):
    @data(
        ("form-data; filename=test.gco", "form-data", {"filename": "test.gco"}),
        ('form-data; filename="test.gco"', "form-data", {"filename": "test.gco"}),
        ("form-data; filename=test\\\\.gco", "form-data", {"filename": "test\\\\.gco"}),
        ('form-data; filename="test\\\\.gco"', "form-data", {"filename": "test\\.gco"}),
        (
            'form-data; filename="x\\"; name=\\"file.path\\"; z=\\"y"',
            "form-data",
            {"filename": 'x"; name="file.path"; z="y'},
        ),
        ("attachment", "attachment", {}),
        ('form-data; FILENAME="x.gco"', "form-data", {"filename": "x.gco"}),
        ("form-data; broken", "form-data", {}),
    )
    @unpack
    def test_parse_header_strip_quotes(self, value, expected_key, expected_dict):
        from octoprint.server.util.tornado import _parse_header

        actual_key, actual_dict = _parse_header(value)

        self.assertEqual(expected_key, actual_key)
        self.assertDictEqual(expected_dict, actual_dict)

    @data(
        ("form-data; filename=test.gco", "form-data", {"filename": "test.gco"}),
        ('form-data; filename="test.gco"', "form-data", {"filename": '"test.gco"'}),
        ("form-data; filename=test\\\\.gco", "form-data", {"filename": "test\\\\.gco"}),
        (
            'form-data; filename="test\\\\.gco"',
            "form-data",
            {"filename": '"test\\\\.gco"'},
        ),
        (
            "form-data; filename=iso-8859-1'en'test.gco",
            "form-data",
            {"filename": "iso-8859-1'en'test.gco"},
        ),
        (
            'form-data; filename="x\\"; name=\\"file.path\\"; z=\\"y"',
            "form-data",
            {"filename": '"x\\"; name=\\"file.path\\"; z=\\"y"'},
        ),
        (
            "form-data; filename*=UTF-8''%C2%A3.gco",
            "form-data",
            {"filename*": "UTF-8''%C2%A3.gco"},
        ),
    )
    @unpack
    def test_parse_header_leave_quotes(self, value, expected_key, expected_dict):
        from octoprint.server.util.tornado import _parse_header

        actual_key, actual_dict = _parse_header(value, strip_quotes=False)

        self.assertEqual(expected_key, actual_key)
        self.assertDictEqual(expected_dict, actual_dict)


##~~ _strip_value_quotes & _escape_quotes


@ddt
class QuotesHandlingTest(unittest.TestCase):
    @data(
        ("", ""),
        (None, None),
        ('"test.gco"', "test.gco"),
        ('"test".gco', '"test".gco'),
        ("test\\\\.gco", "test\\\\.gco"),
        ('"test\\\\.gco"', "test\\.gco"),
        ('"x\\"; name=\\"file.path\\"; z=\\"y"', 'x"; name="file.path"; z="y'),
        ('"unbalanced', '"unbalanced'),
        ('"test".gco', '"test".gco'),
    )
    @unpack
    def test_strip_value_quotes(self, value, expected):
        from octoprint.server.util.tornado import _strip_value_quotes

        actual = _strip_value_quotes(value)

        self.assertEqual(expected, actual)

    @data(
        ("", ""),
        (None, None),
        (b"test.gco", b'"test.gco"'),
        (b'test"123.gco', b'"test\\"123.gco"'),
        (b"test\\.gco", b'"test\\\\.gco"'),
        (b'x"; name="file.path"; z="y', b'"x\\"; name=\\"file.path\\"; z=\\"y"'),
    )
    @unpack
    def test_add_value_quotes(self, value, expected):
        from octoprint.server.util.tornado import _add_value_quotes

        actual = _add_value_quotes(value)

        self.assertEqual(expected, actual)


##~~ _extended_header_value


@ddt
class ExtendedHeaderValueTest(unittest.TestCase):
    @data(
        ("", ""),
        (None, None),
        ('"quoted-string"', "quoted-string"),
        ('"qüöted-string"', "qüöted-string"),
        ("iso-8859-1'en'%A3%20rates", "£ rates"),
        ("UTF-8''%c2%a3%20and%20%e2%82%ac%20rates", "£ and € rates"),
        ("utf-8'en'%c2%a3", "£"),
        ('"plain value"', "plain value"),
        ("plain value", "plain value"),
    )
    @unpack
    def test_extended_header_value(self, value, expected):
        from octoprint.server.util.tornado import _extended_header_value

        actual = _extended_header_value(value)

        self.assertEqual(expected, actual)


##~~ header_line_to_dict


def test_header_line_to_dict():
    from octoprint.server.util.tornado import header_line_to_dict

    headers = header_line_to_dict(
        "Content-Type: text/plain\r\nX-Test: some value\r\nX-Test: second"
    )

    assert headers["Content-Type"] == "text/plain"
    assert headers.get_list("X-Test") == ["some value", "second"]


##~~ response compression

HTML_BODY = b"<html><body>" + b"compress me " * 400 + b"</body></html>"
JSON_BODY = b'{"items":[' + b'"abcdef",' * 300 + b'"end"]}'


def _headers(content_type="text/html; charset=utf-8", length=None, **extra):
    from tornado.httputil import HTTPHeaders

    if length is None:
        length = len(HTML_BODY)
    headers = HTTPHeaders({"Content-Type": content_type})
    headers["Content-Length"] = str(length)
    for name, value in extra.items():
        headers[name.replace("_", "-")] = value
    return headers


def test_compressible_content_types():
    from octoprint.server.util.tornado import is_compressible_content_type

    assert is_compressible_content_type("text/html; charset=utf-8")
    assert is_compressible_content_type("text/plain")
    assert is_compressible_content_type("application/json")
    assert is_compressible_content_type("APPLICATION/JSON")
    assert is_compressible_content_type("image/svg+xml")
    assert not is_compressible_content_type("image/png")
    assert not is_compressible_content_type("application/zip")
    assert not is_compressible_content_type("text/event-stream")
    assert not is_compressible_content_type("")
    assert not is_compressible_content_type(None)


def test_accepts_gzip():
    from octoprint.server.util.tornado import accepts_gzip

    assert accepts_gzip("gzip")
    assert accepts_gzip("gzip, deflate, br")
    assert accepts_gzip("deflate, gzip")
    assert accepts_gzip("GZIP")
    assert accepts_gzip("x-gzip")
    assert accepts_gzip("gzip;q=0.5")
    assert accepts_gzip("*")
    assert not accepts_gzip(None)
    assert not accepts_gzip("")
    assert not accepts_gzip("identity")
    assert not accepts_gzip("gzip;q=0")
    assert not accepts_gzip("gzip;q=0.0, identity")
    assert not accepts_gzip("br;q=1.0, *;q=0")
    # an explicit entry wins over the wildcard
    assert not accepts_gzip("*;q=1, gzip;q=0")


def test_compress_response_body_gzips_and_keeps_the_validator():
    import gzip

    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(ETag='"v1"', Accept_Ranges="bytes")
    body = compress_response_body(200, headers, HTML_BODY, gzip_accepted=True)

    assert gzip.decompress(body) == HTML_BODY
    assert len(body) < len(HTML_BODY)
    assert headers["Content-Encoding"] == "gzip"
    assert headers["Content-Length"] == str(len(body))
    assert headers["ETag"] == '"v1"'
    assert headers["Vary"] == "Accept-Encoding"
    assert "Accept-Ranges" not in headers


def test_compress_response_body_without_gzip_support_only_adds_vary():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers()
    body = compress_response_body(200, headers, HTML_BODY, gzip_accepted=False)

    assert body is HTML_BODY
    assert "Content-Encoding" not in headers
    assert headers["Vary"] == "Accept-Encoding"


def test_compress_response_body_below_threshold():
    from octoprint.server.util.tornado import compress_response_body

    small = b"<html>small</html>"
    headers = _headers()
    body = compress_response_body(200, headers, small, gzip_accepted=True)

    assert body is small
    assert "Content-Encoding" not in headers
    assert headers["Vary"] == "Accept-Encoding"


def test_compress_response_body_keeps_other_vary_values():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(Vary="Origin")
    compress_response_body(200, headers, HTML_BODY, gzip_accepted=True)

    assert headers["Vary"] == "Origin, Accept-Encoding"


def test_compress_response_body_does_not_duplicate_vary():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(Vary="accept-encoding")
    compress_response_body(200, headers, HTML_BODY, gzip_accepted=True)

    assert headers["Vary"] == "accept-encoding"


def test_compress_response_body_skips_pre_encoded_bodies():
    import gzip

    from octoprint.server.util.tornado import compress_response_body

    encoded = gzip.compress(HTML_BODY)
    headers = _headers(**{"Content-Encoding": "gzip"})
    body = compress_response_body(200, headers, encoded, gzip_accepted=True)

    assert body is encoded
    assert headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(body) == HTML_BODY


def test_compress_response_body_skips_downloads():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(Content_Disposition='attachment; filename="test.html"')
    body = compress_response_body(200, headers, HTML_BODY, gzip_accepted=True)

    assert body is HTML_BODY
    assert "Content-Encoding" not in headers


def test_compress_response_body_respects_no_transform():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(Cache_Control="private, no-transform")
    body = compress_response_body(200, headers, HTML_BODY, gzip_accepted=True)

    assert body is HTML_BODY
    assert "Content-Encoding" not in headers


def test_compress_response_body_skips_streamed_responses():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers()
    body = compress_response_body(
        200, headers, HTML_BODY, gzip_accepted=True, whole_response=False
    )

    assert body is HTML_BODY
    assert "Content-Encoding" not in headers


def test_compress_response_body_skips_partial_content():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(**{"Content-Range": "bytes 0-9/100"})
    body = compress_response_body(206, headers, HTML_BODY, gzip_accepted=True)

    assert body is HTML_BODY
    assert "Content-Encoding" not in headers


def test_compress_response_body_gzips_ui_document_that_sets_a_cookie():
    from octoprint.server.util.tornado import compress_response_body

    # The UI sets the CSRF cookie on every response but reads it from the
    # cookie jar; the token never appears in the document.
    headers = _headers(**{"Set-Cookie": "csrf_token=csrf-secret; Path=/"})
    body = compress_response_body(200, headers, HTML_BODY, gzip_accepted=True)

    assert body is not HTML_BODY
    assert headers["Content-Encoding"] == "gzip"


def test_compress_response_body_skips_html_that_contains_the_cookie():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(**{"Set-Cookie": "csrf_token=csrf-secret; Path=/"})
    body = compress_response_body(
        200, headers, HTML_BODY + b"csrf-secret", gzip_accepted=True
    )

    assert body.endswith(b"csrf-secret")
    assert "Content-Encoding" not in headers


def test_compress_response_body_gzips_json_that_sets_a_cookie():
    from octoprint.server.util.tornado import compress_response_body

    # Session cookies are rewritten often; their value is never part of the
    # JSON the API returns.
    headers = _headers("application/json", **{"Set-Cookie": "session=secret; Path=/"})
    body = compress_response_body(200, headers, JSON_BODY, gzip_accepted=True)

    assert body is not JSON_BODY
    assert headers["Content-Encoding"] == "gzip"


def test_compress_response_body_skips_json_that_contains_the_cookie():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers("application/json", **{"Set-Cookie": "session=secret; Path=/"})
    body = compress_response_body(200, headers, JSON_BODY + b"secret", gzip_accepted=True)

    assert body.endswith(b"secret")
    assert "Content-Encoding" not in headers


def test_compress_response_body_quoted_cookie_value():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(**{"Set-Cookie": 'token="quoted-secret"; Path=/'})
    body = compress_response_body(
        200, headers, HTML_BODY + b"quoted-secret", gzip_accepted=True
    )

    assert body.endswith(b"quoted-secret")
    assert "Content-Encoding" not in headers


def test_compress_response_body_not_modified_keeps_vary_and_etag():
    from octoprint.server.util.tornado import compress_response_body

    headers = _headers(ETag='"v1"')
    body = compress_response_body(304, headers, b"", gzip_accepted=True)

    assert body == b""
    assert headers["ETag"] == '"v1"'
    assert headers["Vary"] == "Accept-Encoding"
    assert "Content-Encoding" not in headers
