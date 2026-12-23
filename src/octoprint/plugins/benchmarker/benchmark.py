__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

"""
Simulation harness that estimates how many printers a DecaPrint server can
drive concurrently.

A benchmark run creates N throwaway ``Printer`` instances connected to the
virtual printer transport (``VIRTUAL``, ``VIRTUAL2``, ...), feeds each of them
the same generated G-code job through the real serial connector stack
(``MachineCom`` monitor/send threads, ack pacing, temperature polling), and
measures completion time, throughput, CPU and memory while they print. No
real serial port is ever opened: the port names are derived from the printer
index and only ever passed to the virtual transport.

The runner is deliberately duck-typed around the printer interface
(``connect``/``set_job``/``start_print``/``get_current_data``/...) so tests can
inject fake printers instead of real ``MachineCom`` instances.
"""

import logging
import threading
import time

# octoprint.printer and octoprint.filemanager import each other, which only works when
# the latter comes first. This plugin can be the first one to import either.
import octoprint.filemanager  # noqa: F401
from octoprint.printer import PrinterCallback

MAX_PRINTERS = 100
MIN_LINES = 100
MAX_LINES = 200000
MIN_SECONDS = 5
MAX_SECONDS = 600
CONNECT_TIMEOUT_S = 15.0
POLL_INTERVAL_S = 0.1

logger = logging.getLogger(__name__)


class BenchmarkError(ValueError):
    pass


def validate_params(count, lines, max_seconds):
    try:
        count = int(count)
        lines = int(lines)
        max_seconds = float(max_seconds)
    except (TypeError, ValueError):
        raise BenchmarkError("count, lines and max_seconds must be numbers") from None
    if not 1 <= count <= MAX_PRINTERS:
        raise BenchmarkError(f"count must be between 1 and {MAX_PRINTERS}")
    if not MIN_LINES <= lines <= MAX_LINES:
        raise BenchmarkError(f"lines must be between {MIN_LINES} and {MAX_LINES}")
    if not MIN_SECONDS <= max_seconds <= MAX_SECONDS:
        raise BenchmarkError(
            f"max_seconds must be between {MIN_SECONDS:g} and {MAX_SECONDS:g}"
        )
    return count, lines, max_seconds


def virtual_port(index):
    return "VIRTUAL" if index == 0 else f"VIRTUAL{index + 1}"


