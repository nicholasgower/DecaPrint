# Hardware testing roadmap

Status: in progress · Owner: TBD · Last reviewed: 2026-12-15

The Python suite is in good shape by software measures: roughly 5,500 tests, about
80% combined coverage and 72% branch coverage, plus mutation baselines for the
G-code interpreter and the serial streaming loop. None of those numbers measure
whether DecaPrint actually works with a real printer.

This roadmap is about the boundary between DecaPrint and physical hardware: serial
ports, USB devices, firmware dialects, timing, motion, heaters and power loss. It
does not chase another coverage percentage. Hardware compatibility is measured in
scenarios that must pass on real firmware, with faster software-only tiers that
catch most regressions before a machine moves. The bench setup, supervision,
physical prints, failure triage and release sign-off that require a person are
planned separately in
[hardware-testing-human-roadmap.md](hardware-testing-human-roadmap.md).

It complements [testing-roadmap.md](testing-roadmap.md) through
[testing-roadmap-4.md](testing-roadmap-4.md). Those passes deliberately left
hardware out ("no hardware-in-the-loop matrix" in pass 2 and pass 3).

## Why this exists

The existing tests exercise protocol logic against a virtual device:

- `tests/_fakes/serial.py` replaces `serial.Serial` with an in-memory queue.
- The bundled `virtual_printer` implements one friendly firmware model with
  scripted `!!DEBUG:` faults.
- `tests/plugins/serial_connector/` drives the real `MachineCom` state machine
  against those doubles.

That is the right foundation for fast PR feedback, but both doubles share
assumptions with the code under test:

- `FakeSerial` bypasses pyserial, the USB CDC driver, the operating system's
  serial stack and every real latency.
- The virtual printer is one firmware dialect, not Marlin, Klipper, RepRapFirmware
  or a vendor fork.
- No hardware test covers re-enumeration, USB drops, controller resets, power
  loss, firmware timing, real motion, real heaters or SD card behaviour.

Hardware interaction is business-critical because the failure mode is expensive:
a protocol bug stops a print, corrupts a job, leaves heaters or motion in an
unknown state, or makes an installation look broken. Real-print testing is slow,
so most discovery has to happen in seconds-long tests, with hardware reserved for
what software genuinely cannot prove.

Recent fork work makes the gap more urgent: resume from a G-code line, upload
compression and resume, connection VID/PID profiles, and timed cancel confirmation
all touch the printer boundary. Each needs a scenario that proves the inherited
behaviour still holds on real devices.

## What is invisible today

| Surface | Covered by today | Still invisible |
| --- | --- | --- |
| Framing, checksums, resends | `FakeSerial`, virtual printer | OS serial buffering, USB latency, half-written lines, `ok` timing |
| Handshake and firmware detection | Scripted firmware strings | Real `M115` variants, boot noise, line endings, busy startup |
| Connection lifecycle | Fake close/reopen | USB re-enumeration, COM/tty renames, permissions, autoconnect |
| Job control | Protocol state machine | Real firmware `action:` commands, pause triggers, emergency parser |
| Temperature | Parser and polling tests | Auto-report cadence, blocking `M109`/`M190`, multi-extruder, chamber |
| SD operations | Scripted `M20`/`M27`/`M33` | Firmware SD quirks, real progress reporting, cancel/reset |
| Power loss and resume | In-memory recovery tests | Controller reset, power cut, resume from a line on real firmware |
| Throughput and timing | Queued fake replies | Buffer starvation, slow firmware, long-move timing |
| Host serial stack | None | Windows COM vs Linux tty, hotplug, udev, permission errors |

## Test tiers and cadence

Hardware time is the scarce resource, so it is split into four tiers. Lower tiers
run more often and catch most regressions; higher tiers prove the parts that
depend on real devices.

