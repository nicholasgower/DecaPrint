"""Tests for the development-only serial proxy and fault injection tool."""

from __future__ import annotations

import importlib.util
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest
from _fakes.serial_trace import TraceSerial, load_trace

_SCRIPT = Path(__file__).resolve().parents[3] / "tools" / "dev" / "serial_proxy.py"
LISTEN = "/dev/fake-local"
UPSTREAM = "/dev/fake-printer"


def _load_module():
    spec = importlib.util.spec_from_file_location("serial_proxy_dev", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolves annotations through sys.modules; without registering
    # the module, Python 3.11-3.14 fail while Python 3.15 happens to pass.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def proxy_tool():
    return _load_module()


class FakeClock:
    def __init__(self, start_ms: float = 1000.0):
        self.now = start_ms
        self.sleeps: list[float] = []

    def now_ms(self) -> float:
        return self.now

    def sleep(self, ms: float) -> None:
        self.sleeps.append(ms)
        self.now += ms

    def advance(self, ms: float) -> None:
        self.now += ms


class FakePort:
    def __init__(self, address: str, baudrate: int, *, supports_reset: bool = False):
        self.address = address
        self.baudrate = baudrate
        self.is_open = True
        self.timeout = 0
        self.fail_write = False
        self.close_count = 0
        self.written: list[bytes] = []
        self._incoming: list[bytes] = []
        if supports_reset:
            self.dtr = True
            self.rts = True

    def feed(self, data: str | bytes) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        self._incoming.append(bytes(data))

    @property
    def in_waiting(self) -> int:
        if not self.is_open:
            return 0
        return sum(len(chunk) for chunk in self._incoming)

    def read(self, size: int = 1) -> bytes:
        if not self.is_open:
            return b""
        output = bytearray()
        while self._incoming and len(output) < size:
            chunk = self._incoming[0]
            take = min(size - len(output), len(chunk))
            output.extend(chunk[:take])
            if take == len(chunk):
                self._incoming.pop(0)
            else:
                self._incoming[0] = chunk[take:]
        return bytes(output)

    def write(self, data) -> int:
        if not self.is_open:
            raise OSError("port is closed")
        if self.fail_write:
            raise OSError("simulated write failure")
        raw = bytes(data)
        self.written.append(raw)
        return len(raw)

    def close(self) -> None:
        if self.is_open:
            self.is_open = False
            self.close_count += 1


class FakePortFactory:
    def __init__(self, *, supports_reset: bool = False):
        self.supports_reset = supports_reset
        self.calls: list[tuple[str, int]] = []
        self.ports: dict[str, list[FakePort]] = {}
        self.fail_calls: set[int] = set()

    def __call__(self, address: str, baudrate: int) -> FakePort:
        self.calls.append((address, baudrate))
        if len(self.calls) in self.fail_calls:
            raise OSError(f"cannot open {address}")
        port = FakePort(address, baudrate, supports_reset=self.supports_reset)
        self.ports.setdefault(address, []).append(port)
        return port

    def latest(self, address: str) -> FakePort:
        return self.ports[address][-1]


class PreloadedFactory(FakePortFactory):
    def __init__(self, preload: dict[str, list[bytes]], **kwargs):
        super().__init__(**kwargs)
        self.preload = preload

    def __call__(self, address: str, baudrate: int) -> FakePort:
        port = super().__call__(address, baudrate)
        for data in self.preload.get(address, []):
            port.feed(data)
        return port


def _make_proxy(proxy_tool, *, rules=None, seed=0, supports_reset=False, factory=None):
    clock = FakeClock(1000.0)
    if factory is None:
        factory = FakePortFactory(supports_reset=supports_reset)
    script = None
    if rules is not None:
        script = proxy_tool.parse_fault_script(
            {"version": 1, "seed": seed, "rules": rules}
        )
    header = proxy_tool.build_header(
        captured="2026-01-02",
        firmware_family="Klipper",
        firmware_version="v0.14.0",
        printer="Bench",
        host_os="linux",
        port=LISTEN,
        baudrate=115200,
    )
    proxy = proxy_tool.SerialProxy(
        listen=LISTEN,
        upstream=UPSTREAM,
        baudrate=115200,
        faults=script,
        header=header,
        clock=clock,
        port_factory=factory,
    )
    return proxy, clock, factory


def _sample_script_data():
    return {
        "version": 1,
        "seed": 7,
        "description": "all actions",
        "rules": [
            {
                "name": "slow ok",
                "direction": "rx",
                "match": "^ok",
                "action": "delay",
                "ms": 25,
                "count": 2,
                "seed": 3,
            },
            {"direction": "tx", "match": "M105", "action": "drop"},
            {"direction": "rx", "match": "^ok", "action": "corrupt", "seed": 9},
            {"direction": "rx", "match": "^ok", "action": "duplicate", "count": 3},
            {"direction": "tx", "match": "M105", "action": "truncate", "keep": 2},
            {"direction": "rx", "match": "^ok", "action": "truncate"},
            {"direction": "tx", "match": "G1", "action": "pause", "ms": 40},
            {
                "direction": "rx",
                "match": "^READY",
                "action": "disconnect",
                "reopen_ms": 15,
            },
            {"direction": "tx", "match": "M112", "action": "reset", "hold_ms": 5},
            {"direction": "rx", "match": "^X", "action": "disconnect"},
            {"direction": "rx", "match": "^Y", "action": "reset"},
        ],
    }


def test_parse_fault_script_accepts_all_actions_and_defaults(proxy_tool):
    script = proxy_tool.parse_fault_script(_sample_script_data(), source="f.json")

    assert script.version == 1
    assert script.seed == 7
    assert script.description == "all actions"
    assert len(script.rules) == 11
    first = script.rules[0]
    assert first.name == "slow ok"
    assert first.direction == "rx"
    assert first.action == "delay"
    assert first.count == 2
    assert first.seed == 3
    assert first.ms == 25.0
    assert first.pattern.search("ok\n") is not None
    assert first.pattern.search("M105\n") is None
    assert [rule.name for rule in script.rules[1:3]] == ["rule-2", "rule-3"]
    assert script.rules[4].keep == 2
    assert script.rules[5].keep is None
    assert script.rules[6].ms == 40.0
    assert script.rules[7].reopen_ms == 15.0
    assert script.rules[8].hold_ms == 5.0
    assert script.rules[9].reopen_ms == 0.0
    assert script.rules[10].hold_ms == 50.0
    assert script.rules[1].seed is None
    assert script.rules[1].count == 1


def test_fault_script_text_and_loader(proxy_tool, tmp_path):
    data = _sample_script_data()
    script_path = tmp_path / "faults.json"
    script_path.write_text(json.dumps(data), encoding="utf-8")

    loaded = proxy_tool.load_fault_script(script_path)
    assert loaded == proxy_tool.parse_fault_script(data)

    parsed_text = proxy_tool.parse_fault_script_text(
        json.dumps(data), source="inline.json"
    )
    assert parsed_text == loaded

    with pytest.raises(proxy_tool.FaultScriptError, match="invalid JSON"):
        proxy_tool.parse_fault_script_text("{not json", source="bad.json")

    with pytest.raises(proxy_tool.FaultScriptError, match="could not read fault script"):
        proxy_tool.load_fault_script(tmp_path / "missing.json")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "JSON object"),
        ({"rules": []}, "unsupported fault script version"),
        ({"version": 2, "rules": []}, "unsupported fault script version"),
        ({"version": True, "rules": []}, "unsupported fault script version"),
        ({"version": 1, "rules": [], "typo": 1}, "unknown top-level field"),
        ({"version": 1, "rules": [], "seed": -1}, "seed must be"),
        ({"version": 1, "rules": [], "seed": True}, "seed must be"),
        ({"version": 1, "rules": [], "seed": "1"}, "seed must be"),
        ({"version": 1, "rules": [], "description": 5}, "description"),
        ({"version": 1}, "rules must be a list"),
        ({"version": 1, "rules": "none"}, "rules must be a list"),
        ({"version": 1, "rules": ["nope"]}, "must be an object"),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "drop",
                        "extra": 1,
                    }
                ],
            },
            "unknown field",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {"name": "", "direction": "rx", "match": "ok", "action": "drop"}
                ],
            },
            "name must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {"name": 5, "direction": "rx", "match": "ok", "action": "drop"}
                ],
            },
            "name must be",
        ),
        (
            {
                "version": 1,
                "rules": [{"direction": "both", "match": "ok", "action": "drop"}],
            },
            "direction must be",
        ),
        (
            {
                "version": 1,
                "rules": [{"direction": "rx", "match": "", "action": "drop"}],
            },
            "match must be",
        ),
        (
            {
                "version": 1,
                "rules": [{"direction": "rx", "match": 5, "action": "drop"}],
            },
            "match must be",
        ),
        (
            {
                "version": 1,
                "rules": [{"direction": "rx", "match": "[", "action": "drop"}],
            },
            "invalid match regex",
        ),
        (
            {
                "version": 1,
                "rules": [{"direction": "rx", "match": "ok"}],
            },
            "action must be one of",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "explode",
                    }
                ],
            },
            "action must be one of",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "drop",
                        "count": 0,
                    }
                ],
            },
            "count must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "drop",
                        "count": True,
                    }
                ],
            },
            "count must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "drop",
                        "count": "1",
                    }
                ],
            },
            "count must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "corrupt",
                        "seed": -1,
                    }
                ],
            },
            "seed must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "corrupt",
                        "seed": True,
                    }
                ],
            },
            "seed must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                    }
                ],
            },
            "requires 'ms'",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                        "ms": -1,
                    }
                ],
            },
            "ms must be a finite number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                        "ms": "fast",
                    }
                ],
            },
            "ms must be a number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                        "ms": True,
                    }
                ],
            },
            "ms must be a number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                        "ms": float("nan"),
                    }
                ],
            },
            "ms must be a finite number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                        "ms": float("inf"),
                    }
                ],
            },
            "ms must be a finite number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "delay",
                        "ms": 5,
                        "keep": 1,
                    }
                ],
            },
            "does not accept 'keep'",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "pause",
                    }
                ],
            },
            "requires 'ms'",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "truncate",
                        "keep": -1,
                    }
                ],
            },
            "keep must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "truncate",
                        "keep": True,
                    }
                ],
            },
            "keep must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "disconnect",
                        "reopen_ms": -1,
                    }
                ],
            },
            "reopen_ms must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "disconnect",
                        "reopen_ms": "soon",
                    }
                ],
            },
            "reopen_ms must be a number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "reset",
                        "hold_ms": -2,
                    }
                ],
            },
            "hold_ms must be",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "reset",
                        "hold_ms": "long",
                    }
                ],
            },
            "hold_ms must be a number",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "drop",
                        "ms": 1,
                    }
                ],
            },
            "does not accept 'ms'",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "duplicate",
                        "reopen_ms": 1,
                    }
                ],
            },
            "does not accept 'reopen_ms'",
        ),
        (
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "corrupt",
                        "hold_ms": 1,
                    }
                ],
            },
            "does not accept 'hold_ms'",
        ),
    ],
)
def test_invalid_fault_scripts_are_rejected(proxy_tool, payload, message):
    with pytest.raises(proxy_tool.FaultScriptError, match=message):
        proxy_tool.parse_fault_script(payload, source="faults.json")


