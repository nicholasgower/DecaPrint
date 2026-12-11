__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2021 The OctoPrint Project - Released under terms of the AGPLv3 License"

import unittest
from unittest import mock

import ddt
from packaging.version import parse as parse_version


@ddt.ddt
class VersionUtilTest(unittest.TestCase):
    @ddt.data(
        ("1.6.0.dev303+g328853170.dirty", None, "1.6.0.dev303+g328853170.dirty"),
        ("1.6.0.dev303+g328853170.dirty", 0, "1.6.0"),
        ("1.6.0.dev303+g328853170.dirty", 1, "1.6"),
        ("1.6.0", 0, "1.6.0"),
        ("1.6.0", 23, "1.6.0"),
        ("1.6.0", -1, ValueError),
    )
    @ddt.unpack
    def test_get_comparable_version(self, version, cut, expected):
        from octoprint.util.version import get_comparable_version

        try:
            actual = get_comparable_version(version, cut=cut)
        except Exception as exc:
            if isinstance(expected, type) and isinstance(exc, expected):
                pass
            else:
                raise
        else:
            self.assertEqual(actual, parse_version(expected))

    def test_get_tag_ignores_non_version_tags(self):
        import os

        from octoprint import _version

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GIT_VERSION_TAG", None)
            with mock.patch.object(_version, "_git", return_value="2.0.2") as git:
                self.assertEqual(_version._get_tag(), "2.0.2")
                self.assertIn("--match", git.call_args.args)
                self.assertIn("[0-9]*", git.call_args.args)
                self.assertIn("v[0-9]*", git.call_args.args)

    def test_get_comparable_version_base(self):
        from octoprint.util.version import get_comparable_version

        actual = get_comparable_version("1.6.0.dev303+g328853170.dirty", base=True)
        self.assertEqual(actual, parse_version("1.6.0"))

    @ddt.data(
        ("1.6.0", "1.6.0"),
        ("v1.6.0", "1.6.0"),
        ("V1.6.0", "1.6.0"),
        ("1.6.0+", "1.6.0"),
        ("\t1.6.0  \r\n", "1.6.0"),
    )
    @ddt.unpack
    def test_normalize_version(self, version, expected):
        from octoprint.util.version import normalize_version

        actual = normalize_version(version)

        self.assertEqual(actual, expected)

    def test_is_development_octoprint_version_dev_version(self):
        from octoprint.util.version import is_development_octoprint_version

        self.assertTrue(is_development_octoprint_version("2.1.0.dev1+g1234"))

    def test_is_development_octoprint_version_packaged_release(self):
        from octoprint.util.version import is_development_octoprint_version

        with mock.patch(
            "octoprint._version._get_data_from_static_file",
            return_value={"version": "2.0.3"},
        ):
            self.assertFalse(is_development_octoprint_version("2.0.3"))

    def test_is_development_octoprint_version_source_checkout(self):
        from octoprint.util.version import is_development_octoprint_version

        with mock.patch(
            "octoprint._version._get_data_from_static_file", return_value=None
        ):
            self.assertTrue(is_development_octoprint_version("2.0.3"))

    def test_is_development_octoprint_version_missing_static_file(self):
        from octoprint.util.version import is_development_octoprint_version

        with mock.patch(
            "octoprint._version._get_data_from_static_file",
            side_effect=FileNotFoundError,
        ):
            self.assertTrue(is_development_octoprint_version("2.0.3"))
