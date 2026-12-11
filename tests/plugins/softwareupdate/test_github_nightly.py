"""The nightly check resolves a rolling pre-release to a platform wheel."""

import pytest
import requests
import responses
from packaging.tags import Tag
from responses import matchers

from octoprint.plugins.softwareupdate import exceptions
from octoprint.plugins.softwareupdate.version_checks import github_nightly

USER = "nicholasgower"
REPO = "DecaPrint"
TAG = "nightly"
VERSION = "2.1.0.dev42+gabc1234"
RELEASE_URL = f"https://api.github.com/repos/{USER}/{REPO}/releases/tags/{TAG}"
ASSET_URL = (
    f"https://github.com/{USER}/{REPO}/releases/download/{TAG}/"
    f"octoprint-{VERSION}-py3-none-any.whl"
)
WIN_ASSET_URL = (
    f"https://github.com/{USER}/{REPO}/releases/download/{TAG}/"
    f"octoprint-{VERSION}-cp311-abi3-win_amd64.whl"
)


@pytest.fixture(autouse=True)
def universal_wheel(monkeypatch):
    # Keep the check deterministic across the platforms the unit tests run on.
    monkeypatch.setattr(github_nightly, "sys_tags", lambda: [Tag("py3", "none", "any")])


def release(**overrides):
    data = {
        "tag_name": TAG,
        "html_url": f"https://github.com/{USER}/{REPO}/releases/tag/{TAG}",
        "draft": False,
        "prerelease": True,
        "assets": [
            {
                "name": f"octoprint-{VERSION}-py3-none-any.whl",
                "browser_download_url": ASSET_URL,
            },
            {
                "name": f"octoprint-{VERSION}-cp311-abi3-win_amd64.whl",
                "browser_download_url": WIN_ASSET_URL,
            },
            {"name": f"octoprint-{VERSION}.tar.gz"},
            {"name": "sha512sums.txt"},
        ],
    }
    data.update(overrides)
    return data


def check(current=VERSION, **overrides):
    data = {
        "user": USER,
        "repo": REPO,
        "tag": TAG,
        "package": "octoprint",
        "current": current,
    }
    data.update(overrides)
    return data


@responses.activate
def test_get_latest_returns_the_nightly_version_and_asset():
    responses.add(responses.GET, RELEASE_URL, json=release())

    information, is_current = github_nightly.get_latest("target", check())

    assert is_current is True
    assert information["remote"] == {
        "name": VERSION,
        "value": VERSION,
        "release_notes": f"https://github.com/{USER}/{REPO}/releases/tag/{TAG}",
        "asset": ASSET_URL,
    }


@responses.activate
def test_get_latest_reports_a_different_version():
    responses.add(responses.GET, RELEASE_URL, json=release())

    information, is_current = github_nightly.get_latest(
        "target", check(current="2.1.0.dev41+g1111111")
    )

    assert is_current is False
    assert information["remote"]["value"] == VERSION


@responses.activate
def test_python_comparison_does_not_downgrade_to_an_older_nightly():
    responses.add(responses.GET, RELEASE_URL, json=release())

    _, is_current = github_nightly.get_latest(
        "target", check(current="2.1.0.dev99+g9999999", release_compare="python")
    )

    assert is_current is True


@responses.activate
def test_unequal_comparison_installs_the_nightly_snapshot():
    responses.add(responses.GET, RELEASE_URL, json=release())

    _, is_current = github_nightly.get_latest(
        "target", check(current="2.1.0.dev99+g9999999", release_compare="unequal")
    )

    assert is_current is False


@responses.activate
def test_missing_release_is_current():
    responses.add(responses.GET, RELEASE_URL, status=404, json={"message": "Not Found"})

    information, is_current = github_nightly.get_latest("target", check())

    assert is_current is True
    assert information["remote"] == {
        "name": "-",
        "value": None,
        "release_notes": None,
    }


@responses.activate
def test_draft_release_is_current():
    responses.add(responses.GET, RELEASE_URL, json=release(draft=True))

    information, is_current = github_nightly.get_latest("target", check())

    assert is_current is True
    assert information["remote"]["value"] is None


