#!/usr/bin/env python3
"""Development-only serial capture helper.

The module can be loaded as a small local plugin or imported by one. Its
``serial_factory`` hook wraps the real pyserial connection when the
``DECAPRINT_SERIAL_CAPTURE`` environment variable names an output trace file,
and otherwise returns ``None`` so normal connection handling continues.

The output uses the same ``decaprint-serial-trace`` JSON Lines format as
``tools/dev/serial_log_to_trace.py`` and ``tests/_fakes/serial_trace.py``. The
header is written immediately with ``sanitized: false``; scrub and review the
file before committing it. ``--scrub`` / ``DECAPRINT_SERIAL_CAPTURE_SCRUB=1``
replaces private IPv4 addresses, UUIDs and MAC addresses automatically.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

TRACE_FORMAT = "decaprint-serial-trace"
TRACE_VERSION = 1

_SCRUB_RULES = [
    (
        re.compile(
            r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
        ),
        "192.0.2.10",
    ),
    (
        re.compile(
            r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
            r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b"
        ),
        "00000000-0000-0000-0000-000000000000",
    ),
    (
        re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b"),
        "00:00:00:00:00:00",
    ),
]


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


class TraceWriter:
    """Thread-safe writer for the version 1 serial trace format."""

    def __init__(
        self,
        path: str | Path,
        *,
        firmware_family: str = "unknown",
        firmware_version: str = "unknown",
        printer: str = "unknown",
        host_os: str | None = None,
        scrub: bool = False,
        redact: list[tuple[re.Pattern, str]] | None = None,
    ):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._start = time.monotonic()
        self._lock = threading.Lock()
        self._rules = list(_SCRUB_RULES) if scrub else []
        self._rules.extend(redact or [])
        header = {
            "type": "header",
            "format": TRACE_FORMAT,
            "version": TRACE_VERSION,
            "captured": datetime.now().date().isoformat(),
            "firmware_family": firmware_family,
            "firmware_version": firmware_version,
            "printer": printer,
            "transport": "serial",
            "host_os": host_os or sys.platform,
            "source": "serial_capture",
            "sanitized": False,
        }
        self._handle = self.path.open("w", encoding="utf-8", newline="\n")
        self._write_record(header)

    def _write_record(self, record: dict) -> None:
        self._handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._handle.flush()

    def _scrub(self, text: str) -> str:
        for pattern, replacement in self._rules:
            text = pattern.sub(replacement, text)
        return text

    def record(self, kind: str, data: bytes | str) -> None:
        if isinstance(data, bytes):
            text = data.decode("utf-8", errors="replace")
        else:
            text = data
        text = self._scrub(text)
        if not text:
            return
        t_ms = round((time.monotonic() - self._start) * 1000)
        record = {"type": kind, "t": t_ms, "data": text}
        with self._lock:
            if not self._handle.closed:
                self._write_record(record)

    def event(self, name: str) -> None:
        t_ms = round((time.monotonic() - self._start) * 1000)
        with self._lock:
            if not self._handle.closed:
                self._write_record({"type": "event", "t": t_ms, "name": name})

    def close(self) -> None:
        with self._lock:
            if not self._handle.closed:
                self._handle.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class CapturingSerial:
    """pyserial-like wrapper that forwards to a real port and records traffic."""

    def __init__(self, wrapped, writer: TraceWriter):
        self._wrapped = wrapped
        self._writer = writer
        self._writer.event("connect")

    def __getattr__(self, name):
        return getattr(self._wrapped, name)

    @property
    def timeout(self):
        return self._wrapped.timeout

    @timeout.setter
    def timeout(self, value):
        self._wrapped.timeout = value

    @property
    def port(self):
        return self._wrapped.port

    @property
    def baudrate(self):
        return self._wrapped.baudrate

    @property
    def is_open(self):
        return self._wrapped.is_open

    @property
    def in_waiting(self):
        return self._wrapped.in_waiting

    def write(self, data):
        self._writer.record("tx", data)
        return self._wrapped.write(data)

    def readline(self, *args, **kwargs):
        data = self._wrapped.readline(*args, **kwargs)
        if data:
            self._writer.record("rx", data)
        return data

    def read(self, *args, **kwargs):
        data = self._wrapped.read(*args, **kwargs)
        if data:
            self._writer.record("rx", data)
        return data

    def reset_input_buffer(self):
        return self._wrapped.reset_input_buffer()

    def flush(self):
        return self._wrapped.flush()

    def close(self):
        self._writer.event("disconnect")
        self._writer.close()
        return self._wrapped.close()

    def __enter__(self):
        self._wrapped.__enter__()
        return self

    def __exit__(self, *args):
        self.close()
        return self._wrapped.__exit__(*args)


def serial_factory(
    comm_instance,
    port,
    baudrate,
    read_timeout,
    *args,
    **kwargs,
):
    """``serial_factory`` hook handler used only when explicitly enabled."""
    trace_path = os.environ.get("DECAPRINT_SERIAL_CAPTURE")
    if not trace_path:
        return None

    import serial as pyserial

    writer = TraceWriter(
        trace_path,
        firmware_family=os.environ.get(
            "DECAPRINT_SERIAL_CAPTURE_FIRMWARE_FAMILY", "unknown"
        ),
        firmware_version=os.environ.get(
            "DECAPRINT_SERIAL_CAPTURE_FIRMWARE_VERSION", "unknown"
        ),
        printer=os.environ.get("DECAPRINT_SERIAL_CAPTURE_PRINTER", "unknown"),
        scrub=_truthy(os.environ.get("DECAPRINT_SERIAL_CAPTURE_SCRUB")),
    )
    wrapped = pyserial.Serial(port, baudrate=baudrate, timeout=read_timeout)
    return CapturingSerial(wrapped, writer)


__plugin_hooks__ = {
    "octoprint.comm.transport.serial.factory": serial_factory,
}