| Tier | Runs | Hardware needed | Budget | What it proves |
| --- | --- | --- | --- | --- |
| Recorded trace replay | Every PR | None | Under 15 s for the whole corpus | DecaPrint handles real captured firmware traffic deterministically |
| Serial proxy and fault injection | Nightly | Bench printer through proxy | Under 10 min per family | Recovery from delayed, dropped, corrupted or disconnected bytes against real firmware |
| Hardware-in-the-loop smoke | Nightly | Dedicated bench | Under 10 min per family | Real ports, real firmware, safe motion and thermal commands |
| Physical print acceptance | Release candidate, quarterly | Printer with filament | One small print per family, 20-30 min | Full job, heaters, extrusion, pause/resume and completion |

## Supported matrix

This matrix defines which combinations have evidence, not which printers DecaPrint
supports. A combination is only "supported by the hardware gate" once every cell
for its tier has a test and a recorded result.

| Priority | Family | Representative bench | Traces | Proxy | HIL smoke | Full print |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Marlin 2.x | Ender-class 32-bit controller board | required | required | required | release candidate |
| 1 | Klipper | Raspberry Pi host + MCU board | required | required | required | release candidate |
| 2 | RepRapFirmware | Duet board or supported SBC setup | target | target | target | optional |
| 2 | Prusa firmware (Marlin fork) | Prusa-class printer | target | target | target | optional |
| 3 | Other vendor forks | When hardware is available | opportunistic | opportunistic | optional | optional |

Tier 1 is fixed for the first pass. Tier 2 is added once Tier 1 is stable and the
hardware is available; do not let a long wish list delay the first bench.

## Phase overview

| Phase | Focus | Depends on | Estimate |
| --- | --- | --- | --- |
| H0 | Scope, risk map and support matrix | - | 2-3 days |
| H1 | Trace capture and deterministic replay | H0 | 8-10 days |
| H2 | Serial proxy and fault injection | H0, H1 trace format | 5-7 days |
| H3 | HIL bench and smoke suite | H0; hardware procurement starts in H0 | 8-12 days |
| H4 | CI, release gate and visibility | H1, H2, H3 | 4-6 days |
| H5 | Corpus growth and field regressions | H4 | 2-3 days per quarter |

Total is roughly 27-38 engineer-days plus hardware procurement and lead time.
H1 and H2 can start before the bench is delivered because both use software-only
unit tests and the shared trace format. Hardware procurement is on the critical
path for H3, so order it during H0.

## Phase H0 - Scope, risk map and support matrix

**Goal:** agree what "hardware works" means, which devices are in scope, and which
failures block a release.

### Work

- Confirm the Tier 1 and Tier 2 matrix above and name an owner for each bench
  combination.
- Walk the hardware-facing surfaces and list each scenario in the catalogue below:
  `serial_comm.py` handshake/streaming/resend loop, `connector.py` lifecycle,
  `printer/standard.py` job control, serial port discovery, and the public hooks
  plugins use at the boundary (`serial_factory`, `additional_port_names`,
  `firmware_info`, action command hooks, `printer_factory`).
- Record the recent DecaPrint changes that need characterization on hardware:
  resume from G-code line, upload compression and resume, connection VID/PID
  profiles and timed cancel confirmation.
- Decide the safety policy for the bench: what runs with heaters disabled, what
  requires supervision, and how power is removed on teardown or failure.
- Decide where traces live and how they are sanitized. Raw traces are never
  committed or published before scrubbing.
- Order bench hardware: host, USB hub or switch, controller boards, power relay
  and safety equipment.

### Acceptance

- Every scenario in the catalogue maps to at least one test tier or has an
  explicit "not tested" reason.
- Each Tier 1 matrix row has an owner, a bench location and a target date.
- The safety policy is written down and reviewed before any heated test runs.

## Phase H1 - Recorded traces and deterministic replay

**Goal:** real firmware conversations become fast, deterministic PR tests.

### Trace format

Define a versioned, documented format (JSON Lines or equivalent) under
`tests/_fixtures/serial/` with a short README:

