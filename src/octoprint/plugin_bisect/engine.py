"""High level plugin bisect session operations."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from . import inventory as inventory_module
from . import state, storage
from .lock import is_server_locked
from .state import (
    OUTCOME_ABORTED,
    RESULTS,
    STATUS_ACTIVE,
    build_report,
    compute_validity,
    create_session,
    current_round,
    mark_aborted,
    normalize_inventory,
    utc_now_iso,
)
from .storage import CorruptStateError  # noqa: F401 - re-exported

logger = logging.getLogger(__name__)


class BisectError(Exception):
    code = "bisect_error"

    def __init__(self, message, code=None, details=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        self.details = details


class NoSessionError(BisectError):
    code = "no_session"


class SessionExistsError(BisectError):
    code = "session_exists"


class InvalidStateError(BisectError):
    code = "invalid_state"


def _iso(now):
    if now is None:
        return utc_now_iso()
    if isinstance(now, str):
        return now
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    return str(now)


def safe_mode_reason(settings, safe_mode=None):
    """Resolve a safe mode value into a stable reason string."""

    if not safe_mode:
        return None
    if isinstance(safe_mode, str) and safe_mode not in ("safe_mode", "1", "true"):
        return safe_mode
    try:
        if settings.getBoolean(["server", "startOnceInSafeMode"]):
            return "settings"
    except Exception:
        pass
    try:
        flag = os.path.join(settings._basedir, ".incomplete_startup")
        if os.path.exists(flag) and not settings.getBoolean(
            ["server", "ignoreIncompleteStartup"]
        ):
            return "incomplete_startup"
    except Exception:
        pass
    return "flag"


def detect_safe_mode_evidence(settings, safe_mode=None):
    """Return a safe mode reason when the next/current start would be safe mode."""

    reason = safe_mode_reason(settings, safe_mode)
    if reason:
        return reason
    try:
        if settings.getBoolean(["server", "startOnceInSafeMode"]):
            return "settings"
    except Exception:
        pass
    try:
        flag = os.path.join(settings._basedir, ".incomplete_startup")
        if os.path.exists(flag) and not settings.getBoolean(
            ["server", "ignoreIncompleteStartup"]
        ):
            return "incomplete_startup"
    except Exception:
        pass
    return None


def restore_original_disabled(settings, original_disabled):
    """Put the session-start ``plugins._disabled`` snapshot back into config."""

    original = list(original_disabled or [])
    current = list(settings.get(["plugins", "_disabled"]) or [])
    if current == original:
        return True
    try:
        settings.set(["plugins", "_disabled"], original)
        settings.save()
        return list(settings.get(["plugins", "_disabled"]) or []) == original
    except Exception:
        logger.exception("Could not restore plugins._disabled snapshot")
        return False


def _dedupe(values):
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


class BisectEngine:
    def __init__(
        self,
        settings,
        data_dir=None,
        inventory_provider=None,
        now=None,
        octoprint_version=None,
    ):
        self.settings = settings
        self._data_dir = data_dir
        self._inventory_provider = inventory_provider
        self._now = now
        self._octoprint_version = octoprint_version

    @property
    def bisect_dir(self):
        return storage.bisect_dir(self.settings, self._data_dir)

    @property
    def session_path(self):
        return storage.session_path(self.settings, self._data_dir)

    def now_iso(self):
        return _iso(self._now() if callable(self._now) else self._now)

    def _octoprint_version_string(self):
        if self._octoprint_version:
            return self._octoprint_version
        try:
            import octoprint

            return getattr(octoprint, "__version__", "unknown")
        except Exception:
            return "unknown"

    def _scan_inventory(self):
        if self._inventory_provider is not None:
            result = self._inventory_provider()
        else:
            result = inventory_module.scan_plugins(self.settings)
        if not isinstance(result, dict):
            result = {"installed": result, "suspects": result}
        installed = normalize_inventory(result.get("installed") or [])
        suspects = state.normalize_suspects(result.get("suspects") or [])
        return {"installed": installed, "suspects": suspects}

    def _current_disabled(self):
        return list(self.settings.get(["plugins", "_disabled"]) or [])

    def load_session(self):
        return storage.load_session_file(self.session_path)

    def save_session(self, session):
        storage.save_session_file(self.session_path, session)

    def remove_session(self):
        storage.remove_session_file(self.session_path)

    def drop_session_file(self):
        storage.remove_session_file(self.session_path)

    def _active_session(self):
        session = self.load_session()
        if session is None:
            return None
        if session.get("status") != STATUS_ACTIVE:
            return None
        return session

    def check_drift(self, session, save=True):
        """Detect outside changes and mark the session tainted."""

        if session.get("tainted"):
            return None

        config_changed = self._current_disabled() != list(
            session.get("original_disabled") or []
        )
        current_inventory = self._scan_inventory()["installed"]
        previous_inventory = normalize_inventory(session.get("installed_inventory") or [])

        previous_by_id = {entry["id"]: entry for entry in previous_inventory}
        current_by_id = {entry["id"]: entry for entry in current_inventory}

        added = sorted(set(current_by_id) - set(previous_by_id))
        removed = sorted(set(previous_by_id) - set(current_by_id))
        changed = sorted(
            key
            for key in set(current_by_id) & set(previous_by_id)
            if current_by_id[key] != previous_by_id[key]
        )
        inventory_changed = bool(added or removed or changed)

        if not config_changed and not inventory_changed:
            return None

        details = {
            "config_disabled_changed": config_changed,
            "inventory_changed": inventory_changed,
            "inventory_added": added,
            "inventory_removed": removed,
            "inventory_versions_changed": changed,
        }
        session["tainted"] = True
        session["taint_reason"] = "outside_changes"
        session["taint_details"] = details
        session["tainted_at"] = self.now_iso()
        session["updated_at"] = session["tainted_at"]
        if save:
            self.save_session(session)
        return details

    def start_session(self, safe_mode=None):
        existing = self.load_session()
        if existing is not None:
            if existing.get("status") == STATUS_ACTIVE:
                raise SessionExistsError(
                    "A plugin bisect session is already active. Record a result or abort it first."
                )
            self.remove_session()

        safe_reason = detect_safe_mode_evidence(self.settings, safe_mode)
        if safe_reason:
            raise InvalidStateError(
                _safe_mode_message(safe_reason),
                code="safe_mode",
                details={"reason": safe_reason},
            )

        inventory = self._scan_inventory()
        suspects = inventory["suspects"]
        if not suspects:
            raise InvalidStateError(
                "No enabled third-party plugins are available for a bisect session.",
                code="no_suspects",
            )

        session = create_session(
            suspects=suspects,
            inventory=inventory["installed"],
            original_disabled=self._current_disabled(),
            octoprint_version=self._octoprint_version_string(),
            now=self.now_iso(),
        )
        self.save_session(session)
        return session

    def get_status(self, safe_mode=None, include_candidates=True):
        session = self.load_session()
        active = session is not None and session.get("status") == STATUS_ACTIVE
        if not active:
            session = None

        candidates = []
        if include_candidates:
            try:
                candidates = self._scan_inventory()["suspects"]
            except Exception:
                logger.exception("Could not scan plugin inventory for bisect status")
                candidates = []

        current = current_round(session) if session else None
        validity = compute_validity(session, current) if session else None
        summary = storage.latest_report_summary(self.bisect_dir)
        return {
            "schema_version": state.SCHEMA_VERSION,
            "active": active,
            "session": session,
            "current_round": current,
            "validity": validity,
            "tainted": bool(session.get("tainted")) if session else False,
            "taint_reason": session.get("taint_reason") if session else None,
            "taint_details": session.get("taint_details") if session else None,
            "safe_mode_evidence": detect_safe_mode_evidence(self.settings, safe_mode),
            "candidates": candidates,
            "candidate_count": len(candidates),
            "last_report": summary,
        }

    def record_result(self, result):
        if result not in RESULTS:
            raise InvalidStateError(
                f"Invalid result {result!r}, expected one of: {', '.join(RESULTS)}",
                code="invalid_result",
            )

        session = self._active_session()
        if session is None:
            raise NoSessionError("No active plugin bisect session.")

        drift = self.check_drift(session)
        if session.get("tainted") or drift:
            raise InvalidStateError(
                "Outside changes were detected while the session was active "
                "(plugins._disabled or the installed plugin set changed). "
                "The session is tainted and no result can be recorded; abort it to restore the snapshot.",
                code="tainted",
                details=session.get("taint_details"),
            )

        round_data = current_round(session)
        validity = compute_validity(session, round_data)
        if not validity["valid"]:
            reason = validity["invalid_reason"]
            message = {
                "not_started": "Restart OctoPrint before recording a result: the current round has not booted with its plugin overlay.",
                "safe_mode": "The current round was started in safe mode, so a result would be invalid. Restart OctoPrint normally or abort the session.",
                "incomplete_startup": "The last startup did not complete normally, so the current round is invalid. Restart OctoPrint or abort the session.",
                "already_recorded": "The current round already has a recorded result.",
            }.get(reason, f"The current round is invalid ({reason}).")
            raise InvalidStateError(message, code=reason, details=validity)

        now = self.now_iso()
        transition = state.apply_result(session, result, now=now)
        if transition["finished"]:
            restored = self._current_disabled() == list(
                session.get("original_disabled") or []
            )
            if not restored:
                restored = restore_original_disabled(
                    self.settings, session["original_disabled"]
                )
            report = build_report(session, restored=restored, now=now)
            report_name = storage.write_report(self.bisect_dir, report, now=now)
            self.remove_session()
            return {
                "finished": True,
                "outcome": transition["outcome"],
                "culprit": transition.get("culprit"),
                "inconclusive_reason": session.get("inconclusive_reason"),
                "report": report,
                "report_filename": report_name,
                "restored": restored,
                "session": session,
                "round": round_data,
            }

        session["updated_at"] = now
        self.save_session(session)
        return {
            "finished": False,
            "outcome": None,
            "culprit": None,
            "session": session,
            "round": transition["round"],
        }

    def abort_session(self):
        session = self._active_session()
        if session is None:
            raise NoSessionError("No active plugin bisect session.")

        now = self.now_iso()
        drift = self.check_drift(session)
        drifted = bool(drift or session.get("tainted"))
        current_disabled = self._current_disabled()
        original = list(session.get("original_disabled") or [])
        if drifted or current_disabled != original:
            restored = restore_original_disabled(self.settings, original)
        else:
            restored = True

        mark_aborted(session, now=now)
        report = build_report(session, restored=restored, now=now)
        report_name = storage.write_report(self.bisect_dir, report, now=now)
        self.remove_session()
        return {
            "finished": True,
            "outcome": OUTCOME_ABORTED,
            "culprit": None,
            "drifted": drifted,
            "restored": restored,
            "report": report,
            "report_filename": report_name,
            "session": session,
        }


def _safe_mode_message(reason):
    if reason == "incomplete_startup":
        return (
            "The previous startup failed, so OctoPrint would start in safe mode. "
            "Restart OctoPrint normally first or clear the failed startup before starting a bisect session."
        )
    return (
        "OctoPrint is configured to start in safe mode. Starting a plugin bisect "
        "session is not possible while safe mode is active or pending."
    )


def _make_engine(settings, data_dir=None, inventory_provider=None, now=None, **kwargs):
    return BisectEngine(
        settings,
        data_dir=data_dir,
        inventory_provider=inventory_provider,
        now=now,
        **kwargs,
    )


def start_session(settings, safe_mode=None, **kwargs):
    return _make_engine(settings, **kwargs).start_session(safe_mode=safe_mode)


def get_status(settings, safe_mode=None, **kwargs):
    return _make_engine(settings, **kwargs).get_status(safe_mode=safe_mode)


def record_result(settings, result, **kwargs):
    return _make_engine(settings, **kwargs).record_result(result)


def abort_session(settings, **kwargs):
    return _make_engine(settings, **kwargs).abort_session()


def prepare_server_startup(
    settings,
    safe_mode=None,
    data_dir=None,
    inventory_provider=None,
    now=None,
    octoprint_version=None,
):
    """Apply the active round overlay and record the boot fact.

    Returns a dictionary describing what happened.  Never raises for session
    corruption so a broken session file can never prevent the server from
    starting.
    """

    engine = BisectEngine(
        settings,
        data_dir=data_dir,
        inventory_provider=inventory_provider,
        now=now,
        octoprint_version=octoprint_version,
    )
    try:
        if not os.path.exists(engine.session_path):
            return {"active": False, "overlay": None}
        if is_server_locked(None, data_dir=engine.bisect_dir):
            logger.warning(
                "Another OctoPrint instance appears to be running; not touching the plugin bisect session"
            )
            return {"active": False, "skipped": True, "overlay": None}
        session = engine.load_session()
        if not session or session.get("status") != STATUS_ACTIVE:
            return {"active": False, "overlay": None}

        engine.check_drift(session)
        reason = safe_mode_reason(settings, safe_mode)
        round_data = current_round(session)
        if round_data is None:
            logger.warning("Plugin bisect session has no current round; ignoring it")
            return {"active": False, "overlay": None}

        started_at = engine.now_iso()
        round_data["boot"] = {
            "round_id": round_data["id"],
            "started_at": started_at,
            "completed": False,
            "safe_mode": bool(reason),
            "safe_mode_reason": reason,
        }
        session["updated_at"] = started_at

        overlay = None
        disabled = []
        tainted = bool(session.get("tainted"))
        if not tainted and reason is None:
            disabled = list(round_data.get("disabled") or [])
            overlay = _dedupe(
                list(session.get("original_disabled") or []) + list(disabled)
            )
        engine.save_session(session)

        if tainted:
            logger.warning(
                "Plugin bisect session %s is tainted by outside changes; starting without the round overlay. Abort the session to restore the snapshot.",
                session.get("session_id"),
            )
        elif reason:
            logger.warning(
                "Plugin bisect session %s round %s was started in safe mode (%s); the round is invalid and cannot record a result",
                session.get("session_id"),
                round_data["id"],
                reason,
            )
        else:
            logger.info(
                "Plugin bisect session %s round %s active; disabled suspects: %s",
                session.get("session_id"),
                round_data["id"],
                ", ".join(disabled) if disabled else "(none)",
            )

        return {
            "active": True,
            "overlay": overlay,
            "disabled": disabled,
            "round": round_data["id"],
            "kind": round_data.get("kind"),
            "suspects": list(round_data.get("candidates") or []),
            "tainted": tainted,
            "taint_reason": session.get("taint_reason"),
            "safe_mode": reason,
            "valid": not tainted and reason is None,
            "session_id": session.get("session_id"),
        }
    except CorruptStateError as exc:
        logger.error("Plugin bisect session file is corrupt, ignoring it: %s", exc)
        return {"active": False, "overlay": None, "error": "corrupt_state"}
    except Exception:
        logger.exception("Error while preparing plugin bisect startup")
        return {"active": False, "overlay": None, "error": "error"}


def mark_server_startup_complete(
    settings,
    data_dir=None,
    inventory_provider=None,
    now=None,
    octoprint_version=None,
):
    engine = BisectEngine(
        settings,
        data_dir=data_dir,
        inventory_provider=inventory_provider,
        now=now,
        octoprint_version=octoprint_version,
    )
    try:
        session = engine.load_session()
        if not session or session.get("status") != STATUS_ACTIVE:
            return False
        round_data = current_round(session)
        if not round_data:
            return False
        boot = round_data.get("boot")
        if not boot or boot.get("completed"):
            return False
        completed_at = engine.now_iso()
        boot["completed"] = True
        boot["completed_at"] = completed_at
        session["updated_at"] = completed_at
        engine.save_session(session)
        return True
    except CorruptStateError:
        return False
    except Exception:
        logger.exception("Error while marking plugin bisect startup complete")
        return False


__all__ = [
    "BisectEngine",
    "BisectError",
    "CorruptStateError",
    "InvalidStateError",
    "NoSessionError",
    "SessionExistsError",
    "abort_session",
    "detect_safe_mode_evidence",
    "get_status",
    "mark_server_startup_complete",
    "prepare_server_startup",
    "record_result",
    "restore_original_disabled",
    "safe_mode_reason",
    "start_session",
]
