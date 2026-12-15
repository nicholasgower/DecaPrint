"""Hardware-in-the-loop smoke scenarios.

Every test in this module is marked ``hardware`` and excluded from the default
suite.  Run it explicitly against a configured bench::

    pytest -m hardware tests/hardware -v

All scenarios skip with a clear reason when the bench is not configured or
when an opt-in (``HARDWARE_ALLOW_MOTION``, ``HARDWARE_ALLOW_ESTOP``, relay
control) is absent.  See ``docs/development/hardware-bench.md`` for the wiring,
environment variables and safety policy.
"""

from __future__ import annotations

import time
import uuid

import pytest
from bench import (
    MAX_JOG_MM,
    BenchApiError,
    BenchError,
    build_dry_run_gcode,
    extract_heater_targets,
    validate_dry_run_gcode,
    wait_for,
)

pytestmark = pytest.mark.hardware

# Polling helpers use the real clock only in this hardware-only module.
_REAL_MONOTONIC = time.monotonic
_REAL_SLEEP = time.sleep


def _job_state(bench) -> str:
    try:
        job = bench.client.get_job()
    except BenchApiError:
        return ""
    return str(job.get("state") or "")


def _require_connected(bench) -> None:
    if bench.is_operational():
        return
    if not bench.config.port:
        pytest.skip(
            "printer is not connected and HARDWARE_PORT is not set; set HARDWARE_PORT "
            "(and optionally HARDWARE_CONNECTOR/HARDWARE_BAUDRATE/HARDWARE_PROFILE) so "
            "the bench can connect"
        )
    bench.connect()
    if not bench.wait_until_operational(bench.config.connect_timeout):
        pytest.fail(
            "printer did not become operational within "
            f"{bench.config.connect_timeout:g}s after the connect command; check "
            "HARDWARE_PORT, controller power and serial.log"
        )


def _assert_heaters_off(bench, context: str) -> None:
    targets = extract_heater_targets(bench.client.get_printer())
    assert all(target <= 0 for target in targets.values()), (
        f"{context}; reported heater targets are not zero: {targets}"
    )


def _wait_for_state(bench, states: set[str], *, timeout: float) -> tuple[bool, str]:
    matched = wait_for(
        lambda: _job_state(bench) in states,
        timeout=timeout,
        interval=0.15,
        monotonic=_REAL_MONOTONIC,
        sleep=_REAL_SLEEP,
    )
    return bool(matched), _job_state(bench)


def _delete_synthetic_file(bench, filename: str) -> None:
    try:
        bench.client.delete_file("local", filename)
    except BenchError:
        pass


def test_connect_identify_firmware_and_temperature(hardware_bench):
    bench = hardware_bench
    _require_connected(bench)

    state = bench.client.get_printer()
    temperatures = state.get("temperature")
    assert isinstance(temperatures, dict) and temperatures, (
        "printer state did not include temperature data"
    )
    for key in ("tool0", "bed"):
        if key in temperatures:
            entry = temperatures[key]
            assert isinstance(entry, dict), (
                f"temperature entry for {key} is not an object"
            )
            assert "actual" in entry, f"temperature entry for {key} lacks an actual value"
            assert entry["actual"] is None or isinstance(entry["actual"], (int, float)), (
                f"temperature entry for {key} has a non-numeric actual value"
            )
    _assert_heaters_off(bench, "heaters are not off before the bench run")

    version = bench.client.get_version()
    assert version.get("server") or version.get("text"), (
        "GET /api/version did not identify the server"
    )

    def firmware_info():
        info = bench.client.get_system_info()
        return {
            key: str(value)
            for key, value in info.items()
            if "firmware" in key.lower() and value
        }

    try:
        firmware = wait_for(
            firmware_info,
            timeout=15.0,
            interval=0.5,
            monotonic=_REAL_MONOTONIC,
            sleep=_REAL_SLEEP,
        )
    except BenchApiError as exc:
        pytest.fail(
            "could not read /api/system/info for firmware identification; use an API "
            f"key with SYSTEM permission: {exc}"
        )
    assert firmware, (
        "firmware information was not reported through /api/system/info within 15s; "
        "check the connection handshake and firmware detection settings"
    )
    if bench.config.firmware_family:
        combined = " ".join(firmware.values()).lower()
        expected = bench.config.firmware_family.lower()
        assert expected in combined, (
            f"firmware family mismatch: HARDWARE_FIRMWARE_FAMILY={expected!r}, "
            f"server reported {firmware}"
        )