@responses.activate
def test_missing_asset_list_is_a_check_error():
    responses.add(responses.GET, RELEASE_URL, json=release(assets=None))

    with pytest.raises(exceptions.CheckError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_wheels_with_different_versions_are_rejected():
    payload = release()
    payload["assets"].append(
        {
            "name": "octoprint-2.1.0.dev43+gdef5678-py3-none-any.whl",
            "browser_download_url": ASSET_URL,
        }
    )
    responses.add(responses.GET, RELEASE_URL, json=payload)

    with pytest.raises(exceptions.CheckError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_release_without_a_universal_wheel_uses_the_platform_wheel(monkeypatch):
    monkeypatch.setattr(
        github_nightly,
        "sys_tags",
        lambda: [Tag("cp311", "abi3", "win_amd64")],
    )
    payload = release()
    payload["assets"] = [
        {
            "name": f"octoprint-{VERSION}-cp311-abi3-win_amd64.whl",
            "browser_download_url": WIN_ASSET_URL,
        }
    ]
    responses.add(responses.GET, RELEASE_URL, json=payload)

    information, _ = github_nightly.get_latest("target", check())

    assert information["remote"]["asset"] == WIN_ASSET_URL


def test_find_wheel_prefers_the_platform_wheel():
    version, url = github_nightly._find_wheel(
        release(),
        "octoprint",
        tags=[Tag("cp311", "abi3", "win_amd64"), Tag("py3", "none", "any")],
    )

    assert str(version) == VERSION
    assert url == WIN_ASSET_URL


def test_find_wheel_falls_back_to_the_universal_wheel():
    version, url = github_nightly._find_wheel(
        release(), "octoprint", tags=[Tag("py3", "none", "any")]
    )

    assert str(version) == VERSION
    assert url == ASSET_URL


def test_find_wheel_rejects_an_incompatible_platform():
    with pytest.raises(exceptions.CheckError):
        github_nightly._find_wheel(
            release(), "octoprint", tags=[Tag("cp312", "cp312", "linux_x86_64")]
        )


@responses.activate
def test_a_foreign_asset_url_is_rejected():
    payload = release()
    payload["assets"][0]["browser_download_url"] = "https://evil.example/wheel.whl"
    responses.add(responses.GET, RELEASE_URL, json=payload)

    with pytest.raises(exceptions.CheckError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_network_timeout_is_a_network_error():
    responses.add(responses.GET, RELEASE_URL, body=requests.Timeout("timed out"))

    with pytest.raises(exceptions.NetworkError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_http_error_is_an_api_error():
    responses.add(responses.GET, RELEASE_URL, status=500, json={"message": "boom"})

    with pytest.raises(exceptions.ApiCheckError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_rate_limit_is_reported():
    responses.add(
        responses.GET,
        RELEASE_URL,
        status=403,
        json={"message": "rate limited"},
        headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Limit": "60"},
    )

    with pytest.raises(exceptions.RateLimitCheckError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_malformed_json_is_not_silenced():
    responses.add(responses.GET, RELEASE_URL, body="<html>not json</html>")

    with pytest.raises(ValueError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_non_object_response_is_a_check_error():
    responses.add(responses.GET, RELEASE_URL, json=[])

    with pytest.raises(exceptions.CheckError):
        github_nightly.get_latest("target", check())


@responses.activate
def test_github_token_is_sent():
    responses.add(
        responses.GET,
        RELEASE_URL,
        json=release(),
        match=[matchers.header_matcher({"Authorization": "token secret"})],
    )

    github_nightly.get_latest("target", check(), credentials={"github": "secret"})


def test_offline_check_returns_the_local_version():
    information, is_current = github_nightly.get_latest("target", check(), online=False)

    assert is_current is True
    assert information["remote"]["value"] == "?"


def test_missing_user_or_repo_is_invalid():
    with pytest.raises(exceptions.ConfigurationInvalid):
        github_nightly.get_latest("target", {"repo": REPO})
