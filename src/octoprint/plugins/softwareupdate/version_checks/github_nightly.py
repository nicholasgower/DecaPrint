__author__ = "DecaPrint"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The DecaPrint Project - Released under terms of the AGPLv3 License"

"""
Checks a rolling GitHub pre-release, such as DecaPrint's ``nightly`` tag.

The release tag itself is not a version (it stays ``nightly``), so the version
is read from the wheel assets. The check then selects the best wheel for the
running platform and hands its URL to the updater through
``information["remote"]["asset"]``. That keeps the displayed and logged version
a real version instead of an asset URL.
"""

import logging
from urllib.parse import urlsplit

import requests
from packaging.tags import sys_tags
from packaging.utils import (
    InvalidWheelFilename,
    canonicalize_name,
    parse_wheel_filename,
)

from .github_release import _get_sanitized_compare_type, _is_current

RELEASE_URL = "https://api.github.com/repos/{user}/{repo}/releases/tags/{tag}"

logger = logging.getLogger(
    "octoprint.plugins.softwareupdate.version_checks.github_nightly"
)


def _get_release(user, repo, tag, apikey=None):
    from ..exceptions import NetworkError

    headers = {}
    if apikey:
        headers = {"Authorization": "token " + apikey}

    try:
        response = requests.get(
            RELEASE_URL.format(user=user, repo=repo, tag=tag),
            timeout=(3.05, 30),
            headers=headers,
        )
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise NetworkError(cause=exc) from exc

    from . import check_github_apiresponse, check_github_ratelimit

    check_github_ratelimit(logger, response)
    if response.status_code == 404:
        # No nightly has been published (yet). That is a valid "nothing to
        # install" state, not an API failure.
        return None

    check_github_apiresponse(logger, response)
    data = response.json()

    from ..exceptions import CheckError

    if not isinstance(data, dict):
        raise CheckError("nightly release response is not an object")
    return data


def _is_release_asset(url, user, repo, tag):
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc == "github.com"
        and parsed.path.startswith(f"/{user}/{repo}/releases/download/{tag}/")
    )


def _find_wheel(release, package, tags=None):
    """
    Returns the version and URL of the best wheel in the release.

    ``tags`` is iterable in preference order, defaulting to the tags of the
    running interpreter. A platform wheel therefore wins over the universal
    wheel, and an incompatible platform falls back to the universal one.
    """

    from ..exceptions import CheckError

    assets = release.get("assets")
    if not isinstance(assets, list):
        raise CheckError("nightly release has no asset list")

    candidates = {}
    versions = set()
    package = canonicalize_name(package)

    for asset in assets:
        if not isinstance(asset, dict):
            continue

        name = asset.get("name")
        if not isinstance(name, str) or not name.endswith(".whl"):
            continue

        try:
            wheel_name, version, _build, wheel_tags = parse_wheel_filename(name)
        except InvalidWheelFilename:
            continue

        if wheel_name != package:
            continue

        url = asset.get("browser_download_url")
        if not isinstance(url, str) or not url:
            continue

        versions.add(version)
        for wheel_tag in wheel_tags:
            candidates.setdefault(wheel_tag, (version, url))

    if not versions:
        raise CheckError(f"nightly release has no {package} wheel")
    if len(versions) > 1:
        raise CheckError("nightly release contains wheels of different versions")

    if tags is None:
        tags = sys_tags()

    for tag in tags:
        if tag in candidates:
            version, url = candidates[tag]
            return version, url

    raise CheckError("nightly release has no wheel compatible with this platform")


def get_latest(target, check, online=True, credentials=None, *args, **kwargs):
    from ..exceptions import ConfigurationInvalid

    user = check.get("user", None)
    repo = check.get("repo", None)
    if user is None or repo is None:
        raise ConfigurationInvalid(
            "Update configuration for {} of type github_nightly needs user and repo set and not None".format(
                target
            )
        )

    tag = check.get("tag", "nightly")
    package = check.get("package", "octoprint")
    current = check.get("current", None)

    information = {
        "local": {"name": current, "value": current},
        "remote": {"name": "?", "value": "?", "release_notes": None},
        "needs_online": not check.get("offline", False),
    }
    if not online and information["needs_online"]:
        return information, True

    apikey = credentials.get("github") if credentials else None
    release = _get_release(user, repo, tag, apikey=apikey)
    if release is None or release.get("draft"):
        information["remote"] = {"name": "-", "value": None, "release_notes": None}
        return information, True

    version, asset = _find_wheel(release, package)
    if not _is_release_asset(asset, user, repo, tag):
        from ..exceptions import CheckError

        raise CheckError(
            "nightly release asset does not point at the configured repository"
        )

    version_string = str(version)
    information["remote"] = {
        "name": version_string,
        "value": version_string,
        "release_notes": release.get("html_url"),
        # Used by the update plugin to install the exact wheel the check
        # selected. The displayed and logged version stays version_string.
        "asset": asset,
    }

    compare_type = _get_sanitized_compare_type(check.get("release_compare", "unequal"))
    force_base = check.get("force_base", False)
    return information, _is_current(information, compare_type, force_base=force_base)
