#!/usr/bin/env python3
"""Development-only loopback serial proxy with deterministic fault injection.

WARNING: this is a bench-development tool, not part of DecaPrint's runtime,
web UI or plugin API. It relays between a local virtual serial port (the port
DecaPrint opens) and an upstream printer port, records the
``decaprint-serial-trace`` JSON Lines format and can apply a seeded fault
script. Bind it only to local virtual ports or loopback URLs.

Virtual-port setups
-------------------
POSIX (Linux/macOS) PTY pair::

    socat -d -d pty,raw,echo=0 pty,raw,echo=0
    python tools/dev/serial_proxy.py --listen /dev/pts/5 --upstream /dev/ttyUSB0

Windows virtual COM pair (install com0com first)::

    python tools/dev/serial_proxy.py --listen COM11 --upstream COM4

The address may also be a pyserial local URL such as ``loop://`` or a loopback
``socket://127.0.0.1:PORT`` / ``rfc2217://localhost:PORT`` URL. Non-loopback
network URLs and non-local schemes are rejected.

Fault script format (version 1 JSON object)::

    {
      "version": 1,
      "seed": 1234,
      "description": "optional notes",
      "rules": [
        {
          "name": "slow ok",
          "direction": "rx",
          "match": "^ok",
          "action": "delay",
          "ms": 250,
          "count": 1,
          "seed": 7
        }
      ]
    }

``direction`` is ``tx`` (host to printer) or ``rx`` (printer to host); ``match``
is a Python regex searched against each chunk (with ``re.MULTILINE``); ``count``
is how many times the rule may fire (default 1); ``seed`` overrides the script
seed for that rule's random choices. Actions:

* ``delay`` (``ms``) - hold the matching chunk for ``ms`` milliseconds.
* ``drop`` - do not forward the matching chunk.
* ``corrupt`` - deterministically flip one non-line-ending byte.
* ``duplicate`` - forward the matching chunk one extra time.
* ``truncate`` (``keep``, optional) - keep the first ``keep`` bytes, or remove
  the last byte when ``keep`` is omitted.
* ``pause`` (``ms``) - pause all forwarding for ``ms`` milliseconds; matching
  and pending chunks resume afterwards.
* ``disconnect`` (``reopen_ms``, optional default 0) - close both ports, drop
  pending traffic and reopen them after ``reopen_ms`` milliseconds.
* ``reset`` (``hold_ms``, optional default 50) - assert DTR/RTS on the upstream
  port when it supports them and release after ``hold_ms`` milliseconds.

The trace uses the same version 1 format as ``tests/_fakes/serial_trace.py`` and
``tests/_fixtures/serial/``. It records traffic after fault transforms at the
moment it is forwarded, plus ``event`` records for faults, connect, disconnect
and reconnect.
"""

from __future__ import annotations

import argparse
import contextlib
import ipaddress
import json
import math
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

TRACE_FORMAT = "decaprint-serial-trace"
TRACE_VERSION = 1
FAULT_SCRIPT_VERSION = 1
DIRECTIONS = ("tx", "rx")
ACTIONS = (
    "delay",
    "drop",
    "corrupt",
    "duplicate",
    "truncate",
    "pause",
    "disconnect",
    "reset",
)
_RULE_KEYS = frozenset(
    {
        "name",
        "direction",
        "match",
        "action",
        "count",
        "seed",
        "ms",
        "reopen_ms",
        "keep",
        "hold_ms",
    }
)
_PARAM_KEYS = ("ms", "reopen_ms", "keep", "hold_ms")
_TOP_LEVEL_KEYS = frozenset({"version", "seed", "rules", "description"})
_ACTION_PARAMS = {
    "delay": frozenset({"ms"}),
    "drop": frozenset(),
    "corrupt": frozenset(),
    "duplicate": frozenset(),
    "truncate": frozenset({"keep"}),
    "pause": frozenset({"ms"}),
    "disconnect": frozenset({"reopen_ms"}),
    "reset": frozenset({"hold_ms"}),
}
_LOOPBACK_URL_SCHEMES = frozenset({"socket", "rfc2217"})
_DEFAULT_HOLD_MS = 50.0

