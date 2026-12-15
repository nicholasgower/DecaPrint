# Recorded serial traces

Traces are real host/device serial conversations captured from a printer, stored
as JSON Lines and replayed in pull-request tests by
`tests/_fakes/serial_trace.py`. They prove DecaPrint against firmware traffic it
did not invent; keep them small and focused on one scenario.

## Format

The first line is a header object:

```json
{
    "type": "header",
    "format": "decaprint-serial-trace",
    "version": 1,
    "captured": "2026-12-15",
    "firmware_family": "Klipper",
    "firmware_version": "v0.14.0-17-g9ef7a5b0",
    "printer": "Ender 3 V2 Neo",
    "transport": "serial",
    "host_os": "linux",
    "source": "serial.log",
    "sanitized": true,
    "notes": "Idle reconnect handshake."
}
```

Required header fields are `captured`, `firmware_family`, `transport`,
`host_os` and the boolean `sanitized`. `firmware_version`, `printer`,
`captured_with` and `notes` are expected on committed fixtures.

Each following line is an event with a non-decreasing relative timestamp in
milliseconds:

- `{"type":"tx","t":0,"data":"M115\n"}` — bytes the host wrote to the printer.
- `{"type":"rx","t":12,"data":"ok FIRMWARE_NAME:Klipper\n"}` — bytes the printer
  sent back.
- `{"type":"event","t":0,"name":"connect"}` — optional session marker such as
  `connect` or `disconnect`; markers do not affect command replay.

Data preserves the original bytes as text, including line endings, partial
lines and noise. Timestamps are diagnostics and the basis for later timing
faults; replay itself does not sleep.

## Replay semantics

`TraceSerial` matches host writes against `tx` records in order after stripping
line numbers (`N123`) and checksums (`*45`) and collapsing whitespace. A matched
exchange returns every recorded `rx` chunk for that command. The replay records a
mismatch when the host sends an unexpected command or stops before all recorded
exchanges are used, and `assert_complete()` turns either into a readable test
failure.

## Capture and sanitising

1. Enable **Settings → Serial Connection → Log communication to serial.log** (or
   set `plugins.serial_connector.log: true` through the settings API).
2. Reproduce one scenario with the smallest commands that show it. Turn logging
   off again afterwards.
3. Download `serial.log` (OctoPrint/DecaPrint: `/downloads/logs/serial.log`) and
   convert it:

```bash
python tools/dev/serial_log_to_trace.py serial.log \
    tests/_fixtures/serial/klipper/example.jsonl \
    --firmware-family Klipper --firmware-version v0.14.0 \
    --printer "Ender 3 V2 Neo" --host-os linux --captured 2026-12-15 \
    --scrub --redact '192\.168\.\d+\.\d+=192.0.2.10' --sanitized
```

The converter only emits `>>>` and `<<<` traffic lines. It refuses timestamps
that go backwards and writes `sanitized: false` unless `--sanitized` is passed.
`--scrub` replaces private IPv4 addresses, UUIDs and MAC addresses with
documentation-safe placeholders; `--redact` adds project-specific replacements.
Always inspect the output afterwards.

Before committing a trace, review every line and remove or redact:

- printer serial numbers, UUIDs and firmware build identifiers that identify a
  person's device;
- private LAN IPs, MAC addresses, host names and filesystem paths — use the
  documentation ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`);
- user file names or job names — prefer synthetic names on the bench;
- any API key, token or password, even in a command that should not carry one.

Do not commit a trace whose header still says `"sanitized": false`; the fixture
integrity test rejects it. Keep fixtures under 64 KiB and trim unrelated idle
traffic.

## Capturing with the serial factory hook

`tools/dev/serial_capture.py` is a development-only `serial_factory` hook
handler. Leave `DECAPRINT_SERIAL_CAPTURE` unset and it returns `None`, so
DecaPrint opens the port normally. Set it to a trace path to wrap the real port
and record traffic:

```bash
DECAPRINT_SERIAL_CAPTURE=/tmp/bench-trace.jsonl \
DECAPRINT_SERIAL_CAPTURE_FIRMWARE_FAMILY=Klipper \
DECAPRINT_SERIAL_CAPTURE_PRINTER="Ender 3 V2 Neo" \
DECAPRINT_SERIAL_CAPTURE_SCRUB=1
```

The trace header starts with `sanitized: false`; review the file, trim unrelated
traffic (including accumulated sessions) and set the flag only after scrubbing.

`tools/dev/serial_proxy.py` is the fault-injecting alternative: it relays
between a local virtual port and a bench printer, applies a seeded JSON fault
script and can write a trace with `--trace` in this format. See its `--help`
and module docstring for the fault schema, virtual-port setup and loopback
restrictions.

## Field regressions

Every fixed hardware-interaction bug gets a regression at the lowest tier that
reproduces it. Prefer a sanitized trace in the PR suite; use the proxy or HIL
bench when the failure needs real hardware, timing or a physical fault. A new
hardware-facing feature or boundary hook adds a row to the scenario catalogue in
`docs/development/hardware-testing-roadmap.md` and at least one automated
scenario before it is considered done. No new fixture may carry
`"sanitized": false`.

## Existing traces

- `klipper/connect_handshake.jsonl` — reconnect handshake from an Ender 3 V2 Neo
  running Klipper through DecaPrint/OctoPrint; includes the repeated hello, `M115`
  firmware report, `M21` SD initialisation and an unknown `M117`.
- `klipper/basic_queries.jsonl` — idle `M115`, `M105` and `M114` queries with
  Klipper's single-line temperature report.
- `klipper/status_queries.jsonl` — idle `M119` endstop state, `M20` SD listing,
  `M114` position and `M105` temperature queries; SD filenames are synthetic.

`serial.log` accumulates several sessions; trim to the scenario being captured
before committing, or use a fresh log file on the bench.

## Adding a trace to the suite

Any `*.jsonl` file under this directory is automatically picked up by
`tests/plugins/serial_connector/test_recorded_traces.py`. The parametrized tests
check the header, sanitisation rules and size, replay every exchange through
`TraceSerial`, and drive the real `MachineCom` against the Klipper handshake
trace.