def test_fault_engine_delay_rules_and_direction_filter(proxy_tool):
    script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "delay",
                    "ms": 25,
                    "count": 1,
                }
            ],
        }
    )
    engine = proxy_tool.FaultEngine(script)

    outcome = engine.apply("rx", b"ok\n")
    assert outcome.chunks == (b"ok\n",)
    assert outcome.delay_ms == 25.0
    assert [effect.action for effect in outcome.effects] == ["delay"]
    assert outcome.effects[0].rule == "rule-1"

    second = engine.apply("rx", b"ok\n")
    assert second.chunks == (b"ok\n",)
    assert second.delay_ms == 0.0
    assert second.effects == ()

    tx = engine.apply("tx", b"ok\n")
    assert tx.chunks == (b"ok\n",)
    assert tx.delay_ms == 0.0
    assert tx.effects == ()


def test_fault_engine_drop_and_multiline_match(proxy_tool):
    script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [
                {
                    "direction": "tx",
                    "match": "^M105",
                    "action": "drop",
                    "count": 1,
                }
            ],
        }
    )
    engine = proxy_tool.FaultEngine(script)

    dropped = engine.apply("tx", b"M105\n")
    assert dropped.chunks == ()
    assert [effect.action for effect in dropped.effects] == ["drop"]

    passed = engine.apply("tx", b"M105\n")
    assert passed.chunks == (b"M105\n",)
    assert passed.effects == ()

    multiline = proxy_tool.FaultEngine(
        proxy_tool.parse_fault_script(
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "^ok",
                        "action": "drop",
                        "count": 5,
                    }
                ],
            }
        )
    )
    assert multiline.apply("rx", b"noise\nok\n").chunks == ()


def test_fault_engine_duplicate_and_truncate_composition(proxy_tool):
    script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "truncate",
                    "keep": 2,
                },
                {"direction": "rx", "match": "^ok", "action": "duplicate"},
                {"direction": "rx", "match": "^ok", "action": "duplicate"},
            ],
        }
    )
    outcome = proxy_tool.FaultEngine(script).apply("rx", b"ok\n")
    assert outcome.chunks == (b"ok", b"ok", b"ok")
    assert [effect.action for effect in outcome.effects] == [
        "truncate",
        "duplicate",
        "duplicate",
    ]

    empty_script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "truncate",
                    "keep": 0,
                },
                {"direction": "rx", "match": ".*", "action": "duplicate"},
            ],
        }
    )
    empty = proxy_tool.FaultEngine(empty_script).apply("rx", b"ok\n")
    assert empty.chunks == ()
    assert [effect.action for effect in empty.effects] == ["truncate"]


def test_truncate_chunk_helper(proxy_tool):
    assert proxy_tool.truncate_chunk(b"ok\n", None) == b"ok"
    assert proxy_tool.truncate_chunk(b"ok", None) == b"o"
    assert proxy_tool.truncate_chunk(b"", None) == b""
    assert proxy_tool.truncate_chunk(b"abc", 0) == b""
    assert proxy_tool.truncate_chunk(b"abcdef", 3) == b"abc"
    assert proxy_tool.truncate_chunk(b"abc", 10) == b"abc"