def test_safe_query_commands(hardware_bench):
    bench = hardware_bench
    _require_connected(bench)

    bench.send_safe_commands("M115", "M105", "M114", "M119")
    # Tiny hardware-only settle so a firmware error reply can arrive before we
    # inspect /api/printer/error.  No motion or heaters are involved.
    _REAL_SLEEP(0.5)
    assert bench.is_operational(), (
        "printer stopped being operational after safe query commands"
    )
    error = bench.client.get_printer_error()
    assert not error.get("error"), (
        f"printer reported an error after safe query commands: {error}"
    )


def test_sd_listing_and_select_when_supported(hardware_bench):
    bench = hardware_bench
    _require_connected(bench)

    state = bench.client.get_printer()
    storage_state = None
    for key in ("storage", "sd"):
        if isinstance(state.get(key), dict):
            storage_state = state[key]
            break
    if storage_state is not None and not storage_state.get("ready", True):
        pytest.skip("printer reports storage/SD not mounted")

    storage_name = bench.config.storage
    files = bench.client.list_storage_files(storage_name)
    if files is None and storage_name != "sd":
        storage_name = "sd"
        files = bench.client.list_storage_files(storage_name)
    if files is None:
        pytest.skip("printer storage/SD listing is not available on this bench")
    assert isinstance(files, list), "SD listing response did not contain a file list"

    machinecode = [
        entry
        for entry in files
        if isinstance(entry, dict)
        and str(entry.get("name") or "").lower().endswith((".gcode", ".gco", ".g"))
    ]
    if not machinecode:
        pytest.skip("SD listing works but contains no machinecode file to select")

    entry = machinecode[0]
    display_name = str(entry.get("name"))
    selected_path = str(entry.get("path") or display_name)
    bench.client.select_file(storage_name, selected_path)
    try:
        job = bench.client.get_job()
        job_file = (job.get("job") or {}).get("file") or {}
        job_name = str(job_file.get("name") or job_file.get("path") or "")
        if job_name:
            assert job_name == display_name or display_name in job_name, (
                f"selected SD file {display_name!r} not reflected in /api/job "
                f"(got {job_name!r})"
            )
    finally:
        bench.client.unselect_file(storage_name, "current")


def test_homing_and_safe_jog(hardware_bench):
    bench = hardware_bench
    if not bench.config.allow_motion:
        pytest.skip(
            "motion tests disabled; set HARDWARE_ALLOW_MOTION=1 to opt in on a "
            "clear bench"
        )
    _require_connected(bench)
    _assert_heaters_off(bench, "heaters must be off before homing/jogging")

    step = bench.config.jog_step_mm
    assert 0 < step <= MAX_JOG_MM, f"unsafe jog step configured: {step}"
    bench.home()
    for axis in bench.config.home_axes:
        if axis == "z":
            z_step = min(step, 2.0)
            bench.jog("z", z_step)
            bench.jog("z", -z_step)
        else:
            bench.jog(axis, step)
            bench.jog(axis, -step)
    bench.send_safe_commands("M400")
    if bench.config.motion_settle_seconds > 0:
        _REAL_SLEEP(bench.config.motion_settle_seconds)

    assert bench.is_operational(), (
        "printer stopped being operational during the homing/jog scenario"
    )
    error = bench.client.get_printer_error()
    assert not error.get("error"), f"printer reported an error during homing/jog: {error}"
    _assert_heaters_off(bench, "heaters must remain off during homing/jog")


def test_dry_run_print_completes(hardware_bench):
    bench = hardware_bench
    if not bench.config.allow_motion:
        pytest.skip(
            "dry-run print disabled; set HARDWARE_ALLOW_MOTION=1 to opt in on a "
            "clear bench"
        )
    _require_connected(bench)
    _assert_heaters_off(bench, "heaters must be off before the dry-run print")

    gcode = build_dry_run_gcode(moves=12, extent_mm=10.0, feed_rate=1800)
    validate_dry_run_gcode(gcode)
    filename = f"hardware_dry_run_{uuid.uuid4().hex[:8]}.gcode"
    bench.client.upload_file(
        filename,
        gcode.encode("ascii"),
        target="local",
        select=True,
        print_after_select=True,
    )
    try:
        started, last = _wait_for_state(bench, {"Printing"}, timeout=30.0)
        assert started, (
            f"dry-run job {filename} never entered Printing state (last state {last!r})"
        )
        finished, last = _wait_for_state(
            bench, {"Operational", "Error"}, timeout=bench.config.job_timeout
        )
        assert finished, (
            f"dry-run job {filename} did not finish within "
            f"{bench.config.job_timeout:g}s (last state {last!r})"
        )
        assert last == "Operational", f"dry-run job {filename} ended in state {last!r}"
        assert bench.is_operational(), "printer is not operational after dry-run print"
        error = bench.client.get_printer_error()
        assert not error.get("error"), f"printer reported an error after dry-run: {error}"
        _assert_heaters_off(bench, "heaters must be off after the dry-run print")
    finally:
        _delete_synthetic_file(bench, filename)


