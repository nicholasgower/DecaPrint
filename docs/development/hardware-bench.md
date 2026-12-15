# Hardware-in-the-loop bench runbook

This page is the operator runbook for the `tests/hardware/` suite and the nightly
[scheduled hardware workflow](../../.github/workflows/hardware.yml). The roadmap is in
[`hardware-testing-roadmap.md`](hardware-testing-roadmap.md); recorded release evidence
lives in [`hardware-test-results.md`](hardware-test-results.md).

The suite talks to an already running DecaPrint/OctoPrint server over its HTTP API with
a dependency-free standard-library client (`tests/hardware/bench.py`). It never imports
printer code and never touches a serial port directly. A read-only local check of the
connect/identify/temperature scenario passed against the idle Ender 3 V2 Neo on
2026-12-15; dedicated bench runs, motion, power-cycle and physical prints remain pending.

## Bench status

| Bench   | Firmware family | Current evidence (2026-12-15)                                     | HIL smoke | Physical print |
| ------- | --------------- | ----------------------------------------------------------------- | --------- | -------------- |
| Klipper | Klipper 0.14    | Idle traces captured; safe read-only smoke passed locally (2026-12-15) | pending   | pending        |
| Marlin  | Marlin 2.x      | Bench hardware not yet configured                                 | pending   | pending        |

The workflow is defined in
[`.github/workflows/hardware.yml`](../../.github/workflows/hardware.yml). It runs
nightly and on manual dispatch only, on dedicated self-hosted Linux runners, and
uploads the test log, JUnit XML and bench artifacts. The offline client/teardown unit
tests run in the default pull-request suite; the hardware smoke scenarios do not.

## Bench hardware (BOM)

| Role              | Example                                                       | Notes                                                            |
| ----------------- | ------------------------------------------------------------- | ---------------------------------------------------------------- |
| Bench host        | Linux mini PC or Raspberry Pi 5                               | Dedicated runner account, no personal data, wired network        |
| DecaPrint server  | Same host, isolated basedir                                   | Admin API key with status, control, print and system permissions |
| USB control       | Powered hub with per-port switching                           | Needed for disconnect and re-enumeration scenarios               |
| Marlin controller | Ender-class 32-bit board running Marlin 2.x                   | One board per firmware family to avoid reflashing                |
| Klipper target    | Raspberry Pi host plus MCU board                              | May share the host class with the bench host only when isolated  |
| Power control     | Relay or smart plug on the **controller PSU**                 | Low-voltage/network controlled; never switches the bench host    |
| Safety            | Fireproof surface or enclosure, fuses, physical e-stop, alarm | Required before any heated or extruding run                      |
| Cabling           | Data-capable USB cable, strain relief, labelled ports         | Keep the cable away from mains and moving parts                  |

### Wiring

```text
mains -> RCD/fuse -> physical emergency stop -> relay/smart plug -> controller PSU
                                                                    |
                                                              controller board
                                                                     |
bench host USB -> powered hub (per-port switched) -> controller USB/serial

bench host -> low-voltage/network relay control (open = power off)
```

- The physical e-stop and relay interrupt controller power independently of
  DecaPrint and of this suite. Software teardown is an assertion, not the only
  safeguard.
- A plug-in smart plug or an isolated relay module is preferred over mains wiring.
  Mains work must be done by a qualified person and locked out before service.
- Power the controller from the switched PSU. If the board is back-powered through
  USB, verify that the relay actually removes controller power before relying on it.
- Clear the bed and gantry before motion scenarios. Remove filament or keep the
  hotend clear and cold for dry-run scenarios.

### Relay command hooks

The suite does not assume a particular relay brand. Provide two local commands:

- `HARDWARE_RELAY_OPEN_COMMAND`: cut controller power (relay open).
- `HARDWARE_RELAY_CLOSE_COMMAND`: restore controller power (relay closed).

