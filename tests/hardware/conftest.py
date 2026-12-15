"""Fixtures for the hardware-in-the-loop bench suite.

The fixtures only activate for tests marked ``hardware`` that request
``hardware_bench``.  When the bench environment is not configured, every such
test skips with a clear message instead of erroring, so ``pytest -m hardware``
is safe on a development machine.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from bench import BenchConfig, BenchLock, HardwareBench


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


@pytest.fixture(scope="session")
def bench_config():
    return BenchConfig.from_env()


@pytest.fixture(scope="session")
def hardware_lock(bench_config):
    if not bench_config.configured:
        yield None
        return
    lock = BenchLock(bench_config.lock_path)
    if not lock.acquire():
        pytest.fail(
            "another hardware bench run holds the lock "
            f"{lock.path}; confirm no bench job is running before removing it",
            pytrace=False,
        )
    try:
        yield lock
    finally:
        lock.release()


@pytest.fixture(scope="session")
def hardware_artifact_dir(bench_config):
    if bench_config.artifact_dir is not None:
        path = bench_config.artifact_dir
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = (
            Path(tempfile.gettempdir())
            / "decaprint-hardware-artifacts"
            / f"{stamp}-{os.getpid()}"
        )
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def hardware_bench(
    bench_config,
    hardware_lock,
    hardware_artifact_dir,
    request,
):
    if not bench_config.configured:
        pytest.skip(
            "hardware bench not configured: "
            f"{bench_config.missing_reason}; see docs/development/hardware-bench.md"
        )

    bench = HardwareBench(bench_config, artifact_dir=hardware_artifact_dir)
    bench.start_test(request.node.name)
    try:
        bench.prepare()
        yield bench
    finally:
        call_report = getattr(request.node, "rep_call", None)
        outcome = call_report.outcome if call_report is not None else None
        error = None
        if call_report is not None and call_report.failed:
            error = str(call_report.longrepr)
        report = bench.teardown(test_outcome=outcome, test_error=error)
        if not report.ok:
            pytest.fail(
                "hardware bench teardown did not verify a safe state: "
                f"{report.summary()} (artifacts: {report.artifact_paths})",
                pytrace=False,
            )