def test_corrupt_byte_helper_is_deterministic(proxy_tool):
    original = b"ok B:20\n"
    first = proxy_tool.corrupt_byte(original, random.Random(42))
    second = proxy_tool.corrupt_byte(original, random.Random(42))
    assert first == second
    assert len(first) == len(original)
    assert first != original
    assert sum(left != right for left, right in zip(first, original, strict=True)) == 1
    assert first.endswith(b"\n")
    assert proxy_tool.corrupt_byte(b"", random.Random(1)) == b""

    terminators = b"\r\n"
    changed = proxy_tool.corrupt_byte(terminators, random.Random(3))
    assert len(changed) == 2
    assert (
        sum(left != right for left, right in zip(changed, terminators, strict=True)) == 1
    )
    assert proxy_tool.corrupt_byte(b"\x0b", random.Random(0)) == b"\t"


def test_fault_engine_corrupt_is_seeded_and_reproducible(proxy_tool):
    rules = [
        {
            "direction": "rx",
            "match": "^ok",
            "action": "corrupt",
            "seed": 11,
            "count": 2,
        }
    ]
    script = proxy_tool.parse_fault_script({"version": 1, "seed": 5, "rules": rules})
    first_engine = proxy_tool.FaultEngine(script)
    second_engine = proxy_tool.FaultEngine(script)
    for _ in range(2):
        first = first_engine.apply("rx", b"ok B:20\n")
        second = second_engine.apply("rx", b"ok B:20\n")
        assert first == second
        assert first.chunks[0] != b"ok B:20\n"
        assert len(first.chunks[0]) == len(b"ok B:20\n")
    assert first_engine.apply("rx", b"ok B:20\n").chunks == (b"ok B:20\n",)

    unseeded = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "seed": 9,
            "rules": [{"direction": "rx", "match": "^ok", "action": "corrupt"}],
        }
    )
    assert proxy_tool.FaultEngine(unseeded).apply(
        "rx", b"ok\n"
    ) == proxy_tool.FaultEngine(unseeded).apply("rx", b"ok\n")

    explicit_a = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "seed": 1,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "corrupt",
                    "seed": 4,
                }
            ],
        }
    )
    explicit_b = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "seed": 99,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "corrupt",
                    "seed": 4,
                }
            ],
        }
    )
    assert proxy_tool.FaultEngine(explicit_a).apply(
        "rx", b"ok\n"
    ) == proxy_tool.FaultEngine(explicit_b).apply("rx", b"ok\n")


def test_fault_engine_combines_timing_flags(proxy_tool):
    script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "truncate",
                    "keep": 2,
                },
                {"direction": "rx", "match": "^ok", "action": "duplicate"},
                {"direction": "rx", "match": "^ok", "action": "delay", "ms": 10},
                {"direction": "rx", "match": "^ok", "action": "delay", "ms": 5},
                {"direction": "rx", "match": "^ok", "action": "pause", "ms": 30},
                {
                    "direction": "rx",
                    "match": "^ok",
                    "action": "reset",
                    "hold_ms": 20,
                },
            ],
        }
    )
    outcome = proxy_tool.FaultEngine(script).apply("rx", b"ok\n")
    assert outcome.chunks == (b"ok", b"ok")
    assert outcome.delay_ms == 15.0
    assert outcome.pause_ms == 30.0
    assert outcome.disconnect is False
    assert outcome.reset is True
    assert outcome.hold_ms == 20.0
    assert [effect.action for effect in outcome.effects] == [
        "truncate",
        "duplicate",
        "delay",
        "delay",
        "pause",
        "reset",
    ]


def test_fault_engine_disconnect_and_reopen_flag(proxy_tool):
    script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [
                {
                    "direction": "rx",
                    "match": "^READY",
                    "action": "disconnect",
                    "reopen_ms": 15,
                },
                {
                    "direction": "rx",
                    "match": "^READY",
                    "action": "reset",
                    "hold_ms": 99,
                },
                {
                    "direction": "rx",
                    "match": "^READY",
                    "action": "disconnect",
                    "reopen_ms": 40,
                },
            ],
        }
    )
    outcome = proxy_tool.FaultEngine(script).apply("rx", b"READY\n")
    assert outcome.chunks == ()
    assert outcome.disconnect is True
    assert outcome.reopen_ms == 40.0
    assert outcome.reset is True
    assert outcome.hold_ms == 99.0


def test_fault_engine_handles_empty_data_and_bad_direction(proxy_tool):
    script = proxy_tool.parse_fault_script(
        {
            "version": 1,
            "rules": [{"direction": "rx", "match": ".*", "action": "drop"}],
        }
    )
    engine = proxy_tool.FaultEngine(script)
    assert engine.apply("rx", b"") == proxy_tool.FaultOutcome(chunks=(), effects=())
    with pytest.raises(ValueError, match="direction"):
        engine.apply("sideways", b"x")


@pytest.mark.parametrize(
    "address",
    [
        "/dev/pts/7",
        "COM12",
        "  COM3  ",
        "loop://",
        "socket://127.0.0.1:5000",
        "rfc2217://localhost:4000",
        "socket://[::1]:5000",
        "socket://127.0.0.2:1234",
    ],
)
def test_validate_port_address_accepts_local_and_loopback(proxy_tool, address):
    assert proxy_tool.validate_port_address(address) == address.strip()


@pytest.mark.parametrize(
    ("address", "message"),
    [
        ("", "non-empty"),
        ("   ", "non-empty"),
        (None, "non-empty"),
        ("socket://192.168.1.20:5000", "loopback host"),
        ("socket://example.com:5000", "loopback host"),
        ("rfc2217://10.0.0.5:4000", "loopback host"),
        ("socket://:5000", "loopback host"),
        ("socket://127.0.0.1:notaport", "invalid port"),
        ("socket://127.0.0.1:99999", "invalid port"),
        ("http://127.0.0.1:80", "not allowed"),
        ("socket://127.0.0.1", "explicit port"),
        ("socket://127.0.0.1:0", "explicit port"),
    ],
)
def test_validate_port_address_rejects_remote_or_incomplete(proxy_tool, address, message):
    with pytest.raises(proxy_tool.PortAddressError, match=message):
        proxy_tool.validate_port_address(address)


def test_validate_port_address_reports_role(proxy_tool):
    with pytest.raises(proxy_tool.PortAddressError) as excinfo:
        proxy_tool.validate_port_address("socket://192.168.1.2:1234", role="upstream")
    assert "upstream" in str(excinfo.value)


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("win32", "windows"),
        ("darwin", "macos"),
        ("linux", "linux"),
        ("", "unknown"),
    ],
)
def test_default_host_os(proxy_tool, monkeypatch, platform, expected):
    monkeypatch.setattr(proxy_tool.sys, "platform", platform)
    assert proxy_tool.default_host_os() == expected