class _CountingCallback(PrinterCallback):
    """
    PrinterCallback that counts state updates (a liveness signal). Subclassing
    the full interface matters: the printer logs an exception for every
    callback method a registered callback does not implement.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.updates = 0
        self.temperatures = 0

    def on_printer_send_current_data(self, data):
        with self._lock:
            self.updates += 1

    def on_printer_add_temperature(self, data):
        with self._lock:
            self.temperatures += 1


_cached_process = None


def _process_metrics():
    global _cached_process
    metrics = {"cpu_percent": None, "memory_mb": None, "threads": None}
    metrics["threads"] = threading.active_count()
    try:
        import psutil

        # cpu_percent is per-Process-instance state and always returns 0.0
        # on the first call, so reuse one Process object across samples
        if _cached_process is None:
            _cached_process = psutil.Process()
        process = _cached_process
        metrics["cpu_percent"] = process.cpu_percent(interval=None)
        metrics["memory_mb"] = process.memory_info().rss / (1024 * 1024)
        metrics["available_memory_mb"] = psutil.virtual_memory().available / (1024 * 1024)
    except Exception:
        pass
    return metrics


def summarize(results, duration_s, lines_per_printer):
    completed = [r for r in results if r.get("completed")]
    total_lines = sum(r.get("lines_sent", 0) for r in results)
    elapsed = duration_s or 0.0
    return {
        "printers_tested": len(results),
        "completed": len(completed),
        "duration_s": round(elapsed, 3),
        "lines_per_printer": lines_per_printer,
        "total_lines": total_lines,
        "lines_per_sec_total": round(total_lines / elapsed, 1) if elapsed else 0.0,
        "lines_per_sec_per_printer": (
            round(total_lines / elapsed / len(results), 1) if elapsed and results else 0.0
        ),
        "metrics": _process_metrics(),
        "printers": results,
    }


class BenchmarkRunner:
    """
    Runs one benchmark: connect N printers, start the same job on all of
    them, sample progress until completion/timeout/stop, then clean up.
    """

    def __init__(self, printer_factory, job_factory):
        self._printer_factory = printer_factory
        self._job_factory = job_factory

    def run(self, count, lines, max_seconds, stop_event=None, line_length=9):
        count, lines, max_seconds = validate_params(count, lines, max_seconds)
        stop_event = stop_event or threading.Event()
        total_bytes = lines * line_length

        printers = []
        results = []
        started_at = time.monotonic()
        try:
            # connect phase (sequential; connection itself is threaded inside
            # MachineCom, but connecting one by one keeps the measurement
            # attributable and avoids a thundering herd on startup)
            for index in range(count):
                if stop_event.is_set():
                    break
                printer_id = f"bench-{index}"
                port = virtual_port(index)
                result = {
                    "id": printer_id,
                    "port": port,
                    "connected": False,
                    "connect_s": 0.0,
                    "completed": False,
                    "lines_sent": 0,
                    "updates": 0,
                    "error": None,
                }
                results.append(result)
                try:
                    printer = self._printer_factory(index, printer_id, port)
                    callback = _CountingCallback()
                    printer.register_callback(callback)
                    result["_callback"] = callback
                    result["_printer"] = printer
                    printers.append(printer)

                    connect_start = time.monotonic()
                    printer.connect(
                        connector="serial",
                        parameters={"port": port, "baudrate": 115200},
                    )
                    deadline = connect_start + CONNECT_TIMEOUT_S
                    while time.monotonic() < deadline and not stop_event.is_set():
                        if printer.is_operational():
                            break
                        time.sleep(0.05)
                    result["connect_s"] = round(time.monotonic() - connect_start, 3)
                    result["connected"] = bool(printer.is_operational())
                    if not result["connected"]:
                        result["error"] = "did not become operational"
                except Exception as exc:
                    result["error"] = str(exc)
                    logger.exception("Benchmark printer %s failed to connect", printer_id)

            # start phase
            live = [r for r in results if r.get("connected") and not stop_event.is_set()]
            for result in live:
                printer = result["_printer"]
                try:
                    job = self._job_factory(result["id"])
                    printer.set_job(job)
                    printer.start_print()
                    result["started_at"] = time.monotonic()
                except Exception as exc:
                    result["error"] = str(exc)
                    logger.exception("Benchmark printer %s failed to start", result["id"])

            # sample phase
            deadline = started_at + max_seconds
            peak_metrics = _process_metrics()
            while time.monotonic() < deadline and not stop_event.is_set():
                pending = False
                for result in results:
                    printer = result.get("_printer")
                    if printer is None or "started_at" not in result:
                        continue
                    if result["completed"]:
                        continue
                    try:
                        data = printer.get_current_data() or {}
                    except Exception:
                        data = {}
                    progress = data.get("progress") or {}
                    filepos = progress.get("filepos") or 0
                    result["lines_sent"] = int(filepos) // max(1, line_length)
                    completion = progress.get("completion")
                    if completion is not None and completion >= 100:
                        result["completed"] = True
                    elif filepos >= total_bytes and total_bytes > 0:
                        result["completed"] = True
                    elif not printer.is_printing() and not printer.is_paused():
                        # finished (or died) without reaching 100%: decide by
                        # whether it ever made progress
                        if "started_at" in result and filepos >= total_bytes:
                            result["completed"] = True
                        else:
                            pending = pending or (
                                time.monotonic() - result["started_at"] < 2.0
                            )
                    else:
                        pending = True
                if not pending and all(
                    r["completed"] or "started_at" not in r for r in results
                ):
                    break
                # cpu_percent needs a priming call before it reports real
                # values; sampling every poll also captures the peak load
                sample = _process_metrics()
                for key in ("cpu_percent", "memory_mb"):
                    if sample.get(key) is not None and (
                        peak_metrics.get(key) is None or sample[key] > peak_metrics[key]
                    ):
                        peak_metrics[key] = sample[key]
                time.sleep(POLL_INTERVAL_S)

            duration_s = time.monotonic() - started_at

            for result in results:
                callback = result.pop("_callback", None)
                if callback is not None:
                    result["updates"] = callback.updates
                result.pop("_printer", None)
                result.pop("started_at", None)

            summary = summarize(results, duration_s, lines)
            summary["peak"] = peak_metrics
            summary["stopped"] = stop_event.is_set()
            summary["estimated_printers_by_cpu"] = _estimate_by_cpu(
                count, peak_metrics.get("cpu_percent")
            )
            summary["estimated_printers_by_memory"] = _estimate_by_memory(
                count, peak_metrics
            )
            return summary
        finally:
            for printer in printers:
                try:
                    if printer.is_printing() or printer.is_paused():
                        printer.cancel_print()
                except Exception:
                    pass
                try:
                    printer.disconnect()
                except Exception:
                    pass


def _estimate_by_cpu(count, cpu_percent):
    if not cpu_percent or cpu_percent <= 0:
        return None
    return max(count, int(count * 100.0 / cpu_percent))


def _estimate_by_memory(count, peak_metrics):
    memory_mb = peak_metrics.get("memory_mb")
    available_mb = peak_metrics.get("available_memory_mb")
    if not memory_mb or not available_mb or count <= 0:
        return None
    per_printer_mb = memory_mb / count
    if per_printer_mb <= 0:
        return None
    return max(count, int(available_mb / per_printer_mb))


class BenchmarkService:
    """Thread-safe single-run service used by the plugin API."""

    def __init__(self, printer_factory, job_factory):
        self._printer_factory = printer_factory
        self._job_factory = job_factory
        self._lock = threading.Lock()
        self._thread = None
        self._stop_event = threading.Event()
        self._status = {
            "running": False,
            "params": None,
            "result": None,
            "error": None,
        }

    def status(self):
        with self._lock:
            return dict(self._status)

    def start(self, count, lines, max_seconds, line_length=9):
        count, lines, max_seconds = validate_params(count, lines, max_seconds)
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise BenchmarkError("A benchmark is already running")
            self._stop_event = threading.Event()
            stop_event = self._stop_event
            self._status = {
                "running": True,
                "params": {
                    "count": count,
                    "lines": lines,
                    "max_seconds": max_seconds,
                },
                "result": None,
                "error": None,
            }

        def target():
            try:
                runner = BenchmarkRunner(self._printer_factory, self._job_factory)
                result = runner.run(
                    count,
                    lines,
                    max_seconds,
                    stop_event=stop_event,
                    line_length=line_length,
                )
            except Exception as exc:
                logger.exception("Benchmark run failed")
                with self._lock:
                    self._status["running"] = False
                    self._status["error"] = str(exc)
                return
            with self._lock:
                self._status["running"] = False
                self._status["result"] = result

        self._thread = threading.Thread(
            target=target, name="OctoPrint-Benchmarker", daemon=True
        )
        self._thread.start()
        return self.status()

    def stop(self):
        with self._lock:
            self._stop_event.set()
            running = self._thread is not None and self._thread.is_alive()
        return {"running": running, "stopping": True}
