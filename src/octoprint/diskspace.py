"""Free disk space monitoring for upload and configuration partitions.

This module watches the filesystems that back the upload folder and the
configuration directory.  It groups both purposes by device so a shared
filesystem is reported once, emits log messages and events only when a
threshold level changes, and clears a warning only with hysteresis.  Upload and
configuration write paths use it to refuse writes with an actionable error
when the remaining free space reaches the critical threshold.

The paths come from the server's settings and never from request input.
"""

from __future__ import annotations

import errno
import logging
import os
import pathlib
import shutil
import threading
import time
from dataclasses import dataclass

PURPOSE_UPLOADS = "uploads"
PURPOSE_CONFIGURATION = "configuration"

LEVEL_NORMAL = "normal"
LEVEL_WARNING = "warning"
LEVEL_CRITICAL = "critical"

_DEFAULT_ACTIONS = {
    PURPOSE_UPLOADS: "upload files",
    PURPOSE_CONFIGURATION: "save the configuration",
}

_NO_SPACE_ERRNOS = {errno.ENOSPC}
if hasattr(errno, "EDQUOT"):
    _NO_SPACE_ERRNOS.add(errno.EDQUOT)

_NO_SPACE_WINERRORS = {112}  # ERROR_DISK_FULL

_logger = logging.getLogger(__name__)


class LowDiskSpaceError(OSError):
    """A write was refused because the target filesystem is too full."""

    def __init__(self, message, *, purpose=None, free=None, threshold=None):
        super().__init__(message)
        self.errno = errno.ENOSPC
        self.purpose = purpose
        self.free = free
        self.threshold = threshold


def _format_size(value):
    try:
        from octoprint.util import get_formatted_size

        return get_formatted_size(int(value)).strip()
    except Exception:
        return f"{int(value)} bytes"


def low_space_message(action, free=None, threshold=None):
    """Builds an actionable error message for a refused write."""
    if free is not None and threshold is not None:
        return (
            f"Not enough free disk space to {action}: only {_format_size(free)} free, "
            f"at least {_format_size(threshold)} required. Free up disk space and try again."
        )
    return f"Not enough free disk space to {action}. Free up disk space and try again."


def is_no_space_error(error):
    """Returns True if ``error`` or its cause chain reports a full filesystem."""
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError):
            if getattr(current, "errno", None) in _NO_SPACE_ERRNOS:
                return True
            if getattr(current, "winerror", None) in _NO_SPACE_WINERRORS:
                return True
        cause = getattr(current, "cause", None)
        if cause is None:
            cause = current.__cause__
        if cause is None:
            cause = current.__context__
        current = cause
    return False


def _int_setting(settings_obj, path, default=0):
    try:
        value = settings_obj.getInt(list(path))
    except Exception:
        return default
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, value)


def _config_directory(settings_obj):
    configfile = getattr(settings_obj, "_configfile", None)
    if isinstance(configfile, (str, pathlib.PurePath)):
        try:
            return os.path.dirname(os.path.abspath(str(configfile)))
        except Exception:
            pass
    try:
        return settings_obj.getBaseFolder("base", check_writable=False)
    except TypeError:
        try:
            return settings_obj.getBaseFolder("base")
        except Exception:
            return None
    except Exception:
        return None


def _current_paths(settings_obj):
    paths = {}

    uploads = None
    try:
        uploads = settings_obj.getBaseFolder(
            "uploads", create=False, check_writable=False
        )
    except TypeError:
        try:
            uploads = settings_obj.getBaseFolder("uploads", check_writable=False)
        except Exception:
            uploads = None
    except Exception:
        uploads = None
    if uploads:
        paths[PURPOSE_UPLOADS] = uploads

    config_dir = _config_directory(settings_obj)
    if config_dir:
        paths[PURPOSE_CONFIGURATION] = config_dir

    return paths


def _device_key(path):
    """Identifies the filesystem holding ``path`` so shared mounts are grouped."""
    stat = os.stat(path)
    return ("dev", stat.st_dev)


class _FilesystemState:
    def __init__(self):
        self.level = LEVEL_NORMAL
        self.warning_active = False
        self.critical_active = False
        self.purposes = ()

    def copy_purposes(self):
        return tuple(self.purposes)