def test_build_header_metadata_and_defaults(proxy_tool):
    header = proxy_tool.build_header(
        captured="2026-01-02",
        firmware_family="Klipper",
        firmware_version="v0.14",
        printer="Bench",
        transport="serial",
        host_os="linux",
        sanitized=True,
        notes="hello",
        port="/dev/pts/1",
        baudrate=115200,
    )
    assert header == {
        "type": "header",
        "format": "decaprint-serial-trace",
        "version": 1,
        "captured": "2026-01-02",
        "firmware_family": "Klipper",
        "firmware_version": "v0.14",
        "printer": "Bench",
        "transport": "serial",
        "host_os": "linux",
        "source": "serial_proxy",
        "sanitized": True,
        "notes": "hello",
        "port": "/dev/pts/1",
        "baudrate": 115200,
    }

    defaults = proxy_tool.build_header(captured="2026-01-02")
    assert defaults["firmware_family"] == "unknown"
    assert defaults["firmware_version"] == "unknown"
    assert defaults["printer"] == "unknown"
    assert defaults["transport"] == "serial"
    assert defaults["host_os"] == proxy_tool.default_host_os()
    assert defaults["sanitized"] is False
    assert "notes" not in defaults
    assert "port" not in defaults

    fallback = proxy_tool.build_header(
        captured="2026-01-02",
        firmware_family="",
        firmware_version="",
        printer="",
        transport="",
        host_os="",
        notes="",
    )
    assert fallback["firmware_family"] == "unknown"
    assert fallback["firmware_version"] == "unknown"
    assert fallback["printer"] == "unknown"
    assert fallback["transport"] == "serial"
    assert fallback["host_os"] == proxy_tool.default_host_os()
    assert "notes" not in fallback

    today = proxy_tool.build_header(captured=None)
    assert len(today["captured"]) == 10


def test_real_clock_uses_monotonic_milliseconds_and_seconds_sleep(
    proxy_tool, monkeypatch
):
    values = iter([1.0, 1.25])
    monkeypatch.setattr(proxy_tool.time, "monotonic", lambda: next(values))
    clock = proxy_tool.RealClock()
    assert clock.now_ms() == 1000.0
    assert clock.now_ms() == 1250.0

    sleeps: list[float] = []
    monkeypatch.setattr(proxy_tool.time, "sleep", lambda seconds: sleeps.append(seconds))
    clock.sleep(0)
    clock.sleep(-5)
    clock.sleep(25)
    assert sleeps == [0.025]


def test_trace_recorder_records_monotonic_events_and_saves(proxy_tool, tmp_path):
    clock = FakeClock(500.0)
    header = proxy_tool.build_header(captured="2026-01-02", host_os="linux")
    recorder = proxy_tool.TraceRecorder(header, clock)
    recorder.start()
    recorder.event("connect")
    clock.advance(12.5)
    recorder.tx(b"M115\n")
    recorder.rx(b"")
    recorder.rx(b"ok\xff\n")
    clock.now -= 5.0
    recorder.event("backwards")
    clock.advance(8)
    recorder.event("disconnect")

    assert recorder.records == [
        {"type": "event", "t": 0.0, "name": "connect"},
        {"type": "tx", "t": 12.5, "data": "M115\n"},
        {"type": "rx", "t": 12.5, "data": "ok\ufffd\n"},
        {"type": "event", "t": 12.5, "name": "backwards"},
        {"type": "event", "t": 15.5, "name": "disconnect"},
    ]

    path = recorder.save(tmp_path / "nested" / "trace.jsonl")
    trace = load_trace(path)
    assert trace.header == header
    assert [event.type for event in trace.events] == [
        "event",
        "tx",
        "rx",
        "event",
        "event",
    ]
    assert trace.events[2].data == "ok\ufffd\n"


def test_trace_recorder_starts_lazily(proxy_tool):
    clock = FakeClock(10.0)
    recorder = proxy_tool.TraceRecorder(
        proxy_tool.build_header(captured="2026-01-02"), clock
    )
    clock.advance(5)
    recorder.event("connect")
    assert recorder.records == [{"type": "event", "t": 0.0, "name": "connect"}]


def test_port_helpers_handle_callable_open_and_text_reads(proxy_tool):
    class CallableOpenPort:
        def __init__(self):
            self.data = "ok\n"

        def is_open(self):
            return True

        def read(self, size):
            assert size == len(self.data)
            data = self.data
            self.data = ""
            return data

        @property
        def in_waiting(self):
            return len(self.data)

    class ClosedPort:
        is_open = False

    class EmptyReader:
        is_open = True

        @property
        def in_waiting(self):
            return 1

        def read(self, size):
            return b""

    port = CallableOpenPort()
    assert proxy_tool._port_is_open(port) is True
    assert proxy_tool._read_chunk(port) == b"ok\n"
    assert proxy_tool._read_chunk(port) is None
    assert proxy_tool._port_is_open(ClosedPort()) is False
    assert proxy_tool._port_is_open(None) is False
    assert proxy_tool._read_chunk(ClosedPort()) is None
    assert proxy_tool._read_chunk(EmptyReader()) is None


def test_proxy_forwards_both_directions_and_records_replayable_trace(
    proxy_tool, tmp_path
):
    proxy, clock, factory = _make_proxy(proxy_tool)
    proxy.open()
    assert factory.calls == [(LISTEN, 115200), (UPSTREAM, 115200)]
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    assert proxy.listen_port is listen_port
    assert proxy.upstream_port is upstream_port

    listen_port.feed(b"M115\n")
    clock.advance(10)
    proxy.pump()
    assert upstream_port.written == [b"M115\n"]
    assert listen_port.written == []

    upstream_port.feed(b"ok FIRMWARE_NAME:Klipper\n")
    clock.advance(5)
    proxy.pump()
    assert listen_port.written == [b"ok FIRMWARE_NAME:Klipper\n"]

    clock.advance(2)
    listen_port.feed(b"M105\n")
    proxy.pump()
    upstream_port.feed(b"ok B:20 /0 T0:21 /0\n")
    clock.advance(3)
    proxy.pump()
    assert upstream_port.written == [b"M115\n", b"M105\n"]
    assert listen_port.written[-1] == b"ok B:20 /0 T0:21 /0\n"

    clock.advance(1)
    proxy.close()
    assert listen_port.is_open is False
    assert upstream_port.is_open is False
    assert listen_port.close_count == 1
    assert clock.sleeps == []

    trace_path = proxy.recorder.save(tmp_path / "proxy.jsonl")
    trace = load_trace(trace_path)
    header = trace.header
    assert header["format"] == "decaprint-serial-trace"
    assert header["version"] == 1
    assert header["source"] == "serial_proxy"
    assert header["sanitized"] is False
    assert header["firmware_family"] == "Klipper"
    assert header["firmware_version"] == "v0.14.0"
    assert header["printer"] == "Bench"
    assert header["host_os"] == "linux"
    assert header["captured"] == "2026-01-02"
    assert header["port"] == LISTEN
    assert header["baudrate"] == 115200
    assert [event.type for event in trace.events] == [
        "event",
        "tx",
        "rx",
        "tx",
        "rx",
        "event",
    ]
    assert [event.t_ms for event in trace.events] == [
        0.0,
        10.0,
        15.0,
        17.0,
        20.0,
        21.0,
    ]
    assert trace.events[0].name == "connect"
    assert trace.events[-1].name == "disconnect"
    assert len(trace.exchanges) == 2
    assert trace.exchanges[0].tx == "M115\n"
    assert trace.exchanges[0].rx == b"ok FIRMWARE_NAME:Klipper\n"
    assert trace.exchanges[1].tx == "M105\n"
    assert trace.exchanges[1].rx == b"ok B:20 /0 T0:21 /0\n"

    replay = TraceSerial(trace)
    replay.write(b"M115\n")
    assert replay.readline() == b"ok FIRMWARE_NAME:Klipper\n"
    replay.write(b"M105\n")
    assert replay.readline() == b"ok B:20 /0 T0:21 /0\n"
    replay.assert_complete()
    assert replay.commands == ["M115", "M105"]


