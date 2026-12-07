"""Version checks against a Forgejo API (Codeberg alias and custom base URLs)."""

import pytest
import requests
import responses

from octoprint.plugins.softwareupdate.exceptions import (
    ConfigurationInvalid,
    NetworkError,
)
from octoprint.plugins.softwareupdate.version_checks import (
    ForgejoApiError,
    forgejo_commit,
    forgejo_release,
)

BASEURL = "https://codeberg.org/api/v1"
RELEASES_URL = f"{BASEURL}/repos/foo/bar/releases?draft=false"
REF_URL = f"{BASEURL}/repos/foo/bar/git/refs/heads%2F{{branch}}"
TOKEN = "forgejo-token"


def release(name, *, prerelease=False, commitish="main", url="https://x/release"):
    return {
        "name": name,
        "tag_name": name,
        "html_url": url,
        "published_at": "2026-01-01T00:00:00Z",
        "prerelease": prerelease,
        "target_commitish": commitish,
    }


def release_check(**overrides):
    check = {
        "forge": "codeberg",
        "user": "foo",
        "repo": "bar",
        "current": "1.0.0",
    }
    check.update(overrides)
    return check


# ~~ forgejo_release


@responses.activate
def test_forgejo_release_prefers_stable():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[release("1.0.0"), release("1.1.0rc1", prerelease=True, commitish="next")],
    )

    information, is_current = forgejo_release.get_latest(
        "target", release_check(), credentials={"forgejo": {}}
    )

    assert is_current is True
    assert information["remote"] == {
        "name": "1.0.0",
        "value": "1.0.0",
        "release_notes": "https://x/release",
    }


@responses.activate
def test_forgejo_release_reports_update():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[release("2.0.0", url="https://x/2.0.0")],
    )

    information, is_current = forgejo_release.get_latest(
        "target", release_check(), credentials={"forgejo": {}}
    )

    assert is_current is False
    assert information["remote"]["value"] == "2.0.0"
    assert information["remote"]["release_notes"] == "https://x/2.0.0"


@responses.activate
def test_forgejo_release_prerelease_channel():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[
            release("1.0.0"),
            release("1.1.0rc1", prerelease=True, commitish="next"),
            release("1.2.0rc1", prerelease=True, commitish="future"),
        ],
    )

    information, _ = forgejo_release.get_latest(
        "target",
        release_check(
            prerelease=True,
            prerelease_channel="next",
            prerelease_branches=[{"branch": "next", "commitish": ["next"]}],
        ),
        credentials={"forgejo": {}},
    )

    assert information["remote"]["value"] == "1.1.0rc1"


@responses.activate
def test_forgejo_release_uses_alias_credential():
    responses.add(responses.GET, RELEASES_URL, json=[release("1.0.0")])

    forgejo_release.get_latest(
        "target", release_check(), credentials={"forgejo": {"codeberg": TOKEN}}
    )

    assert responses.calls[0].request.headers["Authorization"] == f"token {TOKEN}"


@responses.activate
def test_forgejo_release_uses_baseurl_credential():
    responses.add(responses.GET, RELEASES_URL, json=[release("1.0.0")])

    forgejo_release.get_latest(
        "target", release_check(), credentials={"forgejo": {BASEURL: TOKEN}}
    )

    assert responses.calls[0].request.headers["Authorization"] == f"token {TOKEN}"


@responses.activate
def test_forgejo_release_accepts_full_baseurl():
    custom = "https://git.example.invalid/api/v1"
    responses.add(responses.GET, f"{custom}/repos/foo/bar/releases?draft=false", json=[])

    information, is_current = forgejo_release.get_latest(
        "target", release_check(forge=custom), credentials={"forgejo": {}}
    )

    assert is_current is True
    assert information["remote"]["name"] == "-"
    assert information["remote"]["value"] is None


def test_forgejo_release_rejects_unknown_forge():
    with pytest.raises(ConfigurationInvalid):
        forgejo_release.get_latest(
            "target", release_check(forge="unknown-forge"), credentials={"forgejo": {}}
        )


@pytest.mark.parametrize(
    "check",
    [
        {"user": "foo", "repo": "bar", "current": "1.0.0"},
        {"forge": "codeberg", "repo": "bar", "current": "1.0.0"},
        {"forge": "codeberg", "user": "foo", "current": "1.0.0"},
        {"forge": "codeberg", "user": "foo", "repo": "bar"},
    ],
)
def test_forgejo_release_requires_configuration(check):
    with pytest.raises(ConfigurationInvalid):
        forgejo_release.get_latest("target", check, credentials={"forgejo": {}})


@responses.activate
def test_forgejo_release_offline_skips_request():
    information, is_current = forgejo_release.get_latest(
        "target", release_check(), online=False, credentials={"forgejo": {}}
    )

    assert len(responses.calls) == 0
    assert is_current is True
    assert information["needs_online"] is True


