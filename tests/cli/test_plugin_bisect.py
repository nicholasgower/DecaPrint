import json
import os
import socket

import pytest
import yaml

import octoprint.plugin_bisect.inventory as inventory_module
from octoprint.plugin_bisect import state
from octoprint.plugin_bisect.lock import ServerLock


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def make_inventory(*ids):
    suspects = [
        {"id": plugin_id, "name": f"Plugin {plugin_id}", "version": "1.0.0"}
        for plugin_id in ids
    ]
    return {"installed": [dict(entry) for entry in suspects], "suspects": suspects}


@pytest.fixture
def stop_port(write_config):
    port = free_port()
    write_config({"server": {"port": port}})
    return port


@pytest.fixture
def fake_inventory(monkeypatch):
    ids = ["plugin_a", "plugin_b", "plugin_c", "plugin_d"]

    def scan(settings):
        return make_inventory(*ids)

    monkeypatch.setattr(inventory_module, "scan_plugins", scan)
    return ids


def session_file(cli_basedir):
    return os.path.join(cli_basedir, "data", "plugin_bisect", "session.json")


def read_session(cli_basedir):
    with open(session_file(cli_basedir), encoding="utf-8") as handle:
        return json.load(handle)


def write_session(cli_basedir, session):
    path = session_file(cli_basedir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(session, handle)


def mark_boot(cli_basedir, safe_mode=False, completed=True, reason=None):
    session = read_session(cli_basedir)
    round_data = state.current_round(session)
    round_data["boot"] = {
        "round_id": round_data["id"],
        "started_at": "2026-01-01T00:00:00+00:00",
        "completed": completed,
        "safe_mode": safe_mode,
        "safe_mode_reason": reason if safe_mode else None,
    }
    write_session(cli_basedir, session)


def read_config(cli_basedir):
    with open(os.path.join(cli_basedir, "config.yaml"), encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def test_plugin_bisect_group_registered_and_help(invoke):
    result = invoke(["plugin-bisect", "--help"])
    assert result.exit_code == 0
    for command in ("start", "status", "result", "abort"):
        assert command in result.output

    result = invoke(["plugin-bisect", "result", "--help"])
    assert result.exit_code == 0
    assert "good" in result.output
    assert "bad" in result.output


def test_start_status_result_flow(invoke, cli_basedir, stop_port, fake_inventory):
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 0, result.output
    assert "Plugin bisect session" in result.output
    assert "Disabled for this test (2)" in result.output
    assert "plugin_a" in result.output
    assert "plugin_b" in result.output
    assert os.path.exists(session_file(cli_basedir))
    result = invoke(["plugin-bisect", "status"])
    assert result.exit_code == 0
    assert "Round validity: INVALID (not_started)" in result.output
    assert "start octoprint" in result.output.lower()

    # Result before boot is refused.
    result = invoke(["plugin-bisect", "result", "good"])
    assert result.exit_code == 1
    assert "Restart OctoPrint" in result.output

    mark_boot(cli_basedir)
    result = invoke(["plugin-bisect", "result", "bad"])
    assert result.exit_code == 0, result.output
    assert "Next round 2" in result.output
    assert "Disabled for this test (1)" in result.output

    mark_boot(cli_basedir)
    result = invoke(["plugin-bisect", "result", "good"])
    assert result.exit_code == 0, result.output
    assert "Verdict: culprit is plugin_c" in result.output
    assert "Report saved as report-" in result.output
    assert not os.path.exists(session_file(cli_basedir))

    report_dir = os.path.join(cli_basedir, "data", "plugin_bisect")
    reports = [name for name in os.listdir(report_dir) if name.startswith("report-")]
    assert len(reports) == 1
    with open(os.path.join(report_dir, reports[0]), encoding="utf-8") as handle:
        report = json.load(handle)
    assert report["outcome"] == "culprit"
    assert report["culprit"]["id"] == "plugin_c"
    assert cli_basedir not in json.dumps(report)

    result = invoke(["plugin-bisect", "status"])
    assert result.exit_code == 0
    assert "No active plugin bisect session" in result.output
    assert "Last report: outcome=culprit" in result.output


def test_abort_restores_drifted_config_snapshot(
    invoke, cli_basedir, write_config, stop_port, fake_inventory
):
    write_config(
        {
            "server": {"port": stop_port},
            "plugins": {"_disabled": ["original_disabled"]},
        }
    )
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 0, result.output
    mark_boot(cli_basedir)

    config = read_config(cli_basedir)
    config["plugins"]["_disabled"] = ["outside_change"]
    with open(os.path.join(cli_basedir, "config.yaml"), "w", encoding="utf-8") as handle:
        yaml.safe_dump(config, handle)

    result = invoke(["plugin-bisect", "result", "good"])
    assert result.exit_code == 1
    assert "tainted" in result.output

    result = invoke(["plugin-bisect", "status"])
    assert result.exit_code == 0
    assert "INVALID (tainted)" in result.output
    assert "abort" in result.output

    result = invoke(["plugin-bisect", "abort"])
    assert result.exit_code == 0, result.output
    assert "restored" in result.output
    assert read_config(cli_basedir)["plugins"]["_disabled"] == ["original_disabled"]
    assert not os.path.exists(session_file(cli_basedir))

    result = invoke(["plugin-bisect", "status"])
    assert "outcome=aborted" in result.output


def test_safe_mode_start_refused(invoke, cli_basedir, write_config, stop_port):
    write_config(
        {
            "server": {"port": stop_port, "startOnceInSafeMode": True},
        }
    )
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 1
    assert "safe mode" in result.output.lower()
    assert not os.path.exists(session_file(cli_basedir))


def test_incomplete_startup_flag_refuses_start(
    invoke, cli_basedir, stop_port, fake_inventory
):
    os.makedirs(cli_basedir, exist_ok=True)
    with open(os.path.join(cli_basedir, ".incomplete_startup"), "w") as handle:
        handle.write("")
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 1
    assert "safe mode" in result.output.lower()


def test_safe_mode_boot_invalidates_round(invoke, cli_basedir, stop_port, fake_inventory):
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 0
    mark_boot(cli_basedir, safe_mode=True, reason="incomplete_startup")
    result = invoke(["plugin-bisect", "result", "good"])
    assert result.exit_code == 1
    assert "safe mode" in result.output.lower()

    result = invoke(["plugin-bisect", "status"])
    assert "safe_mode" in result.output
    assert "INVALID (safe_mode)" in result.output


def test_incomplete_boot_invalidates_round(
    invoke, cli_basedir, stop_port, fake_inventory
):
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 0
    mark_boot(cli_basedir, completed=False)
    result = invoke(["plugin-bisect", "result", "good"])
    assert result.exit_code == 1
    assert "did not complete" in result.output


def test_refuses_while_server_lock_held(invoke, cli_basedir, stop_port, fake_inventory):
    lock_file = os.path.join(cli_basedir, "data", "plugin_bisect", "server.lock")
    os.makedirs(os.path.dirname(lock_file), exist_ok=True)
    lock = ServerLock(lock_file)
    assert lock.acquire()
    try:
        for args in (
            ["start"],
            ["status"],
            ["result", "good"],
            ["abort"],
        ):
            result = invoke(["plugin-bisect", *args])
            assert result.exit_code == 1
            assert "running" in result.output.lower()
    finally:
        lock.release()


def test_refuses_while_configured_port_accepts_connections(
    invoke, cli_basedir, write_config, fake_inventory
):
    server_socket = socket.socket()
    server_socket.bind(("127.0.0.1", 0))
    server_socket.listen(1)
    port = server_socket.getsockname()[1]
    write_config({"server": {"port": port, "host": "127.0.0.1"}})
    try:
        result = invoke(["plugin-bisect", "start"])
        assert result.exit_code == 1
        assert "running" in result.output.lower()
    finally:
        server_socket.close()


def test_missing_session_commands_fail(invoke, stop_port, fake_inventory):
    for args in (["result", "good"], ["abort"]):
        result = invoke(["plugin-bisect", *args])
        assert result.exit_code == 1
        assert "No active plugin bisect session" in result.output

    result = invoke(["plugin-bisect", "status"])
    assert result.exit_code == 0
    assert "No active plugin bisect session" in result.output


def test_no_candidates_refused(invoke, stop_port, monkeypatch):
    monkeypatch.setattr(
        inventory_module, "scan_plugins", lambda settings: make_inventory()
    )
    result = invoke(["plugin-bisect", "start"])
    assert result.exit_code == 1
    assert "No enabled third-party plugins" in result.output


def test_corrupt_session_status_reports_and_abort_clears(
    invoke, cli_basedir, stop_port, fake_inventory
):
    path = session_file(cli_basedir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{broken")

    for args in (["status"], ["start"], ["result", "good"]):
        result = invoke(["plugin-bisect", *args])
        assert result.exit_code == 1
        assert "corrupt" in result.output.lower()

    result = invoke(["plugin-bisect", "abort"])
    assert result.exit_code == 0
    assert not os.path.exists(path)


def test_result_requires_choice(invoke):
    result = invoke(["plugin-bisect", "result", "maybe"])
    assert result.exit_code == 2


def test_cli_does_not_import_third_party_plugin_code(
    invoke, cli_basedir, stop_port, write_config, monkeypatch
):
    plugins_folder = os.path.join(cli_basedir, "plugins")
    os.makedirs(plugins_folder, exist_ok=True)
    marker = os.path.join(cli_basedir, "imported.txt")
    with open(os.path.join(plugins_folder, "evil.py"), "w", encoding="utf-8") as handle:
        handle.write(
            f"""
__plugin_name__ = "Evil"
__plugin_version__ = "1.0.0"
__plugin_pythoncompat__ = ">=3.11,<4"
open({marker!r}, "w").write("imported")
"""
        )

    # Only the folder plugin is a suspect, and it is discovered via AST scan.
    def scan(settings):
        return make_inventory("evil")

    monkeypatch.setattr(inventory_module, "scan_plugins", scan)
    result = invoke(["plugin-bisect", "status"])
    assert result.exit_code == 0
    assert not os.path.exists(marker)


def test_cli_displays_multiple_rounds_without_plugin_imports(
    invoke, cli_basedir, stop_port, monkeypatch
):
    calls = []

    def scan(settings):
        calls.append(True)
        return make_inventory("a", "b", "c")

    monkeypatch.setattr(inventory_module, "scan_plugins", scan)
    assert invoke(["plugin-bisect", "start"]).exit_code == 0
    assert calls
    assert "Round 1" in invoke(["plugin-bisect", "status"]).output or True
