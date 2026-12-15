# Human-in-the-loop hardware testing roadmap

Status: proposed · Owner: TBD · Last reviewed: 2026-12-15

This is the companion to
[hardware-testing-roadmap.md](hardware-testing-roadmap.md). That roadmap builds the
automated tiers: recorded traces, the serial proxy, the HIL bench suite and the
nightly workflow. This roadmap covers the hardware work that cannot be completed by
software alone and needs a named person to set up, supervise, observe, decide or
sign off.

A hardware result only counts when a person has performed the action and recorded
the evidence. Automated tests can prove wire protocol, firmware detection, state
transitions and HTTP behaviour; they cannot prove that a relay actually removed
controller power, that a first layer adhered, that heaters are physically cold, or
that a release is approved for a printer family.

## Why this exists

The automated roadmap is now implemented in software:

- real Klipper idle traces and replay tests in `tests/_fixtures/serial/` and
  `tests/plugins/serial_connector/test_recorded_traces.py`;
- the loopback serial proxy in `tools/dev/serial_proxy.py`;
- the bench client, smoke scenarios, runbook and results template in
  `tests/hardware/`, `docs/development/hardware-bench.md` and
  `docs/development/hardware-test-results.md`;
- the nightly workflow in `.github/workflows/hardware.yml`.

The remaining gaps all need human input:

- the Klipper printer has been used only while idle for trace capture and one safe
  read-only check; no motion, heating, power-cycle or physical print has been run;
- the Marlin bench is not acquired or configured and has no owner;
- the self-hosted runners `hardware-klipper` and `hardware-marlin` are not
  registered, so the scheduled workflow has no runner to execute on;
- safety approval, bench installation and the first supervised physical prints are
  outstanding;
- artifact privacy review, failure triage, release sign-off and quarterly review
  need a person making a decision.

## Principles

1. **Every human step has a who, an action, an evidence record and a gate.** A step
   without an owner is not planned, only hoped for.
2. **Safety is a human decision.** The software e-stop and teardown are assertions,
   not the only safeguard. Heaters remain off by default; heated or extruding runs
   are supervised, fire-safe and explicitly approved.
3. **Record only what happened.** A scenario that has not been run is `pending`, not
   inferred from offline tests, trace replay or a previous firmware version.
4. **One owner per bench and one approval per release.** The bench owner owns the
   physical setup, firmware record and safe state. The release manager owns the
   final ship/block decision.
5. **Least data.** Artifacts, traces, photos and logs are reviewed and scrubbed
   before they are committed or linked publicly. Secrets never enter a repository
   or an artifact.
6. **Manual steps stay bounded.** Hardware sessions run on a schedule or release
   candidate, not on every pull request. Steps that become stable and repeatable
   are promoted into the automated tiers and removed from this checklist.
7. **A red bench run gets a person, not a retry loop.** Flaky hardware failures are
   triaged and fixed or quarantined; they are not silently retried away.

## Roles and authority

| Role | Owns | Required sign-off |
| --- | --- | --- |
| Release manager | Release gate, ship or block decision, waiver record, release notes | Hardware-gate row in `hardware-test-results.md` before a release candidate ships |
| Bench owner (Klipper) | Ender 3 V2 Neo bench, firmware and profile record, Klipper traces, physical prints, bench lock | Bench safety checklist, Klipper result rows, bench maintenance |
| Bench owner (Marlin) | Marlin controller, wiring, firmware and profile record, Marlin traces, physical prints | Bench safety checklist, Marlin result rows, bench maintenance |
| Safety reviewer | Enclosure, fuses, emergency stop, relay power cut, fire-safe surface, supervised run plan | Written approval before any heated or extruding run, and before first motion run on a new bench |
| Maintenance owner | Defects found by HIL, proxy or field traces; regression trace or test; firmware compatibility fixes | Issue link and regression test on the same commit as the fix |
| On-call triager | Nightly hardware workflow failures, offline bench, stale lock, artifact review | Triage note within one business day of a red scheduled run |
| Bench host administrator | Self-hosted runner registration, isolated account/network, runner environment variables | Runner health check and no-secret verification |
| Artifact reviewer | Trace, log, photo and serial-number scrubbing before commit or public link | Sanitisation check on every committed trace and linked artifact |

The bench owners and safety reviewer are currently **unassigned**; assigning them is
the first human action in this roadmap.

## Human touchpoints by cadence

