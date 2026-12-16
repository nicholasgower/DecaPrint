"""Pure state machine and report model for plugin bisect sessions."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone

SCHEMA_VERSION = 1

RESULT_GOOD = "good"
RESULT_BAD = "bad"
RESULTS = (RESULT_GOOD, RESULT_BAD)

ROUND_SPLIT = "split"
ROUND_CONFIRMATION = "confirmation"

OUTCOME_CULPRIT = "culprit"
OUTCOME_INCONCLUSIVE = "inconclusive"
OUTCOME_ABORTED = "aborted"

STATUS_ACTIVE = "active"
STATUS_FINISHED = "finished"

INCONCLUSIVE_CONFIRMATION = "confirmation_failed"
INCONCLUSIVE_NO_ROUNDS = "no_rounds"


def utc_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _suspect_entry(suspect):
    return {
        "id": suspect["id"],
        "name": suspect.get("name") or suspect["id"],
        "version": suspect.get("version"),
    }


def normalize_suspects(suspects):
    """Return the sorted, serializable suspect list (by plugin id)."""

    result = []
    seen = set()
    for item in suspects or []:
        key = item["id"]
        if key in seen:
            continue
        seen.add(key)
        result.append(_suspect_entry(item))
    result.sort(key=lambda entry: entry["id"])
    return result


def normalize_inventory(inventory):
    """Return the sorted installed third-party plugin inventory."""

    result = []
    seen = set()
    for item in inventory or []:
        key = item["id"]
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "id": key,
                "name": item.get("name") or key,
                "version": item.get("version"),
            }
        )
    result.sort(key=lambda entry: entry["id"])
    return result


def create_session(
    suspects,
    inventory,
    original_disabled,
    octoprint_version,
    now=None,
):
    """Create a new active session and its first round."""

    now = now or utc_now_iso()
    normalized = normalize_suspects(suspects)
    session = {
        "schema_version": SCHEMA_VERSION,
        "session_id": uuid.uuid4().hex,
        "status": STATUS_ACTIVE,
        "created_at": now,
        "updated_at": now,
        "octoprint_version": octoprint_version,
        "original_disabled": list(original_disabled or []),
        "installed_inventory": normalize_inventory(inventory),
        "suspects": normalized,
        "remaining": [entry["id"] for entry in normalized],
        "rounds": [],
        "current_round_index": None,
        "tainted": False,
        "taint_reason": None,
        "taint_details": None,
        "tainted_at": None,
        "outcome": None,
        "culprit": None,
        "inconclusive_reason": None,
        "finished_at": None,
    }
    _append_round(session, now)
    return session


def _disabled_for_round(remaining, kind):
    if kind == ROUND_CONFIRMATION:
        return list(remaining)
    half = len(remaining) // 2
    return list(remaining[:half])


def _append_round(session, now):
    remaining = list(session["remaining"])
    if not remaining:
        raise ValueError("A round needs at least one suspect")

    kind = ROUND_CONFIRMATION if len(remaining) == 1 else ROUND_SPLIT
    disabled = _disabled_for_round(remaining, kind)
    disabled_set = set(disabled)
    enabled = [key for key in remaining if key not in disabled_set]

    round_data = {
        "id": len(session["rounds"]) + 1,
        "kind": kind,
        "candidates": remaining,
        "disabled": disabled,
        "enabled": enabled,
        "result": None,
        "recorded_at": None,
        "boot": None,
    }
    session["rounds"].append(round_data)
    session["current_round_index"] = len(session["rounds"]) - 1
    session["updated_at"] = now
    return round_data


def current_round(session):
    if not session:
        return None
    index = session.get("current_round_index")
    rounds = session.get("rounds") or []
    if index is None or index < 0 or index >= len(rounds):
        return None
    return rounds[index]


def compute_validity(session, round_data=None):
    """Return ``{"valid": bool, "reasons": [...]}`` for a round."""

    if round_data is None:
        round_data = current_round(session)

    reasons = []
    if session and session.get("tainted"):
        reasons.append("tainted")

    if round_data is None:
        reasons.append("not_started")
        return {"valid": False, "reasons": reasons, "invalid_reason": "not_started"}

    if round_data.get("result") is not None:
        reasons.append("already_recorded")

    boot = round_data.get("boot")
    if not boot:
        reasons.append("not_started")
    else:
        if boot.get("safe_mode"):
            reasons.append("safe_mode")
        if not boot.get("completed"):
            reasons.append("incomplete_startup")

    # Priority order for a single, user facing reason.
    priority = [
        "tainted",
        "safe_mode",
        "incomplete_startup",
        "not_started",
        "already_recorded",
    ]
    invalid_reason = next((reason for reason in priority if reason in reasons), None)
    return {
        "valid": not reasons,
        "reasons": reasons,
        "invalid_reason": invalid_reason,
    }


def find_suspect(session, plugin_id):
    for suspect in session.get("suspects") or []:
        if suspect["id"] == plugin_id:
            return dict(suspect)
    return {"id": plugin_id, "name": plugin_id, "version": None}


def apply_result(session, result, now=None):
    """Apply a ``good``/``bad`` answer to the current round.

    Mutates ``session`` and returns the transition information:
    ``{"finished": bool, "round": ..., "outcome": ...}``.
    """

    if result not in RESULTS:
        raise ValueError(f"Invalid result: {result!r}")

    now = now or utc_now_iso()
    round_data = current_round(session)
    if not session or session.get("status") != STATUS_ACTIVE:
        raise ValueError("Session is not active")
    if round_data is None:
        raise ValueError("Session has no current round")
    if round_data.get("result") is not None:
        raise ValueError("The current round already has a result")

    round_data["result"] = result
    round_data["recorded_at"] = now
    session["updated_at"] = now

    if round_data["kind"] == ROUND_SPLIT:
        if result == RESULT_GOOD:
            remaining = list(round_data["disabled"])
            session["remaining"] = remaining
            if len(remaining) == 1:
                _finish_culprit(session, remaining[0], now)
                return {
                    "finished": True,
                    "round": round_data,
                    "outcome": OUTCOME_CULPRIT,
                    "culprit": session["culprit"],
                }
        else:
            remaining = list(round_data["enabled"])
            session["remaining"] = remaining

        if len(remaining) == 1:
            # Reached through a bad answer: confirm by disabling only this
            # suspect with all other third-party plugins re-enabled.
            _append_round(session, now)
        else:
            _append_round(session, now)
        return {
            "finished": False,
            "round": current_round(session),
            "outcome": None,
            "culprit": None,
        }

    # Confirmation round: only one suspect is disabled.
    if result == RESULT_GOOD:
        culprit_id = round_data["disabled"][0]
        _finish_culprit(session, culprit_id, now)
        return {
            "finished": True,
            "round": round_data,
            "outcome": OUTCOME_CULPRIT,
            "culprit": session["culprit"],
        }

    session["status"] = STATUS_FINISHED
    session["outcome"] = OUTCOME_INCONCLUSIVE
    session["culprit"] = None
    session["inconclusive_reason"] = INCONCLUSIVE_CONFIRMATION
    session["finished_at"] = now
    return {
        "finished": True,
        "round": round_data,
        "outcome": OUTCOME_INCONCLUSIVE,
        "culprit": None,
    }


def _finish_culprit(session, plugin_id, now):
    session["status"] = STATUS_FINISHED
    session["outcome"] = OUTCOME_CULPRIT
    session["culprit"] = find_suspect(session, plugin_id)
    session["inconclusive_reason"] = None
    session["finished_at"] = now


def mark_aborted(session, now=None):
    now = now or utc_now_iso()
    session["status"] = STATUS_FINISHED
    session["outcome"] = OUTCOME_ABORTED
    session["culprit"] = None
    session["inconclusive_reason"] = None
    session["finished_at"] = now
    session["updated_at"] = now
    return session


def build_report(session, restored, now=None):
    """Build the JSON report for a finished (or aborted) session.

    The report contains no filesystem paths or secrets.
    """

    now = now or utc_now_iso()
    outcome = session.get("outcome")
    rounds = []
    for round_data in session.get("rounds") or []:
        validity = compute_validity(session, round_data)
        boot = round_data.get("boot")
        invalid_reasons = [
            reason for reason in validity["reasons"] if reason != "already_recorded"
        ]
        rounds.append(
            {
                "id": round_data.get("id"),
                "kind": round_data.get("kind"),
                "candidates": list(round_data.get("candidates") or []),
                "disabled": list(round_data.get("disabled") or []),
                "enabled": list(round_data.get("enabled") or []),
                "result": round_data.get("result"),
                "recorded_at": round_data.get("recorded_at"),
                "boot": copy.deepcopy(boot) if boot else None,
                "invalid_reasons": invalid_reasons,
            }
        )

    culprit = session.get("culprit")
    report = {
        "schema_version": SCHEMA_VERSION,
        "session_id": session.get("session_id"),
        "generated_at": now,
        "started_at": session.get("created_at"),
        "finished_at": session.get("finished_at") or now,
        "outcome": outcome,
        "culprit": copy.deepcopy(culprit) if culprit else None,
        "inconclusive_reason": session.get("inconclusive_reason"),
        "suspects": copy.deepcopy(session.get("suspects") or []),
        "rounds": rounds,
        "original_disabled": list(session.get("original_disabled") or []),
        "tainted": bool(session.get("tainted")),
        "taint_reason": session.get("taint_reason"),
        "taint_details": copy.deepcopy(session.get("taint_details")),
        "restored": bool(restored),
        "octoprint_version": session.get("octoprint_version"),
    }
    return report


def report_summary(report):
    if not report:
        return None
    culprit = report.get("culprit")
    return {
        "generated_at": report.get("generated_at"),
        "finished_at": report.get("finished_at"),
        "outcome": report.get("outcome"),
        "culprit": copy.deepcopy(culprit) if culprit else None,
        "inconclusive_reason": report.get("inconclusive_reason"),
        "suspects_count": len(report.get("suspects") or []),
        "rounds_count": len(report.get("rounds") or []),
        "restored": bool(report.get("restored")),
        "octoprint_version": report.get("octoprint_version"),
    }