- header: schema version, capture date, firmware family and version, board,
  transport, host OS, DecaPrint commit, and a sanitized flag;
- events: connect/disconnect with port metadata and baud rate, transmit bytes,
  receive bytes, and relative timestamps in milliseconds;
- exact bytes, including line endings, noise and partial lines, not decoded
  strings;
- a size budget per fixture and a rule that traces are trimmed to the scenario
  being tested.

### Work

- Add a development-only capture helper under `tools/dev/` that wraps a real
  serial port, preferably through the existing `serial_factory` hook so no
  production code path needs to change. It records the format above.
- Add a converter for existing `serial.log` captures as a best-effort source for
  field bugs, with a clear warning that its timestamps are coarser.
- Implement `TraceSerial` next to `tests/_fakes/serial.py`. It should parse a
  trace into host-write/device-response exchanges and autonomous events:
  - match a host command (ignoring line number and checksum) to the recorded
    response and return that response with the configured delay;
  - replay unsolicited output such as temperature reports and action messages on
    a controlled timeline, not wall-clock sleeps;
  - fail with a readable diff when the host sends an unexpected command or stops
    sending one the trace expects.
- Add `tests/plugins/serial_connector/test_recorded_traces.py`, parametrized over
  the corpus. Assert end state, event order and the host command trace.
- Record the first corpus for every Tier 1 family: cold connect and
  identification, a short streamed print with temperature polling, pause/resume
  and cancel, a resend or checksum correction, a firmware error, a disconnect, and
  SD listing/print where the board supports it. Use small files from
  `tests/_fixtures/gcode/`.
- Add a trace integrity test: metadata present, size within budget, no
  unsanitized identifiers, and no fixture that fails to parse.

### Acceptance

- The whole trace corpus runs in the default PR suite in under 15 seconds and
  requires no hardware, network or hidden environment.
- Every Tier 1 family has handshake, short print, control-transition and fault
  traces.
- A deliberate change to the host command stream fails replay or produces a
  reviewed diff; silent drift is not possible.
- Trimming and sanitizing a trace is documented and exercised by a test.

## Phase H2 - Serial proxy and fault injection

**Goal:** make real firmware misbehave in repeatable ways without unplugging a
cable by hand.

### Work

- Add `tools/dev/serial_proxy.py`: a loopback-only relay between DecaPrint and a
  real printer. It records the H1 trace format and accepts a deterministic fault
  script.
- Provide documented virtual-port setups per OS (a PTY pair on Linux, a virtual
  COM pair on Windows) so the proxy can be exercised without hardware in PR
  tests.
- Fault operations, each seeded and reproducible: delay bytes or a line, drop a
  byte or line, corrupt a byte, duplicate a response, truncate a line, pause
  forwarding, close and reopen the port, and toggle reset lines where the port
  supports it.
- Unit-test the proxy and each fault transform in the default suite using a
  software loopback pair. Integration runs use the bench printers nightly.
- Nightly fault scenarios: drop a byte mid-line, corrupt a checksum, hold `ok`
  past the timeout, cause a resend storm, disconnect during a print, reset the
  controller mid-print, and reconnect while the port re-enumerates. Assert
  DecaPrint's state transitions, recovery and that no job is left busy.
- Keep the proxy a development tool: bind to loopback, validate its script, and
  do not expose it in the web UI or plugin API.

### Acceptance

- Two runs of the same seeded fault script produce the same trace and outcome.
- Recorded proxy traffic round-trips through the H1 replayer.
- At least the fault scenarios above run nightly against Tier 1 firmware.
- The proxy adds no protocol behaviour of its own; passthrough mode is covered by
  a smoke test on each bench family.

## Phase H3 - HIL bench and smoke suite

**Goal:** a small, safe, repeatable bench runs real hardware tests unattended for
the scenarios that need a real device.

### Bench hardware