DEV_WARNING = (
    "WARNING: serial_proxy.py is a development-only bench tool. Use it only "
    "with local virtual serial ports or loopback URLs; it is not exposed in "
    "the DecaPrint web UI or plugin API."
)


class FaultScriptError(ValueError):
    """Raised when a fault script is not valid JSON or violates the schema."""


class PortAddressError(ValueError):
    """Raised when a configured port address is not local or loopback only."""


class ProxyError(RuntimeError):
    """Raised for proxy runtime and setup errors."""


@dataclass(frozen=True)
class FaultRule:
    pattern: re.Pattern[str] = field(repr=False, compare=False)
    name: str
    direction: str
    match: str
    action: str
    count: int = 1
    seed: int | None = None
    ms: float = 0.0
    reopen_ms: float = 0.0
    keep: int | None = None
    hold_ms: float = _DEFAULT_HOLD_MS


@dataclass(frozen=True)
class FaultScript:
    version: int
    seed: int
    rules: tuple[FaultRule, ...]
    description: str = ""


@dataclass(frozen=True)
class FaultEffect:
    rule: str
    direction: str
    action: str


@dataclass(frozen=True)
class FaultOutcome:
    chunks: tuple[bytes, ...]
    effects: tuple[FaultEffect, ...]
    delay_ms: float = 0.0
    pause_ms: float = 0.0
    disconnect: bool = False
    reopen_ms: float = 0.0
    reset: bool = False
    hold_ms: float = 0.0


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FaultScriptError(f"{what} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise FaultScriptError(f"{what} must be a finite number >= 0")
    return number


def _parse_rule(raw: object, index: int, source: str) -> FaultRule:
    context = f"{source}: rule {index + 1}"
    if not isinstance(raw, dict):
        raise FaultScriptError(f"{context}: must be an object")
    unknown = sorted(set(raw) - _RULE_KEYS)
    if unknown:
        raise FaultScriptError(f"{context}: unknown field(s): {', '.join(unknown)}")

    name = raw.get("name")
    if name is None:
        name = f"rule-{index + 1}"
    elif not isinstance(name, str) or not name:
        raise FaultScriptError(f"{context}: name must be a non-empty string")
    context = f"{source}: rule {index + 1} ({name})"

    direction = raw.get("direction")
    if direction not in DIRECTIONS:
        raise FaultScriptError(f"{context}: direction must be 'tx' or 'rx'")

    match = raw.get("match")
    if not isinstance(match, str) or not match:
        raise FaultScriptError(f"{context}: match must be a non-empty regex string")
    try:
        pattern = re.compile(match, re.MULTILINE)
    except re.error as exc:
        raise FaultScriptError(f"{context}: invalid match regex: {exc}") from exc

    action = raw.get("action")
    if action not in ACTIONS:
        raise FaultScriptError(f"{context}: action must be one of {', '.join(ACTIONS)}")

    count = raw.get("count", 1)
    if not _is_int(count) or count < 1:
        raise FaultScriptError(f"{context}: count must be a positive integer")

    seed = raw.get("seed")
    if seed is not None and (not _is_int(seed) or seed < 0):
        raise FaultScriptError(f"{context}: seed must be a non-negative integer")

    for key in _PARAM_KEYS:
        if key in raw and key not in _ACTION_PARAMS[action]:
            raise FaultScriptError(
                f"{context}: action {action!r} does not accept {key!r}"
            )

    ms = 0.0
    reopen_ms = 0.0
    keep: int | None = None
    hold_ms = _DEFAULT_HOLD_MS
    if action in {"delay", "pause"}:
        if "ms" not in raw:
            raise FaultScriptError(f"{context}: action {action!r} requires 'ms'")
        ms = _validate_number(raw["ms"], f"{context}: ms")
    elif action == "truncate" and "keep" in raw:
        keep_value = raw["keep"]
        if not _is_int(keep_value) or keep_value < 0:
            raise FaultScriptError(f"{context}: keep must be a non-negative integer")
        keep = keep_value
    elif action == "disconnect" and "reopen_ms" in raw:
        reopen_ms = _validate_number(raw["reopen_ms"], f"{context}: reopen_ms")
    elif action == "reset" and "hold_ms" in raw:
        hold_ms = _validate_number(raw["hold_ms"], f"{context}: hold_ms")

    return FaultRule(
        pattern=pattern,
        name=name,
        direction=direction,
        match=match,
        action=action,
        count=count,
        seed=seed,
        ms=ms,
        reopen_ms=reopen_ms,
        keep=keep,
        hold_ms=hold_ms,
    )


def parse_fault_script(data: object, source: str = "<faults>") -> FaultScript:
    """Validate a decoded fault script object."""
    if not isinstance(data, dict):
        raise FaultScriptError(f"{source}: fault script must be a JSON object")
    unknown = sorted(set(data) - _TOP_LEVEL_KEYS)
    if unknown:
        raise FaultScriptError(
            f"{source}: unknown top-level field(s): {', '.join(unknown)}"
        )
    version = data.get("version")
    if not _is_int(version) or version != FAULT_SCRIPT_VERSION:
        raise FaultScriptError(
            f"{source}: unsupported fault script version {version!r}; "
            f"expected {FAULT_SCRIPT_VERSION}"
        )
    seed = data.get("seed", 0)
    if not _is_int(seed) or seed < 0:
        raise FaultScriptError(f"{source}: seed must be a non-negative integer")
    description = data.get("description", "")
    if not isinstance(description, str):
        raise FaultScriptError(f"{source}: description must be a string")
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list):
        raise FaultScriptError(f"{source}: rules must be a list")
    rules = tuple(
        _parse_rule(item, index, source) for index, item in enumerate(raw_rules)
    )
    return FaultScript(
        version=version,
        seed=seed,
        rules=rules,
        description=description,
    )


