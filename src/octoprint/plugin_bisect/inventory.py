"""Discovery of installed third-party plugins without importing them."""

from __future__ import annotations

import logging
import os
from importlib import metadata

from octoprint.plugin.core import ControlProperties, parse_plugin_metadata
from octoprint.util.version import is_python_compatible

logger = logging.getLogger(__name__)

# Mirrors octoprint.plugin.plugin_manager's default for plugins that are
# installed separately but considered part of OctoPrint.
CONSIDERED_BUNDLED = frozenset(("firmware_check", "file_check", "pi_support"))


def _bundled_plugin_folder():
    import octoprint

    return os.path.join(os.path.dirname(os.path.realpath(octoprint.__file__)), "plugins")


def _folder_entries(folder):
    result = []
    if not folder or not os.path.isdir(folder):
        return result
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return result
    for entry in entries:
        try:
            if entry.is_dir():
                init_py = os.path.join(entry.path, "__init__.py")
                if not os.path.isfile(init_py):
                    continue
                yield entry.name, entry.path
            elif entry.is_file():
                key, ext = os.path.splitext(entry.name)
                if ext != ".py" or key.startswith("__"):
                    continue
                yield key, entry.path
        except OSError:
            continue


def _folder_plugin(key, path, bundled):
    metadata = {}
    incompatible = False
    try:
        metadata = parse_plugin_metadata(path) or {}
    except SyntaxError:
        incompatible = True
    except Exception:
        logger.debug("Could not parse plugin metadata for %s", key, exc_info=True)

    compat = metadata.get(ControlProperties.attr_pythoncompat)
    if compat is not None and not is_python_compatible(compat):
        incompatible = True

    return {
        "id": key,
        "name": metadata.get(ControlProperties.attr_name) or key,
        "version": metadata.get(ControlProperties.attr_version),
        "bundled": bundled,
        "incompatible": incompatible,
        "blocklisted": False,
    }


def _entry_point_source(entry_point):
    value = (entry_point.value or "").split(":", 1)[0].strip()
    return value


def _entry_point_metadata(dist, entry_point):
    value = _entry_point_source(entry_point)
    if not value:
        return {}
    module_path = value.replace(".", "/")
    candidates = (module_path + "/__init__.py", module_path + ".py")
    try:
        files = dist.files or []
    except Exception:
        return {}
    for file in files:
        try:
            posix = str(file).replace("\\", "/")
        except Exception:
            continue
        if posix in candidates:
            try:
                path = os.fspath(dist.locate_file(file))
                return parse_plugin_metadata(path) or {}
            except Exception:
                return {}
    return {}


def _entry_point_plugin(dist, group, entry_point):
    key = entry_point.name
    meta = dist.metadata
    name = None
    version = None
    if meta:
        name = meta.get("Name")
        version = meta.get("Version")
    plugin_metadata = _entry_point_metadata(dist, entry_point)
    incompatible = False
    compat = plugin_metadata.get(ControlProperties.attr_pythoncompat)
    if compat is not None and not is_python_compatible(compat):
        incompatible = True
    return {
        "id": key,
        "name": plugin_metadata.get(ControlProperties.attr_name) or name or key,
        "version": plugin_metadata.get(ControlProperties.attr_version) or version,
        "bundled": False,
        "incompatible": incompatible,
        "blocklisted": False,
        "dist": dist,
    }


def _iter_entry_points():
    try:
        distributions = list(metadata.distributions())
    except Exception:
        logger.debug("Could not enumerate installed distributions", exc_info=True)
        return []
    found = []
    for dist in distributions:
        try:
            entry_points = [
                entry_point
                for entry_point in dist.entry_points
                if entry_point.group == "octoprint.plugin"
            ]
        except Exception:
            continue
        for entry_point in entry_points:
            found.append((dist, entry_point))
    return found


def _load_blocklist(settings):
    try:
        if not settings.getBoolean(["server", "pluginBlocklist", "enabled"]):
            return []
    except Exception:
        return []
    path = os.path.join(settings.getBaseFolder("data"), "plugin_blocklist.yaml")
    if not os.path.isfile(path):
        return []
    try:
        from octoprint.util import yaml

        result = yaml.load_from_file(path=path)
        return result if isinstance(result, list) else []
    except Exception:
        return []


def _is_blocklisted(plugin, blocklist):
    plugin_id = plugin["id"]
    version = plugin.get("version")
    for entry in blocklist:
        if isinstance(entry, (list, tuple)):
            if len(entry) != 2 or entry[0] != plugin_id:
                continue
            spec = str(entry[1])
            if not version:
                continue
            try:
                from packaging.specifiers import SpecifierSet
                from packaging.version import Version

                if Version(str(version)) in SpecifierSet(spec):
                    return True
            except Exception:
                continue
        elif isinstance(entry, str) and entry == plugin_id:
            return True
    return False


def scan_plugins(settings):
    """Discover installed plugins without importing third-party code.

    Returns ``{"installed": [...], "suspects": [...]}``.  ``installed`` holds
    every discovered non-bundled plugin (for drift detection) and ``suspects``
    only those that are enabled, compatible and not blocklisted.
    """

    found = {}
    bundled_keys = set()

    for key, path in _folder_entries(_bundled_plugin_folder()):
        if key in bundled_keys:
            continue
        bundled_keys.add(key)
        found[key] = _folder_plugin(key, path, bundled=True)

    user_folder = None
    try:
        user_folder = settings.getBaseFolder("plugins")
    except Exception:
        user_folder = None

    for key, path in _folder_entries(user_folder):
        if key in found:
            continue
        found[key] = _folder_plugin(key, path, bundled=False)

    for dist, entry_point in _iter_entry_points():
        key = entry_point.name
        if key in found or key in bundled_keys or key in CONSIDERED_BUNDLED:
            continue
        found[key] = _entry_point_plugin(dist, "octoprint.plugin", entry_point)

    for plugin in found.values():
        plugin.pop("dist", None)

    third_party = {
        key: plugin for key, plugin in found.items() if not plugin.get("bundled")
    }

    blocklist = _load_blocklist(settings)
    try:
        disabled = set(settings.get(["plugins", "_disabled"]) or [])
    except Exception:
        disabled = set()
    try:
        forced_compatible = set(settings.get(["plugins", "_forcedCompatible"]) or [])
    except Exception:
        forced_compatible = set()

    installed = []
    suspects = []
    for key in sorted(third_party):
        plugin = third_party[key]
        if _is_blocklisted(plugin, blocklist):
            plugin["blocklisted"] = True
        if plugin["id"] in forced_compatible:
            plugin["incompatible"] = False
        entry = {
            "id": plugin["id"],
            "name": plugin["name"] or plugin["id"],
            "version": plugin.get("version"),
        }
        installed.append(entry)
        if (
            plugin["id"] not in disabled
            and not plugin.get("blocklisted")
            and not plugin.get("incompatible")
        ):
            suspects.append(dict(entry))

    return {"installed": installed, "suspects": suspects}