| Role | Example | Notes |
| --- | --- | --- |
| Bench host | Linux mini PC or Raspberry Pi 5 | Dedicated runner account; no personal data |
| USB control | Powered hub with per-port power switching | For disconnect and re-enumeration tests |
| Marlin controller | Ender-class board running Marlin 2.x | One board per firmware family avoids reflashing |
| Klipper target | Raspberry Pi host plus MCU board | Can share the host class with the bench host if isolated |
| Power control | Relay or smart plug for the controller supply | Teardown opens the relay |
| Safety | Fireproof surface, fuses, emergency stop, smoke alarm | Required before any heated test |

Heaters stay off in protocol and motion tests. Heaters, hotend and bed only run in
supervised thermal scenarios with the printer's thermal-runaway protection
configured, a fire-safe setup and an operator present. Never rely on software
teardown alone: the bench also has a physical power cut.

### Work

- Add a `tests/hardware/` suite marked `hardware` and excluded from the default
  `pytest` run, like `http_api`.
- Build one `HardwareBench` fixture that opens the real port through the existing
  server and printer fixtures in `tests/_fakes/server.py` and
  `tests/plugins/serial_connector/` rather than growing a second harness.
- Implement smoke scenarios on the bench:
  - connect, identify firmware and read temperature;
  - home and jog with safe limits;
  - stream a dry-run G-code file with no extrusion and heaters off;
  - pause, resume and cancel a running job;
  - send emergency stop and confirm heaters are off;
  - list and select an SD file where supported;
  - cut controller power, restore it and reconnect; cover resume-from-line where
    the firmware supports recovery;
  - optionally route the same run through the H2 proxy for fault scenarios.
- Make teardown unconditional and assert it: heaters off, steppers disabled, port
  closed, bench relay open, and trace plus DecaPrint logs saved as artifacts.
  A failed test must still leave the bench safe.
- Document the bench in `docs/development/hardware-bench.md`: wiring, ports,
  commands, safety checks, lockout and recovery procedure.
- Set a strict per-test and per-suite timeout, and ensure the lock prevents two
  runs using the same printer at once.

### Acceptance

- One command on the bench runs the Tier 1 smoke suite in under 10 minutes per
  family and leaves the bench in a verified safe state, including after failure.
- Each Tier 1 family passes the smoke suite on the bench.
- A failed scenario saves its trace, serial log and test log for diagnosis.
- No heated test can start without the safety configuration present.

## Phase H4 - CI, release gate and visibility

**Goal:** hardware results are visible, scheduled and part of shipping without
putting hardware on every pull request.

### Work

- Add a scheduled workflow (nightly plus manual dispatch) that runs the proxy
  fault suite and the HIL smoke suite on a self-hosted bench runner. Upload the
  trace, logs and summary as artifacts and add a job-summary line.
- Serialise bench jobs with a concurrency group and fail clearly if the bench is
  offline.
- **Never run untrusted pull-request or fork code on a bench runner.** Trigger
  only from scheduled runs on the default branch and protected release tags; give
  the runner least privilege and no repository secrets it does not need. Withhold
  approval for any workflow change that adds a PR trigger to a hardware job.
- Add a release checklist step: Tier 1 proxy and smoke suites green, one physical
  print per Tier 1 family completed, results recorded in
  `docs/development/hardware-test-results.md` with date, commit, firmware and
  artifact link. A failure blocks the release for the affected family unless a
  known issue with owner and workaround is recorded.
- Treat a red nightly hardware job like a red main build: triage within one
  working day. New hardware scenarios must pass five consecutive scheduled runs
  before they can block a release.
- Add a small status table or badge in the bench documentation and link the
  workflow from this roadmap.

### Acceptance

- The scheduled workflow runs against each Tier 1 family and publishes logs and
  artifacts.
- An injected disconnect in the proxy suite fails the scheduled job; the same
  run passes when the fault script is removed.
