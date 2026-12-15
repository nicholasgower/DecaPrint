"""Replay recorded serial sessions as a pyserial-like transport.

A trace is a JSON Lines file: a metadata header followed by timestamped ``tx``,
``rx`` and ``event`` records. :class:`TraceSerial` exposes the same surface as
:class:`tests._fakes.serial.FakeSerial`, but answers host commands with the
recorded device responses instead of a scripted responder.

The transport is deterministic and never sleeps: recorded timestamps are kept so
the replay can report timing and future fault injection can use them, while the
default replay returns each response as soon as its command is matched.
"""

from __future__ import annotations

import json
import queue
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .serial import FakeSerial

TRACE_FORMAT = "decaprint-serial-trace"
TRACE_VERSION = 1

_WHITESPACE = re.compile(r"\s+")


class TraceFormatError(ValueError):
    """Raised when a trace file is malformed or uses an unsupported version."""


def normalize_command(line: str) -> str:
    """Strip protocol framing so recorded and replayed commands compare equally.

    Line numbers (``N123``) and checksums (``*45``) vary between sessions while
    the command itself is what identifies an exchange. Internal whitespace is
    collapsed so alignment or padding differences do not cause a mismatch.
    """
    command = line.strip()
    command = re.sub(r"^N\d+\s*", "", command)
    command = re.sub(r"\*\d+$", "", command)
    return _WHITESPACE.sub(" ", command).strip()


@dataclass(frozen=True)
class TraceEvent:
    type: str
    t_ms: float
    data: str = ""
    name: str = ""


@dataclass(frozen=True)
class TraceSegment:
    delay_ms: float
    data: bytes


@dataclass
class TraceExchange:
    tx: str
    command: str
    tx_t_ms: float
    segments: list[TraceSegment] = field(default_factory=list)

    @property
    def rx(self) -> bytes:
        return b"".join(segment.data for segment in self.segments)


@dataclass
class SerialTrace:
    header: dict
    events: list[TraceEvent]
    initial_rx: list[TraceSegment]
    exchanges: list[TraceExchange]


def _number(value, what: str, line_number: int) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TraceFormatError(f"line {line_number}: {what} must be a number")
    if value < 0:
        raise TraceFormatError(f"line {line_number}: {what} must not be negative")
    return float(value)


def parse_trace_lines(text: str, source: str = "<trace>") -> SerialTrace:
    """Parse trace JSONL text into a :class:`SerialTrace`."""
    lines = [
        (number, raw.strip())
        for number, raw in enumerate(text.splitlines(), start=1)
        if raw.strip()
    ]
    if not lines:
        raise TraceFormatError(f"{source}: trace is empty")

    header_number, header_raw = lines[0]
    try:
        header = json.loads(header_raw)
    except json.JSONDecodeError as exc:
        raise TraceFormatError(
            f"{source}: line {header_number}: invalid JSON: {exc.msg}"
        ) from exc
    if not isinstance(header, dict) or header.get("type") != "header":
        raise TraceFormatError(f"{source}: line 1 must be a header object")
    if header.get("format") != TRACE_FORMAT:
        raise TraceFormatError(
            f"{source}: unsupported trace format {header.get('format')!r}"
        )
    if header.get("version") != TRACE_VERSION:
        raise TraceFormatError(
            f"{source}: unsupported trace version {header.get('version')!r}"
        )
    if not isinstance(header.get("sanitized"), bool):
        raise TraceFormatError(f"{source}: header sanitized must be a boolean")
    for required in ("captured", "firmware_family", "transport", "host_os"):
        value = header.get(required)
        if not isinstance(value, str) or not value:
            raise TraceFormatError(
                f"{source}: header field {required!r} must be a non-empty string"
            )

    events: list[TraceEvent] = []
    previous_t = -1.0
    for line_number, raw in lines[1:]:
        try:
            record = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TraceFormatError(
                f"{source}: line {line_number}: invalid JSON: {exc.msg}"
            ) from exc
        if not isinstance(record, dict):
            raise TraceFormatError(f"{source}: line {line_number}: expected an object")
        kind = record.get("type")
        if kind not in {"tx", "rx", "event"}:
            raise TraceFormatError(
                f"{source}: line {line_number}: unsupported event type {kind!r}"
            )
        t_ms = _number(record.get("t"), "timestamp", line_number)
        if t_ms < previous_t:
            raise TraceFormatError(
                f"{source}: line {line_number}: timestamp goes backwards"
            )
        previous_t = t_ms
        if kind == "event":
            name = record.get("name")
            if not isinstance(name, str) or not name:
                raise TraceFormatError(
                    f"{source}: line {line_number}: event needs a name"
                )
            events.append(TraceEvent(type=kind, t_ms=t_ms, name=name))
            continue
        data = record.get("data")
        if not isinstance(data, str) or not data:
            raise TraceFormatError(
                f"{source}: line {line_number}: {kind} needs data text"
            )
        events.append(TraceEvent(type=kind, t_ms=t_ms, data=data))

    initial_rx: list[TraceSegment] = []
    exchanges: list[TraceExchange] = []
    current: TraceExchange | None = None
    for event in events:
        if event.type == "event":
            continue
        if event.type == "tx":
            current = TraceExchange(
                tx=event.data,
                command=normalize_command(event.data),
                tx_t_ms=event.t_ms,
            )
            exchanges.append(current)
        elif current is None:
            initial_rx.append(
                TraceSegment(
                    delay_ms=event.t_ms,
                    data=event.data.encode("utf-8"),
                )
            )
        else:
            current.segments.append(
                TraceSegment(
                    delay_ms=max(0.0, event.t_ms - current.tx_t_ms),
                    data=event.data.encode("utf-8"),
                )
            )

    return SerialTrace(
        header=header,
        events=events,
        initial_rx=initial_rx,
        exchanges=exchanges,
    )


