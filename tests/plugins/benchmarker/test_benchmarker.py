"""Tests for the Printer Benchmarker plugin's simulation harness."""

import threading
import time

import pytest

from octoprint.plugins.benchmarker.benchmark import (
    BenchmarkError,
    BenchmarkRunner,
    BenchmarkService,
    _estimate_by_cpu,
    _estimate_by_memory,
    summarize,
    validate_params,
    virtual_port,
)


class FakePrinter:
    """Duck-typed Printer double that completes its job instantly."""

    def __init__(self, index, printer_id, port, complete=True):
        self.index = index
        self.printer_id = printer_id
        self.port = port
        self.complete = complete
        self.connected = False
        self.started = False
        self.cancelled = False
        self.disconnected = False
        self.job = None
        self.callbacks = []

    def register_callback(self, callback):
        self.callbacks.append(callback)

    def connect(self, connector=None, parameters=None, profile=None):
        assert connector == "serial"
        assert parameters["port"] == self.port
        self.connected = True
        for callback in self.callbacks:
            callback.on_printer_send_current_data({})

    def is_operational(self):
        return self.connected and not self.disconnected

    def is_printing(self):
        return self.started and not self.complete

    def is_paused(self):
        return False

    def set_job(self, job):
        self.job = job

    def start_print(self):
        self.started = True

    def cancel_print(self):
        self.cancelled = True

    def disconnect(self):
        self.disconnected = True

    def get_current_data(self):
        if self.complete and self.started:
            return {"progress": {"completion": 100, "filepos": 9000}}
        return {"progress": {"completion": 0, "filepos": 0}}


def make_factory(created, complete=True):
    def factory(index, printer_id, port):
        printer = FakePrinter(index, printer_id, port, complete=complete)
        created.append(printer)
        return printer

    return factory


def test_validate_params_bounds():
    assert validate_params(5, 1000, 30) == (5, 1000, 30.0)
    for args in [(0, 1000, 30), (101, 1000, 30), (5, 10, 30), (5, 1000, 1), ("x", 1, 1)]:
        with pytest.raises(BenchmarkError):
            validate_params(*args)


def test_virtual_port_naming():
    assert virtual_port(0) == "VIRTUAL"
    assert virtual_port(1) == "VIRTUAL2"
    assert virtual_port(9) == "VIRTUAL10"


def test_runner_completes_all_printers_and_cleans_up():
    created = []
    runner = BenchmarkRunner(make_factory(created), job_factory=lambda pid: object())

    result = runner.run(3, 1000, 30, line_length=9)

    assert result["printers_tested"] == 3
    assert result["completed"] == 3
    assert result["total_lines"] == 3000
    assert result["lines_per_sec_total"] > 0
    assert [p.printer_id for p in created] == ["bench-0", "bench-1", "bench-2"]
    assert [p.port for p in created] == ["VIRTUAL", "VIRTUAL2", "VIRTUAL3"]
    assert all(p.job is not None for p in created)
    assert all(p.disconnected for p in created)
    assert all(entry["updates"] >= 1 for entry in result["printers"])


def test_runner_stop_event_cancels_and_disconnects():
    created = []
    runner = BenchmarkRunner(
        make_factory(created, complete=False), job_factory=lambda pid: object()
    )
    stop = threading.Event()
    stop.set()

    result = runner.run(2, 1000, 30, stop_event=stop, line_length=9)

    assert result["stopped"] is True
    assert result["completed"] == 0
    assert all(p.disconnected for p in created)


def test_runner_connect_failure_is_reported_per_printer():
    class FailingPrinter(FakePrinter):
        def connect(self, connector=None, parameters=None, profile=None):
            raise RuntimeError("no such port")

    def factory(index, printer_id, port):
        return FailingPrinter(index, printer_id, port)

    runner = BenchmarkRunner(factory, job_factory=lambda pid: object())
    result = runner.run(1, 1000, 30, line_length=9)

    assert result["completed"] == 0
    assert "no such port" in result["printers"][0]["error"]


def test_service_lifecycle_status_and_busy_guard():
    created = []
    service = BenchmarkService(make_factory(created), job_factory=lambda pid: object())

    status = service.start(2, 1000, 30)
    # instant fake printers may already have finished by the time we look
    assert status["params"] == {"count": 2, "lines": 1000, "max_seconds": 30.0}

    deadline = time.monotonic() + 10
    while service.status()["running"] and time.monotonic() < deadline:
        time.sleep(0.05)

    final = service.status()
    assert final["running"] is False
    assert final["error"] is None
    assert final["result"]["completed"] == 2
    assert service.stop() == {"running": False, "stopping": True}


def test_service_rejects_second_concurrent_run():
    entered = threading.Event()
    release = threading.Event()

    class BlockingPrinter(FakePrinter):
        def connect(self, connector=None, parameters=None, profile=None):
            super().connect(connector=connector, parameters=parameters, profile=profile)
            entered.set()
            release.wait(timeout=10)

    def factory(index, printer_id, port):
        return BlockingPrinter(index, printer_id, port, complete=False)

    service = BenchmarkService(factory, job_factory=lambda pid: object())
    service.start(1, 1000, 30)
    assert entered.wait(timeout=5)

    with pytest.raises(BenchmarkError):
        service.start(1, 1000, 30)

    service.stop()
    release.set()


def test_estimates():
    assert _estimate_by_cpu(10, 50.0) == 20
    assert _estimate_by_cpu(10, None) is None
    assert (
        _estimate_by_memory(10, {"memory_mb": 1000.0, "available_memory_mb": 8000.0})
        == 80
    )
    assert _estimate_by_memory(10, {}) is None


def test_summarize_empty():
    summary = summarize([], 0.0, 1000)
    assert summary["printers_tested"] == 0
    assert summary["lines_per_sec_total"] == 0.0
