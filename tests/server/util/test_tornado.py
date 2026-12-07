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