def parse_fault_script_text(text: str, source: str = "<faults>") -> FaultScript:
    """Parse and validate fault script JSON text."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FaultScriptError(
            f"{source}: invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from exc
    return parse_fault_script(data, source=source)


def load_fault_script(path: str | Path) -> FaultScript:
    """Load and validate a fault script JSON file."""
    script_path = Path(path)
    try:
        text = script_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FaultScriptError(
            f"{script_path}: could not read fault script: {exc}"
        ) from exc
    return parse_fault_script_text(text, source=str(script_path))


def corrupt_byte(data: bytes, rng: random.Random) -> bytes:
    """Deterministically change one non-line-ending byte using ``rng``."""
    if not data:
        return data
    candidates = [index for index, value in enumerate(data) if value not in (0x0A, 0x0D)]
    if not candidates:
        candidates = list(range(len(data)))
    index = rng.choice(candidates)
    original = data[index]
    replacement = original ^ 0x01
    if replacement in (0x0A, 0x0D):
        replacement = original ^ 0x02
    result = bytearray(data)
    result[index] = replacement
    return bytes(result)


def truncate_chunk(data: bytes, keep: int | None) -> bytes:
    """Truncate a chunk to ``keep`` bytes, or drop its last byte by default."""
    if keep is not None:
        return data[:keep]
    if not data:
        return b""
    return data[:-1]


class FaultEngine:
    """Apply parsed fault rules in order to traffic chunks."""

    def __init__(self, script: FaultScript):
        self.script = script
        self._remaining = [rule.count for rule in script.rules]
        self._rngs = [
            random.Random(rule.seed if rule.seed is not None else script.seed + index)
            for index, rule in enumerate(script.rules)
        ]

    def apply(self, direction: str, data: bytes) -> FaultOutcome:
        if direction not in DIRECTIONS:
            raise ValueError(f"unknown traffic direction {direction!r}")
        if not data:
            return FaultOutcome(chunks=(), effects=())

        current = data
        copies = 1
        dropped = False
        effects: list[FaultEffect] = []
        delay_ms = 0.0
        pause_ms = 0.0
        disconnect = False
        reopen_ms = 0.0
        reset = False
        hold_ms = 0.0

        for index, rule in enumerate(self.script.rules):
            if not current:
                break
            if self._remaining[index] <= 0 or rule.direction != direction:
                continue
            text = current.decode("utf-8", errors="replace")
            if rule.pattern.search(text) is None:
                continue
            self._remaining[index] -= 1
            effects.append(FaultEffect(rule.name, direction, rule.action))
            if rule.action == "drop":
                dropped = True
            elif rule.action == "corrupt":
                current = corrupt_byte(current, self._rngs[index])
            elif rule.action == "duplicate":
                copies += 1
            elif rule.action == "truncate":
                current = truncate_chunk(current, rule.keep)
            elif rule.action == "delay":
                delay_ms += rule.ms
            elif rule.action == "pause":
                pause_ms += rule.ms
            elif rule.action == "disconnect":
                disconnect = True
                reopen_ms = max(reopen_ms, rule.reopen_ms)
            elif rule.action == "reset":
                reset = True
                hold_ms = max(hold_ms, rule.hold_ms)

        if dropped or disconnect or not current:
            chunks: tuple[bytes, ...] = ()
        else:
            chunks = tuple(current for _ in range(copies))
        return FaultOutcome(
            chunks=chunks,
            effects=tuple(effects),
            delay_ms=delay_ms,
            pause_ms=pause_ms,
            disconnect=disconnect,
            reopen_ms=reopen_ms,
            reset=reset,
            hold_ms=hold_ms,
        )


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    lowered = host.lower()
    if lowered == "localhost":
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def validate_port_address(address: str, *, role: str = "port") -> str:
    """Accept a local serial device, loop:// or a loopback pyserial URL."""
    if not isinstance(address, str) or not address.strip():
        raise PortAddressError(f"{role} address must be a non-empty string")
    cleaned = address.strip()
    if "://" not in cleaned:
        return cleaned

    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme == "loop":
        return cleaned
    if scheme not in _LOOPBACK_URL_SCHEMES:
        raise PortAddressError(
            f"{role} URL scheme {scheme!r} is not allowed; use a local serial "
            "device, loop:// or a loopback socket:// or rfc2217:// URL"
        )
    if not _is_loopback_host(parts.hostname):
        raise PortAddressError(
            f"{role} URL {cleaned!r} must point at a loopback host "
            "(localhost, 127.0.0.0/8 or ::1)"
        )
    try:
        port = parts.port
    except ValueError as exc:
        raise PortAddressError(
            f"{role} URL {cleaned!r} has an invalid port: {exc}"
        ) from exc
    if port is None or not 1 <= port <= 65535:
        raise PortAddressError(
            f"{role} URL {cleaned!r} needs an explicit port between 1 and 65535"
        )
    return cleaned