| When | Who | Action |
| --- | --- | --- |
| Pull request | Maintainers only | Review hardware-facing changes and trace/proxy tests; no operator time required |
| Nightly scheduled run | On-call triager; bench owner if hardware fails | Triage red hardware job within one business day; confirm bench is physically clear after a failure |
| Monthly (about 15 min) | Bench host administrator, bench owner | Confirm runners online, firmware versions unchanged, bench lock free, cables/safety intact, artifact links still valid |
| Release candidate | Bench owner, release manager | Run or confirm HIL smoke, proxy fault suite and supervised physical print; sign the release row |
| Quarterly | Bench owners, release manager, safety reviewer | Review results, firmware/hardware drift, physical print acceptance, failures and manual-to-automated promotions |
| Field hardware bug | Reporting user or bench owner; maintainer | Capture `serial.log`, sanitise and convert it, reproduce on the bench if needed, add a regression trace or test |

## Phase overview

Estimates are human time, not engineer-days of coding. Procurement lead time is
calendar time and can overlap HM1 preparation.

| Phase | Human focus | Depends on | Human time |
| --- | --- | --- | --- |
| HM0 | Ownership, approvals and acquisition | - | 1-2 hours plus procurement lead time |
| HM1 | Bench installation and safety sign-off | HM0 | 3-5 hours |
| HM2 | Runner provisioning and bench credentials | HM1 | 1-2 hours |
| HM3 | Operator-assisted trace capture and proxy runs | HM1, HM2 | 2-4 hours per family |
| HM4 | Supervised physical print acceptance | HM1, HM3 | 1-2 hours per family per release |
| HM5 | Hazard, disconnect and recovery drills | HM1 | 2-3 hours per family |
| HM6 | Release gate and sign-off | HM3, HM4, HM5 | 30-60 minutes per release |
| HM7 | Quarterly review and automation promotion | HM6 | 2 hours per quarter |

## Phase HM0 - Ownership, approvals and acquisition

**Goal:** give every physical bench an owner, an approved budget and a signed safety
plan before equipment is installed.

### Human work

- Name a primary and backup bench owner for Klipper and for Marlin in
  `hardware-test-results.md`; replace the `TBD` cells in the release-gate table.
- Approve the bench budget and location using the BOM in `hardware-bench.md`:
  controller boards, powered USB hub or switch, relay or smart plug, safety
  enclosure/equipment and the Marlin controller.
- Have the safety plan reviewed by someone competent for the mains wiring involved:
  enclosure, fuses, physical emergency stop, fire-safe surface, smoke alarm and
  supervised heated-run rule.
- Decide artifact retention and access: who can download workflow artifacts, how
  long they are kept and who reviews traces/photos before public linking.
- Reserve the runner labels `hardware-klipper` and `hardware-marlin` and approve the
  protected refs in `.github/workflows/hardware.yml`.

### Evidence and acceptance

- Both Tier 1 bench rows have a named owner and backup in
  `hardware-test-results.md`.
- The budget and location are approved or explicitly deferred with a date.
- Safety approval is recorded before any heated or extruding run.
- Artifact retention and review responsibility are written down.

## Phase HM1 - Bench installation and safety sign-off

**Goal:** a physical bench exists that is wired safely, labelled and proven safe
before the first automated motion or heat test.

### Human work

- Assemble the Klipper and Marlin benches per `hardware-bench.md`: controller,
  protected USB path, relay or smart plug on the controller PSU, physical
  emergency stop, fuses, fire-safe surface/enclosure and labelled cabling. Mains
  wiring is done by a qualified person and locked out before service.
- Prove the relay actually removes controller power. A board back-powered through
  USB is not off; verify with the USB cable connected and record the result.
- Flash or confirm the intended firmware, printer profile, bed size and heater
  limits; record exact board, firmware family/version and profile in
  `hardware-test-results.md`.
- Run the physical preparation checklist: clear the bed and gantry, keep filament
  and the hotend clear for dry runs, set the bench lock location and test the
  emergency stop/relay from the physical switch.
- Photograph the final bench and wiring for the bench runbook or a private
  artifact; do not publish a photo that contains personal identifiers, addresses or
  serial numbers.

### Evidence and acceptance

- A signed bench checklist exists for each family, listing the installer, reviewer,
  date, relay test result, firmware version and e-stop check.
- Heaters are verified at target 0 with the bench cleared before any motion run.
- The bench owner and safety reviewer sign off before the first motion or heated
  scenario; no exception is made for "just a quick test".

## Phase HM2 - Runner provisioning and bench credentials

**Goal:** the scheduled hardware workflow has a real self-hosted runner for each
Tier 1 family, with credentials held only on the bench host.

### Human work

