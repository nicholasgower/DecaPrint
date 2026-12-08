"""Version checks that do not talk to GitHub or Forgejo."""

import sys

import pytest
import requests
import responses

from octoprint.plugins.softwareupdate.exceptions import (
    CannotCheckOffline,
    CannotUpdateOffline,
    ConfigurationInvalid,
    NetworkError,
)
from octoprint.plugins.softwareupdate.version_checks import (
    commandline,
    git_commit,
    httpheader,
    jsondata,
    pypi_release,
)

PACKAGE_URL = "https://pypi.org/simple/example"
HEADER_URL = "https://example.invalid/version"
JSON_URL = "https://example.invalid/data.json"

GIT = "git.cmd" if sys.platform == "win32" else "git"


def simple_files(*files):
    return {
        "files": [
            {"filename": filename, "requires-python": requires}
            for filename, requires in files
        ]
    }


# ~~ pypi_release


@pytest.fixture
def pypi_local(monkeypatch):
    monkeypatch.setattr(pypi_release, "safe_get_package_version", lambda package: "1.0.0")


@responses.activate
def test_pypi_release_picks_newest_stable(pypi_local):
    responses.add(
        responses.GET,
        PACKAGE_URL,
        json=simple_files(
            ("example-0.9.0.tar.gz", ">=3.7"),
            ("example-1.0.0-py3-none-any.whl", ">=3.7"),
            ("example-1.1.0rc1.tar.gz", ">=3.7"),
        ),
    )

    information, is_current = pypi_release.get_latest("target", {"package": "example"})

    assert information["local"] == {"name": "1.0.0", "value": "1.0.0"}
    assert information["remote"] == {"name": "1.0.0", "value": "1.0.0"}
    assert is_current is True


@responses.activate
def test_pypi_release_detects_update(pypi_local):
    responses.add(
        responses.GET, PACKAGE_URL, json=simple_files(("example-2.0.0.tar.gz", None))
    )

    information, is_current = pypi_release.get_latest("target", {"package": "example"})

    assert information["remote"]["value"] == "2.0.0"
    assert is_current is False


@responses.activate
def test_pypi_release_can_include_prereleases(pypi_local):
    responses.add(
        responses.GET,
        PACKAGE_URL,
        json=simple_files(("example-2.0.0rc1.tar.gz", None)),
    )

    information, _ = pypi_release.get_latest(
        "target", {"package": "example", "prerelease": True}
    )

    assert information["remote"]["value"] == "2.0.0rc1"


@responses.activate
def test_pypi_release_skips_incompatible_python(pypi_local):
    responses.add(
        responses.GET,
        PACKAGE_URL,
        json=simple_files(
            ("example-1.0.0.tar.gz", ">=99"),
            ("example-0.9.0.tar.gz", ">=3.7"),
        ),
    )

    information, _ = pypi_release.get_latest("target", {"package": "example"})

    assert information["remote"]["value"] == "0.9.0"


@responses.activate
def test_pypi_release_skips_invalid_specifier(pypi_local):
    responses.add(
        responses.GET,
        PACKAGE_URL,
        json=simple_files(
            ("example-3.0.0.tar.gz", "not a specifier"),
            ("example-1.0.0.tar.gz", ">=3.7"),
        ),
    )

    information, _ = pypi_release.get_latest("target", {"package": "example"})

    assert information["remote"]["value"] == "1.0.0"


@responses.activate
@pytest.mark.xfail(
    strict=True,
    reason="_get_latest_release tests `if not releases` on a filter object, which is "
    "always truthy, then indexes an empty list instead of returning None",
)
def test_pypi_release_no_candidate_is_current(pypi_local):
    responses.add(
        responses.GET, PACKAGE_URL, json=simple_files(("example-1.1rc1.tar.gz", None))
    )

    information, is_current = pypi_release.get_latest("target", {"package": "example"})

    assert information["remote"] == {"name": None, "value": None}
    assert is_current is True


def test_pypi_release_offline_without_offline_flag(pypi_local):
    with pytest.raises(CannotUpdateOffline):
        pypi_release.get_latest("target", {"package": "example"}, online=False)


@responses.activate
def test_pypi_release_offline_capable_check_still_requests(pypi_local):
    responses.add(
        responses.GET, PACKAGE_URL, json=simple_files(("example-1.0.0.tar.gz", None))
    )

    _, is_current = pypi_release.get_latest(
        "target", {"package": "example", "offline": True}, online=False
    )

    assert len(responses.calls) == 1
    assert is_current is True