def default_host_os() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return sys.platform or "unknown"


def build_header(
    *,
    captured: str | None = None,
    firmware_family: str = "unknown",
    firmware_version: str = "unknown",
    printer: str = "unknown",
    transport: str = "serial",
    host_os: str | None = None,
    source: str = "serial_proxy",
    sanitized: bool = False,
    notes: str = "",
    port: str | None = None,
    baudrate: int | None = None,
) -> dict:
    """Build a trace header accepted by ``tests/_fakes/serial_trace.py``."""
    header: dict = {
        "type": "header",
        "format": TRACE_FORMAT,
        "version": TRACE_VERSION,
        "captured": captured or date.today().isoformat(),
        "firmware_family": firmware_family or "unknown",
        "firmware_version": firmware_version or "unknown",
        "printer": printer or "unknown",
        "transport": transport or "serial",
        "host_os": host_os or default_host_os(),
        "source": source,
        "sanitized": bool(sanitized),
    }
    if notes:
        header["notes"] = notes
    if port is not None:
        header["port"] = port
    if baudrate is not None:
        header["baudrate"] = baudrate
    return header


class Clock(Protocol):
    def now_ms(self) -> float: ...

    def sleep(self, ms: float) -> None: ...


class RealClock:
    """Monotonic millisecond clock backed by :mod:`time`."""

    def now_ms(self) -> float:
        return time.monotonic() * 1000.0

    def sleep(self, ms: float) -> None:
        if ms > 0:
            time.sleep(ms / 1000.0)