def load_trace(path: str | Path) -> SerialTrace:
    """Read and parse a trace file from disk."""
    trace_path = Path(path)
    try:
        text = trace_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TraceFormatError(f"{trace_path}: could not read trace: {exc}") from exc
    return parse_trace_lines(text, source=str(trace_path))


class TraceSerial(FakeSerial):
    """Replay a recorded serial session through the pyserial surface.

    Host writes are matched in order against the recorded commands after
    stripping line numbers and checksums. A mismatch is recorded in
    :attr:`mismatches`; :meth:`assert_complete` turns any mismatch or unplayed
    exchange into a readable test failure.
    """

    def __init__(self, trace: SerialTrace | str | Path):
        super().__init__()
        self.trace = load_trace(trace) if isinstance(trace, (str, Path)) else trace
        self.header = self.trace.header
        self.port = self.header.get("port", "TRACE")
        self.baudrate = int(self.header.get("baudrate", 115200))
        self.commands: list[str] = []
        self.mismatches: list[str] = []
        self._cursor = 0
        self._buffer = bytearray()
        self._read_lock = threading.Lock()
        if self.trace.initial_rx:
            self._incoming.put(b"".join(seg.data for seg in self.trace.initial_rx))

    @property
    def remaining_commands(self) -> list[str]:
        return [exchange.command for exchange in self.trace.exchanges[self._cursor :]]

    def _serve(self, command: str) -> None:
        exchanges = self.trace.exchanges
        if self._cursor < len(exchanges):
            expected = exchanges[self._cursor]
            if command == expected.command:
                self._cursor += 1
                self._queue_exchange(expected)
                return
            for index in range(self._cursor + 1, len(exchanges)):
                candidate = exchanges[index]
                if candidate.command == command:
                    skipped = [
                        exchange.command for exchange in exchanges[self._cursor : index]
                    ]
                    self.mismatches.append(
                        f"expected {expected.command!r} at exchange "
                        f"#{self._cursor}, got {command!r}; skipped {skipped!r}"
                    )
                    self._cursor = index + 1
                    self._queue_exchange(candidate)
                    return
        if self._cursor < len(exchanges):
            expected = exchanges[self._cursor]
            self.mismatches.append(
                f"unexpected command {command!r}; expected {expected.command!r} "
                f"at exchange #{self._cursor}"
            )
        else:
            self.mismatches.append(f"unexpected command {command!r} after trace end")
        # Keep a caller such as MachineCom moving so the test reaches its
        # assertion instead of waiting for a communication timeout.
        self.feed(b"ok\n")

    def _queue_exchange(self, exchange: TraceExchange) -> None:
        for segment in exchange.segments:
            self.feed(segment.data)

    def write(self, data):
        if isinstance(data, str):
            raw = data.encode("utf-8")
        else:
            raw = bytes(data)
        self.written.append(raw)
        if self.on_write is not None:
            self.on_write(self, raw)

        text = raw.decode("utf-8", errors="replace")
        for raw_line in text.splitlines():
            if not raw_line.strip():
                continue
            command = normalize_command(raw_line)
            self.commands.append(command)
            self._serve(command)
        return len(raw)

    def readline(self) -> bytes:
        if not self.is_open:
            return b""
        timeout = self.timeout
        if timeout is None or timeout > 0.05:
            timeout = 0.05
        elif timeout < 0:
            timeout = 0.0

        with self._read_lock:
            while True:
                if b"\n" in self._buffer:
                    line, _, rest = bytes(self._buffer).partition(b"\n")
                    self._buffer = bytearray(rest)
                    return line + b"\n"
                try:
                    chunk = self._incoming.get(timeout=timeout)
                except queue.Empty:
                    if self._buffer:
                        line = bytes(self._buffer)
                        self._buffer.clear()
                        return line
                    return b""
                self._buffer.extend(chunk)

    def read(self, size: int = 1) -> bytes:
        with self._read_lock:
            while len(self._buffer) < size:
                try:
                    self._buffer.extend(self._incoming.get_nowait())
                except queue.Empty:
                    break
            data = bytes(self._buffer[:size])
            del self._buffer[:size]
            return data

    @property
    def in_waiting(self) -> int:
        return len(self._buffer) + self._incoming.qsize()

    def reset_input_buffer(self) -> None:
        super().reset_input_buffer()
        with self._read_lock:
            self._buffer.clear()

    def assert_complete(self) -> None:
        """Fail when the replay diverged from the recorded host command stream."""
        problems = list(self.mismatches)
        if self._cursor < len(self.trace.exchanges):
            remaining = self.remaining_commands
            problems.append(
                f"{len(remaining)} recorded exchange(s) not replayed: {remaining!r}"
            )
        if problems:
            raise AssertionError(
                "recorded trace replay diverged:\n  " + "\n  ".join(problems)
            )