@responses.activate
def test_pypi_release_network_error(pypi_local):
    responses.add(responses.GET, PACKAGE_URL, body=requests.ConnectionError("down"))

    with pytest.raises(NetworkError):
        pypi_release.get_latest("target", {"package": "example"})


@responses.activate
def test_pypi_release_http_error(pypi_local):
    responses.add(responses.GET, PACKAGE_URL, status=500)

    with pytest.raises(requests.HTTPError):
        pypi_release.get_latest("target", {"package": "example"})


def test_pypi_is_current_compares_versions():
    assert (
        pypi_release._is_current(
            {"local": {"value": "1.0.0"}, "remote": {"value": "1.0.0"}}
        )
        is True
    )
    assert (
        pypi_release._is_current(
            {"local": {"value": "2.0.0"}, "remote": {"value": "1.0.0"}}
        )
        is True
    )
    assert (
        pypi_release._is_current(
            {"local": {"value": "1.0.0"}, "remote": {"value": "2.0.0"}}
        )
        is False
    )


def test_pypi_releases_from_files_deduplicates():
    releases = pypi_release._releases_from_files(
        [
            pypi_release.ReleaseFile("example-1.0.0.tar.gz", ">=3.7"),
            pypi_release.ReleaseFile("example-1.0.0-py3-none-any.whl", ">=3.7"),
            pypi_release.ReleaseFile("example-2.0.0.tar.gz", ">=3.8"),
        ]
    )

    assert [str(release.version) for release in releases] == ["1.0.0", "2.0.0"]


# ~~ git_commit


def test_git_commit_up_to_date(fake_process):
    fake_process.register_subprocess([GIT, "rev-parse", "@{0}"], stdout=["abc123"])
    fake_process.register_subprocess([GIT, "fetch"])
    fake_process.register_subprocess([GIT, "rev-parse", "@{u}"], stdout=["abc123"])
    fake_process.register_subprocess(
        [GIT, "merge-base", "@{0}", "@{u}"], stdout=["abc123"]
    )

    information, is_current = git_commit.get_latest(
        "target", {"checkout_folder": "/repo"}
    )

    assert is_current is True
    assert information["local"] == {"name": "Commit abc123", "value": "abc123"}
    assert information["remote"] == {"name": "Commit abc123", "value": "abc123"}
    assert [call for call in fake_process.calls] == [
        [GIT, "rev-parse", "@{0}"],
        [GIT, "fetch"],
        [GIT, "rev-parse", "@{u}"],
        [GIT, "merge-base", "@{0}", "@{u}"],
    ]


def test_git_commit_behind(fake_process):
    fake_process.register_subprocess([GIT, "rev-parse", "@{0}"], stdout=["abc123"])
    fake_process.register_subprocess([GIT, "fetch"])
    fake_process.register_subprocess([GIT, "rev-parse", "@{u}"], stdout=["def456"])
    fake_process.register_subprocess(
        [GIT, "merge-base", "@{0}", "@{u}"], stdout=["abc123"]
    )

    information, is_current = git_commit.get_latest(
        "target", {"checkout_folder": "/repo"}
    )

    assert is_current is False
    assert information["remote"] == {"name": "Commit def456", "value": "def456"}


def test_git_commit_local_commits_ahead_are_current(fake_process):
    fake_process.register_subprocess([GIT, "rev-parse", "@{0}"], stdout=["def456"])
    fake_process.register_subprocess([GIT, "fetch"])
    fake_process.register_subprocess([GIT, "rev-parse", "@{u}"], stdout=["abc123"])
    fake_process.register_subprocess(
        [GIT, "merge-base", "@{0}", "@{u}"], stdout=["abc123"]
    )

    information, is_current = git_commit.get_latest(
        "target", {"checkout_folder": "/repo"}
    )

    assert is_current is True
    assert information["remote"] == {"name": "Commit def456", "value": "def456"}


def test_git_commit_unreadable_checkout_is_current(fake_process):
    fake_process.register_subprocess([GIT, "rev-parse", "@{0}"], returncode=128)

    result = git_commit.get_latest("target", {"checkout_folder": "/repo"})

    assert result == (None, True)


