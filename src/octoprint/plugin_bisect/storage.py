"""Atomic persistence for plugin bisect sessions and reports."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone

from .state import SCHEMA_VERSION, report_summary

BISECT_DIR_NAME = "plugin_bisect"
SESSION_FILE_NAME = "session.json"
MAX_REPORTS = 10

_REPORT_NAME_RE = re.compile(r"^report-\d{8}-\d{6}(?:-\d+)?\.json$")


def bisect_dir(settings=None, data_dir=None):
    if data_dir is not None:
        return os.fspath(data_dir)
    if settings is None:
        raise ValueError("Either settings or data_dir is required")
    return os.path.join(settings.getBaseFolder("data"), BISECT_DIR_NAME)


def session_path(settings=None, data_dir=None):
    return os.path.join(bisect_dir(settings, data_dir), SESSION_FILE_NAME)


def reports_dir(settings=None, data_dir=None):
    return bisect_dir(settings, data_dir)


def lock_path(settings=None, data_dir=None):
    return os.path.join(bisect_dir(settings, data_dir), "server.lock")


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def write_json_atomic(path, data):
    """Write JSON through a temporary file in the same directory and replace."""

    directory = os.path.dirname(os.path.abspath(path))
    ensure_dir(directory)
    fd, tmp_path = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".",
        suffix=".tmp",
        dir=directory,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, indent=2, sort_keys=True, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def validate_session_shape(data):
    if not isinstance(data, dict):
        raise ValueError("Session state is not a JSON object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported plugin bisect schema version: {data.get('schema_version')!r}"
        )
    for key in (
        "session_id",
        "status",
        "original_disabled",
        "suspects",
        "rounds",
    ):
        if key not in data:
            raise ValueError(f"Session state is missing {key!r}")
    if not isinstance(data.get("original_disabled"), list):
        raise ValueError("Session original_disabled must be a list")
    if not isinstance(data.get("suspects"), list):
        raise ValueError("Session suspects must be a list")
    if not isinstance(data.get("rounds"), list):
        raise ValueError("Session rounds must be a list")
    index = data.get("current_round_index")
    rounds = data["rounds"]
    if rounds and (not isinstance(index, int) or index < 0 or index >= len(rounds)):
        raise ValueError("Session current_round_index is out of range")
    if "remaining" not in data:
        data["remaining"] = []
    if not isinstance(data["remaining"], list):
        raise ValueError("Session remaining must be a list")
    return data


class CorruptStateError(Exception):
    """Raised when a session or report file cannot be parsed safely."""

    code = "corrupt_state"


def read_json_file(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def load_session_file(path, missing_ok=True):
    if not os.path.exists(path):
        if missing_ok:
            return None
        raise FileNotFoundError(path)
    try:
        data = read_json_file(path)
        return validate_session_shape(data)
    except CorruptStateError:
        raise
    except Exception as exc:
        raise CorruptStateError(f"Invalid plugin bisect session state: {exc}") from exc


def save_session_file(path, session):
    write_json_atomic(path, session)


def remove_session_file(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _report_filename(now):
    if isinstance(now, datetime):
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    else:
        stamp = str(now)[:19].replace("-", "").replace(":", "").replace("T", "-")
        # ``str(now)`` for an ISO timestamp gives YYYYMMDD-HHMMSS already
        if not re.match(r"^\d{8}-\d{6}$", stamp):
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"report-{stamp}.json"


def write_report(directory, report, now=None):
    """Write a report and prune older reports to ``MAX_REPORTS``.

    Returns the relative report file name (never an absolute path).
    """

    ensure_dir(directory)
    base_name = _report_filename(now or report.get("generated_at"))
    name = base_name
    suffix = 2
    while os.path.exists(os.path.join(directory, name)):
        name = base_name[: -len(".json")] + f"-{suffix}.json"
        suffix += 1
    write_json_atomic(os.path.join(directory, name), report)
    prune_reports(directory, keep=MAX_REPORTS)
    return name


def list_report_files(directory):
    try:
        names = [
            entry.name
            for entry in os.scandir(directory)
            if entry.is_file(follow_symlinks=False) and _REPORT_NAME_RE.match(entry.name)
        ]
    except FileNotFoundError:
        return []
    names.sort()
    return names


def prune_reports(directory, keep=MAX_REPORTS):
    names = list_report_files(directory)
    if len(names) <= keep:
        return []
    removed = []

    def sort_key(name):
        path = os.path.join(directory, name)
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            mtime = 0
        return (mtime, name)

    ordered = sorted(names, key=sort_key)
    for name in ordered[: len(ordered) - keep]:
        try:
            os.unlink(os.path.join(directory, name))
            removed.append(name)
        except OSError:
            pass
    return removed


def latest_report(directory):
    """Return ``(name, report)`` for the newest readable report, or ``(None, None)``."""

    names = list_report_files(directory)
    if not names:
        return None, None

    def sort_key(name):
        path = os.path.join(directory, name)
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            mtime = 0
        return (mtime, name)

    for name in sorted(names, key=sort_key, reverse=True):
        try:
            data = read_json_file(os.path.join(directory, name))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("schema_version") == SCHEMA_VERSION:
            return name, data
    return None, None


def latest_report_summary(directory):
    name, report = latest_report(directory)
    if report is None:
        return None
    summary = report_summary(report) or {}
    summary["filename"] = name
    return summary
