import json
import os
from datetime import datetime, timezone

import pytest
import yaml

from octoprint.plugin_bisect import state, storage
from octoprint.plugin_bisect.engine import (
    BisectEngine,
    CorruptStateError,
    InvalidStateError,
    NoSessionError,
    SessionExistsError,
    detect_safe_mode_evidence,
)
from octoprint.plugin_bisect.lock import ServerLock, is_server_locked


def make_inventory(*ids):
    suspects = [
        {"id": plugin_id, "name": f"Plugin {plugin_id}", "version": "1.0.0"}
        for plugin_id in ids
    ]
    return {"installed": [dict(entry) for entry in suspects], "suspects": suspects}


class Inventory:
    def __init__(self, *ids):
        self.ids = list(ids)

    def __call__(self):
        return make_inventory(*self.ids)

    def set(self, *ids):
        self.ids = list(ids)


@pytest.fixture
def settings_manager_env(settings_manager, basedir):
    settings_manager.set(["plugins", "_disabled"], ["pre_disabled"])
    settings_manager.save()
    return settings_manager


def make_engine(settings, inventory, now=None):
    return BisectEngine(settings, inventory_provider=inventory, now=now)


def boot_round(engine_obj, settings, safe_mode=None, now=None, complete=True):
    prep = engine_module_prepare(engine_obj, settings, safe_mode=safe_mode, now=now)
    if complete:
        engine_module_complete(engine_obj, now=now)
    return prep


def engine_module_prepare(engine_obj, settings, safe_mode=None, now=None):
    # Use the module-level helper with the same data dir and provider as the engine.
    return engine_prepare(
        settings,
        safe_mode=safe_mode,
        data_dir=engine_obj._data_dir,
        inventory_provider=engine_obj._inventory_provider,
        now=now,
    )


def engine_module_complete(engine_obj, now=None):
    return engine_complete(
        engine_obj.settings,
        data_dir=engine_obj._data_dir,
        inventory_provider=engine_obj._inventory_provider,
        now=now,
    )


from octoprint.plugin_bisect.engine import (  # noqa: E402
    mark_server_startup_complete as engine_complete,
)
from octoprint.plugin_bisect.engine import (  # noqa: E402
    prepare_server_startup as engine_prepare,
)


def test_start_session_refuses_without_candidates(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory())
    with pytest.raises(InvalidStateError) as exc:
        engine_obj.start_session()
    assert exc.value.code == "no_suspects"


def test_start_session_refuses_existing_session(settings_manager_env):
    inventory = Inventory("a", "b", "c")
    engine_obj = make_engine(settings_manager_env, inventory)
    engine_obj.start_session()
    with pytest.raises(SessionExistsError):
        engine_obj.start_session()


def test_start_session_refuses_safe_mode_evidence(settings_manager_env, basedir):
    settings_manager_env.setBoolean(["server", "startOnceInSafeMode"], True)
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    with pytest.raises(InvalidStateError) as exc:
        engine_obj.start_session()
    assert exc.value.code == "safe_mode"
    assert detect_safe_mode_evidence(settings_manager_env) == "settings"

    settings_manager_env.setBoolean(["server", "startOnceInSafeMode"], False)
    (basedir / ".incomplete_startup").write_text("")
    with pytest.raises(InvalidStateError):
        engine_obj.start_session()
    assert detect_safe_mode_evidence(settings_manager_env) == "incomplete_startup"


def test_full_offline_cli_flow_and_report_clears_session(settings_manager_env):
    settings_manager_env.set(["plugins", "_disabled"], ["pre_disabled"])
    settings_manager_env.save()
    inventory = Inventory("a", "b", "c", "d")
    time_value = ["2026-01-01T10:00:00+00:00"]

    def now():
        return time_value[0]

    engine_obj = make_engine(settings_manager_env, inventory, now=now)
    session = engine_obj.start_session()
    assert session["original_disabled"] == ["pre_disabled"]
    assert (settings_manager_env.get(["plugins", "_disabled"])) == ["pre_disabled"]

    # Round 1: not started yet, result refused.
    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("good")
    assert exc.value.code == "not_started"

    # Server boots with overlay applied.
    prep = boot_round(engine_obj, settings_manager_env, now="2026-01-01T10:01:00+00:00")
    assert prep["overlay"] == ["pre_disabled", "a", "b"]
    assert prep["valid"] is True
    # Config is untouched by normal rounds.
    assert settings_manager_env.get(["plugins", "_disabled"]) == ["pre_disabled"]

    # Problem is still present -> culprit is in enabled half (c, d).
    time_value[0] = "2026-01-01T10:02:00+00:00"
    result = engine_obj.record_result("bad")
    assert result["finished"] is False
    assert result["round"]["id"] == 2
    assert result["round"]["disabled"] == ["c"]

    # New round requires a boot.
    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("bad")
    assert exc.value.code == "not_started"

    boot_round(engine_obj, settings_manager_env, now="2026-01-01T10:03:00+00:00")
    time_value[0] = "2026-01-01T10:04:00+00:00"
    result = engine_obj.record_result("good")
    assert result["finished"] is True
    assert result["outcome"] == state.OUTCOME_CULPRIT
    assert result["culprit"]["id"] == "c"
    assert result["restored"] is True

    assert not os.path.exists(engine_obj.session_path)
    assert settings_manager_env.get(["plugins", "_disabled"]) == ["pre_disabled"]

    name, report = storage.latest_report(engine_obj.bisect_dir)
    assert name == result["report_filename"]
    assert report["outcome"] == "culprit"
    assert report["culprit"]["id"] == "c"
    assert settings_manager_env._basedir not in json.dumps(report)