class TraceRecorder:
    """Collect trace records using an injectable clock."""

    def __init__(self, header: dict, clock: Clock):
        self.header = dict(header)
        self._clock = clock
        self._start_ms: float | None = None
        self._last_t_ms = 0.0
        self.records: list[dict] = []

    def start(self) -> None:
        if self._start_ms is None:
            self._start_ms = self._clock.now_ms()
            self._last_t_ms = 0.0

    def _timestamp_ms(self) -> float:
        self.start()
        assert self._start_ms is not None
        elapsed = max(0.0, self._clock.now_ms() - self._start_ms)
        elapsed = round(elapsed, 3)
        if elapsed < self._last_t_ms:
            elapsed = self._last_t_ms
        self._last_t_ms = elapsed
        return elapsed

    def event(self, name: str) -> None:
        self.records.append({"type": "event", "t": self._timestamp_ms(), "name": name})

    def _traffic(self, kind: str, data: bytes) -> None:
        text = data.decode("utf-8", errors="replace")
        if not text:
            return
        self.records.append({"type": kind, "t": self._timestamp_ms(), "data": text})

    def tx(self, data: bytes) -> None:
        self._traffic("tx", data)

    def rx(self, data: bytes) -> None:
        self._traffic("rx", data)

    def save(self, path: str | Path) -> Path:
        trace_path = Path(path)
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        records = [self.header, *self.records]
        trace_path.write_text(
            "\n".join(json.dumps(record, ensure_ascii=False) for record in records)
            + "\n",
            encoding="utf-8",
        )
        return trace_path


def open_serial_port(address: str, baudrate: int):
    """Open a pyserial device or URL with non-blocking reads."""
    try:
        import serial
    except ImportError as exc:
        raise ProxyError("pyserial is required to run the serial proxy") from exc
    if "://" in address:
        return serial.serial_for_url(address, baudrate=baudrate, timeout=0)
    return serial.Serial(address, baudrate=baudrate, timeout=0)


def _safe_close(port: object | None) -> None:
    if port is None:
        return
    with contextlib.suppress(Exception):
        port.close()


def _port_is_open(port: object | None) -> bool:
    if port is None:
        return False
    is_open = getattr(port, "is_open", True)
    if callable(is_open):
        is_open = is_open()
    return bool(is_open)


def _read_chunk(port: object | None) -> bytes | None:
    if not _port_is_open(port):
        return None
    assert port is not None
    waiting = int(getattr(port, "in_waiting", 0) or 0)
    if waiting <= 0:
        return None
    data = port.read(waiting)
    if not data:
        return None
    if isinstance(data, str):
        return data.encode("utf-8")
    return bytes(data)


@dataclass
class _PendingChunk:
    due_ms: float
    direction: str
    data: bytes