def test_pause_resume_and_cancel_dry_run(hardware_bench):
    bench = hardware_bench
    if not bench.config.allow_motion:
        pytest.skip(
            "pause/resume/cancel disabled; set HARDWARE_ALLOW_MOTION=1 to opt in on a "
            "clear bench"
        )
    _require_connected(bench)
    _assert_heaters_off(bench, "heaters must be off before the pause/resume/cancel test")

    gcode = build_dry_run_gcode(moves=100, extent_mm=10.0, feed_rate=1800)
    validate_dry_run_gcode(gcode)
    filename = f"hardware_pause_{uuid.uuid4().hex[:8]}.gcode"
    bench.client.upload_file(
        filename,
        gcode.encode("ascii"),
        target="local",
        select=True,
        print_after_select=True,
    )
    try:
        started, last = _wait_for_state(bench, {"Printing"}, timeout=30.0)
        assert started, f"job {filename} never started (last state {last!r})"

        bench.client.pause_job()
        paused, last = _wait_for_state(bench, {"Paused"}, timeout=30.0)
        assert paused, f"job {filename} did not pause (last state {last!r})"

        bench.client.resume_job()
        resumed, last = _wait_for_state(bench, {"Printing"}, timeout=30.0)
        assert resumed, f"job {filename} did not resume (last state {last!r})"

        bench.client.cancel_job()
        cancelled, last = _wait_for_state(bench, {"Operational"}, timeout=30.0)
        assert cancelled, f"job {filename} did not cancel (last state {last!r})"
        assert bench.is_operational(), "printer is not operational after cancel"
        _assert_heaters_off(bench, "heaters must be off after cancelling the dry-run")
    finally:
        _delete_synthetic_file(bench, filename)


def test_power_cycle_and_reconnect(hardware_bench):
    bench = hardware_bench
    if not bench.config.relay_configured:
        pytest.skip(
            "relay control not configured; set HARDWARE_RELAY_OPEN_COMMAND and "
            "HARDWARE_RELAY_CLOSE_COMMAND"
        )
    if not bench.config.port:
        pytest.skip("HARDWARE_PORT is not set; cannot reconnect after a power cycle")
    _require_connected(bench)
    _assert_heaters_off(bench, "heaters must be off before cutting controller power")

    bench.relay_open()
    lost = wait_for(
        lambda: not bench.is_operational(),
        timeout=bench.config.power_cycle_timeout,
        interval=0.25,
        monotonic=_REAL_MONOTONIC,
        sleep=_REAL_SLEEP,
    )
    assert lost, (
        f"server still reported printer operational "
        f"{bench.config.power_cycle_timeout:g}s after cutting controller power"
    )

    bench.relay_close()
    if bench.config.boot_delay_seconds > 0:
        _REAL_SLEEP(bench.config.boot_delay_seconds)
    connected, last_error = bench.connect_with_retry()
    assert connected, (
        "printer did not reconnect after controller power was restored: "
        f"{last_error or 'connect timed out'}"
    )
    state = bench.client.get_printer()
    assert state.get("temperature"), (
        "reconnected printer state did not include temperature data"
    )
    _assert_heaters_off(bench, "heaters must be off after the power-cycle reconnect")