- On each bench host, a person registers the self-hosted runner with the approved
  label (`hardware-klipper` or `hardware-marlin`) under a dedicated account and
  isolated network. The runner must not be a personal workstation.
- Start the isolated DecaPrint instance for the bench, create the admin API key
  and set `HARDWARE_URL` and `HARDWARE_API_KEY` in the runner environment. Do not
  put the key in the repository, workflow YAML or a public issue.
- Confirm the bench lock path, artifact directory and serial-log fetch are writable
  by the runner account only.
- Trigger a manual `workflow_dispatch` run for the configured bench and have the
  host administrator confirm the checkout does not persist credentials and the
  runner receives no repository secrets.
- Review the uploaded workflow artifacts for privacy and retention, then record the
  first successful runner run in `hardware-test-results.md`.

### Evidence and acceptance

- `workflow_dispatch` runs against each configured bench; the job summary and
  JUnit/log artifacts are readable by the intended reviewers.
- No API key appears in the workflow file, trace, serial log, test output or
  artifact.
- The bench host administrator confirms the runner account is dedicated and the
  workflow still has no pull-request trigger.

## Phase HM3 - Operator-assisted trace capture and proxy runs

**Goal:** complete the real trace corpus and prove the serial proxy against real
firmware with an operator present.

### Human work

- Capture the missing Tier 1 traces with `tools/dev/serial_capture.py` or a short
  `serial.log` session: short streamed print, pause/resume/cancel, a resend or
  firmware error, and SD list/print where supported. Use synthetic file names on
  the bench where practical.
- Review every trace line, scrub identifiers (`--scrub` and `--redact`), trim
  unrelated idle traffic and add the fixture with metadata. A person sets
  `"sanitized": true` only after the review.
- Have a person run the fault scripts through `tools/dev/serial_proxy.py` with the
  virtual port setup documented in its `--help`; run the seeded drop/corrupt/delay/
  disconnect cases against the real printer and record the trace and result in
  `hardware-test-results.md`.
- After each fault run, inspect the physical bench (heaters, motion, relay) and
  confirm the safe state before releasing the lock.

### Evidence and acceptance

- Each Tier 1 family has the required trace set and a recorded proxy fault run.
- Every committed trace has `sanitized: true` and passed the fixture integrity
  test; no personal data is present.
- No proxy or trace run is recorded as passing unless a person actually executed it
  on the bench.

## Phase HM4 - Supervised physical print acceptance

**Goal:** prove a real print completes under observation on each Tier 1 family,
with physical outcomes checked by a person.

### Human work

- Prepare the bench: clean bed, correct filament and profile, clear the gantry,
  confirm safety equipment and decide the operator/spotter.
- Run a dry-run first, then a small test print appropriate for the printer. Keep
  the run supervised; observe the first layer in person or through the camera and
  check progress beyond firmware counters. Counters alone do not prove extrusion.
- Exercise pause, resume and cancel on the small test, and verify the printer
  recovers or stops as expected; complete one print cleanly for the release row.
- After the print, confirm heaters are off, fans/motion are safe and the bench is
  clear. Save serial log, timestamps, camera photos and the test command/commit.
- Record the result row with date, commit, firmware version, bench, scenario, result
  and artifact link; if it fails, keep the artifacts, open an issue and mark the
  release gate blocked.

### Evidence and acceptance

- One completed physical print result per Tier 1 family per release candidate,
  signed in `hardware-test-results.md`.
- The result includes a human observation of first layer/progress, not only a
  firmware completion counter.
- The bench is left safe and the artifacts are sanitised before any public link.

## Phase HM5 - Hazard, disconnect and recovery drills

**Goal:** prove the physical safety and recovery paths that unit tests and API
checks cannot prove.

### Human work

- With safety approval and the bench clear, trigger the emergency stop path and
  confirm from outside the software that heaters are off, motion stopped and the
  relay/e-stop is effective.
- Perform the planned disconnect, USB replug/re-enumeration, controller power cut
  and reconnect/resume-from-line drills where the firmware supports them. Confirm
  the physical state after each step and restore the bench before the next drill.
- Exercise a firmware error or resend/fault response without creating a real
  thermal hazard; record what the printer displayed and what DecaPrint reported.
- Review any unexpected physical behaviour with the safety reviewer before
  continuing; a drill never leaves a heater or motion active unattended.

### Evidence and acceptance

- Each drill has a dated result row and named operator.
- The emergency stop and relay power-cut observation is explicitly recorded, not
  assumed from `M112` being queued.
- The bench is restored to the verified safe state and the lock released after
  every drill.

## Phase HM6 - Release gate and sign-off