@dataclass(frozen=True)
class DiskSpaceResult:
    purposes: tuple[str, ...]
    free: int
    total: int
    level: str
    warning: int
    critical: int
    hysteresis: int


class DiskSpaceMonitor:
    """Tracks free space and warning levels for a set of backing paths."""

    def __init__(
        self,
        settings_provider=None,
        *,
        cache_seconds=5.0,
        clock=time.monotonic,
    ):
        self._settings_provider = settings_provider
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self._states = {}
        self._usage_cache = {}

    def _get_settings(self):
        provider = self._settings_provider
        if provider is None:
            from octoprint.settings import settings

            return settings()
        if callable(provider):
            return provider()
        return provider

    def check_all(self, force=False):
        """Checks upload and configuration storage and prunes stale targets."""
        try:
            settings_obj = self._get_settings()
            paths = _current_paths(settings_obj)
            return self._check(
                paths,
                settings_obj,
                force=force,
                prune=True,
                exact_purposes=True,
            )
        except Exception:
            _logger.debug("Could not check free disk space", exc_info=True)
            return {}

    def check_purpose(self, purpose, path, settings_obj=None, force=False):
        """Checks one purpose and returns its result, or ``None`` if unknown."""
        if not path:
            return None
        try:
            if settings_obj is None:
                settings_obj = self._get_settings()
            paths = _current_paths(settings_obj)
            paths[purpose] = path
            results = self._check(
                paths,
                settings_obj,
                force=force,
                prune=False,
                exact_purposes=False,
            )
        except Exception:
            _logger.debug(
                "Could not check free disk space for %s", purpose, exc_info=True
            )
            return None
        return results.get(purpose)

    def _check(self, paths, settings_obj, *, force, prune, exact_purposes):
        warning = _int_setting(settings_obj, ("server", "diskspace", "warning"))
        critical = _int_setting(settings_obj, ("server", "diskspace", "critical"))
        hysteresis = _int_setting(settings_obj, ("server", "diskspace", "hysteresis"))

        groups = {}
        for purpose, path in paths.items():
            if not path:
                continue
            try:
                key = _device_key(path)
            except Exception:
                _logger.debug(
                    "Could not determine filesystem for %s storage",
                    purpose,
                    exc_info=True,
                )
                continue
            if key is None:
                key = ("path", os.path.abspath(path))
            group = groups.setdefault(key, {"purposes": [], "paths": []})
            group["purposes"].append(purpose)
            group["paths"].append(path)

        now = self._clock()
        results = {}
        transitions = []
        current_keys = set()

        with self._lock:
            for key, group in groups.items():
                current_keys.add(key)
                path = group["paths"][0]
                cached = self._usage_cache.get(key)
                if (
                    not force
                    and cached is not None
                    and now - cached[0] < self._cache_seconds
                ):
                    _, free, total = cached
                else:
                    try:
                        usage = shutil.disk_usage(path)
                    except Exception:
                        _logger.debug(
                            "Could not read free disk space for %s storage",
                            ", ".join(group["purposes"]),
                            exc_info=True,
                        )
                        continue
                    free = int(usage.free)
                    total = int(usage.total)
                    self._usage_cache[key] = (now, free, total)

                state = self._states.get(key)
                if state is None:
                    state = _FilesystemState()
                    self._states[key] = state

                if exact_purposes:
                    state.purposes = tuple(sorted(set(group["purposes"])))
                else:
                    state.purposes = tuple(
                        sorted(set(state.purposes) | set(group["purposes"]))
                    )

                if free <= critical:
                    state.critical_active = True
                elif state.critical_active and free >= critical + hysteresis:
                    state.critical_active = False

                if free <= warning:
                    state.warning_active = True
                elif state.warning_active and free >= warning + hysteresis:
                    state.warning_active = False

                if state.critical_active:
                    new_level = LEVEL_CRITICAL
                elif state.warning_active:
                    new_level = LEVEL_WARNING
                else:
                    new_level = LEVEL_NORMAL

                previous = state.level
                state.level = new_level
                result = DiskSpaceResult(
                    purposes=state.copy_purposes(),
                    free=free,
                    total=total,
                    level=new_level,
                    warning=warning,
                    critical=critical,
                    hysteresis=hysteresis,
                )
                for purpose in group["purposes"]:
                    results[purpose] = result

                if new_level != previous:
                    transitions.append(
                        (
                            state.copy_purposes(),
                            previous,
                            new_level,
                            free,
                            total,
                            warning,
                            critical,
                        )
                    )

            if prune:
                for key in list(self._states):
                    if key not in current_keys:
                        del self._states[key]
                for key in list(self._usage_cache):
                    if key not in current_keys:
                        del self._usage_cache[key]

        for transition in transitions:
            self._emit_transition(*transition)

        return results

    def _emit_transition(
        self,
        purposes,
        previous,
        new_level,
        free,
        total,
        warning,
        critical,
    ):
        areas = " and ".join(purposes) if purposes else "storage"
        free_text = _format_size(free)
        warning_text = _format_size(warning)
        critical_text = _format_size(critical)

        if new_level == LEVEL_NORMAL:
            threshold = 0
            _logger.info(
                "Disk space recovered on %s storage: %s free "
                "(warning threshold %s, critical threshold %s)",
                areas,
                free_text,
                warning_text,
                critical_text,
            )
        elif new_level == LEVEL_CRITICAL:
            threshold = critical
            _logger.warning(
                "Disk space critically low on %s storage: %s free, "
                "critical threshold %s. Uploads and configuration saves will fail "
                "until disk space is freed.",
                areas,
                free_text,
                critical_text,
            )
        elif previous == LEVEL_CRITICAL:
            threshold = warning
            _logger.warning(
                "Disk space on %s storage eased from critical to warning: %s free, "
                "warning threshold %s",
                areas,
                free_text,
                warning_text,
            )
        else:
            threshold = warning
            _logger.warning(
                "Low disk space on %s storage: %s free, warning threshold %s",
                areas,
                free_text,
                warning_text,
            )

        payload = {
            "level": new_level,
            "areas": list(purposes),
            "free": int(free),
            "total": int(total),
            "threshold": int(threshold),
            "warning": int(warning),
            "critical": int(critical),
        }
        event = None
        try:
            from octoprint.events import Events, eventManager

            event = (
                Events.DISK_SPACE_RECOVERED
                if new_level == LEVEL_NORMAL
                else Events.DISK_SPACE_LOW
            )
            eventManager().fire(event, payload)
        except Exception:
            _logger.debug("Could not fire disk space event %s", event, exc_info=True)


