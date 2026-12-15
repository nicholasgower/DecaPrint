"""Tests for the development serial capture wrapper."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import serial as pyserial
from _fakes.serial import FakeSerial
from _fakes.serial_trace import load_trace

_SCRIPT = Path(__file__).resolve().parents[3] / "tools" / "dev" / "serial_capture.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("serial_capture_dev", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_capturing_serial_records_both_directions(tmp_path):
    module = _load_module()
    trace_path = tmp_path / "capture.jsonl"
    writer = module.TraceWriter(
        trace_path,
        firmware_family="Klipper",
        firmware_version="v0.14.0",
        printer="Bench",
        host_os="linux",
    )
    wrapped = FakeSerial()
    serial = module.CapturingSerial(wrapped, writer)

    serial.write(b"M105\n")
    wrapped.feed(b"ok B:20 /0 T0:21 /0\n")
    assert serial.readline() == b"ok B:20 /0 T0:21 /0\n"
    serial.close()
    serial.close()

    trace = load_trace(trace_path)
    assert trace.header["format"] == "decaprint-serial-trace"
    assert trace.header["sanitized"] is False
    assert trace.header["firmware_family"] == "Klipper"
    assert [event.type for event in trace.events] == [
        "event",
        "tx",
        "rx",
        "event",
    ]
    assert trace.events[0].name == "connect"
    assert trace.exchanges[0].tx == "M105\n"
    assert trace.exchanges[0].rx == b"ok B:20 /0 T0:21 /0\n"
    assert trace.events[-1].name == "disconnect"


def test_trace_writer_scrubs_configured_identifiers(tmp_path):
    module = _load_module()
    trace_path = tmp_path / "scrubbed.jsonl"
    writer = module.TraceWriter(trace_path, scrub=True)
    writer.record("rx", "IP:192.168.1.20 MAC:aa:bb:cc:dd:ee:ff\n")
    writer.record("rx", b"UUID:12345678-1234-5678-1234-567812345678\n")
    writer.record("rx", "")
    writer.close()

    text = trace_path.read_text(encoding="utf-8")
    assert "192.168.1.20" not in text
    assert "aa:bb:cc:dd:ee:ff" not in text
    assert "12345678-1234-5678-1234-567812345678" not in text
    lines = [json.loads(line) for line in text.splitlines()]
    assert len(lines) == 3


def test_serial_factory_is_inert_without_environment(monkeypatch):
    module = _load_module()
    monkeypatch.delenv("DECAPRINT_SERIAL_CAPTURE", raising=False)

    assert module.serial_factory(None, "PORT", 115200, 10.0) is None


def test_serial_factory_wraps_the_real_port_when_enabled(tmp_path, monkeypatch):
    module = _load_module()
    trace_path = tmp_path / "factory.jsonl"
    monkeypatch.setenv("DECAPRINT_SERIAL_CAPTURE", str(trace_path))
    monkeypatch.setenv("DECAPRINT_SERIAL_CAPTURE_FIRMWARE_FAMILY", "Klipper")
    monkeypatch.setenv("DECAPRINT_SERIAL_CAPTURE_SCRUB", "1")

    created = []

    class OpenedSerial(FakeSerial):
        def __init__(self, port, baudrate, timeout):
            super().__init__(read_timeout=timeout)
            self.port = port
            self.baudrate = baudrate
            created.append(self)

    monkeypatch.setattr(pyserial, "Serial", OpenedSerial)

    serial = module.serial_factory(None, "BENCH", 115200, 10.0)

    assert isinstance(serial, module.CapturingSerial)
    assert created and created[0].port == "BENCH"
    assert serial.timeout == 10.0
    serial.write(b"M115\n")
    created[0].feed(b"ok FIRMWARE_NAME:Klipper IP:10.0.0.5\n")
    assert serial.readline() == b"ok FIRMWARE_NAME:Klipper IP:10.0.0.5\n"
    serial.close()
    trace = load_trace(trace_path)
    assert trace.header["firmware_family"] == "Klipper"
    assert "10.0.0.5" not in trace_path.read_text(encoding="utf-8")
    assert "192.0.2.10" in trace_path.read_text(encoding="utf-8")