**Goal:** a release either has the required hardware evidence or does not ship for
that family.

### Human work

- Before tagging a release candidate, the release manager opens
  `hardware-test-results.md` and checks that every required Tier 1 row (proxy, HIL
  smoke, physical print, current commit/firmware) is present and green.
- Run any missing step with the bench owner rather than inferring it from an
  earlier release or an offline test.
- Sign the release-gate decision in the results document with date, commit,
  firmware family/version, bench and artifact links.
- If a family fails, block that family's release or record a waiver with a named
  owner, known issue, user workaround and expiry; the waiver is approved by the
  release manager, not hidden in a comment.
- Include the tested hardware matrix in the release notes/announcement and keep
  results readable for users and support.

### Evidence and acceptance

- No release ships with a missing or failing required Tier 1 row unless a recorded
  waiver exists.
- The release-gate row links the current evidence and names the signer.
- Artifacts linked from the record are sanitised and access-appropriate.

## Phase HM7 - Quarterly review and automation promotion

**Goal:** the human process stays current, equipped and no larger than it needs to
be.

### Human work

- Review the quarter's hardware results, nightly failures, flaky scenarios, bench
  wear, firmware updates and field bug reports with the bench owners and release
  manager.
- Re-run physical print acceptance and update installed firmware/board records; a
  firmware change invalidates the old trace corpus for that family until refreshed.
- Promote repeated manual checks into the automated tiers (new smoke scenario,
  trace fixture, relay/camera automation) or document why they remain manual.
- Update BOM/spares, safety equipment, runner health, artifact retention and
  owners; set the next quarter's physical-print dates.
- Record the review note in `hardware-test-results.md` and update the reviewed date
  in this roadmap.

### Evidence and acceptance

- A quarterly review note exists with owners, actions and dates.
- Firmware/hardware versions and trace corpus status are current.
- At least one manual step is automated or explicitly retained with a reason.

## Human evidence checklist

Before committing a trace or linking a public artifact, the reviewer confirms:

- no API key, password, token or credential in any file or screen capture;
- private IPv4 addresses, MAC addresses, UUIDs, host names, filesystem paths and
  user file names are scrubbed or replaced;
- bench file names and job names are synthetic where possible;
- photos show no personal identifiers or private location details;
- the result row names the human operator/reviewer, date, commit and firmware
  version, and only records runs that actually happened.

## Risks

| Risk | Mitigation |
| --- | --- |
| Bench owner unavailable or bench offline | Name a backup owner in HM0; keep workflow queued/red visible; monthly runner check |
| Fire, burns or hardware damage | Heaters off by default; fuses, e-stop, relay, fire-safe setup; supervised heated runs; stop work and review after any incident |
| Manual step skipped or evidence inferred | Release gate requires current dated rows; only completed runs are recorded; pending stays visible |
| Private data in logs/photos/artifacts | Synthetic bench names, scrubbers, human review, retention rules; no raw field logs committed |
| Firmware or hardware drift | Record exact versions; rerun trace/proxy and physical print after any firmware change |
| Manual process grows without bound | Quarterly review promotes stable checks to automation; bounded cadence; no hardware work on every PR |
| Self-hosted runner compromise | Dedicated account/network, protected refs only, no repository secrets, pinned actions and workflow guard test |
| False confidence from offline tests | Physical print and human observation are required acceptance gates, not substitutes |

## Metrics and exit criteria

- Both Tier 1 benches have a named owner, backup owner and signed safety approval.
- Both self-hosted runners are registered and a manual/nightly run has passed; the
  workflow stays free of pull-request triggers and repository secrets.
- Each Tier 1 family has a complete trace corpus, a recorded proxy fault run, HIL
  smoke results and a completed supervised physical print.
- Every release candidate has a signed hardware-gate record; no required row is
  missing or inferred.
- Every red nightly hardware failure is triaged within one business day.
- Every committed trace and linked artifact has passed human sanitisation review.
- A quarterly review has happened and is recorded; the reviewed date is current.

## What this roadmap does not do

- Certify electrical safety, EMC, fire code or regulatory compliance; those belong
  to qualified people and firmware/hardware engineering.
- Set dimensional print-quality or material standards; those belong to calibration
  and slicing work.
- Replace the automated roadmap; traces, proxy tests and the HIL suite remain the
  fast PR feedback, and the manual gates cover only what needs a person.
- Cover every printer or firmware fork; the evidence-backed support matrix bounds
  the human effort.
- Ask operators to run untrusted pull-request code on a bench or to keep working
  after an unsafe physical observation.