_monitor = None
_monitor_lock = threading.Lock()


def get_monitor():
    """Returns the process-wide monitor, creating it on first use."""
    global _monitor
    with _monitor_lock:
        if _monitor is None:
            _monitor = DiskSpaceMonitor()
        return _monitor


def set_monitor(monitor):
    """Replaces the process-wide monitor (used by the server lifecycle)."""
    global _monitor
    with _monitor_lock:
        _monitor = monitor


def reset_monitor():
    """Drops the process-wide monitor and its cached state."""
    set_monitor(None)


def ensure_free_space(purpose, path, settings_obj=None, action=None, monitor=None):
    """Raises :class:`LowDiskSpaceError` if ``path`` is at the critical threshold.

    The check also updates the monitor state, so a first crossing observed on a
    write attempt logs and emits the warning before the write is refused.
    """
    if not path:
        return None
    monitor = monitor or get_monitor()
    result = monitor.check_purpose(purpose, path, settings_obj=settings_obj)
    if result is not None and result.free <= result.critical:
        # Re-read once before refusing so a user who just freed space can retry
        # immediately instead of waiting for the cached value to expire.
        fresh = monitor.check_purpose(
            purpose, path, settings_obj=settings_obj, force=True
        )
        if fresh is not None:
            result = fresh
    if result is None:
        return None
    if result.free <= result.critical:
        message = low_space_message(
            action or _DEFAULT_ACTIONS.get(purpose, "write files"),
            result.free,
            result.critical,
        )
        raise LowDiskSpaceError(
            message,
            purpose=purpose,
            free=result.free,
            threshold=result.critical,
        )
    return result