def test_resume_from_line_after_power_loss(hardware_bench):
    bench = hardware_bench
    if not bench.config.relay_configured:
        pytest.skip(
            "relay control not configured; set HARDWARE_RELAY_OPEN_COMMAND and "
            "HARDWARE_RELAY_CLOSE_COMMAND"
        )
    if not bench.config.allow_motion:
        pytest.skip(
            "resume-from-line test moves the printer; set HARDWARE_ALLOW_MOTION=1 to "
            "opt in on a clear bench"
        )
    if not bench.config.port:
        pytest.skip("HARDWARE_PORT is not set; cannot reconnect after a power loss")
    if set(bench.config.home_axes) != {"x", "y", "z"}:
        pytest.skip(
            "resume-from-line requires homing x, y and z; set HARDWARE_HOME_AXES=xyz"
        )
    _require_connected(bench)
    _assert_heaters_off(bench, "heaters must be off before the resume-from-line test")

    gcode = build_dry_run_gcode(moves=120, extent_mm=10.0, feed_rate=1800)
    validate_dry_run_gcode(gcode)
    filename = f"hardware_resume_{uuid.uuid4().hex[:8]}.gcode"
    bench.client.upload_file(
        filename,
        gcode.encode("ascii"),
        target="local",
        select=True,
        print_after_select=True,
    )
    try:
        started, last = _wait_for_state(bench, {"Printing"}, timeout=30.0)
        assert started, f"job {filename} never started (last state {last!r})"

        def progressed():
            try:
                job = bench.client.get_job()
            except BenchApiError:
                return None
            completion = (job.get("progress") or {}).get("completion")
            if isinstance(completion, (int, float)) and 0 < completion < 100:
                return True
            return None

        advanced = wait_for(
            progressed,
            timeout=30.0,
            interval=0.25,
            monotonic=_REAL_MONOTONIC,
            sleep=_REAL_SLEEP,
        )
        assert advanced, "job never reported progress before the power cut"

        bench.relay_open()
        lost = wait_for(
            lambda: not bench.is_operational(),
            timeout=bench.config.power_cycle_timeout,
            interval=0.25,
            monotonic=_REAL_MONOTONIC,
            sleep=_REAL_SLEEP,
        )
        assert lost, (
            "server still reported printer operational after cutting power mid-job"
        )

        bench.relay_close()
        if bench.config.boot_delay_seconds > 0:
            _REAL_SLEEP(bench.config.boot_delay_seconds)
        connected, last_error = bench.connect_with_retry()
        assert connected, (
            "printer did not reconnect after power was restored mid-job: "
            f"{last_error or 'connect timed out'}"
        )

        bench.home()

        def homed_resume_info():
            info = bench.client.get_resume_info()
            homed = {str(axis).lower() for axis in (info.get("homedAxes") or [])}
            if {"x", "y", "z"}.issubset(homed):
                return info
            return None

        info = wait_for(
            homed_resume_info,
            timeout=bench.config.power_cycle_timeout,
            interval=0.25,
            monotonic=_REAL_MONOTONIC,
            sleep=_REAL_SLEEP,
        )
        assert info is not None, "printer did not report all axes homed after reconnect"
        if not info.get("available"):
            blockers = "; ".join(str(item) for item in (info.get("blockers") or []))
            if "does not support resuming" in blockers:
                pytest.skip(
                    f"connected firmware/connector does not support resume from line: "
                    f"{blockers}"
                )
            pytest.fail(
                "resume-from-line is not available after power-loss recovery: "
                f"{blockers or 'no blockers reported'}"
            )
        line = info.get("line")
        preamble = info.get("preamble")
        assert isinstance(line, int) and line >= 1, (
            f"resume info reported invalid line {line!r}"
        )
        assert isinstance(preamble, list) and preamble, (
            "resume info did not include a preamble"
        )
        bench.client.resume_from_line(line=line, preamble=preamble)

        resumed, last = _wait_for_state(bench, {"Printing"}, timeout=30.0)
        assert resumed, f"resumed job {filename} never entered Printing (last {last!r})"
        finished, last = _wait_for_state(
            bench, {"Operational", "Error"}, timeout=bench.config.job_timeout
        )
        assert finished and last == "Operational", (
            f"resumed job {filename} did not finish cleanly (last state {last!r})"
        )
        _assert_heaters_off(bench, "heaters must be off after the resumed dry-run")
    finally:
        _delete_synthetic_file(bench, filename)


def test_emergency_stop_and_confirm_heaters_off(hardware_bench):
    bench = hardware_bench
    if not bench.config.allow_estop:
        pytest.skip(
            "emergency-stop test disabled; set HARDWARE_ALLOW_ESTOP=1 to opt in "
            "(the controller needs a power cycle or firmware restart afterwards)"
        )
    _require_connected(bench)
    _assert_heaters_off(bench, "heaters must be off before the emergency-stop test")

    bench.emergency_stop()

    def safe_after_stop():
        try:
            state = bench.client.get_printer()
        except BenchApiError as exc:
            if exc.status == 409:
                return "disconnected"
            raise
        targets = extract_heater_targets(state)
        if all(target <= 0 for target in targets.values()):
            return "heaters-off"
        return None

    outcome = wait_for(
        safe_after_stop,
        timeout=bench.config.estop_timeout,
        interval=0.25,
        monotonic=_REAL_MONOTONIC,
        sleep=_REAL_SLEEP,
    )
    assert outcome in {"disconnected", "heaters-off"}, (
        "emergency stop did not leave heaters off or the printer disconnected "
        f"within {bench.config.estop_timeout:g}s"
    )
