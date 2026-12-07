"""Version checks against the GitHub API (releases and branch heads)."""

import pytest
import requests
import responses

from octoprint.plugins.softwareupdate.exceptions import (
    ConfigurationInvalid,
    NetworkError,
)
from octoprint.plugins.softwareupdate.version_checks import (
    GitHubApiError,
    GitHubRateLimitCheckError,
    github_commit,
    github_release,
)

RELEASES_URL = "https://api.github.com/repos/foo/bar/releases"
BRANCH_URL = "https://api.github.com/repos/foo/bar/git/refs/heads/{branch}"
TOKEN = "s3cr3t"


def release(
    name,
    tag=None,
    *,
    prerelease=False,
    draft=False,
    commitish="main",
    published="2026-01-01T00:00:00Z",
    url="https://example.invalid/release",
):
    return {
        "name": name,
        "tag_name": tag if tag is not None else name,
        "html_url": url,
        "draft": draft,
        "prerelease": prerelease,
        "published_at": published,
        "target_commitish": commitish,
    }


def release_check(**overrides):
    check = {"user": "foo", "repo": "bar", "current": "1.0.0"}
    check.update(overrides)
    return check


# ~~ github_release


@responses.activate
def test_github_release_prefers_stable_and_skips_drafts():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[
            release("1.0.0"),
            release("1.1.0rc1", prerelease=True, published="2026-03-01T00:00:00Z"),
            release("9.9.9", draft=True, published="2026-04-01T00:00:00Z"),
        ],
    )

    information, is_current = github_release.get_latest("target", release_check())

    assert is_current is True
    assert information["local"] == {"name": "1.0.0", "value": "1.0.0"}
    assert information["remote"] == {
        "name": "1.0.0",
        "value": "1.0.0",
        "release_notes": "https://example.invalid/release",
    }
    assert information["needs_online"] is True


@responses.activate
def test_github_release_reports_newer_stable_version():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[
            release("1.0.0"),
            release("1.1.0", published="2026-02-01T00:00:00Z", url="https://x/1.1.0"),
        ],
    )

    information, is_current = github_release.get_latest("target", release_check())

    assert is_current is False
    assert information["remote"]["value"] == "1.1.0"
    assert information["remote"]["release_notes"] == "https://x/1.1.0"


@responses.activate
def test_github_release_selects_prerelease_channel():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[
            release("1.0.0"),
            release("1.1.0rc1", prerelease=True, commitish="next"),
            release("1.2.0rc1", prerelease=True, commitish="devel"),
        ],
    )

    information, is_current = github_release.get_latest(
        "target",
        release_check(
            prerelease=True,
            prerelease_channel="next",
            prerelease_branches=[
                {"branch": "next", "commitish": ["next", "develop"]},
                {"branch": "devel", "commitish": ["devel"]},
            ],
        ),
    )

    assert is_current is False
    assert information["remote"]["value"] == "1.1.0rc1"


@responses.activate
def test_github_release_prerelease_without_branch_mapping():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[
            release("1.0.0"),
            release("1.2.0rc1", prerelease=True, commitish="whatever"),
        ],
    )

    information, _ = github_release.get_latest("target", release_check(prerelease=True))

    assert information["remote"]["value"] == "1.2.0rc1"


@responses.activate
def test_github_release_filters_incomplete_entries():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[
            {"name": "incomplete", "tag_name": "1.0.0"},
            release("2.0.0"),
        ],
    )

    information, is_current = github_release.get_latest("target", release_check())

    assert information["remote"]["value"] == "2.0.0"
    assert is_current is False


@responses.activate
def test_github_release_without_matching_release_is_current():
    responses.add(
        responses.GET, RELEASES_URL, json=[release("1.2.0rc1", prerelease=True)]
    )

    information, is_current = github_release.get_latest("target", release_check())

    assert is_current is True
    assert information["remote"] == {
        "name": "-",
        "value": None,
        "release_notes": None,
    }


@responses.activate
def test_github_release_uses_tag_if_name_missing():
    entry = release("", tag="1.5.0")
    responses.add(responses.GET, RELEASES_URL, json=[entry])

    information, _ = github_release.get_latest("target", release_check())

    assert information["remote"]["name"] == "1.5.0"
    assert information["remote"]["value"] == "1.5.0"


@responses.activate
def test_github_release_force_base_ignores_prerelease_suffix():
    responses.add(
        responses.GET,
        RELEASES_URL,
        json=[release("1.1.0", published="2026-02-01T00:00:00Z")],
    )

    information, is_current = github_release.get_latest(
        "target", release_check(current="1.1.0rc1", force_base=True)
    )

    assert information["remote"]["value"] == "1.1.0"
    assert is_current is True


@responses.activate
def test_github_release_offline_skips_request():
    information, is_current = github_release.get_latest(
        "target", release_check(), online=False
    )

    assert len(responses.calls) == 0
    assert is_current is True
    assert information["remote"]["value"] == "?"
    assert information["needs_online"] is True


@responses.activate
def test_github_release_offline_capable_check_still_requests():
    responses.add(responses.GET, RELEASES_URL, json=[release("1.0.0")])

    information, is_current = github_release.get_latest(
        "target", release_check(offline=True), online=False
    )

    assert len(responses.calls) == 1
    assert information["needs_online"] is False
    assert is_current is True


@responses.activate
def test_github_release_sends_credentials():
    responses.add(responses.GET, RELEASES_URL, json=[release("1.0.0")])

    github_release.get_latest("target", release_check(), credentials={"github": TOKEN})

    assert responses.calls[0].request.headers["Authorization"] == f"token {TOKEN}"