- No hardware job can be triggered by an external pull request.
- The release checklist links the current matrix result.

## Phase H5 - Corpus growth and field regressions

**Goal:** the corpus gets stronger from real failures instead of slowly going
stale.

### Work

- Rule: every fixed hardware-interaction bug gets a regression at the lowest
  usable tier. Prefer a sanitized recorded trace in the PR suite; use the proxy or
  bench when the failure genuinely needs real hardware or timing.
- Add a scenario row and a trace or HIL case for every new hardware-facing feature
  or hook, before the feature is considered done.
- Sanitize field `serial.log` captures with the documented scrubber and convert
  them when the timestamps are good enough. Synthetic files and test printers on
  the bench avoid most privacy issues in the first place.
- Expand to Tier 2 families when hardware is available, and record any gap in the
  matrix explicitly instead of leaving it implied.
- Re-run the physical print acceptance quarterly and after any change to serial,
  connection or job-control code. Re-check mutation sampling for
  `serial_comm.py` and `connector.py` when that work lands.

### Acceptance

- No hardware-interaction bug fix ships without a regression at trace, proxy or
  bench level.
- Every new boundary hook or feature has a scenario and an owner.
- The trace corpus stays under its default-suite time budget; large or redundant
  fixtures are trimmed rather than silently skipped.

## Scenario catalogue

The table below is the source of truth for what must be covered. A check means the
tier is required; a dash means it is intentionally out of scope for that tier.

| Scenario | Trace replay (PR) | Proxy (nightly) | HIL smoke (nightly) | Physical print (release) |
| --- | --- | --- | --- | --- |
| Cold connect, banner and firmware identification | yes | yes | yes | - |
| Wrong baud, busy startup and retry | yes | yes | yes | - |
| Streamed print completes | yes | yes | dry-run | yes |
| Resend storm, checksum and line-number errors | yes | yes | yes | - |
| Long job timing and buffer pressure | yes | yes | dry-run | yes |
| Pause, resume and cancel | yes | yes | yes | yes |
| Emergency stop and heater shutdown | yes | yes | dry-run | - |
| Temperature report, offsets, `M109`/`M190` | yes | yes | safe thermal | yes |
| Firmware thermal error path | yes | - | simulated | - |
| Homing, jog and endstop handling | yes | yes | yes | yes |
| SD list, select, print and cancel | yes | yes | if supported | - |
| USB disconnect, replug and reset | yes | yes | yes | - |
| Controller power loss and recovery | yes | simulated | yes | - |
| Port enumeration, VID/PID and autoconnect | - | - | yes | - |
| Host action commands and pause triggers | yes | yes | yes | - |
| Resume from G-code line | yes | yes | yes | - |

## Existing building blocks

Reuse these instead of adding parallel doubles:

- `tests/_fakes/serial.py`: in-memory pyserial surface; add the trace-driven
  variant beside it.
- `tests/plugins/serial_connector/`: protocol loop, failure modes, debug command
  matrix and resume tests.
- `virtual_printer`: scripted firmware faults and `!!DEBUG:` scenarios for
  software-only cases.
- `tests/_fakes/server.py`, `app.py`, `events.py`, `plugins.py`: server and
  recording harnesses for in-process bench scenarios.
- `tests/_fixtures/gcode/`: small deterministic print files.
- `serial.log` and the serial connector's `serial_factory` hook: capture and proxy
  attach points.
- `tools/dev/`: home for capture, proxy and bench helper scripts.

## Safety, security and data handling

- Default all bench jobs to heaters off, extrusion disabled and steppers released
  on teardown. Heated or extruding runs are supervised, fire-safe and separately
  marked.
- Give the bench an independent physical power cut and emergency stop; software
  teardown is an assertion, not the only safeguard.
- Bind capture and proxy helpers to loopback, reject paths outside the test
  workspace and do not expose them in the application.
