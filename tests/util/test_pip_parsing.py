"""Tests for pip output parsing and install command cleaning."""

import site

import pytest
from packaging.version import parse as parse_version

import octoprint.util.pip as pip_util
from octoprint.util.pip import PipCaller


@pytest.mark.parametrize(
    "lines,expected",
    [
        ([], ""),
        (["Collecting foo"], ""),
        (["Successfully installed foo-1.0"], "Successfully installed foo-1.0"),
        (["Could not install packages"], "Could not install packages"),
        (
            [
                "Successfully installed foo-1.0",
                "Something unrelated",
                "Could not install packages due to an OSError",
                "trailing line",
            ],
            "Could not install packages due to an OSError",
        ),
    ],
)
def test_get_result_line(lines, expected):
    assert pip_util.get_result_line(lines) == expected


@pytest.mark.parametrize(
    "lines,expected",
    [
        ([], False),
        (["Requirement already satisfied: foo"], True),
        (
            [
                "Requirement already satisfied: foo",
                "ERROR: something went wrong",
            ],
            False,
        ),
        (
            [
                "Requirement already satisfied: foo",
                "Successfully installed bar-1.0",
            ],
            False,
        ),
        (["Successfully installed bar-1.0"], False),
    ],
)
def test_is_already_installed(lines, expected):
    assert pip_util.is_already_installed(lines) is expected


@pytest.mark.parametrize(
    "lines,expected",
    [
        ([], False),
        (["foo requires a different Python: 3.6.0 not in '>=3.7'"], True),
        (["SyntaxError: invalid syntax"], True),
        (["Successfully installed foo-1.0"], False),
    ],
)
def test_is_python_mismatch(lines, expected):
    assert pip_util.is_python_mismatch(lines) is expected


@pytest.mark.parametrize(
    "lines,expected",
    [
        ([], False),
        (["FileNotFoundError: /foo/bar.egg: No such file or directory"], True),
        (["The system cannot find the file specified: 'foo.egg'"], True),
        (["No such file or directory"], False),
        (["foo.egg is fine"], False),
    ],
)
def test_is_egg_problem(lines, expected):
    assert pip_util.is_egg_problem(lines) is expected


@pytest.mark.parametrize(
    "pip_command,args,expected",
    [
        ("pip", ("install", "foo"), ["pip", "install", "foo"]),
        (
            ["python", "-m", "pip"],
            ("install", "foo"),
            ["python", "-m", "pip", "install", "foo"],
        ),
        ("pip", (), ["pip"]),
    ],
)
def test_to_sarge_command(pip_command, args, expected):
    assert PipCaller.to_sarge_command(pip_command, *args) == expected


@pytest.mark.parametrize(
    "version,flags,expected",
    [
        # modern pip keeps everything
        (
            "25.0",
            ["--process-dependency-links", "--no-cache-dir"],
            ["--process-dependency-links", "--no-cache-dir"],
        ),
        # old pip does not understand the flags
        ("1.4.0", ["--process-dependency-links"], []),
        ("1.5.0", ["--no-cache-dir"], ["--no-use-wheel"]),
        ("5.0.0", ["--disable-pip-version-check"], []),
    ],
)
def test_clean_install_command_strips_unsupported_flags(version, flags, expected):
    assert (
        PipCaller.clean_install_command(flags, parse_version(version), True, False, False)
        == expected
    )


def test_clean_install_command_adds_no_use_wheel_for_150():
    result = PipCaller.clean_install_command(
        ["install", "foo"], parse_version("1.5.0"), True, False, False
    )

    assert result == ["install", "foo", "--no-use-wheel"]


@pytest.mark.parametrize("use_user,force_user", [(True, False), (False, True)])
def test_clean_install_command_adds_user_outside_virtualenv(
    monkeypatch, use_user, force_user
):
    monkeypatch.setattr(site, "ENABLE_USER_SITE", True)

    result = PipCaller.clean_install_command(
        ["install", "foo"], parse_version("25.0"), False, use_user, force_user
    )

    assert result == ["install", "foo", "--user"]


def test_clean_install_command_does_not_add_user_without_reason(monkeypatch):
    monkeypatch.setattr(site, "ENABLE_USER_SITE", True)

    result = PipCaller.clean_install_command(
        ["install", "foo"], parse_version("25.0"), False, False, False
    )

    assert result == ["install", "foo"]


@pytest.mark.parametrize("virtual_env", [True, False])
def test_clean_install_command_removes_user_in_virtualenv(monkeypatch, virtual_env):
    monkeypatch.setattr(site, "ENABLE_USER_SITE", True)

    result = PipCaller.clean_install_command(
        ["install", "--user", "foo"],
        parse_version("25.0"),
        virtual_env,
        True,
        False,
    )

    if virtual_env:
        assert result == ["install", "foo"]
    else:
        assert result == ["install", "--user", "foo"]


def test_clean_install_command_removes_user_when_user_site_disabled(monkeypatch):
    monkeypatch.setattr(site, "ENABLE_USER_SITE", False)

    result = PipCaller.clean_install_command(
        ["install", "--user", "foo"], parse_version("25.0"), False, True, False
    )

    assert result == ["install", "foo"]


@pytest.mark.parametrize(
    "op,expected",
    [
        ("__lt__", True),
        ("__le__", True),
        ("__gt__", False),
        ("__ge__", False),
    ],
)
def test_comparisons_with_known_version(op, expected):
    caller = object.__new__(PipCaller)
    caller._version = parse_version("1.0.0")

    other = parse_version("2.0.0")

    assert getattr(caller, op)(other) is expected


@pytest.mark.parametrize("op", ["__lt__", "__le__", "__gt__", "__ge__"])
def test_comparisons_without_version_are_false(op):
    caller = object.__new__(PipCaller)
    caller._version = None

    assert getattr(caller, op)(parse_version("2.0.0")) is False
