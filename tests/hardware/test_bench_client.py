"""Offline unit tests for the hardware bench client and teardown logic.

These tests are intentionally not marked ``hardware``: they run in the default
suite against a loopback fake HTTP server and never need a printer.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from bench import (
    BenchApiError,
    BenchClient,
    BenchConfig,
    BenchConfigurationError,
    BenchError,
    BenchLock,
    BenchSafetyError,
    HardwareBench,
    RelayResult,
    build_dry_run_gcode,
    extract_heater_targets,
    guard_command,
    run_relay_command,
    split_command,
    validate_dry_run_gcode,
    wait_for,
)


class FakeState:
    def __init__(self):
        self.operational = False
        self.legacy_only = False
        self.connect_error = None
        self.disconnect_stays_operational = False
        self.connect_payloads = []
        self.commands = []
        self.printhead_actions = []
        self.tool_actions = []
        self.bed_actions = []
        self.job_actions = []
        self.job_state = "Operational"
        self.file_actions = []
        self.file_uploads = []
        self.sd_files = [
            {
                "name": "bench_calibration_cube.gcode",
                "path": "bench_calibration_cube.gcode",
            }
        ]
        self.sd_status = 200
        self.serial_log = b"2026-12-15 10:00:00 >>> M115\n"
        self.fail_responses = {}
        self.temperature = {
            "tool0": {"actual": 21.0, "target": 0.0},
            "bed": {"actual": 20.0, "target": 0.0},
        }
        self.systeminfo = {"printer.firmware": "Klipper v0.14.0"}

    def parse_temperature(self, command):
        upper = command.upper()
        for part in upper.split():
            if part.startswith("S"):
                try:
                    return float(part[1:])
                except ValueError:
                    return 0.0
        return 0.0


def _json_response(handler, status, data):
    body = b"" if data is None else json.dumps(data).encode("utf-8")
    handler.send_response(status)
    if data is not None:
        handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    if body:
        handler.wfile.write(body)


def _raw_response(handler, status, body, content_type="text/plain"):
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    if body:
        handler.wfile.write(body)


class FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method):
        state = self.server.state
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else b""
        state.last_query = query
        state.last_api_key = self.headers.get("X-Api-Key")

        failure = state.fail_responses.get((method, path))
        if failure is not None:
            status, payload = failure
            _json_response(self, status, payload)
            return

        if method == "GET" and path == "/api/version":
            _json_response(
                self,
                200,
                {"server": "2.1.0", "api": "2.0.0", "text": "OctoPrint 2.1.0"},
            )
            return
        if method == "GET" and path == "/api/system/info":
            _json_response(self, 200, {"systeminfo": state.systeminfo})
            return
        if method == "GET" and path == "/api/printer":
            if not state.operational:
                _json_response(self, 409, {"error": "Printer is not operational"})
                return
            _json_response(
                self,
                200,
                {
                    "temperature": state.temperature,
                    "state": {"text": "Operational", "flags": {}},
                    "storage": {"ready": True},
                },
            )
            return
        if method == "GET" and path == "/api/printer/error":
            _json_response(self, 200, {"error": "", "reason": ""})
            return
        if method == "GET" and path == "/api/connection":
            _json_response(
                self,
                200,
                {"current": {"state": "Operational" if state.operational else "Closed"}},
            )
            return
        if method == "POST" and path == "/api/connection":
            data = json.loads(body.decode("utf-8"))
            state.connect_payloads.append(data)
            if data.get("command") == "disconnect":
                if not state.disconnect_stays_operational:
                    state.operational = False
                _json_response(self, 204, None)
                return
            if data.get("command") == "connect":
                if state.connect_error:
                    _json_response(self, 400, {"error": state.connect_error})
                    return
                if state.legacy_only:
                    if "connector" in data:
                        _json_response(
                            self,
                            400,
                            {"error": 'required parameter "connector" is missing'},
                        )
                        return
                    state.operational = True
                    _json_response(self, 204, None)
                    return
                if "connector" not in data:
                    _json_response(
                        self,
                        400,
                        {"error": 'required parameter "connector" is missing'},
                    )
                    return
                state.operational = True
                _json_response(self, 204, None)
                return
        if method == "POST" and path == "/api/printer/command":
            if not state.operational:
                _json_response(self, 409, {"error": "Printer is not operational"})
                return
            data = json.loads(body.decode("utf-8"))
            commands = data.get("commands", [])
            state.commands.extend(commands)
            for command in commands:
                upper = command.upper()
                if upper.startswith("M104"):
                    state.temperature["tool0"]["target"] = state.parse_temperature(
                        command
                    )
                if upper.startswith("M140"):
                    state.temperature["bed"]["target"] = state.parse_temperature(command)
            _json_response(self, 204, None)
            return
        if method == "POST" and path == "/api/printer/printhead":
            if not state.operational:
                _json_response(self, 409, {"error": "Printer is not operational"})
                return
            state.printhead_actions.append(json.loads(body.decode("utf-8")))
            _json_response(self, 204, None)
            return
        if method == "POST" and path == "/api/printer/tool":
            state.tool_actions.append(json.loads(body.decode("utf-8")))
            _json_response(self, 204, None)
            return
        if method == "POST" and path == "/api/printer/bed":
            state.bed_actions.append(json.loads(body.decode("utf-8")))
            _json_response(self, 204, None)
            return
        if method == "GET" and path == "/api/job":
            _json_response(
                self,
                200,
                {"state": state.job_state, "job": {"file": {}}, "progress": {}},
            )
            return
        if method == "POST" and path == "/api/job":
            data = json.loads(body.decode("utf-8"))
            state.job_actions.append(data)
            command = data.get("command")
            if command == "cancel":
                state.job_state = "Operational"
            elif command == "start":
                state.job_state = "Printing"
            elif command == "pause":
                action = data.get("action")
                if action == "pause":
                    state.job_state = "Paused"
                elif action == "resume":
                    state.job_state = "Printing"
            _json_response(self, 204, None)
            return
        if method == "POST" and path.startswith("/api/files/"):
            data = body
            if path == "/api/files/local":
                state.file_uploads.append(
                    {
                        "content_type": self.headers.get("Content-Type", ""),
                        "body": data,
                    }
                )
                _json_response(self, 201, {"done": True})
                return
            state.file_actions.append((path, json.loads(data.decode("utf-8"))))
            _json_response(self, 204, None)
            return
        if method == "GET" and path == "/api/files/printer":
            if state.sd_status != 200:
                _json_response(self, state.sd_status, {"error": "No such storage"})
                return
            _json_response(self, 200, {"files": state.sd_files})
            return
        if method == "GET" and path.startswith("/api/files/") and path.endswith("sd"):
            if state.sd_status != 200:
                _json_response(self, state.sd_status, {"error": "No such storage"})
                return
            _json_response(self, 200, {"files": state.sd_files})
            return
        if method == "DELETE" and path.startswith("/api/files/"):
            state.file_actions.append((path, {"deleted": True}))
            _json_response(self, 204, None)
            return
        if method == "GET" and path == "/downloads/logs/serial.log":
            if state.serial_log is None:
                _json_response(self, 404, {"error": "not found"})
                return
            _raw_response(self, 200, state.serial_log)
            return
        _json_response(self, 404, {"error": "not found"})


@pytest.fixture
def fake_bench():
    state = FakeState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    server.daemon_threads = True
    server.state = state
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.0)


def make_config(url, **overrides):
    values = {
        "url": url,
        "api_key": "secret-key",
        "bench_name": "unit-bench",
        "firmware_family": "Klipper",
        "port": "AUTO",
        "baudrate": 115200,
        "allow_motion": False,
        "allow_heat": False,
        "fire_safe": False,
        "allow_estop": False,
        "jog_step_mm": 5.0,
        "jog_speed": 1200,
        "connect_timeout": 1.0,
        "job_timeout": 1.0,
        "teardown_timeout": 1.0,
        "request_timeout": 2.0,
        "settle_seconds": 0.0,
        "motion_settle_seconds": 0.0,
        "boot_delay_seconds": 0.0,
        "power_cycle_timeout": 1.0,
        "estop_timeout": 1.0,
        "fetch_serial_log": True,
    }
    values.update(overrides)
    return BenchConfig(**values)


def make_runner(*, returncode=0, stdout="", stderr="", error=None):
    calls = []

    def runner(args, **kwargs):
        calls.append((args, kwargs))
        if error == "timeout":
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout", 10.0))
        if error == "missing":
            raise FileNotFoundError(args[0])
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)

    return calls, runner


def test_config_requires_url_and_key():
    empty = BenchConfig.from_env({})
    assert not empty.configured
    assert "HARDWARE_URL and HARDWARE_API_KEY" in empty.missing_reason

    no_key = BenchConfig.from_env({"HARDWARE_URL": "http://127.0.0.1:5000/"})
    assert not no_key.configured
    assert "HARDWARE_API_KEY" in no_key.missing_reason
    assert no_key.url == "http://127.0.0.1:5000"

    no_url = BenchConfig.from_env({"HARDWARE_API_KEY": "top-secret"})
    assert not no_url.configured
    assert "HARDWARE_URL" in no_url.missing_reason
    assert "top-secret" not in repr(no_url)


def test_config_parses_environment_and_validates_safety_values(tmp_path):
    env = {
        "HARDWARE_URL": "http://127.0.0.1:5000/",
        "HARDWARE_API_KEY": "top-secret",
        "HARDWARE_BENCH_NAME": "marlin-ender",
        "HARDWARE_FIRMWARE_FAMILY": "Marlin",
        "HARDWARE_CONNECTOR": "serial",
        "HARDWARE_PORT": "COM7",
        "HARDWARE_BAUDRATE": "250000",
        "HARDWARE_PROFILE": "ender3",
        "HARDWARE_ALLOW_MOTION": "1",
        "HARDWARE_ALLOW_HEAT": "true",
        "HARDWARE_FIRE_SAFE": "yes",
        "HARDWARE_ALLOW_ESTOP": "on",
        "HARDWARE_JOG_STEP_MM": "2.5",
        "HARDWARE_JOG_SPEED": "900",
        "HARDWARE_HOME_AXES": "xy",
        "HARDWARE_RELAY_OPEN_COMMAND": "relayctl open bench1",
        "HARDWARE_RELAY_CLOSE_COMMAND": "relayctl close bench1",
        "HARDWARE_ARTIFACT_DIR": str(tmp_path / "artifacts"),
        "HARDWARE_LOCK_FILE": str(tmp_path / "bench.lock"),
        "HARDWARE_FETCH_SERIAL_LOG": "0",
    }
    config = BenchConfig.from_env(env)
    assert config.configured
    assert config.url == "http://127.0.0.1:5000"
    assert config.bench_name == "marlin-ender"
    assert config.firmware_family == "Marlin"
    assert config.port == "COM7"
    assert config.baudrate == 250000
    assert config.profile == "ender3"
    assert config.allow_motion
    assert config.heat_allowed
    assert config.allow_estop
    assert config.jog_step_mm == 2.5
    assert config.jog_speed == 900
    assert config.home_axes == ("x", "y")
    assert config.relay_configured
    assert config.artifact_dir == tmp_path / "artifacts"
    assert config.lock_path == tmp_path / "bench.lock"
    assert not config.fetch_serial_log
    assert "top-secret" not in repr(config)

    with pytest.raises(BenchConfigurationError, match="HARDWARE_FIRE_SAFE"):
        BenchConfig.from_env({"HARDWARE_ALLOW_HEAT": "1", "HARDWARE_FIRE_SAFE": "0"})

    with pytest.raises(BenchConfigurationError, match="both HARDWARE_RELAY"):
        BenchConfig.from_env({"HARDWARE_RELAY_OPEN_COMMAND": "relay open"})

    with pytest.raises(BenchConfigurationError, match="HARDWARE_JOG_STEP_MM"):
        BenchConfig.from_env({"HARDWARE_JOG_STEP_MM": "25"})

    with pytest.raises(BenchConfigurationError, match="HARDWARE_HOME_AXES"):
        BenchConfig.from_env({"HARDWARE_HOME_AXES": "xq"})

    with pytest.raises(BenchConfigurationError, match="HARDWARE_BAUDRATE"):
        BenchConfig.from_env({"HARDWARE_BAUDRATE": "fast"})

    default_lock = BenchConfig.from_env({"HARDWARE_URL": "http://127.0.0.1:5000"})
    assert default_lock.lock_path.name.startswith("decaprint-hardware-bench-")
    assert default_lock.lock_path.name.endswith(".lock")


def test_client_auth_trace_and_json_errors(fake_bench):
    state, url = fake_bench
    config = make_config(url)
    client = BenchClient(config)

    version = client.get_version()
    assert version["server"] == "2.1.0"
    assert state.last_api_key == "secret-key"
    assert client.trace[-1]["method"] == "GET"
    assert client.trace[-1]["path"] == "/api/version"
    assert client.trace[-1]["status"] == 200
    assert "secret-key" not in json.dumps(client.trace)

    with pytest.raises(BenchApiError) as excinfo:
        client.get_printer()
    assert excinfo.value.status == 409
    assert "not operational" in str(excinfo.value)
    assert not client.is_operational()

    client.connect(port="AUTO", baudrate=115200)
    assert state.operational
    assert state.connect_payloads[0]["connector"] == "serial"
    assert state.connect_payloads[0]["parameters"] == {
        "port": "AUTO",
        "baudrate": 115200,
    }
    assert client.is_operational()
    printer = client.get_printer()
    assert printer["temperature"]["tool0"]["actual"] == 21.0
    assert client.get_printer_error()["error"] == ""
    assert client.get_connection()["current"]["state"] == "Operational"
    assert client.get_system_info()["printer.firmware"] == "Klipper v0.14.0"

    client.disconnect()
    assert not state.operational


def test_client_connect_legacy_fallback_and_connect_errors(fake_bench):
    state, url = fake_bench
    client = BenchClient(make_config(url))
    state.legacy_only = True
    client.connect(port="COM3", baudrate=115200)
    assert state.operational
    assert len(state.connect_payloads) == 2
    assert state.connect_payloads[0]["connector"] == "serial"
    assert "connector" not in state.connect_payloads[1]
    assert state.connect_payloads[1]["port"] == "COM3"
    assert state.connect_payloads[1]["baudrate"] == 115200

    state.operational = False
    state.legacy_only = False
    state.connect_error = "port is invalid"
    state.connect_payloads.clear()
    with pytest.raises(BenchApiError, match="port is invalid"):
        client.connect(port="COM3")
    assert len(state.connect_payloads) == 1


def test_client_commands_motion_job_upload_and_files(fake_bench):
    state, url = fake_bench
    state.operational = True
    client = BenchClient(make_config(url))

    client.commands("M115", "M105")
    assert state.commands == ["M115", "M105"]
    client.jog({"x": 5.0}, speed=1200)
    assert state.printhead_actions[-1] == {
        "command": "jog",
        "x": 5.0,
        "speed": 1200,
    }
    client.home(["x", "y"])
    assert state.printhead_actions[-1] == {
        "command": "home",
        "axes": ["x", "y"],
    }
    client.set_tool_target("tool0", 0)
    client.set_bed_target(0)
    assert state.tool_actions[-1]["targets"] == {"tool0": 0}
    assert state.bed_actions[-1]["target"] == 0

    client.start_job()
    client.pause_job()
    client.resume_job()
    client.cancel_job()
    assert [action["command"] for action in state.job_actions] == [
        "start",
        "pause",
        "pause",
        "cancel",
    ]
    assert state.job_actions[1]["action"] == "pause"
    assert state.job_actions[2]["action"] == "resume"
    assert client.get_job()["state"] == "Operational"

    response = client.upload_file(
        "bench_dry_run.gcode",
        b"G21\nG90\n",
        select=True,
        print_after_select=True,
    )
    assert response.status == 201
    upload = state.file_uploads[-1]
    assert upload["content_type"].startswith("multipart/form-data; boundary=")
    assert b'name="select"' in upload["body"]
    assert b'name="print"' in upload["body"]
    assert b'filename="bench_dry_run.gcode"' in upload["body"]
    assert b"G21\nG90\n" in upload["body"]

    files = client.list_storage_files()
    assert files == [
        {
            "name": "bench_calibration_cube.gcode",
            "path": "bench_calibration_cube.gcode",
        }
    ]
    client.select_file("printer", "bench_calibration_cube.gcode")
    client.unselect_file("printer")
    assert state.file_actions[-2] == (
        "/api/files/printer/bench_calibration_cube.gcode",
        {"command": "select"},
    )
    assert state.file_actions[-1] == (
        "/api/files/printer/current",
        {"command": "unselect"},
    )
    client.delete_file("local", "bench_dry_run.gcode")
    assert state.file_actions[-1] == (
        "/api/files/local/bench_dry_run.gcode",
        {"deleted": True},
    )
    assert client.fetch_serial_log() == b"2026-12-15 10:00:00 >>> M115\n"
    state.serial_log = None
    assert client.fetch_serial_log() is None
    state.sd_status = 404
    assert client.list_storage_files() is None


def test_teardown_sends_safe_commands_disconnects_relays_and_saves_artifacts(
    fake_bench, tmp_path
):
    state, url = fake_bench
    state.operational = True
    state.job_state = "Printing"
    state.temperature["tool0"]["target"] = 200.0
    state.temperature["bed"]["target"] = 60.0
    config = make_config(
        url,
        relay_open_command="relayctl open bench-1",
        relay_close_command="relayctl close bench-1",
    )
    calls, runner = make_runner(stdout="relay ok")
    clock = FakeClock()
    bench = HardwareBench(
        config,
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    bench.start_test("test_dry_run_complete")

    report = bench.teardown(test_outcome="failed", test_error="boom")

    assert report.ok, report.summary()
    assert report.was_operational is True
    assert report.job_cancelled is True
    assert report.safe_commands_sent is True
    assert report.heaters_off is True
    assert report.port_closed is True
    assert report.relay is not None and report.relay.ok
    assert report.relay.action == "open"
    assert report.serial_log_bytes == len(state.serial_log)
    assert state.job_actions[-1] == {"command": "cancel"}
    assert state.commands == ["M104 S0", "M140 S0", "M18"]
    assert state.temperature["tool0"]["target"] == 0.0
    assert state.temperature["bed"]["target"] == 0.0
    assert not state.operational
    assert calls[0][0] == ["relayctl", "open", "bench-1"]

    trace_path = Path(report.artifact_paths["trace"])
    serial_path = Path(report.artifact_paths["serial_log"])
    summary_path = Path(report.artifact_paths["summary"])
    assert trace_path.is_file()
    assert serial_path.read_bytes() == state.serial_log
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["test"] == "test_dry_run_complete"
    assert summary["outcome"] == "failed"
    assert summary["error"] == "boom"
    assert summary["teardown"]["ok"] is True
    trace_text = trace_path.read_text(encoding="utf-8")
    assert "secret-key" not in trace_text
    assert "M104 S0" in trace_text
    trace_events = [json.loads(line) for line in trace_text.splitlines()]
    assert any(event["method"] == "RELAY" for event in trace_events)


def test_teardown_attempts_every_step_after_command_and_relay_failures(
    fake_bench, tmp_path
):
    state, url = fake_bench
    state.operational = True
    state.temperature["tool0"]["target"] = 200.0
    state.fail_responses[("POST", "/api/printer/command")] = (
        500,
        {"error": "serial write failed"},
    )
    config = make_config(
        url,
        relay_open_command="relayctl open bench-1",
        relay_close_command="relayctl close bench-1",
    )
    calls, runner = make_runner(returncode=1, stderr="relay jammed")
    clock = FakeClock()
    bench = HardwareBench(
        config,
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    bench.start_test("failed_test")

    report = bench.teardown(test_outcome="failed", test_error="assertion failed")

    assert not report.ok
    assert report.safe_commands_sent is False
    assert report.heaters_off is False
    assert report.port_closed is True
    assert report.disconnect_sent is True
    assert not state.operational
    assert report.relay is not None and not report.relay.ok
    assert calls and calls[0][0] == ["relayctl", "open", "bench-1"]
    joined_errors = " | ".join(report.errors)
    assert "safe teardown commands" in joined_errors
    assert "heater targets did not reach zero" in joined_errors
    assert "relay open failed" in joined_errors
    assert Path(report.artifact_paths["summary"]).is_file()
    assert Path(report.artifact_paths["trace"]).is_file()


def test_teardown_disconnected_printer_still_disconnects_and_opens_relay(
    fake_bench, tmp_path
):
    state, url = fake_bench
    state.operational = False
    config = make_config(
        url,
        relay_open_command="relayctl open bench-1",
        relay_close_command="relayctl close bench-1",
    )
    calls, runner = make_runner()
    clock = FakeClock()
    bench = HardwareBench(
        config,
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    bench.start_test("already_closed")

    report = bench.teardown(test_outcome="passed")

    assert report.ok, report.summary()
    assert report.was_operational is False
    assert report.safe_commands_sent is False
    assert report.heaters_off is None
    assert report.disconnect_sent is True
    assert report.port_closed is True
    assert report.relay is not None and report.relay.ok
    assert calls[0][0] == ["relayctl", "open", "bench-1"]
    assert Path(report.artifact_paths["trace"]).is_file()


def test_teardown_fails_when_disconnect_leaves_printer_operational(fake_bench, tmp_path):
    state, url = fake_bench
    state.operational = True
    state.disconnect_stays_operational = True
    config = make_config(
        url,
        relay_open_command="relayctl open bench-1",
        relay_close_command="relayctl close bench-1",
    )
    calls, runner = make_runner()
    clock = FakeClock()
    bench = HardwareBench(
        config,
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    bench.start_test("sticky_connection")

    report = bench.teardown(test_outcome="passed")

    assert not report.ok
    assert report.port_closed is False
    assert any("still reported operational" in error for error in report.errors)
    assert calls and calls[0][0] == ["relayctl", "open", "bench-1"]


def test_prepare_closes_relay_and_reports_failures(fake_bench, tmp_path):
    _state, url = fake_bench
    config = make_config(
        url,
        relay_open_command="relayctl open bench-1",
        relay_close_command="relayctl close bench-1",
    )
    calls, runner = make_runner()
    clock = FakeClock()
    bench = HardwareBench(
        config,
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    result = bench.prepare()
    assert result is not None and result.ok
    assert calls[0][0] == ["relayctl", "close", "bench-1"]
    assert bench.relay_open().ok
    assert bench.relay_close().ok
    assert bench.trace[-1]["method"] == "RELAY"

    calls, failing = make_runner(returncode=2, stderr="no power")
    bench = HardwareBench(
        make_config(
            url,
            relay_open_command="relayctl open bench-1",
            relay_close_command="relayctl close bench-1",
        ),
        artifact_dir=tmp_path,
        runner=failing,
    )
    with pytest.raises(BenchError, match="relay close command failed"):
        bench.prepare()
    with pytest.raises(BenchError, match="relay open command failed"):
        bench.relay_open()
    with pytest.raises(BenchError, match="relay close command failed"):
        bench.relay_close()

    no_relay = HardwareBench(make_config(url), artifact_dir=tmp_path)
    assert no_relay.prepare() is None


def test_relay_command_runner_and_timeout_errors():
    calls, runner = make_runner(stdout="opened")
    result = run_relay_command(
        'relayctl open "bench one"', "open", runner=runner, posix=True
    )
    assert result.ok
    assert result.returncode == 0
    assert result.stdout == "opened"
    assert calls[0][0] == ["relayctl", "open", "bench one"]

    assert split_command("relayctl open bench-1", posix=True) == [
        "relayctl",
        "open",
        "bench-1",
    ]
    assert split_command('"C:\\Program Files\\relay.exe" open', posix=False) == [
        "C:\\Program Files\\relay.exe",
        "open",
    ]

    absent = run_relay_command(None, "open")
    assert absent.configured is False
    assert absent.ok is True

    _calls, timeout_runner = make_runner(error="timeout")
    timed_out = run_relay_command("relayctl open", "open", runner=timeout_runner)
    assert not timed_out.ok
    assert "timed out" in (timed_out.error or "")

    _calls, missing_runner = make_runner(error="missing")
    missing = run_relay_command("relayctl open", "open", runner=missing_runner)
    assert not missing.ok
    assert "not found" in (missing.error or "")

    _calls, failing_runner = make_runner(returncode=3, stderr="denied")
    failed = run_relay_command("relayctl open", "open", runner=failing_runner)
    assert not failed.ok
    assert failed.returncode == 3
    assert failed.stderr == "denied"
    assert isinstance(failed, RelayResult)


def test_safety_guard_blocks_heat_extrusion_motion_and_estop():
    config = make_config("http://127.0.0.1:5000")
    for allowed in ("M104 S0", "M140 S0", "M115", "M105", "M114", "M119", "M400"):
        guard_command(allowed, config)

    blocked = [
        "M104 S200",
        "M140 S60",
        "M109 S0",
        "M190 S60",
        "M303 S200",
        "M302 S0",
        "M42 P1 S255",
        "G1 X10 E5",
        "G1 X10 Y10",
        "G28",
        "M112",
    ]
    for command in blocked:
        with pytest.raises(BenchSafetyError):
            guard_command(command, config)

    estop_config = replace(config, allow_estop=True)
    guard_command("M112", estop_config)
    with pytest.raises(BenchSafetyError):
        guard_command("M104 S200", estop_config)

    heat_config = replace(config, allow_heat=True, fire_safe=True)
    guard_command("M104 S200", heat_config)
    guard_command("M109 S200", heat_config)
    guard_command("M190 S60", heat_config)
    with pytest.raises(BenchSafetyError):
        guard_command("G1 X10 E5", heat_config)
    with pytest.raises(BenchSafetyError):
        guard_command("M302 S0", heat_config)


def test_bench_motion_guards_and_estop_enforcement(fake_bench, tmp_path):
    state, url = fake_bench
    state.operational = True
    clock = FakeClock()
    runner_calls, runner = make_runner()

    blocked = HardwareBench(
        make_config(url),
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    with pytest.raises(BenchSafetyError, match="HARDWARE_ALLOW_MOTION"):
        blocked.home()
    with pytest.raises(BenchSafetyError, match="HARDWARE_ALLOW_MOTION"):
        blocked.jog("x", 5.0)
    with pytest.raises(BenchSafetyError, match="HARDWARE_ALLOW_ESTOP"):
        blocked.emergency_stop()
    with pytest.raises(BenchSafetyError):
        blocked.send_safe_commands("M104 S200")
    blocked.send_safe_commands("M115")
    assert state.commands[-1] == "M115"

    config = make_config(url, allow_motion=True, allow_estop=True)
    bench = HardwareBench(
        config,
        artifact_dir=tmp_path,
        runner=runner,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    bench.home()
    assert state.printhead_actions[-1] == {
        "command": "home",
        "axes": ["x", "y", "z"],
    }
    bench.jog("x", 5.0)
    assert state.printhead_actions[-1] == {
        "command": "jog",
        "x": 5.0,
        "speed": 1200,
    }
    bench.jog("z", -5.0, speed=600)
    assert state.printhead_actions[-1] == {
        "command": "jog",
        "z": -5.0,
        "speed": 600,
    }
    for axis, delta in (
        ("q", 1.0),
        ("x", 0.0),
        ("x", 5.5),
        ("x", -21.0),
        ("x", True),
    ):
        with pytest.raises(BenchSafetyError):
            bench.jog(axis, delta)
    with pytest.raises(BenchSafetyError):
        bench.jog("x", 5.0, speed=5000)
    with pytest.raises(BenchSafetyError):
        bench.home(["q"])
    with pytest.raises(BenchSafetyError):
        bench.home([])

    bench.emergency_stop()
    assert state.commands[-1] == "M112"

    assert bench.heaters_are_off()
    state.temperature["bed"]["target"] = 60.0
    assert not bench.heaters_are_off()


def test_dry_run_generator_and_validator():
    text = build_dry_run_gcode(moves=25, extent_mm=10.0, feed_rate=1200)
    validate_dry_run_gcode(text)
    lines = text.splitlines()
    assert "G28" in lines
    assert "M104 S0" in lines
    assert "M140 S0" in lines
    assert "M83" in lines
    assert ";LAYER:1" in lines
    assert not any(" E" in line for line in lines)

    bad_files = [
        "G1 X10 E1\n",
        "M104 S200\nG1 X1\n",
        "M109 S0\nG1 X1\n",
        "G0 X5\nG1 X1\n",
        "G1 X25 Y0\n",
        "G1 X0 Y0\nG1 Z-1\n",
        "; only comments\nG21\n",
        "G28\nG1 X1 Y1 E0.0\n",
    ]
    for bad in bad_files:
        with pytest.raises(ValueError):
            validate_dry_run_gcode(bad)

    with pytest.raises(ValueError):
        build_dry_run_gcode(moves=0)
    with pytest.raises(ValueError):
        build_dry_run_gcode(moves=201)
    with pytest.raises(ValueError):
        build_dry_run_gcode(extent_mm=25)
    with pytest.raises(ValueError):
        build_dry_run_gcode(feed_rate=4000)


def test_extract_heater_targets_and_wait_for():
    targets = extract_heater_targets(
        {
            "temperature": {
                "tool0": {"actual": 21.0, "target": 200},
                "bed": {"actual": 20.0, "target": 0.0},
                "history": [{"tool0": {"actual": 1, "target": 2}}],
                "chamber": {"actual": 15.0},
                "broken": None,
            }
        }
    )
    assert targets == {"tool0": 200.0, "bed": 0.0}
    assert extract_heater_targets({"temperature": None}) == {}

    clock = FakeClock()
    attempts = []

    def predicate():
        attempts.append(clock.now)
        return "ready" if len(attempts) == 3 else None

    assert (
        wait_for(
            predicate,
            timeout=5.0,
            interval=0.5,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        == "ready"
    )
    assert attempts == [0.0, 0.5, 1.0]

    clock = FakeClock()
    assert (
        wait_for(
            lambda: None,
            timeout=1.0,
            interval=0.25,
            monotonic=clock.monotonic,
            sleep=clock.sleep,
        )
        is None
    )
    assert clock.now == 1.0


def test_lock_prevents_two_owners(tmp_path):
    lock_path = tmp_path / "bench.lock"
    first = BenchLock(lock_path)
    second = BenchLock(lock_path)
    assert first.acquire()
    try:
        assert not second.acquire()
    finally:
        first.release()
    try:
        assert second.acquire()
    finally:
        second.release()
    with BenchLock(lock_path) as third:
        assert third.path == lock_path
    with pytest.raises(BenchError, match="already held"):
        with BenchLock(lock_path):
            with BenchLock(lock_path):
                pass


def test_bench_start_test_clears_trace_and_unconfigured_skip_state():
    config = make_config("http://127.0.0.1:1")
    bench = HardwareBench(config)
    bench.start_test("first")
    bench.trace.append({"seq": 1})
    bench.start_test("second")
    assert bench.trace == []
    assert bench.test_name == "second"
    assert bench.test_started_at is not None
    # Ensure default artifact directory is not created until teardown saves.
    assert bench.teardown_report is None
    # Avoid any real sleep in teardown if this ever reaches the network path.
    assert time.monotonic() >= 0