- Never run untrusted pull-request code on a self-hosted hardware runner. Use a
  dedicated account and network for the bench.
- Scrub serial numbers, UUIDs, hostnames, MAC/IP addresses, user file names and
  other identifiers from traces before they enter the repository. Prefer
  synthetic filenames on the bench.

## Metrics

- Default PR suite stays free of hardware and adds no more than 15 seconds for
  trace replay.
- Every Tier 1 family has a complete trace set and green nightly proxy and HIL
  runs; nightly pass rate is at least 95% over a rolling 20 runs.
- Every catalogue row has at least one automated tier, and every new hardware bug
  fix carries a regression test at the appropriate tier.
- Each release candidate has a recorded Tier 1 result and one completed physical
  print per family.
- No hardware job is triggered by untrusted code, and no unsanitized trace is
  committed or uploaded as a public artifact.

## Risks

| Risk | Mitigation |
| --- | --- |
| Fire, burns or hardware damage during tests | Heaters off by default, fire-safe enclosure, fuses, emergency stop, supervised heated runs, relay power cut |
| Self-hosted runner compromised through a PR | Only scheduled default-branch and protected-tag jobs; least privilege, no secrets, dedicated account and network |
| Flaky hardware or timeouts erode trust | Bounded timeouts, deterministic reset and teardown, saved artifacts, five-run gate before release-blocking, quarantine with an issue link |
| Traces leak private data | Synthetic bench files, scrubber before commit, trace review, sanitization test |
| Trace corpus drifts after core changes | Replayer fails on unexpected host command diffs; refresh is an explicit reviewed change |
| Bench cost or maintenance stalls the work | Start with two Tier 1 families on one shared host; procurement during H0; keep H1/H2 independent of hardware |
| Slow hardware feedback | Four tiers with PR tests free of hardware; bench only for smoke and faults; full prints only per release candidate |

## Status after the implementation pass

Updated 2026-12-15. The software and documentation deliverables for H0-H5 are in
place; the remaining items need real bench hardware, a dedicated self-hosted runner
or a physical print and are marked as pending below.

| Phase | Status | Where / remaining |
| --- | --- | --- |
| H0 | Done | Support matrix, scenario catalogue and safety rules in this file; bench runbook and BOM in `docs/development/hardware-bench.md`; results gate in `docs/development/hardware-test-results.md`. Marlin/RepRapFirmware/Prusa hardware procurement remains external. |
| H1 | Mostly done; capture gaps remain | Trace format/replayer, converter, capture helper, real Klipper traces and PR tests below. Still missing real traces for short print, pause/resume/cancel, resend/firmware fault and SD print, plus Marlin-family traces. |
| H2 | Done; bench run pending | `tools/dev/serial_proxy.py` and 119 offline tests below. Live bench fault run is pending. |
| H3 | Suite and runbook done; physical bench acceptance pending | `tests/hardware/` client, smoke scenarios, runbook and results template below. One safe read-only scenario passed against the idle live Klipper printer; motion, heated, power-cycle and physical-print runs were not executed on the live printer. Marlin bench pending. |
| H4 | Workflow and gate done; first runner runs pending | `.github/workflows/hardware.yml`, `tests/test_hardware_workflow.py` and results-gate document below. Dedicated runner labels `hardware-klipper` and `hardware-marlin` must be registered before the schedule can go green. |
| H5 | Rules and scrubber in place; ongoing | Field-regression rule and `--scrub` option recorded below; corpus and physical acceptance continue per release. |

### Delivered in H1

- Trace format and fixture guide in `tests/_fixtures/serial/README.md`.
- `TraceSerial` and `load_trace` in `tests/_fakes/serial_trace.py`: command
  matching after stripping line numbers/checksums, partial-line buffering, and
  readable mismatches for unexpected, skipped or unsent exchanges.
- `tools/dev/serial_log_to_trace.py` with `--redact`, built-in `--scrub` for
  private IPv4/UUID/MAC identifiers, and an explicit `--sanitized` gate.