@pytest.mark.parametrize(
    "failing_command",
    [
        ["fetch"],
        ["rev-parse", "@{u}"],
        ["merge-base", "@{0}", "@{u}"],
    ],
)
def test_git_commit_partial_failure_keeps_local_information(
    fake_process, failing_command
):
    sequence = [
        ([GIT, "rev-parse", "@{0}"], {"stdout": ["abc123"]}),
        ([GIT, "fetch"], {}),
        ([GIT, "rev-parse", "@{u}"], {"stdout": ["def456"]}),
        ([GIT, "merge-base", "@{0}", "@{u}"], {"stdout": ["abc123"]}),
    ]
    for command, kwargs in sequence:
        if command == [GIT, *failing_command]:
            kwargs = {"returncode": 1}
        fake_process.register_subprocess(command, **kwargs)

    information, is_current = git_commit.get_latest(
        "target", {"checkout_folder": "/repo"}
    )

    assert is_current is True
    assert information["local"]["value"] == "abc123"
    assert information["remote"] == {"name": "?", "value": "?"}


def test_git_commit_offline_only_reads_local(fake_process):
    fake_process.register_subprocess([GIT, "rev-parse", "@{0}"], stdout=["abc123"])

    information, is_current = git_commit.get_latest(
        "target", {"checkout_folder": "/repo"}, online=False
    )

    assert is_current is True
    assert information["needs_online"] is True
    assert len(fake_process.calls) == 1


def test_git_commit_requires_checkout_folder():
    with pytest.raises(ConfigurationInvalid):
        git_commit.get_latest("target", {})


def test_git_executables_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert git_commit._get_git_executables() == ["git.cmd", "git.exe"]


# ~~ httpheader


@responses.activate
def test_httpheader_reads_head_header():
    responses.add(responses.HEAD, HEADER_URL, headers={"X-Version": "1.2.3"})

    information, is_current = httpheader.get_latest(
        "target",
        {"header_url": HEADER_URL, "header_name": "X-Version", "current": "1.2.2"},
    )

    assert is_current is False
    assert information["local"] == {"name": "X-Version 1.2.2", "value": "1.2.2"}
    assert information["remote"] == {"name": "X-Version 1.2.3", "value": "1.2.3"}
    assert responses.calls[0].request.method == "HEAD"


@responses.activate
def test_httpheader_up_to_date():
    responses.add(responses.HEAD, HEADER_URL, headers={"X-Version": "1.2.3"})

    _, is_current = httpheader.get_latest(
        "target",
        {"header_url": HEADER_URL, "header_name": "X-Version", "current": "1.2.3"},
    )

    assert is_current is True


@responses.activate
def test_httpheader_without_current_is_current():
    responses.add(responses.HEAD, HEADER_URL, headers={"X-Version": "1.2.3"})

    information, is_current = httpheader.get_latest(
        "target", {"url": HEADER_URL, "header_name": "X-Version"}
    )

    assert is_current is True
    assert information["local"] == {"name": "X-Version -", "value": None}


@responses.activate
def test_httpheader_missing_header_value():
    responses.add(responses.HEAD, HEADER_URL, headers={})

    information, is_current = httpheader.get_latest(
        "target",
        {"header_url": HEADER_URL, "header_name": "X-Version", "current": "1.0"},
    )

    assert is_current is True
    assert information["remote"] == {"name": "X-Version -", "value": None}


@responses.activate
def test_httpheader_custom_method_and_prefix():
    responses.add(responses.POST, HEADER_URL, headers={"X-Version": "9"})

    information, _ = httpheader.get_latest(
        "target",
        {
            "header_url": HEADER_URL,
            "header_name": "X-Version",
            "header_method": "post",
            "header_prefix": "v",
            "current": "8",
        },
    )

    assert information["remote"] == {"name": "v 9", "value": "9"}
    assert responses.calls[0].request.method == "POST"


@responses.activate
def test_httpheader_empty_prefix_disables_prefix():
    responses.add(responses.HEAD, HEADER_URL, headers={"X-Version": "9"})

    information, _ = httpheader.get_latest(
        "target",
        {
            "header_url": HEADER_URL,
            "header_name": "X-Version",
            "header_prefix": "",
            "current": "8",
        },
    )

    assert information["remote"]["name"] == "9"


def test_httpheader_offline():
    with pytest.raises(CannotCheckOffline):
        httpheader.get_latest(
            "target", {"header_url": HEADER_URL, "header_name": "X"}, online=False
        )