Commands are split into arguments without a shell and executed directly. Both must
be set or neither. The fixture runs the close command before each test and the open
command unconditionally in teardown, including after failures. The open command is
also the hard backup if firmware teardown commands fail.

Examples (use your relay tool's real command):

```bash
export HARDWARE_RELAY_OPEN_COMMAND="relayctl open bench-klipper"
export HARDWARE_RELAY_CLOSE_COMMAND="relayctl close bench-klipper"
```

## Server configuration

1. Start DecaPrint with an isolated bench basedir, for example
   `octoprint -b /var/lib/decaprint-bench serve`.
2. Create an admin API key and use it as `HARDWARE_API_KEY`. Read-only scenarios use
   `/api/system/info`, which needs the `SYSTEM` permission.
3. Configure the printer profile for the attached printer (bed size, heaters, Z
   height) and select the port/baud rate matching the controller.
4. Enable **Settings -> Serial Connection -> Log communication to serial.log** (or
   set `plugins.serial_connector.log: true`). The suite fetches
   `/downloads/logs/serial.log` on teardown when available; without serial logging
   only the HTTP trace is saved. Disable serial logging after captures if not needed.
5. Do not point the bench suite at a production printer. Use a dedicated bench host
   and printer; never run it against a printer someone is using.

## Ports

- **Real port**: `/dev/serial/by-id/...` or `/dev/ttyUSB0` on Linux, `COMx` on
  Windows. Use the stable `/dev/serial/by-id/...` name where possible so a USB reset
  that renumbers `ttyUSB*` does not break reconnect. On Linux add the runner account
  to `dialout` (or the distribution's serial group).
- **Automatic port**: `HARDWARE_PORT=AUTO` lets DecaPrint discover the port. Explicit
  ports are preferred for repeatable benches and are required for power-cycle
  reconnect tests.
- **Virtual ports (software only)**: a PTY pair on Linux (`socat`) or a virtual COM
  pair on Windows (for example com0com) can connect the H2 serial proxy
  (`tools/dev/serial_proxy.py`) to DecaPrint without hardware. Virtual ports are for
  proxy development and fault runs, not a substitute for the HIL smoke suite.
- The fixtures connect through `POST /api/connection` using `HARDWARE_CONNECTOR`
  (default `serial`), `HARDWARE_PORT`, `HARDWARE_BAUDRATE` (default `115200`) and
  optional `HARDWARE_PROFILE`. A legacy pre-2.0 connection payload is retried when the
  server reports that `connector` is the missing parameter.

## Environment variables

| Variable                           | Default                    | Purpose                                                                                       |
| ---------------------------------- | -------------------------- | --------------------------------------------------------------------------------------------- |
| `HARDWARE_URL`                     | unset                      | Base URL of the bench DecaPrint server, e.g. `http://127.0.0.1:5000`                          |
| `HARDWARE_API_KEY`                 | unset                      | Admin API key; never logged or written to artifacts                                           |
| `HARDWARE_FIRMWARE_FAMILY`         | unset                      | Optional expected family; checked case-insensitively against `/api/system/info`               |
| `HARDWARE_BENCH_NAME`              | `bench`                    | Bench label written to artifact summaries                                                     |
| `HARDWARE_CONNECTOR`               | `serial`                   | Connection connector id passed to `/api/connection`                                           |
| `HARDWARE_PORT`                    | unset                      | Serial port or `AUTO`; needed to connect and to reconnect after power cycles                  |
| `HARDWARE_BAUDRATE`                | `115200`                   | Connection baud rate                                                                          |
| `HARDWARE_PROFILE`                 | unset                      | Optional printer profile id                                                                   |
| `HARDWARE_ALLOW_MOTION`            | `0`                        | Opt-in for homing, jogging, dry-run prints and pause/resume/cancel (`1`)                      |
| `HARDWARE_ALLOW_HEAT`              | `0`                        | Opt-in for heating commands; requires `HARDWARE_FIRE_SAFE=1`; not used by current smoke tests |
| `HARDWARE_FIRE_SAFE`               | `0`                        | Confirms fire-safe setup and operator supervision for heated runs                             |
| `HARDWARE_ALLOW_ESTOP`             | `0`                        | Opt-in for the emergency-stop scenario (`1`)                                                  |
| `HARDWARE_JOG_STEP_MM`             | `5.0`                      | Maximum jog distance per command in mm; hard cap `20`                                         |
| `HARDWARE_JOG_SPEED`               | `1200`                     | Jog feed rate; hard cap `3000`                                                                |
| `HARDWARE_HOME_AXES`               | `xyz`                      | Axes homed/jogged by the motion scenario (`x`, `y`, `z`)                                      |
| `HARDWARE_RELAY_OPEN_COMMAND`      | unset                      | Local command that cuts controller power; also run unconditionally in teardown                |
| `HARDWARE_RELAY_CLOSE_COMMAND`     | unset                      | Local command that restores controller power; required with the open command and in setup     |
| `HARDWARE_ARTIFACT_DIR`            | temp directory             | Where trace/serial/summary artifacts are saved; CI sets a job artifact path                   |
| `HARDWARE_LOCK_FILE`               | temp dir, URL-derived name | Exclusive lock file preventing two runs on the same printer                                   |
| `HARDWARE_FETCH_SERIAL_LOG`        | `1`                        | Fetch `/downloads/logs/serial.log` on teardown when serial logging is enabled                 |
| `HARDWARE_SD_STORAGE`              | `printer`                  | Storage key tried for SD listing; `sd` is tried as a fallback                                 |
| `HARDWARE_CONNECT_TIMEOUT`         | `60`                       | Seconds to wait for the printer to become operational                                         |
| `HARDWARE_JOB_TIMEOUT`             | `180`                      | Seconds to wait for dry-run and resumed jobs to finish                                        |
| `HARDWARE_TEARDOWN_TIMEOUT`        | `15`                       | Seconds allowed for cancel, heater verification and port-close verification                   |
| `HARDWARE_REQUEST_TIMEOUT`         | `10`                       | Per-request HTTP timeout in seconds                                                           |
| `HARDWARE_TEARDOWN_SETTLE_SECONDS` | `1.0`                      | Pause after teardown commands and heater verification before closing the port                 |
| `HARDWARE_MOTION_SETTLE_SECONDS`   | `5.0`                      | Wait after `M400` in the homing/jog scenario before checking state                            |
| `HARDWARE_BOOT_DELAY_SECONDS`      | `3.0`                      | Wait after restoring controller power before connecting                                       |
| `HARDWARE_POWER_CYCLE_TIMEOUT`     | `60`                       | Seconds to wait for the server to notice power loss and for reconnect/homing                  |
| `HARDWARE_ESTOP_TIMEOUT`           | `15`                       | Seconds to observe heaters off or disconnection after `M112`                                  |

Setting `HARDWARE_ALLOW_HEAT=1` without `HARDWARE_FIRE_SAFE=1` is a configuration
error. Only one relay command set (open without close, or the reverse) is also a
configuration error. Invalid numeric or axis values fail before any hardware call.

## Scenarios

All scenarios are in `tests/hardware/test_smoke.py`, marked `hardware`, and excluded
from the default pytest run. Each one skips with a specific reason when its
precondition is absent; none silently marks a missing bench as passed.

| Scenario test                                    | What it checks                                                                                                                     | Opt-in / precondition                                                                                                               |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `test_connect_identify_firmware_and_temperature` | Connects if needed, reads temperatures, `/api/version` and firmware identity from `/api/system/info`; requires zero heater targets | `HARDWARE_URL`, `HARDWARE_API_KEY`; `HARDWARE_PORT` if not already connected                                                        |
| `test_safe_query_commands`                       | Sends only `M115`, `M105`, `M114`, `M119` and checks operational state and no printer error                                        | Connected printer                                                                                                                   |
| `test_sd_listing_and_select_when_supported`      | Lists printer/SD storage, selects one machinecode file, verifies selection if reported, unselects it                               | Connected printer; skips if storage unavailable, unmounted or empty                                                                 |
| `test_homing_and_safe_jog`                       | Homes configured axes, jogs each axis out and back within step limits, sends `M400`, checks heaters remain off                     | `HARDWARE_ALLOW_MOTION=1`, clear bench                                                                                              |
| `test_dry_run_print_completes`                   | Uploads a generated no-extrusion/no-heat G-code file, prints it, waits for `Operational`, checks no error, deletes it              | `HARDWARE_ALLOW_MOTION=1`                                                                                                           |
| `test_pause_resume_and_cancel_dry_run`           | Starts a longer dry-run job, pauses to `Paused`, resumes to `Printing`, cancels to `Operational`                                   | `HARDWARE_ALLOW_MOTION=1`                                                                                                           |
| `test_power_cycle_and_reconnect`                 | Cuts controller power, waits until the server reports not operational, restores power, reconnects, reads temperature               | Relay pair and `HARDWARE_PORT`                                                                                                      |
| `test_resume_from_line_after_power_loss`         | Starts a dry-run job, cuts power mid-progress, restores/reconnects, homes, requests `/api/job/resume`, resumes and completes       | Relay pair, `HARDWARE_ALLOW_MOTION=1`, `HARDWARE_PORT`, `HARDWARE_HOME_AXES=xyz`; skips only if connector reports no resume support |
| `test_emergency_stop_and_confirm_heaters_off`    | With heaters off, sends `M112` and accepts either disconnected printer or zero heater targets                                      | `HARDWARE_ALLOW_ESTOP=1`; run last because the controller needs recovery                                                            |

Heated and extruding operations are intentionally not part of the current smoke
suite. `HARDWARE_ALLOW_HEAT` and `HARDWARE_FIRE_SAFE` exist so future supervised
thermal scenarios cannot start without the safety configuration; see the safety
policy below.

### Known suite limitations

- The REST API has no readback for stepper enable state or serial command queue
  depth. Teardown verifies heater targets through `/api/printer`, sends `M18`, waits
  `HARDWARE_TEARDOWN_SETTLE_SECONDS`, then disconnects and opens the relay. The relay
  is the authoritative power cut.
- Firmware identification relies on `/api/system/info` reporting the name learned
  during the serial handshake. Wait for the connection to finish before expecting
  firmware data.
- The motion scenario uses `HARDWARE_MOTION_SETTLE_SECONDS` after `M400` because the
  HTTP API does not expose a queue-empty signal. Increase it for slow printers.
- Resume-from-line needs a homed printer. After controller power loss the test homes
  all axes before requesting resume information.
- The suite verifies its own client and teardown offline in
  `tests/hardware/test_bench_client.py`; that is not evidence that a physical bench
  has passed. Record real runs in `hardware-test-results.md`.

## Running the suite

The default suite runs only the offline client tests and deselects the hardware
marker:

```bash
pytest tests/hardware -q
```

Read-only bench scenarios (connect, identify, query, SD listing; no motion, no
heat):

```bash
export HARDWARE_URL="http://127.0.0.1:5000"
export HARDWARE_API_KEY="<admin api key>"
export HARDWARE_PORT="/dev/serial/by-id/usb-..."
export HARDWARE_FIRMWARE_FAMILY="Klipper"
pytest -m hardware tests/hardware -q -rs
```

Full safe smoke suite with motion opt-in and relay control on a clear, cold bench:

```bash
export HARDWARE_URL="http://127.0.0.1:5000"
export HARDWARE_API_KEY="<admin api key>"
export HARDWARE_PORT="/dev/serial/by-id/usb-..."
export HARDWARE_BAUDRATE="115200"
export HARDWARE_FIRMWARE_FAMILY="Klipper"
export HARDWARE_ALLOW_MOTION="1"
export HARDWARE_RELAY_OPEN_COMMAND="relayctl open bench-klipper"
export HARDWARE_RELAY_CLOSE_COMMAND="relayctl close bench-klipper"
export HARDWARE_ARTIFACT_DIR="/var/tmp/hardware-artifacts"
pytest -m hardware tests/hardware -v -rs
```

Add `HARDWARE_ALLOW_ESTOP=1` when you intend to run the emergency-stop scenario; it
is the last test in the module, leaves heaters off or the controller disconnected,
and requires a power cycle or firmware restart before the next run. One scenario:

```bash
pytest -m hardware "tests/hardware/test_smoke.py::test_safe_query_commands" -q
```

CI-style invocation with saved logs and JUnit XML:

```bash
pytest tests/hardware -m hardware -q \
  --junitxml="$RUNNER_TEMP/hardware-klipper.xml" | tee "$RUNNER_TEMP/hardware-klipper.log"
```

A full run should finish in under ten minutes per firmware family. Per-test waits are
bounded by `HARDWARE_JOB_TIMEOUT`, `HARDWARE_CONNECT_TIMEOUT`,
`HARDWARE_POWER_CYCLE_TIMEOUT` and `HARDWARE_TEARDOWN_TIMEOUT`; the Nightly workflow
also has a 15-minute job timeout. The fixture acquires an exclusive lock
(`HARDWARE_LOCK_FILE`, or a URL-derived file in the system temp directory) for the
whole pytest session. A second run against the same bench fails immediately with the
lock path instead of driving the printer concurrently.

## Safety policy

- **Heaters off by default.** No current smoke scenario enables a heater or
  extrusion. Heater targets must read zero before connect/motion/dry-run checks and
  again after teardown.
- **Command guard.** The bench wrapper refuses positive heating commands, blocking
  `M109`/`M190`, `M302`, `M303`, `M42`, raw motion (`G0`/`G1`/`G2`/`G3`/`G28`/`G29`),
  any extrusion `E` word, and `M112` unless opted in. `M104 S0` and `M140 S0` are
  always allowed for shutdown.
- **Heated or extruding runs require explicit configuration and supervision.**
  Set `HARDWARE_ALLOW_HEAT=1` and `HARDWARE_FIRE_SAFE=1` only with an operator
  present, a fireproof enclosure or surface, fuses, thermal-runaway protection
  configured and tested in firmware, an alarm and a physical e-stop/relay within
  reach. Never run heated tests unattended. Never rely on software teardown alone.
- **Dry-run prints are motion only.** The generated file is validated before upload:
  no `E` words, no positive heater targets, XY within 0-10 mm, Z at 5 mm, and only
  the whitelisted commands. It is small and bounded by the configured job timeout.
- **Emergency stop.** `M112` is sent only by the opt-in emergency-stop test after
  confirming heaters are off. The physical e-stop and relay remain the primary
  safeguards. The test passes only if the printer becomes disconnected or reports
  zero targets; then teardown still attempts disconnect and relay open.
- **Relay power cut.** If relay commands are configured, teardown always opens the
  relay after attempting safe firmware commands and closing the connection, even
  when a test failed. If the relay command itself fails, teardown fails loudly and
  you must cut power manually before continuing.
- **Lockout.** Before moving or servicing the printer, lock out mains power at the
  plug/breaker and use the physical e-stop. Do not rely on the API lock or software
  disconnect. The pytest lock only prevents two bench jobs from overlapping.
- **Dedicated runner.** Hardware runs are limited to scheduled default-branch jobs
  and protected release tags on self-hosted bench runners. Never add a pull-request
  trigger or run untrusted fork code on a bench runner.

## Teardown invariant and artifacts

The `hardware_bench` fixture wraps every scenario. In its finalizer, even if the test
failed or skipped mid-way, it attempts this sequence and records every step in the
teardown report:

1. Check whether the printer is operational.
2. If a job is active, cancel it and wait briefly for `Operational`/`Error`.
3. Send `M104 S0`, `M140 S0`, `M18` through `/api/printer/command`.
4. Poll `/api/printer` until all heater targets are zero (bounded by
   `HARDWARE_TEARDOWN_TIMEOUT`).
5. Wait `HARDWARE_TEARDOWN_SETTLE_SECONDS`, disconnect, and poll until
   `/api/printer` reports not operational (HTTP 409 / closed).
6. Run `HARDWARE_RELAY_OPEN_COMMAND` if configured.
7. Fetch `/downloads/logs/serial.log` when serial logging is enabled.
8. Save the HTTP trace, serial log and summary JSON to `HARDWARE_ARTIFACT_DIR`.

If the teardown report is not safe (for example heater targets stayed nonzero,
disconnect left the printer operational, or the relay command failed), the fixture
fails teardown with the report summary and artifact paths. A failed test does not
skip the safety checks.

Artifacts per test are named after the test:

- `trace-<test>.jsonl`: every HTTP request/response with method, path, status and
  JSON bodies (large bodies are truncated); the API key header is never recorded.
- `serial-<test>.log`: raw server `serial.log` when available.
- `summary-<test>.json`: test name, outcome, failure text, bench name, server URL,
  firmware family, request count and the full teardown report.

Artifacts still need review before public sharing: `/api/system/info` or a serial log
can contain host names, IP addresses or serial numbers. Scrub private identifiers
before attaching artifacts to a public issue or pull request; prefer retaining them
only in the private CI artifact store (the workflow keeps them for 14 days).

## Failure handling and recovery

If a scenario fails or the printer stops unexpectedly:

1. **Make the bench safe first.** Press the physical e-stop or open the relay/switch.
   Do not reach into moving axes or near a heater. Wait for motion to stop and any
   hot surfaces to cool; check for smoke or smell.
2. **Confirm power and state.** Verify the relay is open and the controller is off.
   If a heater was stuck on, keep physical power removed and investigate the
   firmware/relay before reconnecting.
3. **Inspect artifacts.** Read `summary-<test>.json`, `trace-<test>.jsonl` and
   `serial-<test>.log`. Check whether the failure was host/API, firmware response,
   timing or a teardown invariant.
4. **Recover the controller.** Restore controller power with the relay close
   command or physical switch; wait the boot delay; confirm the serial device
   re-enumerated (`/dev/serial/by-id/...` or Device Manager). Restart DecaPrint if
   the connection or serial task is stuck. Clear any firmware error state.
5. **Recover resume data if needed.** If power was cut mid-job, inspect
   `GET /api/job/resume`. Blockers usually mean the printer is not homed, the file
   changed or was removed, or the job ended before recovery data was written. Home
   all axes, reconnect, and remove stale synthetic `hardware_*.gcode` files from
   local storage before rerunning.
6. **Verify with read-only checks.** Run
   `pytest -m hardware tests/hardware/test_smoke.py::test_connect_identify_firmware_and_temperature -q`
   and then `test_safe_query_commands`. Only after those pass should you rerun motion
   scenarios with `HARDWARE_ALLOW_MOTION=1`.
7. **Recover a stale lock.** The lock is held by the running pytest process and is
   released by the operating system when that process exits. If a run was killed,
   confirm no pytest/bench job is still running before removing the lock file by
   hand.
8. **Record the result.** A persistent failure blocks the release for that family
   unless it has a known issue with an owner and workaround in
   [`hardware-test-results.md`](hardware-test-results.md). Triage a red nightly run
   within one working day; a new scenario must pass five consecutive scheduled runs
   before it can block a release.

### Emergency stop recovery

After the emergency-stop scenario (`M112`) the controller may be halted:

- Klipper: restart the firmware (`FIRMWARE_RESTART`) or power-cycle the controller
  with the relay.
- Marlin: reset or power-cycle the controller; reconnect through DecaPrint.
- In both cases, verify heaters are off and the bed/nozzle are clear, then follow
  the read-only verification steps above. Do not resume a print that was interrupted
  by an emergency stop without inspecting the machine.
