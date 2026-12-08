"""Tests for version helpers without doctest coverage."""

import importlib.metadata

import pytest
from packaging.specifiers import SpecifierSet
from packaging.version import Version

import octoprint
import octoprint.util.version as version_util


def test_get_package_version():
    assert version_util.get_package_version("pip") == importlib.metadata.version("pip")


def test_get_package_version_unknown():
    with pytest.raises(importlib.metadata.PackageNotFoundError):
        version_util.get_package_version("definitely-not-a-package-xyz")


def test_safe_get_package_version():
    assert version_util.safe_get_package_version("pip") == importlib.metadata.version(
        "pip"
    )


@pytest.mark.parametrize("default", [None, "0.0.0"])
def test_safe_get_package_version_unknown(default):
    assert (
        version_util.safe_get_package_version("definitely-not-a-package-xyz", default)
        == default
    )


def test_parse_specifier():
    specifier = version_util.parse_specifier(">=1.2,<2")

    assert isinstance(specifier, SpecifierSet)
    assert Version("1.5") in specifier


@pytest.mark.parametrize(
    "version,specifier,expected",
    [
        ("1.5", ">=1.2", True),
        (Version("1.5"), ">=1.2", True),
        ("1.5", SpecifierSet(">=1.2"), True),
        ("1.0", ">=1.2", False),
        ("1.0", "", True),
    ],
)
def test_is_version_compatible(version, specifier, expected):
    assert version_util.is_version_compatible(version, specifier) is expected


@pytest.mark.parametrize(
    "compat,expected",
    [
        ("", True),
        (">=3.0", True),
        ("<3.0", False),
    ],
)
def test_is_python_compatible(compat, expected):
    assert version_util.is_python_compatible(compat, python_version="3.11.4") is expected


@pytest.mark.parametrize(
    "entries,version,expected",
    [
        ((), "2.0.0", True),
        (("2.0",), "2.1.0", True),
        (("2.0",), "1.9.0", False),
        (("2.0", ">=2.1.0"), "2.1.0", True),
        (("!=2.1.0", ">=3.0"), "2.1.0", False),
    ],
)
def test_is_octoprint_compatible(entries, version, expected):
    assert (
        version_util.is_octoprint_compatible(*entries, octoprint_version=version)
        is expected
    )


def test_is_octoprint_compatible_logs_invalid_specifier(caplog):
    assert not version_util.is_octoprint_compatible(">=>=", octoprint_version="2.0.0")
    assert "Something is wrong with this compatibility string" in caplog.text


def test_get_octoprint_version_string_matches_module():
    assert version_util.get_octoprint_version_string() == octoprint.__version__


def test_get_octoprint_version_is_comparable():
    version = version_util.get_octoprint_version()

    assert isinstance(version, Version)


def test_get_python_version_is_comparable():
    version = version_util.get_python_version()

    assert isinstance(version, Version)
    assert version.major == 3