@pytest.mark.parametrize(
    "check",
    [
        {"header_name": "X-Version"},
        {"header_url": HEADER_URL},
    ],
)
def test_httpheader_requires_configuration(check):
    with pytest.raises(ConfigurationInvalid):
        httpheader.get_latest("target", check)


@responses.activate
def test_httpheader_network_error():
    responses.add(responses.HEAD, HEADER_URL, body=requests.ConnectionError("down"))

    with pytest.raises(NetworkError):
        httpheader.get_latest(
            "target", {"header_url": HEADER_URL, "header_name": "X-Version"}
        )


# ~~ jsondata


@responses.activate
def test_jsondata_reads_version():
    responses.add(responses.GET, JSON_URL, json={"version": "2.0.0"})

    information, is_current = jsondata.get_latest(
        "target", {"jsondata": JSON_URL, "current": "1.0.0"}
    )

    assert is_current is False
    assert information["local"] == {"name": "1.0.0", "value": "1.0.0"}
    assert information["remote"] == {"name": "2.0.0", "value": "2.0.0"}


@responses.activate
def test_jsondata_missing_version_is_current():
    responses.add(responses.GET, JSON_URL, json={})

    information, is_current = jsondata.get_latest(
        "target", {"jsondata": JSON_URL, "current": "1.0.0"}
    )

    assert is_current is True
    assert information["remote"] == {"name": "-", "value": None}


def test_jsondata_offline():
    with pytest.raises(CannotCheckOffline):
        jsondata.get_latest("target", {"jsondata": JSON_URL}, online=False)


def test_jsondata_requires_configuration():
    with pytest.raises(ConfigurationInvalid):
        jsondata.get_latest("target", {})


@responses.activate
def test_jsondata_invalid_json_is_network_error():
    responses.add(responses.GET, JSON_URL, body="not json")

    with pytest.raises(NetworkError):
        jsondata.get_latest("target", {"jsondata": JSON_URL})


@responses.activate
def test_jsondata_network_error():
    responses.add(responses.GET, JSON_URL, body=requests.ConnectionError("down"))

    with pytest.raises(NetworkError):
        jsondata.get_latest("target", {"jsondata": JSON_URL})


# ~~ commandline


def test_commandline_parses_two_lines(monkeypatch):
    calls = []

    def execute(command, **kwargs):
        calls.append((command, kwargs))
        return 1, "1.0.0\n1.1.0\n", ""

    monkeypatch.setattr(commandline, "execute", execute)

    information, is_current = commandline.get_latest("target", {"command": "check.sh"})

    assert information["local"] == {"name": "1.0.0", "value": "1.0.0"}
    assert information["remote"] == {"name": "1.1.0", "value": "1.1.0"}
    assert is_current is True
    assert calls == [("check.sh", {"evaluate_returncode": False})]


def test_commandline_returncode_zero_means_update(monkeypatch):
    monkeypatch.setattr(
        commandline, "execute", lambda command, **kwargs: (0, "1.0\n1.1\n", "")
    )

    _, is_current = commandline.get_latest("target", {"command": "check.sh"})

    assert is_current is False


def test_commandline_single_line(monkeypatch):
    monkeypatch.setattr(
        commandline, "execute", lambda command, **kwargs: (0, "1.1\n", "")
    )

    information, _ = commandline.get_latest("target", {"command": "check.sh"})

    assert information["local"] == {"name": "unknown", "value": "unknown"}
    assert information["remote"] == {"name": "1.1", "value": "1.1"}


def test_commandline_empty_output_and_blank_lines(monkeypatch):
    monkeypatch.setattr(
        commandline, "execute", lambda command, **kwargs: (1, "\n \n", "")
    )

    information, is_current = commandline.get_latest("target", {"command": "check.sh"})

    assert information["local"]["value"] == "unknown"
    assert information["remote"]["value"] == "unknown"
    assert is_current is True


def test_commandline_requires_command():
    with pytest.raises(ConfigurationInvalid):
        commandline.get_latest("target", {})


def test_commandline_offline_without_flag():
    with pytest.raises(CannotCheckOffline):
        commandline.get_latest("target", {"command": "check.sh"}, online=False)


def test_commandline_offline_capable_runs_command(monkeypatch):
    monkeypatch.setattr(
        commandline, "execute", lambda command, **kwargs: (1, "1.0\n", "")
    )

    information, is_current = commandline.get_latest(
        "target", {"command": "check.sh", "offline": True}, online=False
    )

    assert information["remote"]["value"] == "1.0"
    assert is_current is True
