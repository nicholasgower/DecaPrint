# Hardware test results

Status: living record · Last updated: 2026-12-15

This page is the release-gate record for the hardware tiers described in
[`hardware-testing-roadmap.md`](hardware-testing-roadmap.md). Only completed runs
belong here. A scenario that has not been executed on real hardware is marked
`pending`, not inferred from offline tests.

- Runbook, safety policy and artifact handling:
  [`hardware-bench.md`](hardware-bench.md).
- Scheduled workflow and artifact upload:
  [`.github/workflows/hardware.yml`](../../.github/workflows/hardware.yml).
- One row per completed run: date, commit, firmware family/version, bench, scenario,
  result, artifact/log link and notes.
- A failure blocks the release for the affected family unless a known issue with
  owner and workaround is recorded.
- New hardware scenarios must pass five consecutive scheduled runs before they can
  block a release.
- Scrub host names, IP addresses, serial numbers and user file names from artifacts
  before linking them publicly.

## Release-gate summary

| Priority | Family         | Bench                              | Owner | Proxy fault suite | HIL smoke | Physical print | Release gate |
| -------- | -------------- | ---------------------------------- | ----- | ----------------- | --------- | -------------- | ------------ |
| 1        | Marlin 2.x     | Ender-class 32-bit board (pending) | TBD   | pending           | pending   | pending        | pending      |
| 1        | Klipper        | Ender 3 V2 Neo (idle captures)     | TBD   | pending           | pending   | pending        | pending      |
| 2        | RepRapFirmware | not acquired                       | TBD   | pending           | pending   | not required   | target       |
| 2        | Prusa firmware | not acquired                       | TBD   | pending           | pending   | not required   | target       |

The Klipper bench has idle trace-capture evidence and one safe read-only local
client scenario. The HIL suite in `tests/hardware/` was added on 2026-12-15 and its
client/teardown behaviour was verified offline against a fake HTTP server; the
read-only connect/identify/temperature scenario also passed against the idle live
Klipper printer, with teardown safely disconnecting it and the connection restored
afterwards. Motion, heated, power-cycle, pause/cancel and physical-print scenarios
have not been run on a dedicated bench yet. The Marlin bench is not configured.

## Recorded results

| Date       | Commit                     | Firmware family / version      | Bench                 | Tier / scenario                                         | Result              | Artifact / log link                                      | Notes                                                                                                                              |
| ---------- | -------------------------- | ------------------------------ | --------------------- | ------------------------------------------------------- | ------------------- | -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| 2026-12-15 | pending (base `ca909f3f2`) | Klipper `v0.14.0-17-g9ef7a5b0` | Ender 3 V2 Neo (idle) | H1 trace capture: idle reconnect handshake              | Pass (capture only) | `tests/_fixtures/serial/klipper/connect_handshake.jsonl` | Idle reconnect only. No motion, extrusion or heaters commanded. Serial logging enabled for capture and restored to off afterwards. |
| 2026-12-15 | pending (base `ca909f3f2`) | Klipper `v0.14.0-17-g9ef7a5b0` | Ender 3 V2 Neo (idle) | H1 trace capture: idle `M115` / `M105` / `M114` queries | Pass (capture only) | `tests/_fixtures/serial/klipper/basic_queries.jsonl`     | Idle queries only. No motion, extrusion or heaters commanded. HIL smoke and physical print were not run.                           |
| 2026-12-15 | pending (base `ca909f3f2`) | Klipper `v0.14.0-17-g9ef7a5b0` | Ender 3 V2 Neo (idle) | H3 read-only smoke: `test_connect_identify_firmware_and_temperature` | Pass (local check) | `tests/hardware/test_smoke.py`; artifacts under `hardware-smoke` temp dir | Idle live printer through the local API. No motion, heat or e-stop; teardown disconnected and the connection was restored. Not a dedicated-bench acceptance; the pending rows remain required. |

These rows record trace capture, replay fixtures and one safe read-only local
client check. They are not dedicated-bench HIL smoke, proxy-fault or physical-print
acceptance results. The `tests/hardware/` smoke scenarios must still be run on
each bench and recorded below.

## Pending release-gate rows

Fill every row for both Tier 1 families before a release candidate ships. Use the
`tests/hardware/test_smoke.py::<scenario>` name or the physical print description in
the scenario column.

| Date         | Commit  | Firmware family / version | Bench                 | Tier / scenario                                                  | Result  | Artifact / log link | Notes |
| ------------ | ------- | ------------------------- | --------------------- | ---------------------------------------------------------------- | ------- | ------------------- | ----- |
| `YYYY-MM-DD` | `<sha>` | Klipper `<version>`       | `<bench id/location>` | H2 proxy fault suite (nightly, green)                            | pending | `<link>`            |       |
| `YYYY-MM-DD` | `<sha>` | Klipper `<version>`       | `<bench id/location>` | H3 HIL smoke suite: one command, under 10 minutes, teardown safe | pending | `<link>`            |       |
| `YYYY-MM-DD` | `<sha>` | Klipper `<version>`       | `<bench id/location>` | Physical print acceptance: small print completed, pause/resume   | pending | `<link>`            |       |
| `YYYY-MM-DD` | `<sha>` | Marlin 2.x `<version>`    | `<bench id/location>` | H2 proxy fault suite (nightly, green)                            | pending | `<link>`            |       |
| `YYYY-MM-DD` | `<sha>` | Marlin 2.x `<version>`    | `<bench id/location>` | H3 HIL smoke suite: one command, under 10 minutes, teardown safe | pending | `<link>`            |       |
| `YYYY-MM-DD` | `<sha>` | Marlin 2.x `<version>`    | `<bench id/location>` | Physical print acceptance: small print completed, pause/resume   | pending | `<link>`            |       |

Also fill the trace-replay coverage gaps for each Tier 1 family before the corpus is
complete: short streamed print, pause/resume/cancel, resend or firmware error, and SD
list/print where supported. The current Klipper fixtures cover the idle handshake and
idle queries only.

## Current gaps (2026-12-15)

- **HIL smoke:** suite implemented in `tests/hardware/` and excluded from the default
  suite; verified offline and one safe read-only scenario passed on the idle Klipper
  printer. Remaining scenarios and Marlin bench acceptance are pending.
- **Klipper bench:** idle reconnect and query traces captured on an Ender 3 V2 Neo
  running Klipper `v0.14.0-17-g9ef7a5b0`; no motion, extrusion or heaters were
  commanded. Physical print not yet run.
- **Marlin bench:** hardware/owner not yet configured; no results.
- **Proxy fault suite:** results pending on both families.
- **Physical prints:** pending on both families; must be completed under the
  supervised, fire-safe policy in `hardware-bench.md`.
- **Thermal/heated smoke:** no heated scenario is implemented or permitted without
  `HARDWARE_ALLOW_HEAT=1`, `HARDWARE_FIRE_SAFE=1` and an operator present.

Remove or update this section when the rows above have real results. Do not record
offline fake-server runs from `tests/hardware/test_bench_client.py` as hardware
evidence.