@pytest.mark.parametrize(
    "check",
    [
        {"repo": "bar", "current": "1.0.0"},
        {"user": "foo", "current": "1.0.0"},
        {"user": "foo", "repo": "bar"},
    ],
)
def test_github_release_requires_configuration(check):
    with pytest.raises(ConfigurationInvalid):
        github_release.get_latest("target", check)


@responses.activate
def test_github_release_api_error_uses_api_message():
    responses.add(
        responses.GET,
        RELEASES_URL,
        status=404,
        json={"message": "Not Found"},
    )

    with pytest.raises(GitHubApiError) as exc:
        github_release.get_latest("target", release_check())

    assert exc.value.status_code == 404
    assert str(exc.value) == "GitHub API error: Not Found (HTTP 404)"


@responses.activate
def test_github_release_api_error_without_json():
    responses.add(
        responses.GET,
        RELEASES_URL,
        status=500,
        body="internal server error",
    )

    with pytest.raises(GitHubApiError) as exc:
        github_release.get_latest("target", release_check())

    assert str(exc.value) == "GitHub API error: Not a valid JSON response (HTTP 500)"


@responses.activate
def test_github_release_rate_limit_is_reported():
    responses.add(
        responses.GET,
        RELEASES_URL,
        status=403,
        headers={
            "X-RateLimit-Limit": "60",
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": "1700000000",
        },
        json={"message": "API rate limit exceeded"},
    )

    with pytest.raises(GitHubRateLimitCheckError) as exc:
        github_release.get_latest("target", release_check())

    assert exc.value.remaining == 0
    assert exc.value.limit == 60
    assert exc.value.reset is not None


@responses.activate
def test_github_release_connection_error_becomes_network_error():
    responses.add(responses.GET, RELEASES_URL, body=requests.ConnectionError("boom"))

    with pytest.raises(NetworkError) as exc:
        github_release.get_latest("target", release_check())

    assert isinstance(exc.value.cause, requests.ConnectionError)


@responses.activate
def test_github_release_malformed_json_is_not_silenced():
    responses.add(responses.GET, RELEASES_URL, body="<html>not json</html>")

    with pytest.raises(ValueError):
        github_release.get_latest("target", release_check())


def test_github_release_sanitized_compare_type_falls_back_to_python():
    assert github_release._get_sanitized_compare_type("nonsense") == "python"
    assert github_release._get_sanitized_compare_type("custom") == "python"
    assert (
        github_release._get_sanitized_compare_type("custom", custom=lambda a, b: True)
        == "custom"
    )


# ~~ github_commit


def commit_check(**overrides):
    check = {"user": "foo", "repo": "bar", "current": "abc123"}
    check.update(overrides)
    return check


@responses.activate
def test_github_commit_up_to_date():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="master"),
        json={"object": {"sha": "abc123"}},
    )

    information, is_current = github_commit.get_latest("target", commit_check())

    assert is_current is True
    assert information["local"] == {"name": "Commit abc123", "value": "abc123"}
    assert information["remote"] == {"name": "Commit abc123", "value": "abc123"}


@responses.activate
def test_github_commit_detects_new_commit():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="main"),
        json={"object": {"sha": "def456"}},
    )

    information, is_current = github_commit.get_latest(
        "target", commit_check(branch="main")
    )

    assert is_current is False
    assert information["remote"] == {"name": "Commit def456", "value": "def456"}


@responses.activate
def test_github_commit_branch_is_optional():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="master"),
        json={"object": {"sha": "abc123"}},
    )

    _, is_current = github_commit.get_latest("target", commit_check(branch=None))

    assert is_current is True


@responses.activate
def test_github_commit_missing_object_is_current():
    responses.add(responses.GET, BRANCH_URL.format(branch="master"), json={})

    information, is_current = github_commit.get_latest("target", commit_check())

    assert is_current is True
    assert information["remote"] == {"name": "-", "value": None}


@responses.activate
def test_github_commit_offline_skips_request():
    information, is_current = github_commit.get_latest(
        "target", commit_check(), online=False
    )

    assert len(responses.calls) == 0
    assert is_current is True
    assert information["remote"]["value"] == "?"
    assert information["needs_online"] is True


@responses.activate
def test_github_commit_sends_credentials():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="master"),
        json={"object": {"sha": "abc123"}},
    )

    github_commit.get_latest("target", commit_check(), credentials={"github": TOKEN})

    assert responses.calls[0].request.headers["Authorization"] == f"token {TOKEN}"


@pytest.mark.parametrize("check", [{"repo": "bar"}, {"user": "foo"}])
def test_github_commit_requires_configuration(check):
    with pytest.raises(ConfigurationInvalid):
        github_commit.get_latest("target", check)


@responses.activate
def test_github_commit_api_error():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="master"),
        status=404,
        json={"message": "Branch not found"},
    )

    with pytest.raises(GitHubApiError) as exc:
        github_commit.get_latest("target", commit_check())

    assert "Branch not found" in str(exc.value)


@responses.activate
def test_github_commit_rate_limit():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="master"),
        status=403,
        headers={"X-RateLimit-Remaining": "0"},
        json={"message": "rate limited"},
    )

    with pytest.raises(GitHubRateLimitCheckError):
        github_commit.get_latest("target", commit_check())


@responses.activate
def test_github_commit_network_error():
    responses.add(
        responses.GET,
        BRANCH_URL.format(branch="master"),
        body=requests.ConnectionError("offline"),
    )

    with pytest.raises(NetworkError):
        github_commit.get_latest("target", commit_check())
