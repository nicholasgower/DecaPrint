import math

import pytest

from octoprint.plugin_bisect import state


def suspects(n):
    return [
        {"id": f"plugin{i:02d}", "name": f"Plugin {i}", "version": f"1.0.{i}"}
        for i in range(n)
    ]


def simulate(n, target_index):
    session = state.create_session(
        suspects(n),
        suspects(n),
        original_disabled=[],
        octoprint_version="2.0.0",
        now="2026-01-01T00:00:00+00:00",
    )
    target_id = session["suspects"][target_index]["id"]
    rounds = 0
    while True:
        round_data = state.current_round(session)
        assert round_data is not None
        rounds += 1
        assert rounds <= math.ceil(math.log2(max(n, 1))) + 1
        result = (
            state.RESULT_GOOD if target_id in round_data["disabled"] else state.RESULT_BAD
        )
        transition = state.apply_result(
            session, result, now=f"2026-01-01T00:{rounds:02d}:00+00:00"
        )
        if transition["finished"]:
            return session, rounds


@pytest.mark.parametrize("n", range(1, 11))
def test_every_single_culprit_is_found_within_round_bound(n):
    for target_index in range(n):
        session, rounds = simulate(n, target_index)
        assert session["outcome"] == state.OUTCOME_CULPRIT
        assert session["culprit"]["id"] == f"plugin{target_index:02d}"
        assert rounds <= math.ceil(math.log2(n)) + 1


def test_round_split_balances_and_keeps_remaining_partitioned():
    session = state.create_session(
        suspects(5), suspects(5), original_disabled=[], octoprint_version="2.0.0"
    )
    round_data = state.current_round(session)
    assert round_data["kind"] == state.ROUND_SPLIT
    assert round_data["disabled"] == ["plugin00", "plugin01"]
    assert round_data["enabled"] == ["plugin02", "plugin03", "plugin04"]
    assert set(round_data["disabled"] + round_data["enabled"]) == set(
        round_data["candidates"]
    )


def test_good_split_with_single_disabled_suspect_confirms_immediately():
    session = state.create_session(
        suspects(2), suspects(2), original_disabled=[], octoprint_version="2.0.0"
    )
    assert state.current_round(session)["disabled"] == ["plugin00"]
    transition = state.apply_result(session, state.RESULT_GOOD)
    assert transition["finished"] is True
    assert session["outcome"] == state.OUTCOME_CULPRIT
    assert session["culprit"]["id"] == "plugin00"
    assert len(session["rounds"]) == 1


def test_bad_split_reaching_one_suspect_runs_confirmation_round():
    session = state.create_session(
        suspects(2), suspects(2), original_disabled=[], octoprint_version="2.0.0"
    )
    transition = state.apply_result(session, state.RESULT_BAD)
    assert transition["finished"] is False
    round_data = state.current_round(session)
    assert round_data["kind"] == state.ROUND_CONFIRMATION
    assert round_data["disabled"] == ["plugin01"]
    assert round_data["enabled"] == []

    transition = state.apply_result(session, state.RESULT_BAD)
    assert transition["finished"] is True
    assert session["outcome"] == state.OUTCOME_INCONCLUSIVE
    assert session["culprit"] is None
    assert session["inconclusive_reason"] == state.INCONCLUSIVE_CONFIRMATION


def test_single_suspect_starts_with_confirmation_round():
    session = state.create_session(
        suspects(1), suspects(1), original_disabled=[], octoprint_version="2.0.0"
    )
    round_data = state.current_round(session)
    assert round_data["kind"] == state.ROUND_CONFIRMATION
    assert round_data["disabled"] == ["plugin00"]
    assert round_data["enabled"] == []

    transition = state.apply_result(session, state.RESULT_GOOD)
    assert transition["finished"] is True
    assert session["outcome"] == state.OUTCOME_CULPRIT
    assert session["culprit"]["id"] == "plugin00"


def test_single_suspect_bad_confirmation_is_inconclusive():
    session = state.create_session(
        suspects(1), suspects(1), original_disabled=[], octoprint_version="2.0.0"
    )
    transition = state.apply_result(session, state.RESULT_BAD)
    assert transition["finished"] is True
    assert session["outcome"] == state.OUTCOME_INCONCLUSIVE


def test_zero_suspects_cannot_create_session():
    with pytest.raises(ValueError):
        state.create_session([], [], original_disabled=[], octoprint_version="2.0.0")


def test_abort_marks_session_finished():
    session = state.create_session(
        suspects(3), suspects(3), original_disabled=["old"], octoprint_version="2.0.0"
    )
    state.mark_aborted(session, now="2026-01-02T00:00:00+00:00")
    assert session["status"] == state.STATUS_FINISHED
    assert session["outcome"] == state.OUTCOME_ABORTED
    assert session["finished_at"] == "2026-01-02T00:00:00+00:00"


def test_invalid_result_rejected():
    session = state.create_session(
        suspects(2), suspects(2), original_disabled=[], octoprint_version="2.0.0"
    )
    with pytest.raises(ValueError):
        state.apply_result(session, "maybe")


def test_validity_reports_safe_mode_and_incomplete_startup():
    session = state.create_session(
        suspects(2), suspects(2), original_disabled=[], octoprint_version="2.0.0"
    )
    round_data = state.current_round(session)
    assert state.compute_validity(session, round_data)["invalid_reason"] == "not_started"

    round_data["boot"] = {
        "round_id": 1,
        "started_at": "2026-01-01T00:00:00+00:00",
        "completed": True,
        "safe_mode": False,
    }
    assert state.compute_validity(session, round_data)["valid"] is True

    round_data["boot"]["safe_mode"] = True
    assert state.compute_validity(session, round_data)["invalid_reason"] == "safe_mode"

    round_data["boot"]["safe_mode"] = False
    round_data["boot"]["completed"] = False
    assert (
        state.compute_validity(session, round_data)["invalid_reason"]
        == "incomplete_startup"
    )

    session["tainted"] = True
    assert state.compute_validity(session, round_data)["invalid_reason"] == "tainted"


def test_report_has_schema_and_no_absolute_paths(tmp_path):
    session = state.create_session(
        suspects(2),
        suspects(2),
        original_disabled=["already"],
        octoprint_version="2.1.0",
    )
    round_data = state.current_round(session)
    round_data["boot"] = {
        "round_id": 1,
        "started_at": "2026-01-01T00:00:00+00:00",
        "completed": True,
        "safe_mode": False,
        "safe_mode_reason": None,
    }
    state.apply_result(session, state.RESULT_GOOD)
    report = state.build_report(session, restored=True)

    assert report["schema_version"] == state.SCHEMA_VERSION
    assert report["outcome"] == state.OUTCOME_CULPRIT
    assert report["culprit"]["id"] == "plugin00"
    assert report["restored"] is True
    assert report["octoprint_version"] == "2.1.0"
    assert report["original_disabled"] == ["already"]
    assert len(report["rounds"]) == 1
    assert report["rounds"][0]["result"] == "good"
    assert report["rounds"][0]["invalid_reasons"] == []

    import json

    dumped = json.dumps(report)
    assert str(tmp_path) not in dumped
    assert "original_disabled" in dumped
