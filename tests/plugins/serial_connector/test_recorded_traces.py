"""Recorded serial trace replay tests.

The fixtures under ``tests/_fixtures/serial/`` are real conversations captured
from printers. They are replayed deterministically by :class:`TraceSerial` here
so protocol handling is checked against traffic the virtual printer did not
invent, without needing hardware in pull-request CI.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from _fakes.events import RecordingEventManager
from _fakes.serial_trace import (
    TraceFormatError,
    TraceSerial,
    load_trace,
    normalize_command,
    parse_trace_lines,
)
from test_serial_comm_protocol import MachineComHarness

import octoprint.plugins.serial_connector.serial_comm as comm

STATE = comm.MachineCom

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "_fixtures" / "serial"
TRACE_FILES = sorted(FIXTURE_DIR.rglob("*.jsonl"))
TRACE_IDS = [path.relative_to(FIXTURE_DIR).as_posix() for path in TRACE_FILES] or [
    "no-traces"
]
MAX_TRACE_BYTES = 64 * 1024

PRIVATE_IP = re.compile(
    r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
)
MAC_ADDRESS = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")


def _header(**overrides):
    header = {
        "type": "header",
        "format": "decaprint-serial-trace",
        "version": 1,
        "captured": "2026-01-02",
        "firmware_family": "Klipper",
        "firmware_version": "test",
        "printer": "Bench",
        "transport": "serial",
        "host_os": "linux",
        "source": "synthetic",
        "sanitized": True,
    }
    header.update(overrides)
    return header


def _write_records(path: Path, records) -> Path:
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )
    return path


def _write_trace(path: Path, exchanges) -> Path:
    records = [_header()]
    timestamp = 0
    for tx, responses in exchanges:
        records.append({"type": "tx", "t": timestamp, "data": tx})
        timestamp += 1
        for response in responses:
            records.append({"type": "rx", "t": timestamp, "data": response})
            timestamp += 1
    return _write_records(path, records)


def _read_expected(serial: TraceSerial, expected: bytes) -> bytes:
    return b"".join(serial.readline() for _ in expected.splitlines(keepends=True))


@pytest.mark.parametrize("path", TRACE_FILES, ids=TRACE_IDS)
def test_committed_trace_metadata_and_sanitisation(path):
    assert path.stat().st_size <= MAX_TRACE_BYTES
    trace = load_trace(path)
    header = trace.header

    assert header["sanitized"] is True
    for field in (
        "captured",
        "firmware_family",
        "firmware_version",
        "printer",
        "transport",
        "host_os",
    ):
        assert isinstance(header.get(field), str) and header[field]
    assert trace.exchanges
    assert any(event.type == "rx" for event in trace.events)

    raw = path.read_text(encoding="utf-8")
    assert PRIVATE_IP.search(raw) is None
    assert MAC_ADDRESS.search(raw) is None
    assert "/home/" not in raw
    assert "C:\\Users\\" not in raw


@pytest.mark.parametrize("path", TRACE_FILES, ids=TRACE_IDS)
def test_committed_trace_replays_every_exchange(path):
    trace = load_trace(path)
    serial = TraceSerial(trace)

    initial = b"".join(segment.data for segment in trace.initial_rx)
    assert _read_expected(serial, initial) == initial

    for exchange in trace.exchanges:
        serial.write(exchange.tx.encode("utf-8"))
        assert _read_expected(serial, exchange.rx) == exchange.rx

    serial.assert_complete()
    assert serial.commands == [exchange.command for exchange in trace.exchanges]


def test_normalize_command_strips_framing_and_whitespace():
    assert normalize_command("N12 M115*45") == "M115"
    assert normalize_command("N0 M110 N0*125") == "M110 N0"
    assert normalize_command("  M105  ") == "M105"
    assert normalize_command("M117 IP 192.0.2.10\r") == "M117 IP 192.0.2.10"


def test_trace_replay_matches_numbered_checksummed_commands(tmp_path):
    path = _write_trace(tmp_path / "trace.jsonl", [("M115\n", ["ok\n"])])
    serial = TraceSerial(path)

    serial.write(b"N12 M115*45\n")

    assert serial.readline() == b"ok\n"
    serial.assert_complete()


def test_trace_replay_reads_initial_output_and_chunks(tmp_path):
    records = [
        _header(),
        {"type": "rx", "t": 0, "data": "boot banner\n"},
        {"type": "tx", "t": 1, "data": "M105\n"},
        {"type": "rx", "t": 2, "data": "ok B:20\n"},
        {"type": "tx", "t": 3, "data": "M105\n"},
        {"type": "rx", "t": 4, "data": "ok B:21\n"},
    ]
    path = _write_records(tmp_path / "initial.jsonl", records)
    serial = TraceSerial(path)

    assert serial.in_waiting
    assert serial.readline() == b"boot banner\n"
    serial.write(b"M105\n")
    assert serial.read(2) == b"ok"
    assert serial.read(10) == b" B:20\n"
    serial.write(b"M105\n")
    assert serial.readline() == b"ok B:21\n"
    serial.reset_input_buffer()
    assert serial.readline() == b""
    serial.close()
    assert serial.readline() == b""
    serial.assert_complete()


def test_trace_replay_joins_partial_lines(tmp_path):
    records = [
        _header(),
        {"type": "tx", "t": 0, "data": "M105\n"},
        {"type": "rx", "t": 1, "data": "ok B:20"},
        {"type": "rx", "t": 2, "data": " /0 T0:21 /0\n"},
    ]
    path = _write_records(tmp_path / "partial.jsonl", records)
    serial = TraceSerial(path)

    serial.write(b"M105\n")

    assert serial.readline() == b"ok B:20 /0 T0:21 /0\n"
    serial.assert_complete()


def test_trace_replay_mismatch_names_expected_and_actual(tmp_path):
    path = _write_trace(
        tmp_path / "trace.jsonl",
        [
            ("M115\n", ["ok FIRMWARE_NAME:Klipper\n"]),
            ("M105\n", ["ok B:20 /0 T0:20 /0\n"]),
        ],
    )
    serial = TraceSerial(path)

    serial.write(b"M105\n")

    assert serial.readline() == b"ok B:20 /0 T0:20 /0\n"
    with pytest.raises(AssertionError) as excinfo:
        serial.assert_complete()
    message = str(excinfo.value)
    assert "expected 'M115'" in message
    assert "got 'M105'" in message


def test_trace_replay_reports_unexpected_and_unsent_commands(tmp_path):
    path = _write_trace(tmp_path / "trace.jsonl", [("M115\n", ["ok\n"])])
    serial = TraceSerial(path)

    serial.write(b"M115\n")
    assert serial.readline() == b"ok\n"
    serial.write(b"M999\n")
    assert serial.readline() == b"ok\n"

    with pytest.raises(AssertionError) as excinfo:
        serial.assert_complete()
    assert "unexpected command 'M999'" in str(excinfo.value)

    unsent = TraceSerial(path)
    with pytest.raises(AssertionError) as excinfo:
        unsent.assert_complete()
    assert "not replayed" in str(excinfo.value)
    assert "M115" in str(excinfo.value)


@pytest.mark.parametrize(
    ("records", "message"),
    [
        ([{"type": "tx", "t": 0, "data": "M115\n"}], "header"),
        ([_header(format="wrong")], "unsupported trace format"),
        ([_header(version=2)], "unsupported trace version"),
        ([_header(sanitized="yes")], "sanitized must be a boolean"),
        ([_header(captured="")], "captured"),
        (
            [
                _header(),
                {"type": "tx", "t": 5, "data": "M115\n"},
                {"type": "rx", "t": 4, "data": "ok\n"},
            ],
            "goes backwards",
        ),
        (
            [_header(), {"type": "noise", "t": 0, "data": "x"}],
            "unsupported event type",
        ),
        ([_header(), {"type": "tx", "t": 0}], "needs data"),
        ([_header(), {"type": "tx", "t": "0", "data": "M115\n"}], "number"),
        ([_header(), {"type": "event", "t": 0}], "needs a name"),
    ],
)
def test_malformed_trace_is_rejected(records, message):
    with pytest.raises(TraceFormatError, match=message):
        parse_trace_lines("\n".join(json.dumps(record) for record in records))


def test_empty_trace_is_rejected():
    with pytest.raises(TraceFormatError, match="empty"):
        parse_trace_lines("   \n")


def test_serial_log_converter_builds_a_sanitised_trace(tmp_path):
    log = tmp_path / "serial.log"
    log.write_text(
        "\n".join(
            [
                "2026-01-02 03:04:05,000 - Enabling serial logging",
                "2026-01-02 03:04:05,100 - >>> M115",
                "2026-01-02 03:04:05,112 - <<< ok FIRMWARE_NAME:Klipper",
                "2026-01-02 03:04:05,120 - >>> M117 IP 192.168.1.70",
                "2026-01-02 03:04:05,124 - <<< ok",
                "2026-01-02 03:04:05,130 - Disabling serial logging",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "trace.jsonl"
    script = (
        Path(__file__).resolve().parents[3] / "tools" / "dev" / ("serial_log_to_trace.py")
    )
    base_command = [
        sys.executable,
        str(script),
        str(log),
        str(output),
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
    ]

    completed = subprocess.run(
        [
            *base_command,
            "--redact",
            r"192\.168\.1\.70=192.0.2.10",
            "--sanitized",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    trace = load_trace(output)
    assert trace.header["sanitized"] is True
    assert trace.header["source"] == "serial.log"
    assert [event.type for event in trace.events] == ["tx", "rx", "tx", "rx"]
    assert [event.t_ms for event in trace.events] == [0, 12, 20, 24]
    assert trace.exchanges[0].tx == "M115\n"
    assert trace.exchanges[0].rx == b"ok FIRMWARE_NAME:Klipper\n"
    assert trace.exchanges[1].tx == "M117 IP 192.0.2.10\n"
    assert "192.168." not in output.read_text(encoding="utf-8")

    unsanitized = subprocess.run(
        [*base_command, "--redact", r"192\.168\.1\.70=192.0.2.10"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert unsanitized.returncode == 0, unsanitized.stderr
    assert load_trace(output).header["sanitized"] is False


def test_serial_log_converter_scrub_replaces_common_identifiers(tmp_path):
    log = tmp_path / "serial.log"
    log.write_text(
        "\n".join(
            [
                "2026-01-02 03:04:05,000 - >>> M115",
                "2026-01-02 03:04:05,010 - <<< ok UUID:12345678-"
                "1234-5678-1234-567812345678",
                "2026-01-02 03:04:05,020 - <<< ok IP:10.0.0.42 MAC:aa:bb:cc:dd:ee:ff",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "trace.jsonl"
    script = (
        Path(__file__).resolve().parents[3] / "tools" / "dev" / ("serial_log_to_trace.py")
    )
    completed = subprocess.run(
        [
            sys.executable,
            str(script),
            str(log),
            str(output),
            "--firmware-family",
            "Klipper",
            "--firmware-version",
            "test",
            "--printer",
            "Bench",
            "--host-os",
            "linux",
            "--scrub",
            "--sanitized",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    text = output.read_text(encoding="utf-8")
    assert "10.0.0.42" not in text
    assert "12345678-1234-5678-1234-567812345678" not in text
    assert "aa:bb:cc:dd:ee:ff" not in text
    assert "192.0.2.10" in text
    assert "00000000-0000-0000-0000-000000000000" in text
    assert "00:00:00:00:00:00" in text


def test_serial_log_converter_rejects_bad_input(tmp_path):
    script = (
        Path(__file__).resolve().parents[3] / "tools" / "dev" / ("serial_log_to_trace.py")
    )
    log = tmp_path / "serial.log"
    output = tmp_path / "trace.jsonl"
    base = [
        sys.executable,
        str(script),
        str(log),
        str(output),
        "--firmware-family",
        "Klipper",
        "--firmware-version",
        "test",
        "--printer",
        "Bench",
    ]

    log.write_text(
        "2026-01-02 03:04:05,000 - Enabling serial logging\n", encoding="utf-8"
    )
    empty = subprocess.run(base, check=False, capture_output=True, text=True)
    assert empty.returncode != 0
    assert "no >>> or <<< traffic lines" in empty.stderr

    log.write_text(
        "\n".join(
            [
                "2026-01-02 03:04:05,100 - >>> M115",
                "2026-01-02 03:04:05,050 - <<< ok",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    backwards = subprocess.run(base, check=False, capture_output=True, text=True)
    assert backwards.returncode != 0
    assert "timestamps go backwards" in backwards.stderr

    bad_redact = subprocess.run(
        [*base, "--redact", "missing-equals"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert bad_redact.returncode != 0
    assert "REGEX=REPLACEMENT" in bad_redact.stderr


@pytest.fixture
def replay_machine_factory(monkeypatch):
    events = RecordingEventManager()
    monkeypatch.setattr(comm, "eventManager", lambda: events)

    def valid_file_type(filename, type=None, **kwargs):
        if not filename:
            return False
        suffix = Path(filename).suffix.lower()
        return suffix in {".g", ".gco", ".gcode"}

    monkeypatch.setattr(comm, "valid_file_type", valid_file_type)

    created: list[MachineComHarness] = []

    def factory(serial):
        harness = MachineComHarness(serial=serial)
        harness.events = events
        created.append(harness)
        return harness

    yield factory

    for harness in reversed(created):
        harness.close()


def test_klipper_handshake_trace_drives_machinecom(replay_machine_factory):
    trace = load_trace(FIXTURE_DIR / "klipper" / "connect_handshake.jsonl")
    serial = TraceSerial(trace)
    machine = replay_machine_factory(serial)

    machine.start()
    assert machine.callback.wait_for_state(STATE.STATE_OPERATIONAL)
    assert machine.wait_for_firmware()

    # The captured session includes two commands the OctoPrint server sends
    # after MachineCom is up: initialise the SD card and show the LAN address.
    machine.comm.sendCommand("M21")
    machine.comm.sendCommand("M117 IP 192.0.2.10")
    deadline = time.monotonic() + 2
    while serial.remaining_commands and time.monotonic() < deadline:
        time.sleep(0.01)
    machine.close()

    serial.assert_complete()
    assert machine.callback.firmware_info
    firmware_name, firmware_data = machine.callback.firmware_info[-1]
    assert firmware_name == "Klipper"
    assert firmware_data["FIRMWARE_VERSION"] == "v0.14.0-17-g9ef7a5b0"