@responses.activate
def test_forgejo_release_api_error():
    responses.add(responses.GET, RELEASES_URL, status=404, json={"message": "Not Found"})

    with pytest.raises(ForgejoApiError) as exc:
        forgejo_release.get_latest("target", release_check(), credentials={"forgejo": {}})

    assert "Not Found" in str(exc.value)


@responses.activate
def test_forgejo_release_network_error():
    responses.add(responses.GET, RELEASES_URL, body=requests.ConnectionError("down"))

    with pytest.raises(NetworkError):
        forgejo_release.get_latest("target", release_check(), credentials={"forgejo": {}})


@pytest.mark.xfail(
    strict=True,
    reason="forgejo_release.get_latest dereferences credentials without a default; "
    "the documented credentials=None default raises AttributeError",
)
def test_forgejo_release_default_credentials_should_work():
    with responses.RequestsMock() as mocked:
        mocked.add(responses.GET, RELEASES_URL, json=[release("1.0.0")])

        forgejo_release.get_latest("target", release_check())


# ~~ forgejo_commit


def commit_check(**overrides):
    check = {"forge": "codeberg", "user": "foo", "repo": "bar", "current": "abc123"}
    check.update(overrides)
    return check


@responses.activate
def test_forgejo_commit_reads_sha():
    responses.add(
        responses.GET,
        REF_URL.format(branch="main"),
        json=[{"ref": "refs/heads/main", "object": {"type": "commit", "sha": "abc123"}}],
    )

    information, is_current = forgejo_commit.get_latest(
        "target", commit_check(), credentials={"forgejo": {}}
    )

    assert is_current is True
    assert information["remote"] == {"name": "Commit abc123", "value": "abc123"}


@responses.activate
def test_forgejo_commit_skips_non_commit_objects():
    responses.add(
        responses.GET,
        REF_URL.format(branch="main"),
        json=[
            {"object": {"type": "tag", "sha": "tagsha"}},
            {"object": {"type": "commit", "sha": "commitsha"}},
        ],
    )

    information, is_current = forgejo_commit.get_latest(
        "target", commit_check(), credentials={"forgejo": {}}
    )

    assert is_current is False
    assert information["remote"]["value"] == "commitsha"


@responses.activate
def test_forgejo_commit_encoded_branch_name():
    responses.add(
        responses.GET,
        REF_URL.format(branch="feature%2Fx"),
        json=[{"object": {"type": "commit", "sha": "abc123"}}],
    )

    _, is_current = forgejo_commit.get_latest(
        "target", commit_check(branch="feature/x"), credentials={"forgejo": {}}
    )

    assert is_current is True


@responses.activate
def test_forgejo_commit_without_useful_reference_is_current():
    responses.add(responses.GET, REF_URL.format(branch="main"), json=[])

    information, is_current = forgejo_commit.get_latest(
        "target", commit_check(), credentials={"forgejo": {}}
    )

    assert is_current is True
    assert information["remote"] == {"name": "-", "value": None}


@responses.activate
def test_forgejo_commit_offline_skips_request():
    information, is_current = forgejo_commit.get_latest(
        "target", commit_check(), online=False, credentials={"forgejo": {}}
    )

    assert len(responses.calls) == 0
    assert is_current is True
    assert information["needs_online"] is True


@pytest.mark.parametrize(
    "check",
    [
        {"user": "foo", "repo": "bar"},
        {"forge": "codeberg", "repo": "bar"},
        {"forge": "codeberg", "user": "foo"},
    ],
)
def test_forgejo_commit_requires_configuration(check):
    with pytest.raises(ConfigurationInvalid):
        forgejo_commit.get_latest("target", check, credentials={"forgejo": {}})


def test_forgejo_commit_rejects_unknown_forge():
    with pytest.raises(ConfigurationInvalid):
        forgejo_commit.get_latest(
            "target",
            commit_check(forge="nope"),
            credentials={"forgejo": {}},
        )


@responses.activate
def test_forgejo_commit_api_error():
    responses.add(responses.GET, REF_URL.format(branch="main"), status=404, json={})

    with pytest.raises(ForgejoApiError):
        forgejo_commit.get_latest("target", commit_check(), credentials={"forgejo": {}})


@responses.activate
def test_forgejo_commit_network_error():
    responses.add(
        responses.GET,
        REF_URL.format(branch="main"),
        body=requests.ConnectionError("down"),
    )

    with pytest.raises(NetworkError):
        forgejo_commit.get_latest("target", commit_check(), credentials={"forgejo": {}})


@pytest.mark.xfail(
    strict=True,
    reason="forgejo_commit.get_latest dereferences credentials without a default; "
    "the documented credentials=None default raises AttributeError",
)
def test_forgejo_commit_default_credentials_should_work():
    with responses.RequestsMock() as mocked:
        mocked.add(
            responses.GET,
            REF_URL.format(branch="main"),
            json=[{"object": {"type": "commit", "sha": "abc123"}}],
        )

        forgejo_commit.get_latest("target", commit_check())