def test_proxy_constructor_defaults_without_opening_ports(proxy_tool):
    proxy = proxy_tool.SerialProxy(listen="COM1", upstream="COM2")
    assert isinstance(proxy.clock, proxy_tool.RealClock)
    assert proxy.port_factory is proxy_tool.open_serial_port
    assert proxy.header["port"] == "COM1"
    assert proxy.header["baudrate"] == 115200
    assert proxy.listen_port is None
    assert proxy.upstream_port is None
    assert proxy.faults is None
    proxy._handle_chunk("tx", b"")
    assert proxy.recorder.records == []


def test_proxy_open_failures_and_double_open(proxy_tool):
    proxy, clock, factory = _make_proxy(proxy_tool)
    factory.fail_calls = {2}
    with pytest.raises(OSError, match="cannot open"):
        proxy.open()
    assert proxy.listen_port is None
    assert proxy.upstream_port is None
    created_listen = factory.ports[LISTEN][0]
    assert created_listen.is_open is False
    assert created_listen.close_count == 1
    proxy.close()
    assert proxy.recorder.records == []

    proxy2, _, factory2 = _make_proxy(proxy_tool)
    factory2.fail_calls = {1}
    with pytest.raises(OSError, match="cannot open"):
        proxy2.open()
    assert factory2.ports == {}
    proxy2.close()
    assert proxy2.recorder.records == []

    proxy3, _, factory3 = _make_proxy(proxy_tool)
    proxy3.open()
    with pytest.raises(proxy_tool.ProxyError, match="already open"):
        proxy3.open()
    assert len(factory3.calls) == 2
    proxy3.close()