- `tools/dev/serial_capture.py`: development-only `serial_factory` hook wrapper
  that stays inert without `DECAPRINT_SERIAL_CAPTURE`, records the same trace
  format and scrubs identifiers when requested.
- Three real Klipper traces from the idle Ender 3 V2 Neo running
  `v0.14.0-17-g9ef7a5b0`: `klipper/connect_handshake.jsonl`,
  `klipper/basic_queries.jsonl` and `klipper/status_queries.jsonl` (SD filenames
  replaced with synthetic bench names). Only safe idle queries and a reconnect were
  used; serial logging was restored to off, and no heaters, extrusion or motion were
  commanded.
- `tests/plugins/serial_connector/test_recorded_traces.py` and
  `test_serial_capture.py`: fixture integrity/sanitisation, replay of every
  exchange, mismatch/unsent diagnostics, converter rejection and scrub paths,
  malformed trace validation, capture wrapper and the real Klipper handshake
  driving `MachineCom`.

### Delivered in H2

- `tools/dev/serial_proxy.py`: loopback-only serial relay with a versioned JSON
  fault script (delay, drop, corrupt, duplicate, truncate, pause, disconnect,
  reset), seeded determinism, local/loopback address validation, injectable
  clock/ports and recorded trace output compatible with `load_trace`.
- `tests/plugins/serial_connector/test_serial_proxy.py`: 119 offline tests covering
  the fault engine, relay directions, trace round-trip, replayability, port
  validation, CLI and error paths. Live bench proxy runs remain pending.

### Delivered in H3

- `tests/hardware/bench.py`, `conftest.py`, `test_bench_client.py` and
  `test_smoke.py`: HTTP bench client, environment configuration, lock file,
  safety-command guard, dry-run G-code validation, relay hooks, unconditional
  teardown and artifact capture; hardware scenarios are excluded by default via the
  `hardware` marker in `pytest.ini`.
- `docs/development/hardware-bench.md`: BOM, wiring, ports, environment variables,
  scenarios, safety policy, lockout, teardown and recovery.
- `docs/development/hardware-test-results.md`: release-gate summary and pending
  result rows.
- 2026-12-15 local check on the idle Klipper printer: the read-only
  `test_connect_identify_firmware_and_temperature` scenario passed through the
  local OctoPrint API and safe teardown disconnected it; the connection was
  restored afterwards. `test_safe_query_commands` skipped because the bench port
  was not configured for auto-reconnect. This is not a dedicated-bench acceptance
  or a substitute for the pending HIL rows.

### Delivered in H4/H5

- `.github/workflows/hardware.yml`: nightly and manual only, default branch and
  protected tags only, self-hosted `hardware-klipper`/`hardware-marlin` jobs,
  loopback proxy/trace tests, JUnit/log/artifact upload, read-only permissions, no
  repository secrets and commit-pinned actions. `tests/test_hardware_workflow.py`
  pins those invariants; `docs/security.md` V71 records the audit.
- `docs/development/index.rst` links the hardware roadmap, bench runbook and
  results page; `AGENTS.md` points agents at them.
- `tests/_fixtures/serial/README.md` documents the field-regression rule and the
  scrubber; `docs/development/hardware-test-results.md` is updated per release
  candidate.

## What this roadmap deliberately does not do

- Certify electrical safety, EMC or regulatory compliance; those remain hardware
  engineering and firmware responsibilities.
- Test print quality, dimensional accuracy or slicing; those belong to G-code and
  calibration work.
- Test the internals of Marlin, Klipper or other firmware; only the wire protocol
  and observed behaviour matter here.
- Cover every printer model or community firmware fork; the matrix defines the
  evidence-backed subset.
- Put real hardware or real-time waits in pull-request CI.
- Chase a global coverage target; the existing coverage floors, `diff-cover` gate
  and mutation targets continue to apply.