def test_confirmation_round_reenables_others_and_inconclusive(settings_manager_env):
    inventory = Inventory("only")
    engine_obj = make_engine(settings_manager_env, inventory)
    session = engine_obj.start_session()
    round_data = state.current_round(session)
    assert round_data["kind"] == state.ROUND_CONFIRMATION
    assert round_data["disabled"] == ["only"]

    prep = boot_round(engine_obj, settings_manager_env)
    assert prep["overlay"] == ["pre_disabled", "only"]
    result = engine_obj.record_result("bad")
    assert result["finished"] is True
    assert result["outcome"] == state.OUTCOME_INCONCLUSIVE
    assert result["culprit"] is None
    assert not os.path.exists(engine_obj.session_path)


def test_safe_mode_boot_blocks_result(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    engine_obj.start_session()
    prep = boot_round(
        engine_obj, settings_manager_env, safe_mode="settings", complete=True
    )
    assert prep["overlay"] is None
    assert prep["safe_mode"] == "settings"
    assert prep["valid"] is False

    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("good")
    assert exc.value.code == "safe_mode"


def test_incomplete_startup_blocks_result(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    engine_obj.start_session()
    prep = boot_round(engine_obj, settings_manager_env, complete=False)
    assert prep["overlay"] == ["pre_disabled", "a"]
    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("good")
    assert exc.value.code == "incomplete_startup"


def test_interrupted_restart_overwrites_boot_record(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    engine_obj.start_session()
    boot_round(engine_obj, settings_manager_env, complete=True)
    # Restart in the same round before recording a result: boot starts again.
    boot_round(engine_obj, settings_manager_env, complete=False)
    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("good")
    assert exc.value.code == "incomplete_startup"
    session = engine_obj.load_session()
    assert len(session["rounds"]) == 1
    assert state.current_round(session)["boot"]["completed"] is False


def test_drift_of_disabled_list_taints_and_abort_restores(settings_manager_env):
    inventory = Inventory("a", "b", "c")
    engine_obj = make_engine(settings_manager_env, inventory)
    engine_obj.start_session()
    boot_round(engine_obj, settings_manager_env, complete=True)

    settings_manager_env.set(["plugins", "_disabled"], ["outside_change"])
    settings_manager_env.save()

    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("good")
    assert exc.value.code == "tainted"
    session = engine_obj.load_session()
    assert session["tainted"] is True
    assert session["taint_details"]["config_disabled_changed"] is True

    # Starting again with tainted session would not overlay.
    prep = engine_prepare(
        settings_manager_env,
        data_dir=engine_obj._data_dir,
        inventory_provider=inventory,
    )
    assert prep["tainted"] is True
    assert prep["overlay"] is None

    outcome = engine_obj.abort_session()
    assert outcome["outcome"] == state.OUTCOME_ABORTED
    assert outcome["drifted"] is True
    assert outcome["restored"] is True
    assert settings_manager_env.get(["plugins", "_disabled"]) == ["pre_disabled"]
    assert not os.path.exists(engine_obj.session_path)
    _, report = storage.latest_report(engine_obj.bisect_dir)
    assert report["outcome"] == "aborted"
    assert report["restored"] is True
    assert report["tainted"] is True


def test_drift_of_inventory_taints_and_abort_reports(settings_manager_env):
    inventory = Inventory("a", "b", "c")
    engine_obj = make_engine(settings_manager_env, inventory)
    engine_obj.start_session()
    boot_round(engine_obj, settings_manager_env, complete=True)
    inventory.set("a", "b", "c", "newplugin")

    with pytest.raises(InvalidStateError) as exc:
        engine_obj.record_result("good")
    assert exc.value.code == "tainted"
    session = engine_obj.load_session()
    assert session["taint_details"]["inventory_added"] == ["newplugin"]

    outcome = engine_obj.abort_session()
    assert outcome["outcome"] == state.OUTCOME_ABORTED
    assert outcome["restored"] is True
    # Newly installed plugin remains installed; only config snapshot restored.
    assert "newplugin" in [entry["id"] for entry in inventory()["installed"]]


def test_abort_without_drift_leaves_config_untouched(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    engine_obj.start_session()
    outcome = engine_obj.abort_session()
    assert outcome["outcome"] == state.OUTCOME_ABORTED
    assert outcome["drifted"] is False
    assert outcome["restored"] is True
    assert settings_manager_env.get(["plugins", "_disabled"]) == ["pre_disabled"]
    assert not os.path.exists(engine_obj.session_path)


def test_abort_without_session_raises(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a"))
    with pytest.raises(NoSessionError):
        engine_obj.abort_session()
    with pytest.raises(NoSessionError):
        engine_obj.record_result("good")


def test_corrupt_session_state_handling(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    os.makedirs(engine_obj.bisect_dir, exist_ok=True)
    with open(engine_obj.session_path, "w", encoding="utf-8") as handle:
        handle.write("{not json")

    with pytest.raises(CorruptStateError):
        engine_obj.start_session()
    with pytest.raises(CorruptStateError):
        engine_obj.load_session()

    # Startup must not crash on corrupt state.
    prep = engine_prepare(
        settings_manager_env,
        data_dir=engine_obj._data_dir,
        inventory_provider=Inventory("a", "b"),
    )
    assert prep["active"] is False
    assert prep["error"] == "corrupt_state"


def test_corrupt_schema_version_rejected(settings_manager_env, tmp_path):
    path = tmp_path / "session.json"
    path.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")
    with pytest.raises(CorruptStateError):
        storage.load_session_file(str(path))


def test_atomic_write_leaves_valid_json_and_no_temp_files(tmp_path):
    path = tmp_path / "session.json"
    data = {"schema_version": 1, "value": "x"}
    storage.write_json_atomic(str(path), data)
    assert json.loads(path.read_text(encoding="utf-8")) == data
    assert [entry.name for entry in tmp_path.iterdir()] == ["session.json"]


def test_report_pruning_keeps_newest_ten(tmp_path):
    reports_dir = str(tmp_path / "reports")
    names = []
    for index in range(12):
        now = datetime(2026, 1, 1, 0, 0, index, tzinfo=timezone.utc)
        name = storage.write_report(
            reports_dir,
            {
                "schema_version": state.SCHEMA_VERSION,
                "outcome": "aborted",
                "generated_at": now.isoformat(),
                "finished_at": now.isoformat(),
            },
            now=now,
        )
        names.append(name)

    remaining = storage.list_report_files(reports_dir)
    assert len(remaining) == 10
    assert names[0] not in remaining
    assert names[1] not in remaining
    assert set(names[2:]) == set(remaining)


def test_report_unique_suffix_for_same_timestamp(tmp_path):
    directory = str(tmp_path)
    now = "2026-01-01T00:00:00+00:00"
    first = storage.write_report(
        directory, {"schema_version": 1, "outcome": "aborted"}, now=now
    )
    second = storage.write_report(
        directory, {"schema_version": 1, "outcome": "aborted"}, now=now
    )
    assert first == "report-20260101-000000.json"
    assert second == "report-20260101-000000-2.json"


def test_get_status_reports_candidates_and_last_report(settings_manager_env):
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    status = engine_obj.get_status()
    assert status["active"] is False
    assert status["candidates"] == [
        {"id": "a", "name": "Plugin a", "version": "1.0.0"},
        {"id": "b", "name": "Plugin b", "version": "1.0.0"},
    ]
    assert status["last_report"] is None

    engine_obj.start_session()
    status = engine_obj.get_status()
    assert status["active"] is True
    assert status["current_round"]["id"] == 1
    assert status["validity"]["valid"] is False


def test_server_lock_held_and_released(settings_manager_env, tmp_path):
    data_dir = str(tmp_path / "lock_test")
    lock = ServerLock(os.path.join(data_dir, "server.lock"))
    assert is_server_locked(None, data_dir=data_dir) is False
    assert lock.acquire() is True
    assert is_server_locked(None, data_dir=data_dir) is True
    other = ServerLock(os.path.join(data_dir, "server.lock"))
    assert other.acquire() is False
    lock.release()
    assert is_server_locked(None, data_dir=data_dir) is False
    assert other.acquire() is True
    other.release()


def test_startup_skips_session_when_lock_held(settings_manager_env, tmp_path):
    data_dir = str(tmp_path / "locked")
    engine_obj = BisectEngine(
        settings_manager_env,
        data_dir=data_dir,
        inventory_provider=Inventory("a", "b"),
    )
    engine_obj.start_session()
    lock = ServerLock(os.path.join(data_dir, "server.lock"))
    assert lock.acquire()
    try:
        prep = engine_prepare(
            settings_manager_env,
            data_dir=data_dir,
            inventory_provider=Inventory("a", "b"),
        )
        assert prep["active"] is False
        assert prep.get("skipped") is True
        session = engine_obj.load_session()
        assert state.current_round(session)["boot"] is None
    finally:
        lock.release()


def test_config_file_never_written_during_normal_round(settings_manager_env):
    config_path = settings_manager_env._configfile
    settings_manager_env.set(["plugins", "_disabled"], ["pre_disabled"])
    settings_manager_env.save()
    with open(config_path, encoding="utf-8") as handle:
        before = handle.read()
    engine_obj = make_engine(settings_manager_env, Inventory("a", "b"))
    engine_obj.start_session()
    boot_round(engine_obj, settings_manager_env)
    engine_obj.record_result("bad")
    with open(config_path, encoding="utf-8") as handle:
        after = handle.read()
    assert yaml.safe_load(after)["plugins"]["_disabled"] == ["pre_disabled"]
    assert after == before