def test_proxy_delay_fault_waits_for_clock(proxy_tool):
    rules = [
        {
            "direction": "rx",
            "match": "^ok",
            "action": "delay",
            "ms": 50,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written == []
    assert [r for r in proxy.recorder.records if r["type"] == "rx"] == []

    clock.advance(49)
    proxy.pump()
    assert listen_port.written == []

    clock.advance(1)
    proxy.pump()
    assert listen_port.written == [b"ok\n"]
    rx_records = [r for r in proxy.recorder.records if r["type"] == "rx"]
    assert rx_records == [{"type": "rx", "t": 50.0, "data": "ok\n"}]
    fault_events = [
        r
        for r in proxy.recorder.records
        if r["type"] == "event" and r["name"].startswith("fault:")
    ]
    assert fault_events == [{"type": "event", "t": 0.0, "name": "fault:delay:rx:rule-1"}]

    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written == [b"ok\n", b"ok\n"]
    upstream_port.feed(b"echo: busy\n")
    clock.advance(2)
    proxy.pump()
    assert listen_port.written[-1] == b"echo: busy\n"
    assert clock.sleeps == []
    proxy.close()


def test_proxy_drop_fault_skips_once(proxy_tool):
    rules = [
        {
            "direction": "tx",
            "match": "^M105",
            "action": "drop",
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    listen_port.feed(b"M105\n")
    proxy.pump()
    assert upstream_port.written == []
    assert [r["name"] for r in proxy.recorder.records if r["type"] == "event"] == [
        "connect",
        "fault:drop:tx:rule-1",
    ]
    assert not any(r["type"] == "tx" for r in proxy.recorder.records)

    listen_port.feed(b"M105\n")
    proxy.pump()
    assert upstream_port.written == [b"M105\n"]
    assert [r["type"] for r in proxy.recorder.records] == [
        "event",
        "event",
        "tx",
    ]
    proxy.close()


def test_proxy_corrupt_fault_changes_one_byte_deterministically(proxy_tool, tmp_path):
    rules = [
        {
            "direction": "rx",
            "match": "^ok",
            "action": "corrupt",
            "seed": 7,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    upstream_port.feed(b"ok\n")
    proxy.pump()
    corrupted = listen_port.written[0]
    assert len(corrupted) == 3
    assert corrupted != b"ok\n"
    assert corrupted.endswith(b"\n")
    assert sum(left != right for left, right in zip(corrupted, b"ok\n", strict=True)) == 1
    rx_records = [r for r in proxy.recorder.records if r["type"] == "rx"]
    assert rx_records[0]["data"] == corrupted.decode("utf-8")
    assert rx_records[0]["data"].endswith("\n")

    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written[1] == b"ok\n"

    trace = load_trace(proxy.recorder.save(tmp_path / "corrupt.jsonl"))
    assert [event.data for event in trace.events if event.type == "rx"] == [
        corrupted.decode("utf-8"),
        "ok\n",
    ]
    proxy.close()


def test_proxy_duplicate_fault_emits_two_copies(proxy_tool):
    rules = [
        {
            "direction": "rx",
            "match": "^ok",
            "action": "duplicate",
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written == [b"ok\n", b"ok\n"]
    assert [r["data"] for r in proxy.recorder.records if r["type"] == "rx"] == [
        "ok\n",
        "ok\n",
    ]

    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written == [b"ok\n", b"ok\n", b"ok\n"]
    proxy.close()


def test_proxy_truncate_fault_cuts_bytes(proxy_tool):
    rules = [
        {
            "direction": "tx",
            "match": "^M105",
            "action": "truncate",
            "count": 1,
        },
        {
            "direction": "rx",
            "match": "^ok",
            "action": "truncate",
            "keep": 2,
            "count": 1,
        },
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    listen_port.feed(b"M105\n")
    proxy.pump()
    assert upstream_port.written == [b"M105"]
    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written == [b"ok"]
    assert [r["data"] for r in proxy.recorder.records if r["type"] in {"tx", "rx"}] == [
        "M105",
        "ok",
    ]
    proxy.close()


def test_proxy_pause_holds_matching_and_pending_chunks(proxy_tool):
    rules = [
        {
            "direction": "rx",
            "match": "^slow",
            "action": "delay",
            "ms": 20,
            "count": 1,
        },
        {
            "direction": "rx",
            "match": "^PAUSE",
            "action": "pause",
            "ms": 50,
            "count": 1,
        },
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    upstream_port.feed(b"slow\n")
    proxy.pump()
    assert listen_port.written == []

    clock.advance(5)
    upstream_port.feed(b"PAUSE\n")
    proxy.pump()
    assert listen_port.written == []
    assert clock.sleeps == []

    clock.advance(40)
    proxy.pump()
    assert listen_port.written == []

    clock.advance(10)
    proxy.pump()
    assert listen_port.written == [b"slow\n", b"PAUSE\n"]

    upstream_port.feed(b"ok\n")
    proxy.pump()
    assert listen_port.written[-1] == b"ok\n"
    fault_names = [
        r["name"]
        for r in proxy.recorder.records
        if r["type"] == "event" and r["name"].startswith("fault:")
    ]
    assert fault_names == [
        "fault:delay:rx:rule-1",
        "fault:pause:rx:rule-2",
    ]
    rx_records = [r for r in proxy.recorder.records if r["type"] == "rx"]
    assert [r["t"] for r in rx_records] == [55.0, 55.0, 55.0]
    proxy.close()


def test_proxy_disconnect_closes_reopens_and_discards_pending(proxy_tool, tmp_path):
    rules = [
        {
            "direction": "rx",
            "match": "^slow",
            "action": "delay",
            "ms": 100,
            "count": 1,
        },
        {
            "direction": "rx",
            "match": "^READY",
            "action": "disconnect",
            "reopen_ms": 25,
            "count": 1,
        },
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    old_listen = factory.latest(LISTEN)
    old_upstream = factory.latest(UPSTREAM)

    old_upstream.feed(b"slow\n")
    proxy.pump()
    assert old_listen.written == []

    old_upstream.feed(b"READY\n")
    proxy.pump()
    assert old_listen.is_open is False
    assert old_upstream.is_open is False
    assert old_listen.close_count == 1
    assert old_upstream.close_count == 1
    assert old_listen.written == []
    assert len(factory.calls) == 2
    assert [r["name"] for r in proxy.recorder.records if r["type"] == "event"] == [
        "connect",
        "fault:delay:rx:rule-1",
        "fault:disconnect:rx:rule-2",
        "disconnect",
    ]

    clock.advance(10)
    proxy.pump()
    assert len(factory.calls) == 2
    assert old_listen.written == []

    clock.advance(15)
    proxy.pump()
    assert len(factory.calls) == 4
    assert factory.calls[2:] == [(LISTEN, 115200), (UPSTREAM, 115200)]
    new_listen = factory.latest(LISTEN)
    new_upstream = factory.latest(UPSTREAM)
    assert new_listen is not old_listen
    assert new_upstream is not old_upstream
    assert new_listen.is_open is True
    assert new_upstream.is_open is True
    assert [r["name"] for r in proxy.recorder.records if r["type"] == "event"][
        -1
    ] == "reconnect"

    clock.advance(100)
    proxy.pump()
    assert new_listen.written == []

    new_listen.feed(b"M115\n")
    new_upstream.feed(b"ok\n")
    proxy.pump()
    assert new_upstream.written == [b"M115\n"]
    assert new_listen.written == [b"ok\n"]

    proxy.close()
    trace = load_trace(proxy.recorder.save(tmp_path / "disconnect.jsonl"))
    names = [event.name for event in trace.events if event.type == "event"]
    assert names == [
        "connect",
        "fault:delay:rx:rule-1",
        "fault:disconnect:rx:rule-2",
        "disconnect",
        "reconnect",
        "disconnect",
    ]
    assert [event.type for event in trace.events].count("tx") == 1
    assert [event.type for event in trace.events].count("rx") == 1


@pytest.mark.parametrize("fail_call", [3, 4])
def test_proxy_reopen_failure_is_recorded_and_leaves_ports_closed(proxy_tool, fail_call):
    rules = [
        {
            "direction": "rx",
            "match": "^READY",
            "action": "disconnect",
            "reopen_ms": 0,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules)
    proxy.open()
    upstream_port = factory.latest(UPSTREAM)
    factory.fail_calls = {fail_call}

    upstream_port.feed(b"READY\n")
    proxy.pump()
    assert proxy.listen_port is None
    assert proxy.upstream_port is None

    proxy.pump()
    assert proxy.listen_port is None
    assert proxy.upstream_port is None
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names[-1] == "reopen_failed"
    if fail_call == 4:
        reopened_listen = factory.ports[LISTEN][1]
        assert reopened_listen.is_open is False
        assert reopened_listen.close_count == 1
    else:
        assert len(factory.ports.get(LISTEN, [])) == 1
    assert len(factory.ports.get(UPSTREAM, [])) == 1

    proxy.run()
    assert clock.sleeps == []
    proxy.close()


def test_proxy_reset_action_toggles_dtr_and_rts_when_supported(proxy_tool):
    rules = [
        {
            "direction": "tx",
            "match": "^M112",
            "action": "reset",
            "hold_ms": 30,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, supports_reset=True)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    assert upstream_port.dtr is True
    assert upstream_port.rts is True

    listen_port.feed(b"M112\n")
    proxy.pump()
    assert upstream_port.written == [b"M112\n"]
    assert upstream_port.dtr is False
    assert upstream_port.rts is False
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names[-2:] == ["fault:reset:tx:rule-1", "reset"]

    clock.advance(29)
    proxy.pump()
    assert upstream_port.dtr is False
    assert upstream_port.rts is False

    clock.advance(1)
    proxy.pump()
    assert upstream_port.dtr is True
    assert upstream_port.rts is True
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names[-1] == "reset_released"
    proxy.close()


def test_proxy_reset_without_reset_lines_records_unsupported(proxy_tool):
    rules = [
        {
            "direction": "tx",
            "match": "^M112",
            "action": "reset",
            "hold_ms": 30,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, supports_reset=False)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    assert not hasattr(upstream_port, "dtr")

    listen_port.feed(b"M112\n")
    proxy.pump()
    assert upstream_port.written == [b"M112\n"]
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "reset_unsupported" in names
    assert "reset" not in names

    clock.advance(30)
    proxy.pump()
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "reset_released" not in names
    proxy.close()


def test_proxy_reset_release_skipped_when_port_closed(proxy_tool):
    rules = [
        {
            "direction": "tx",
            "match": "^M112",
            "action": "reset",
            "hold_ms": 30,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, supports_reset=True)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    listen_port.feed(b"M112\n")
    proxy.pump()
    upstream_port.is_open = False

    clock.advance(30)
    proxy.pump()
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "reset_released" not in names
    proxy.close()


def test_proxy_reset_ignores_closed_upstream(proxy_tool):
    rules = [
        {
            "direction": "tx",
            "match": "^M112",
            "action": "reset",
            "hold_ms": 30,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, supports_reset=True)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    listen_port.feed(b"M112\n")
    upstream_port.is_open = False

    proxy.pump()
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "reset" not in names
    assert "fault:undeliverable:tx" in names
    proxy.close()


class FlakyResetPort(FakePort):
    def __init__(self, address, baudrate):
        super().__init__(address, baudrate)
        self._dtr = True
        self._rts = True

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, value):
        if not value:
            raise OSError("cannot assert dtr")
        self._dtr = value

    @property
    def rts(self):
        return self._rts

    @rts.setter
    def rts(self, value):
        if value:
            raise OSError("cannot release rts")
        self._rts = value


class DtrOnlyPort(FakePort):
    def __init__(self, address, baudrate):
        super().__init__(address, baudrate)
        self.dtr = True


class CustomPortFactory(FakePortFactory):
    port_class = FakePort

    def __call__(self, address, baudrate):
        self.calls.append((address, baudrate))
        port = self.port_class(address, baudrate)
        self.ports.setdefault(address, []).append(port)
        return port


def test_proxy_reset_tolerates_setter_errors(proxy_tool):
    class FlakyFactory(CustomPortFactory):
        port_class = FlakyResetPort

    rules = [
        {
            "direction": "tx",
            "match": "^M112",
            "action": "reset",
            "hold_ms": 30,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, factory=FlakyFactory())
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    listen_port.feed(b"M112\n")
    proxy.pump()
    assert upstream_port.rts is False
    assert upstream_port.dtr is True
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "reset" in names

    clock.advance(30)
    proxy.pump()
    assert upstream_port.rts is False
    assert upstream_port.dtr is True
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names[-1] == "reset_released"
    proxy.close()


def test_proxy_reset_handles_port_without_rts(proxy_tool):
    class DtrOnlyFactory(CustomPortFactory):
        port_class = DtrOnlyPort

    rules = [
        {
            "direction": "tx",
            "match": "^M112",
            "action": "reset",
            "hold_ms": 30,
            "count": 1,
        }
    ]
    proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, factory=DtrOnlyFactory())
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    assert not hasattr(upstream_port, "rts")
    listen_port.feed(b"M112\n")
    proxy.pump()
    assert upstream_port.dtr is False
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "reset" in names

    clock.advance(30)
    proxy.pump()
    assert upstream_port.dtr is True
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names[-1] == "reset_released"
    proxy.close()


def test_proxy_deliver_records_write_error_and_undeliverable(proxy_tool):
    proxy, clock, factory = _make_proxy(proxy_tool)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    upstream_port.fail_write = True
    listen_port.feed(b"M115\n")
    proxy.pump()
    assert upstream_port.written == []
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert "fault:write_error:tx" in names
    assert not any(r["type"] == "tx" for r in proxy.recorder.records)
    upstream_port.fail_write = False
    listen_port.feed(b"M115\n")
    proxy.pump()
    assert upstream_port.written == [b"M115\n"]
    proxy.close()

    rules = [
        {
            "direction": "rx",
            "match": "^ok",
            "action": "delay",
            "ms": 50,
            "count": 1,
        }
    ]
    proxy2, clock2, factory2 = _make_proxy(proxy_tool, rules=rules)
    proxy2.open()
    listen_port = factory2.latest(LISTEN)
    upstream_port = factory2.latest(UPSTREAM)
    upstream_port.feed(b"ok\n")
    proxy2.pump()
    listen_port.is_open = False
    clock2.advance(50)
    proxy2.pump()
    names = [r["name"] for r in proxy2.recorder.records if r["type"] == "event"]
    assert "fault:undeliverable:rx" in names
    proxy2.close()


def test_proxy_run_loop_uses_clock_sleep_and_exits(proxy_tool):
    proxy, clock, factory = _make_proxy(proxy_tool)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)
    listen_port.feed(b"M115\n")

    proxy.run(iterations=2)
    assert upstream_port.written == [b"M115\n"]
    assert clock.sleeps == [10.0]
    assert proxy.recorder.records[-1] == {
        "type": "tx",
        "t": 0.0,
        "data": "M115\n",
    }
    proxy.run(iterations=0)
    assert clock.sleeps == [10.0]
    proxy.close()

    proxy2, clock2, factory2 = _make_proxy(proxy_tool)
    proxy2.open()
    factory2.latest(LISTEN).is_open = False
    factory2.latest(UPSTREAM).is_open = False
    proxy2.run()
    assert clock2.sleeps == []
    proxy2.close()


def test_proxy_close_is_idempotent_and_suppresses_port_errors(proxy_tool):
    proxy, clock, factory = _make_proxy(proxy_tool)
    proxy.open()
    listen_port = factory.latest(LISTEN)
    upstream_port = factory.latest(UPSTREAM)

    def raising_close():
        raise OSError("close failed")

    listen_port.close = raising_close
    proxy.close()
    assert upstream_port.is_open is False
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names == ["connect", "disconnect"]

    proxy.close()
    names = [r["name"] for r in proxy.recorder.records if r["type"] == "event"]
    assert names == ["connect", "disconnect"]
    assert proxy.listen_port is None
    assert proxy.upstream_port is None


def test_two_runs_of_seeded_fault_script_produce_identical_trace(proxy_tool, tmp_path):
    rules = [
        {
            "direction": "tx",
            "match": "^M105",
            "action": "drop",
            "count": 1,
        },
        {
            "direction": "rx",
            "match": "^ok",
            "action": "corrupt",
            "seed": 7,
            "count": 1,
        },
        {
            "direction": "rx",
            "match": "^other",
            "action": "duplicate",
            "count": 1,
        },
        {
            "direction": "rx",
            "match": "^T0",
            "action": "truncate",
            "keep": 4,
            "count": 1,
        },
    ]

    def run_once():
        proxy, clock, factory = _make_proxy(proxy_tool, rules=rules, seed=1234)
        proxy.open()
        listen_port = factory.latest(LISTEN)
        upstream_port = factory.latest(UPSTREAM)
        listen_port.feed(b"M105\n")
        clock.advance(1)
        proxy.pump()
        listen_port.feed(b"M115\n")
        clock.advance(2)
        proxy.pump()
        upstream_port.feed(b"ok\n")
        clock.advance(3)
        proxy.pump()
        upstream_port.feed(b"other\n")
        clock.advance(4)
        proxy.pump()
        upstream_port.feed(b"T0:21\n")
        clock.advance(5)
        proxy.pump()
        clock.advance(1)
        proxy.close()
        return (
            proxy.recorder.header,
            proxy.recorder.records,
            listen_port.written,
            upstream_port.written,
        )

    first = run_once()
    second = run_once()
    assert first == second
    header, records, listen_written, upstream_written = first
    assert header["sanitized"] is False
    assert upstream_written == [b"M115\n"]
    assert len(listen_written) == 4
    assert listen_written[0] != b"ok\n"
    assert listen_written[1:] == [b"other\n", b"other\n", b"T0:2"]
    assert any(record.get("data") == "T0:2" for record in records)

    trace_path = tmp_path / "deterministic.jsonl"
    trace_path.write_text(
        "\n".join(json.dumps(record) for record in [header, *records]) + "\n",
        encoding="utf-8",
    )
    trace = load_trace(trace_path)
    assert [event.type for event in trace.events].count("tx") == 1


def test_open_serial_port_uses_pyserial_device_and_url(proxy_tool, monkeypatch):
    created = []

    class FakeSerialModule:
        def Serial(self, address, baudrate, timeout):
            port = ("device", address, baudrate, timeout)
            created.append(port)
            return port

        def serial_for_url(self, address, baudrate, timeout):
            port = ("url", address, baudrate, timeout)
            created.append(port)
            return port

    monkeypatch.setitem(sys.modules, "serial", FakeSerialModule())
    assert proxy_tool.open_serial_port("/dev/ttyUSB0", 115200) == (
        "device",
        "/dev/ttyUSB0",
        115200,
        0,
    )
    assert proxy_tool.open_serial_port("loop://", 9600) == (
        "url",
        "loop://",
        9600,
        0,
    )
    assert len(created) == 2


def test_open_serial_port_reports_missing_pyserial(proxy_tool, monkeypatch):
    monkeypatch.setitem(sys.modules, "serial", None)
    with pytest.raises(proxy_tool.ProxyError, match="pyserial is required"):
        proxy_tool.open_serial_port("/dev/ttyUSB0", 115200)


def test_main_runs_with_fake_ports_and_writes_trace(proxy_tool, tmp_path, capsys):
    faults_path = tmp_path / "faults.json"
    faults_path.write_text(
        json.dumps(
            {
                "version": 1,
                "seed": 2,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "^NOPE",
                        "action": "drop",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    trace_path = tmp_path / "out" / "trace.jsonl"
    factory = PreloadedFactory(
        {
            LISTEN: [b"M115\n"],
            UPSTREAM: [b"ok FIRMWARE_NAME:Klipper\n"],
        }
    )
    rc = proxy_tool.main(
        [
            "--listen",
            LISTEN,
            "--upstream",
            UPSTREAM,
            "--baudrate",
            "57600",
            "--faults",
            str(faults_path),
            "--trace",
            str(trace_path),
            "--firmware-family",
            "Klipper",
            "--firmware-version",
            "v0.14.0",
            "--printer",
            "Bench",
            "--host-os",
            "linux",
            "--captured",
            "2026-01-02",
            "--notes",
            "proxy smoke",
            "--sanitized",
        ],
        port_factory=factory,
        iterations=1,
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "development-only" in captured.err
    assert "Wrote trace" in captured.err
    assert factory.calls == [(LISTEN, 57600), (UPSTREAM, 57600)]
    assert factory.latest(LISTEN).written == [b"ok FIRMWARE_NAME:Klipper\n"]
    assert factory.latest(UPSTREAM).written == [b"M115\n"]

    trace = load_trace(trace_path)
    header = trace.header
    assert header["captured"] == "2026-01-02"
    assert header["firmware_family"] == "Klipper"
    assert header["firmware_version"] == "v0.14.0"
    assert header["printer"] == "Bench"
    assert header["host_os"] == "linux"
    assert header["source"] == "serial_proxy"
    assert header["sanitized"] is True
    assert header["notes"] == "proxy smoke"
    assert header["port"] == LISTEN
    assert header["baudrate"] == 57600
    assert [event.type for event in trace.events] == [
        "event",
        "tx",
        "rx",
        "event",
    ]
    assert trace.events[0].name == "connect"
    assert trace.events[-1].name == "disconnect"
    assert trace.exchanges[0].tx == "M115\n"
    assert trace.exchanges[0].rx == b"ok FIRMWARE_NAME:Klipper\n"


def test_main_without_trace_or_faults_does_not_write_file(proxy_tool, tmp_path, capsys):
    factory = PreloadedFactory({LISTEN: [b"M105\n"], UPSTREAM: [b"ok\n"]})
    rc = proxy_tool.main(
        ["--listen", LISTEN, "--upstream", UPSTREAM],
        port_factory=factory,
        iterations=1,
    )
    assert rc == 0
    err = capsys.readouterr().err
    assert "development-only" in err
    assert "Wrote trace" not in err
    assert factory.calls == [(LISTEN, 115200), (UPSTREAM, 115200)]
    assert factory.latest(UPSTREAM).written == [b"M105\n"]
    assert factory.latest(LISTEN).written == [b"ok\n"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["--listen", "socket://192.168.1.50:5000", "--upstream", "COM2"],
            "loopback host",
        ),
        (["--listen", "COM1", "--upstream", "COM1"], "must differ"),
        (
            ["--listen", "COM1", "--upstream", "COM2", "--baudrate", "0"],
            "baudrate",
        ),
        (
            [
                "--listen",
                "COM1",
                "--upstream",
                "COM2",
                "--captured",
                "2026/01/02",
            ],
            "captured must be YYYY-MM-DD",
        ),
    ],
)
def test_main_rejects_invalid_arguments_before_opening_ports(
    proxy_tool, capsys, args, message
):
    factory = FakePortFactory()
    with pytest.raises(SystemExit) as excinfo:
        proxy_tool.main(args, port_factory=factory)
    assert excinfo.value.code == 2
    assert factory.calls == []
    err = capsys.readouterr().err
    assert message in err
    assert "development-only" in err


def test_main_reports_fault_script_errors_before_opening_ports(
    proxy_tool, tmp_path, capsys
):
    factory = FakePortFactory()
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        proxy_tool.main(
            [
                "--listen",
                "COM1",
                "--upstream",
                "COM2",
                "--faults",
                str(bad_json),
            ],
            port_factory=factory,
        )
    assert excinfo.value.code == 2
    assert factory.calls == []
    assert "invalid JSON" in capsys.readouterr().err

    bad_rule = tmp_path / "bad_rule.json"
    bad_rule.write_text(
        json.dumps(
            {
                "version": 1,
                "rules": [
                    {
                        "direction": "rx",
                        "match": "ok",
                        "action": "explode",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as excinfo:
        proxy_tool.main(
            [
                "--listen",
                "COM1",
                "--upstream",
                "COM2",
                "--faults",
                str(bad_rule),
            ],
            port_factory=factory,
        )
    assert excinfo.value.code == 2
    assert factory.calls == []
    assert "action must be one of" in capsys.readouterr().err

    with pytest.raises(SystemExit) as excinfo:
        proxy_tool.main(
            [
                "--listen",
                "COM1",
                "--upstream",
                "COM2",
                "--faults",
                str(tmp_path / "missing.json"),
            ],
            port_factory=factory,
        )
    assert excinfo.value.code == 2
    assert factory.calls == []
    assert "could not read fault script" in capsys.readouterr().err


@pytest.mark.parametrize("failure", ["oserror", "proxyerror"])
def test_main_reports_open_errors_and_still_saves_trace(
    proxy_tool, tmp_path, capsys, failure
):
    trace_path = tmp_path / "failed.jsonl"
    if failure == "proxyerror":

        def factory(address, baudrate):
            raise proxy_tool.ProxyError("pyserial missing")

        message = "pyserial missing"
    else:
        factory = FakePortFactory()
        factory.fail_calls = {1}
        message = "cannot open"

    with pytest.raises(SystemExit) as excinfo:
        proxy_tool.main(
            [
                "--listen",
                "COM1",
                "--upstream",
                "COM2",
                "--trace",
                str(trace_path),
            ],
            port_factory=factory,
        )
    assert excinfo.value.code == 2
    assert message in capsys.readouterr().err
    trace = load_trace(trace_path)
    assert trace.events == []


def test_main_handles_keyboard_interrupt_and_saves_trace(proxy_tool, tmp_path, capsys):
    class InterruptFactory(FakePortFactory):
        def __call__(self, address, baudrate):
            port = super().__call__(address, baudrate)
            if address == LISTEN:
                port.feed(b"M105\n")

                def interrupt(size=1):
                    raise KeyboardInterrupt

                port.read = interrupt
            return port

    trace_path = tmp_path / "interrupt.jsonl"
    factory = InterruptFactory()
    rc = proxy_tool.main(
        [
            "--listen",
            LISTEN,
            "--upstream",
            UPSTREAM,
            "--trace",
            str(trace_path),
        ],
        port_factory=factory,
        iterations=1,
    )
    assert rc == 0
    assert "Wrote trace" in capsys.readouterr().err
    trace = load_trace(trace_path)
    assert [event.name for event in trace.events if event.type == "event"] == [
        "connect",
        "disconnect",
    ]


def test_cli_subprocess_help_and_invalid_script(tmp_path):
    completed = subprocess.run(
        [sys.executable, str(_SCRIPT), "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0
    assert "--faults" in completed.stdout
    assert "--trace" in completed.stdout
    assert "socat" in completed.stdout
    assert "com0com" in completed.stdout

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    failed = subprocess.run(
        [
            sys.executable,
            str(_SCRIPT),
            "--listen",
            "COM1",
            "--upstream",
            "COM2",
            "--faults",
            str(bad),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert failed.returncode == 2
    assert "invalid JSON" in failed.stderr
    assert "development-only" in failed.stderr
