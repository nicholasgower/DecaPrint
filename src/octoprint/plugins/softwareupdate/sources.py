__author__ = "DecaPrint"
__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The DecaPrint Project - Released under terms of the AGPLv3 License"

"""
Core source profiles for the software update plugin.

Both OctoPrint and DecaPrint are distributed as the same Python distribution
(``OctoPrint``), so switching between them is a reinstall of that distribution
followed by a restart.  A profile describes where the selected source lives and
how it is installed.
"""

import copy
import os
import shutil

# The source a fresh DecaPrint installation tracks.  Set to ``octoprint`` to
# default to upstream releases instead, or ``nightly`` to follow the rolling
# nightly pre-release.
DEFAULT_SOURCE = "decaprint"

CORE_SOURCES = {
    "decaprint": {
        "displayName": "DecaPrint",
        "type": "github_commit",
        "user": "nicholasgower",
        "repo": "DecaPrint",
        "branch": "dev",
        "method": "pip",
        "pip": "https://github.com/nicholasgower/DecaPrint/archive/{target_version}.zip",
        "restart": "octoprint",
    },
    "nightly": {
        "displayName": "DecaPrint Nightly",
        "type": "github_nightly",
        "user": "nicholasgower",
        "repo": "DecaPrint",
        "package": "octoprint",
        "tag": "nightly",
        "method": "pip",
        # Fallback if the check cannot resolve a platform wheel. The checker
        # normally returns the exact asset for the running platform.
        "pip": "https://github.com/nicholasgower/DecaPrint/releases/download/nightly/octoprint-{target_version}-py3-none-any.whl",
        "restart": "octoprint",
        # The nightly is a snapshot of dev, so it may be older than the
        # installed commit. Selecting the source should still install it.
        "release_compare": "unequal",
        # Only the latest run's assets are kept, so do not reuse a resolved
        # wheel URL for a whole day.
        "cache_ttl": 30,
    },
    "octoprint": {
        "displayName": "OctoPrint",
        "type": "github_release",
        "user": "OctoPrint",
        "repo": "OctoPrint",
        "method": "pip",
        "pip": "https://github.com/OctoPrint/OctoPrint/archive/{target_version}.zip",
        "restart": "octoprint",
        "stable_branch": {
            "branch": "stable",
            "commitish": ["main"],
            "name": "Stable",
        },
        "prerelease_branches": [
            {
                "branch": "prerelease",
                "commitish": ["next"],
                "name": "Release Candidates",
            }
        ],
    },
}

# Profiles that install the same distribution. A DecaPrint dev checkout and a
# DecaPrint nightly wheel are both DecaPrint, so changing between them is a
# channel change, not a source switch that needs a forced reinstall.
CORE_SOURCE_FAMILIES = {
    "decaprint": "decaprint",
    "nightly": "decaprint",
    "octoprint": "octoprint",
}

SWITCH_PLUGIN_KEY = "decaprint_switch"
SWITCH_PLUGIN_VERSION = "0.1.0"
SWITCH_PLUGIN_MARKER = ".decaprint-managed"

_SWITCH_PLUGIN_SOURCE = os.path.join(os.path.dirname(__file__), "switch_plugin")


def installed_source():
    """
    Returns the source of the currently running installation.

    The marker is defined in :mod:`octoprint` and is absent from upstream
    OctoPrint, so installing one over the other flips it automatically.
    """

    import octoprint

    return "decaprint" if getattr(octoprint, "__decaprint__", False) else "octoprint"


def selected_source(check):
    """Returns the configured source of a check, or ``None`` if it is custom."""

    source = check.get("source") if check else None
    return source if source in CORE_SOURCES else None


def source_family(source):
    """Returns the distribution a core source installs, or ``None`` if unknown."""

    return CORE_SOURCE_FAMILIES.get(source)


def same_core_source(left, right):
    """Whether two core sources install the same distribution."""

    family = source_family(left)
    return family is not None and family == source_family(right)


def expand_check(check):
    """
    Expands a check that selects a core source into a complete check config.

    Keys other than ``source`` are treated as user overrides on top of the
    profile, so manual tweaks such as a custom ``pip`` target keep working.
    Checks with an unknown or missing source are returned unchanged.
    """

    if not check:
        return check

    source = check.get("source")
    profile = CORE_SOURCES.get(source)
    if profile is None:
        return check

    result = copy.deepcopy(profile)
    result.update({key: value for key, value in check.items() if key != "source"})
    result["source"] = source
    return result


def switch_target(installed):
    """Returns the source a switch would move to, or ``None`` if unknown."""

    if installed == "decaprint":
        return "octoprint"
    if installed == "octoprint":
        return "decaprint"
    return None


def _is_managed_switch_plugin(target):
    if not os.path.isdir(target):
        return False

    if os.path.isfile(os.path.join(target, SWITCH_PLUGIN_MARKER)):
        return True

    # A partial copy may have lost the marker. Recognize our own plugin by its
    # name so the next attempt can repair it.
    init_py = os.path.join(target, "__init__.py")
    try:
        with open(init_py, encoding="utf-8") as init_file:
            return '__plugin_name__ = "DecaPrint Switch"' in init_file.read()
    except OSError:
        return False


def ensure_switch_plugin(plugins_folder):
    """
    Installs or refreshes the DecaPrint switch plugin in the basedir plugin
    folder.

    The plugin lives outside the ``octoprint`` distribution, so replacing that
    distribution does not remove it.  Returns a ``(success, message)`` tuple.
    """

    if not plugins_folder:
        return False, "no basedir plugin folder configured"

    source = _SWITCH_PLUGIN_SOURCE
    target = os.path.join(plugins_folder, SWITCH_PLUGIN_KEY)

    if not os.path.isdir(source):
        return False, f"switch plugin source {source!r} is missing"

    if os.path.exists(target) and not _is_managed_switch_plugin(target):
        return (
            False,
            f"{target!r} already exists but is not managed by DecaPrint",
        )

    marker = os.path.join(target, SWITCH_PLUGIN_MARKER)

    try:
        os.makedirs(plugins_folder, exist_ok=True)
        shutil.copytree(
            source,
            target,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        with open(marker, "w", encoding="utf-8") as marker_file:
            marker_file.write(SWITCH_PLUGIN_VERSION)
    except OSError as exc:
        return False, f"could not install switch plugin: {exc}"

    return True, "ok"