class SerialProxy:
    """Deterministic relay between a local virtual port and an upstream port."""

    def __init__(
        self,
        *,
        listen: str,
        upstream: str,
        baudrate: int = 115200,
        faults: FaultScript | None = None,
        header: dict | None = None,
        clock: Clock | None = None,
        port_factory=None,
        poll_interval_ms: float = 10.0,
    ):
        self.listen = listen
        self.upstream = upstream
        self.baudrate = baudrate
        self.faults = FaultEngine(faults) if faults is not None else None
        self.clock = clock or RealClock()
        self.port_factory = port_factory or open_serial_port
        self.poll_interval_ms = poll_interval_ms
        self.header = header or build_header(port=listen, baudrate=baudrate)
        self.recorder = TraceRecorder(self.header, self.clock)
        self.listen_port = None
        self.upstream_port = None
        self._pending: list[_PendingChunk] = []
        self._paused_until_ms = float("-inf")
        self._reopen_due_ms: float | None = None
        self._reset_release_ms: float | None = None
        self._reset_port = None
        self._session_open = False

    def open(self) -> None:
        if self.listen_port is not None or self.upstream_port is not None:
            raise ProxyError("serial proxy is already open")
        self.recorder.start()
        listen_port = self.port_factory(self.listen, self.baudrate)
        try:
            upstream_port = self.port_factory(self.upstream, self.baudrate)
        except Exception:
            _safe_close(listen_port)
            raise
        self.listen_port = listen_port
        self.upstream_port = upstream_port
        self._session_open = True
        self.recorder.event("connect")

    def _close_ports(self) -> None:
        listen_port = self.listen_port
        upstream_port = self.upstream_port
        self.listen_port = None
        self.upstream_port = None
        _safe_close(listen_port)
        _safe_close(upstream_port)

    def close(self) -> None:
        if self._session_open:
            self.recorder.event("disconnect")
            self._session_open = False
        self._close_ports()
        self._pending.clear()
        self._reopen_due_ms = None
        self._reset_release_ms = None
        self._reset_port = None

    def pump(self) -> None:
        now = self.clock.now_ms()
        self._process_reopen(now)
        self._process_reset_release(now)
        if now >= self._paused_until_ms:
            self._drain("tx")
        if self.clock.now_ms() >= self._paused_until_ms:
            self._drain("rx")
        self._flush_pending(self.clock.now_ms())

    def run(self, iterations: int | None = None) -> None:
        if iterations is not None and iterations <= 0:
            return
        count = 0
        while iterations is None or count < iterations:
            self.pump()
            count += 1
            if iterations is not None and count >= iterations:
                break
            open_ports = _port_is_open(self.listen_port) or _port_is_open(
                self.upstream_port
            )
            if not open_ports and self._reopen_due_ms is None:
                break
            self.clock.sleep(self.poll_interval_ms)

    def _drain(self, direction: str) -> None:
        port = self.listen_port if direction == "tx" else self.upstream_port
        while _port_is_open(port) and self.clock.now_ms() >= self._paused_until_ms:
            data = _read_chunk(port)
            if data is None:
                break
            self._handle_chunk(direction, data)

    def _handle_chunk(self, direction: str, data: bytes) -> None:
        if not data:
            return
        if self.faults is not None:
            outcome = self.faults.apply(direction, data)
        else:
            outcome = FaultOutcome(chunks=(data,), effects=())
        now = self.clock.now_ms()
        for effect in outcome.effects:
            self.recorder.event(f"fault:{effect.action}:{effect.direction}:{effect.rule}")
        if outcome.pause_ms > 0:
            self._paused_until_ms = max(self._paused_until_ms, now + outcome.pause_ms)
            for pending in self._pending:
                pending.due_ms = max(pending.due_ms, self._paused_until_ms)
        if outcome.disconnect:
            self._trigger_disconnect(now, outcome.reopen_ms)
            return
        if outcome.reset:
            self._trigger_reset(now, outcome.hold_ms)
        due_ms = max(now + outcome.delay_ms, self._paused_until_ms)
        for chunk in outcome.chunks:
            self._pending.append(_PendingChunk(due_ms, direction, chunk))

    def _flush_pending(self, now: float) -> None:
        remaining: list[_PendingChunk] = []
        for pending in self._pending:
            if pending.due_ms <= now:
                self._deliver(pending)
            else:
                remaining.append(pending)
        self._pending = remaining

    def _deliver(self, pending: _PendingChunk) -> None:
        port = self.upstream_port if pending.direction == "tx" else self.listen_port
        if not _port_is_open(port):
            self.recorder.event(f"fault:undeliverable:{pending.direction}")
            return
        try:
            port.write(pending.data)
        except Exception:
            self.recorder.event(f"fault:write_error:{pending.direction}")
            return
        if pending.direction == "tx":
            self.recorder.tx(pending.data)
        else:
            self.recorder.rx(pending.data)

    def _trigger_disconnect(self, now: float, reopen_ms: float) -> None:
        self._close_ports()
        self._pending.clear()
        self._paused_until_ms = float("-inf")
        self._reset_release_ms = None
        self._reset_port = None
        self.recorder.event("disconnect")
        self._reopen_due_ms = now + max(0.0, reopen_ms)

    def _process_reopen(self, now: float) -> None:
        if self._reopen_due_ms is None or now < self._reopen_due_ms:
            return
        self._reopen_due_ms = None
        try:
            listen_port = self.port_factory(self.listen, self.baudrate)
            try:
                upstream_port = self.port_factory(self.upstream, self.baudrate)
            except Exception:
                _safe_close(listen_port)
                raise
        except Exception:
            self.recorder.event("reopen_failed")
            return
        self.listen_port = listen_port
        self.upstream_port = upstream_port
        self.recorder.event("reconnect")

    def _trigger_reset(self, now: float, hold_ms: float) -> None:
        port = self.upstream_port
        if not _port_is_open(port):
            return
        assert port is not None
        supported = False
        for line in ("dtr", "rts"):
            if hasattr(port, line):
                try:
                    setattr(port, line, False)
                    supported = True
                except Exception:
                    pass
        if not supported:
            self.recorder.event("reset_unsupported")
            return
        self.recorder.event("reset")
        self._reset_port = port
        self._reset_release_ms = now + max(0.0, hold_ms)

    def _process_reset_release(self, now: float) -> None:
        if self._reset_release_ms is None or now < self._reset_release_ms:
            return
        port = self._reset_port
        self._reset_release_ms = None
        self._reset_port = None
        if port is None or not _port_is_open(port):
            return
        for line in ("dtr", "rts"):
            if hasattr(port, line):
                try:
                    setattr(port, line, True)
                except Exception:
                    pass
        self.recorder.event("reset_released")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="serial_proxy.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--listen",
        required=True,
        help="local virtual serial port that DecaPrint opens",
    )
    parser.add_argument(
        "--upstream",
        required=True,
        help="real printer serial port (or loopback URL)",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=115200,
        help="serial baud rate (default: 115200)",
    )
    parser.add_argument(
        "--faults",
        type=Path,
        metavar="SCRIPT",
        help="fault script JSON file",
    )
    parser.add_argument(
        "--trace",
        type=Path,
        metavar="OUTPUT",
        help="write the recorded trace JSONL to OUTPUT",
    )
    parser.add_argument("--firmware-family", default="unknown")
    parser.add_argument("--firmware-version", default="unknown")
    parser.add_argument("--printer", default="unknown")
    parser.add_argument(
        "--host-os",
        default=None,
        help="host OS label for the trace (default: detected)",
    )
    parser.add_argument(
        "--captured",
        default=None,
        help="capture date YYYY-MM-DD (default: today)",
    )
    parser.add_argument("--notes", default="")
    parser.add_argument(
        "--sanitized",
        action="store_true",
        help="confirm the trace was reviewed and contains no private data",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    port_factory=None,
    iterations: int | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    print(DEV_WARNING, file=sys.stderr)
    try:
        listen = validate_port_address(args.listen, role="listen")
        upstream = validate_port_address(args.upstream, role="upstream")
        if listen == upstream:
            raise PortAddressError("listen and upstream addresses must differ")
        if args.baudrate <= 0:
            raise ValueError("baudrate must be a positive integer")
        captured = args.captured
        if captured is not None:
            try:
                captured = date.fromisoformat(captured).isoformat()
            except ValueError as exc:
                raise ValueError(
                    f"captured must be YYYY-MM-DD, got {args.captured!r}"
                ) from exc
        faults = load_fault_script(args.faults) if args.faults else None
    except (PortAddressError, FaultScriptError, ValueError) as exc:
        parser.error(str(exc))

    header = build_header(
        captured=captured,
        firmware_family=args.firmware_family,
        firmware_version=args.firmware_version,
        printer=args.printer,
        host_os=args.host_os,
        sanitized=args.sanitized,
        notes=args.notes,
        port=listen,
        baudrate=args.baudrate,
    )
    proxy = SerialProxy(
        listen=listen,
        upstream=upstream,
        baudrate=args.baudrate,
        faults=faults,
        header=header,
        port_factory=port_factory,
    )
    try:
        proxy.open()
        proxy.run(iterations=iterations)
    except KeyboardInterrupt:
        pass
    except (OSError, ProxyError) as exc:
        parser.error(str(exc))
    finally:
        proxy.close()
        if args.trace is not None:
            proxy.recorder.save(args.trace)
            print(f"Wrote trace to {args.trace}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
