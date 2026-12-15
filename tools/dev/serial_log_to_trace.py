#!/usr/bin/env python3
"""Convert an OctoPrint/DecaPrint ``serial.log`` into a replayable trace.

Only traffic lines (``>>>`` host commands and ``<<<`` device responses) become
trace events. Timestamps are made relative to the first traffic event so the
fixture is independent of when it was captured.

Raw logs can contain private IP addresses, printer identifiers, file names or
other local data. ``--redact`` applies a regex replacement to every event, and
the header only claims ``sanitized: true`` when ``--sanitized`` is passed after
reviewing the output. See ``tests/_fixtures/serial/README.md`` for the format and
the sanitising checklist.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

TRACE_FORMAT = "decaprint-serial-trace"
TRACE_VERSION = 1

_LOG_LINE = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) - (?P<message>.*)$"
)
_TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S,%f"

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


def _parse_timestamp(text: str) -> datetime:
    return datetime.strptime(text, _TIMESTAMP_FORMAT)


def _parse_redactions(values: list[str]) -> list[tuple[re.Pattern, str]]:
    redactions = []
    for value in values:
        if "=" not in value:
            raise ValueError(f"redaction must be REGEX=REPLACEMENT, got {value!r}")
        pattern, replacement = value.split("=", 1)
        redactions.append((re.compile(pattern), replacement))
    return redactions


def convert_serial_log(
    text: str,
    *,
    firmware_family: str,
    firmware_version: str,
    printer: str,
    transport: str = "serial",
    host_os: str = "unknown",
    captured: str | None = None,
    captured_with: str | None = None,
    notes: str = "",
    sanitized: bool = False,
    scrub: bool = False,
    redactions: list[tuple[re.Pattern, str]] | None = None,
) -> list[dict]:
    """Return the header and event records for a serial log's traffic."""
    rules = list(_SCRUB_RULES) if scrub else []
    rules.extend(redactions or [])
    raw_events: list[tuple[datetime, str, str]] = []
    for raw_line in text.splitlines():
        match = _LOG_LINE.match(raw_line)
        if match is None:
            continue
        message = match.group("message")
        if message.startswith(">>> "):
            kind, data = "tx", message[4:]
        elif message.startswith("<<< "):
            kind, data = "rx", message[4:]
        else:
            continue
        for pattern, replacement in rules:
            data = pattern.sub(replacement, data)
        raw_events.append((_parse_timestamp(match.group("timestamp")), kind, data + "\n"))

    if not raw_events:
        raise ValueError("serial log contains no >>> or <<< traffic lines")

    start = raw_events[0][0]
    if captured is None:
        captured = start.date().isoformat()

    header = {
        "type": "header",
        "format": TRACE_FORMAT,
        "version": TRACE_VERSION,
        "captured": captured,
        "firmware_family": firmware_family,
        "firmware_version": firmware_version,
        "printer": printer,
        "transport": transport,
        "host_os": host_os,
        "source": "serial.log",
        "sanitized": sanitized,
    }
    if captured_with:
        header["captured_with"] = captured_with
    if notes:
        header["notes"] = notes

    records = [header]
    previous_ms = -1
    for timestamp, kind, data in raw_events:
        t_ms = round((timestamp - start).total_seconds() * 1000)
        if t_ms < previous_ms:
            raise ValueError(f"serial log timestamps go backwards at {timestamp}")
        previous_ms = t_ms
        records.append({"type": kind, "t": t_ms, "data": data})
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="serial.log to convert")
    parser.add_argument("output", type=Path, help="trace JSONL file to write")
    parser.add_argument("--firmware-family", required=True)
    parser.add_argument("--firmware-version", required=True)
    parser.add_argument("--printer", required=True)
    parser.add_argument("--transport", default="serial")
    parser.add_argument("--host-os", default="unknown")
    parser.add_argument("--captured", help="YYYY-MM-DD; defaults to the first event")
    parser.add_argument("--captured-with")
    parser.add_argument("--notes", default="")
    parser.add_argument(
        "--scrub",
        action="store_true",
        help=(
            "replace private IPv4 addresses, UUIDs and MAC addresses with "
            "documentation-safe placeholders"
        ),
    )
    parser.add_argument(
        "--redact",
        action="append",
        default=[],
        metavar="REGEX=REPLACEMENT",
        help="regex replacement applied to every event; may be repeated",
    )
    parser.add_argument(
        "--sanitized",
        action="store_true",
        help="confirm the output has been reviewed and contains no private data",
    )
    args = parser.parse_args(argv)

    try:
        redactions = _parse_redactions(args.redact)
        records = convert_serial_log(
            args.log.read_text(encoding="utf-8"),
            firmware_family=args.firmware_family,
            firmware_version=args.firmware_version,
            printer=args.printer,
            transport=args.transport,
            host_os=args.host_os,
            captured=args.captured,
            captured_with=args.captured_with,
            notes=args.notes,
            sanitized=args.sanitized,
            scrub=args.scrub,
            redactions=redactions,
        )
    except (OSError, ValueError, re.error) as exc:
        parser.error(str(exc))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n",
        encoding="utf-8",
    )
    print(
        f"Wrote {len(records) - 1} events to {args.output} (sanitized={args.sanitized})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
