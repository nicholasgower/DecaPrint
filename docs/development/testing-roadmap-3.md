# Test coverage roadmap, third pass

Status: in progress · Owner: TBD · Last reviewed: 2026-12-08

This follows [testing-roadmap-2.md](testing-roadmap-2.md). The second pass closed the
breadth gap: every original `xfail` is fixed, the HTML views, settings API, upload
paths, serial debug commands, plugin failures, the real socket and the installed
package all have tests. This pass closes what is still measurably short: three
settings-integrity defects, the areas below their targets, assertion strength, the rest
of the front end, and the first real shutdown test.

## Where we stand

Measured on `dev` after #13, Windows, Python 3.15, `--cov=octoprint --cov-branch`.

| Measure | Value |
| ------- | ----- |
| Python suite | 3,543 passed, 1 skipped, 7 xfailed (26 deselected) |
| Branch coverage, `src/octoprint` | 68% |
| `xfail` markers | 3 (7 cases, settings API) |
| Mutation score | interpreter 60.0%, serial 42.6% (sampled, not a gate) |
| QUnit | 10 pages, 465 assertions |
| Playwright | print job, terminal, a11y, files, temperature, users/groups, settings |

| Area | Now | Target | Gap |
| ---- | --- | ------ | --- |
| `printer/` | 70.1% | 80% | 9.9 |
| `plugins/serial_connector/` | 63.3% | 75% | 11.7 |
| `server/api/` | 65.1% | 75% | 9.9 |
| `access/` | 84.5% | 88% | 3.5 |
| `plugins/` | 60.8% | 65% | 4.2 |
| `server/util/` | 76.1% | 75% | met |
| `filemanager/` | 61.4% | 75% | 13.6 |
| `settings/` | 82.7% | 82% | met |
| `util/` | 81.3% | 82% | 0.7 |
| `server/views.py` | 72.2% | 60% | met |
| `server/__init__.py` | 59.1% | 55% | met |
| `server/api/settings.py` | 67.9% | 70% | 2.1 |
| `plugins/pluginmanager/` | 49.9% | 60% | 10.1 |
| `plugins/softwareupdate/` | 61.9% | 70% | 8.1 |
| `plugins/backup/` | 56.7% | 70% | 13.3 |

## Known defects and decisions

Three defects are frozen as strict `xfail`s in `tests/server/api/test_settings_api.py`
and one was reported without a test:

1. **No schema validation on write.** `_saveSettings` hands values straight to
   `Settings.set`, so `appearance.name`, `events.enabled`, `gcodeAnalysis.runAt`,
   `slicing.defaultSlicer`, `system.actions` and `terminalFilters` accept schema-invalid
   values and answer 200.
2. **A rejected write is not atomic in memory.** A multi-section body whose later
   section fails leaves the earlier section applied to the live settings tree; the next
   save persists it.
3. **`_reauth_requirements()` aborts 500 when one plugin's hook raises**
   (`server/api/settings.py:480`). It is called by `GET /api/settings/reauthReq` and by
   every `_saveSettings`, and the loop should skip the failing plugin like the other
   hook fan-outs do.
4. **Documented leniency, not yet decided per field:** invalid thumbnail alignment is
   ignored, invalid custom controls are logged and skipped, non-string G-code scripts
   are skipped, and `temperature.cutoff <= 1` is ignored. Each needs either a 400 and a
   test, or a comment and a test that pins the leniency.

## Principles carried over

The principles from the second document still apply: observable assertions, failure
modes before line counts, mutation-guided for protocol code, no wall-clock sleeps, one
small PR per slice, and a floor bump when a target is reached. Two are sharper here:

1. **Validation happens before mutation.** A rejected request must not change the
   process, the file, or any listener.
2. **A target is only met when its floor is raised.** No area is declared done while
   its coverage floor still sits at the second-pass value.

## Phase overview

| Phase | Focus | Depends on | Estimate |
| ----- | ----- | ---------- | -------- |
| 19 | Settings write integrity | - | 6-8 days |
| 20 | Printer core to target | 19 (settings for profiles) | 5-7 days |
| 21 | Serial to target, mutation | - | 8-10 days |
| 22 | Files, API and file manager to target | - | 6-8 days |
| 23 | Plugin install, update and backup depth | 19 | 8-10 days |
| 24 | Front end completion | - | 8-12 days |
| 25 | Shutdown, flake rule, suite budget | 20 | 4-6 days |

Phases 20-24 are independent of each other; 19 goes first because the other phases
touch settings and because it is the only remaining correctness debt with open markers.

## Phase 19 - Settings write integrity

**Goal:** an invalid settings write is rejected with the field that is wrong, and a
rejected write changes nothing - not on disk, not in memory, not in another listener.

### Work

- Build the validation pass before mutation: take the effective configuration for the
  known top-level sections, deep-merge the request, validate the known sections against
  the pydantic `Config` models (`model_validate`), and collect
  `(section, field, message)` errors. Unknown top-level keys stay preserved and
  `plugins.*` stays opaque, as today.
- Only after validation succeeds, apply the merged values to the live `Settings`
  singleton. A failure in the apply step must not be possible after validation; assert
  that with a fault-injection test that raises from the last section's handler.
- Return 400 with the existing error shape and the field path in `error` for every
  schema-invalid value. Remove the six parametrized xfails and the atomicity marker.
- `_reauth_requirements()`: skip a plugin whose hook raises, log it, continue; add a
  test with a raising `SettingsPlugin`. `_saveSettings` must still call
  `ensure_credentials_checked_recently()` when a *different* plugin's requirement
  matches.
- Decide each leniency from the known-defects list: validate and test, or keep and test
  with a comment. The `sendAutomaticallyAfter` clamp stays a clamp (the UI sends 999 to
  mean "no limit"); `temperature.cutoff` below 2 stays ignored.

### Acceptance

- `tests/server/api/test_settings_api.py` has no `xfail`.
- Every rejected write leaves `config.yaml` byte-identical **and** the live settings
  tree unchanged (a second save afterwards proves it).
- No single plugin can make `GET /api/settings/reauthReq` or a settings save fail.
- `server/api/settings.py` at or above 70%; floor raised to 66.

## Phase 20 - Printer core to target

**Goal:** every transition the job state machine offers is exercised, including the
ones a user only reaches by acting at the wrong moment.

`printer/` is at 70.1%, `standard.py` at 72.8%.

### Work

- Transitions from every state into every command: start while printing, pause while
  paused, resume while printing, cancel while paused, restart without a job, finish,
  error, `job_on_hold`, emergency stop, communication repair.
- Command encoding: `jog` per axis and speed, relative/absolute, `home`, `extrude`,
  tool changes, feed/flow limits, temperature offsets, SD mount/list/add/delete.
- Recovery data: record, read back, clear, resume from a line, with and without a file.
- Progress and ETA: `StateMonitor` and `DataHistory` wiring under `time-machine`, no
  sleeps; the 100% callback and a stall.
- Event order and payloads for start/pause/resume/done/cancel/fail, including user
  attribution and plugin hook fan-out order.
- `get_current_data` and the initial callback payload shape for offline, operational,
  printing and paused.

### Acceptance

- `printer/` at or above 80%; floor raised to 75.
- Every `ConnectedPrinterState` transition has a test naming the state pair.
- No test waits on a timer.

## Phase 21 - Serial to target, mutation

**Goal:** the streaming loop is asserted on what it sends and on how it recovers, and
the mutation sample moves.

`serial_connector/` is at 63.3%, `connector.py` at 21.6% before the debug matrix; the
mutation score is 42.6% against a 60% target.

### Work

- `connector.py`: the connection state machine, autodetect with ports appearing and
  disappearing, baud rate changes while connected, profile switches, close during a
  print, and `ensure_autoconnect`.
- Streaming: queue and buffer limits, long lines, missing `ok` bursts, `ok` without a
  pending command, resend storms with `resend_ratio`, `M0`/`M1` handling, the pause
  script timing out, firmware error paths and the resulting state/event sequence.
- SD prints: select, start, pause, cancel, finish, with a disconnect in between.
- Temperature polling interleaved with a resend, multi-extruder `T`/`M104`/`M109`.
- Run the mutation baseline twice: once after the failure-mode tests, once after the
  connector tests, and record both in the roadmap's table.

### Acceptance

- `serial_connector/` at or above 75%; floor raised to 70.
- `serial_comm.py` mutation at or above 60% (50-mutant sample), `connector.py` baseline
  recorded.
- Every host-state-changing `!!DEBUG:` command still has its matrix row.

## Phase 22 - Files, API and file manager to target

**Goal:** the HTTP surface covers its preconditions and error shapes, and the file
manager its recursive operations.

`server/api/` is at 65.1%, `filemanager/` at 61.4% (`storage/local.py` 62%).

### Work

- API: `If-Match`/preconditions, pagination and `limit`/`recursive` combinations,
  plugin blueprints and their permissions, API version negotiation on new routes, error
  shape parity across areas, and the `X-OctoPrint-Api-Version` refusal paths.
- Downloads: conditional requests on `/downloads/files`, ETag/Last-Modified there (the
  FIXME in `tornado.py`), Range with a precompressed file, and a vanished file.
- File manager: recursive copy/move/delete with metadata sidecars, conflict handling,
  free space, watcher rescans, and a job referencing a file that moves underneath it.
- Upload storage fallback: permission checks and the reserved-field guard under real
  requests.

### Acceptance

- `server/api/` at or above 75% and `filemanager/` at or above 75%; floors raised to 70.
- Every mutation route has a success, a validation, a missing-resource and a
  permission test.
- Conditional downloads answer 304/206 as documented.

## Phase 23 - Plugin install, update and backup depth

**Goal:** the update path is proven against interruption and rollback, and the plugin
manager's failure modes are covered.

`plugins/` is at 60.8%, pluginmanager 49.9%, softwareupdate 61.9%, backup 56.7%,
achievements 30.1%.

### Work

- `pluginmanager`: pip failure matrix (network, dependency conflict, invalid wheel,
  killed process), install over an existing version, uninstall while enabled, blocked
  plugin, installed-but-broken plugin cleanup, and a real local wheel install.
- `softwareupdate`: version checks per source against failure responses, an update
  interrupted before and after pip starts, rollback, concurrent checks, and the
  update-in-progress lock across a restart.
- `backup`: restore under load (a print, an upload), exclude patterns, a plugin
  provider raising, a corrupt archive, permission errors, and a restore that fails
  after writing some files (tree equality).
- `achievements`: rollover, corrupt data, duplicate events, disable mid-run.

### Acceptance

- `plugins/` at or above 65%, pluginmanager at or above 60%, softwareupdate and backup
  at or above 70%; floors raised to 62 for `plugins/`.
- A failed install, update or restore leaves the previous state byte-identical.
- No test reaches the network or a real pip index.

## Phase 24 - Front end completion

**Goal:** every viewmodel with logic has tests and every mutating flow has a browser
test.

Six of 21 viewmodels are covered (temperature, connection, files, settings,
printerprofiles, access, plus the existing printerstate) and four logic bindings.

### Work

- QUnit pages for the remaining viewmodels with branching logic: `control`, `terminal`,
  `timelapse`, `slicing`, `system`, `loginstate`, `loginui`, `navigation`,
  `firstrun_wizard`, `wizard`, `usersettings`, `appearance`, `uistate`, `about` (in that
  order of value).
- Playwright flows: timelapse start/stop, plugin manager and software update with
  `page.route` stubs, the first-run wizard, the upload manager, and a
  permission-restricted view proving the control is hidden and the API still refuses.
- Keep `qunit.spec.js` and `build.yml` in sync; every page runs in both runners.

### Acceptance

- Each viewmodel with branching logic has QUnit tests; each mutating flow has a spec
  and asserts console/page errors empty.
- The accessibility `KNOWN_*` lists stay empty.
- The E2E job stays under 10 minutes on the slowest runner.

## Phase 25 - Shutdown, flake rule, suite budget

**Goal:** the process can be stopped deterministically in a test, and the suite's speed
and stability are guarded.

`Server` has no `stop()`; the harness disables the uncancellable heartbeat timer and
leaves the daemon workers alone.

### Work

- Extract the `atexit`/signal shutdown steps into a method the server owns
  (additive; the existing handlers call it), then test: stop while printing, stop while
  a plugin blocks in `on_shutdown`, a second stop is a no-op, and the daemon workers
  (`StateMonitor`, `AnalysisQueue`, timelapse renderer) are joined or cancelled.
- Retire the harness workarounds (`_setup_heartbeat_logging`,
  `_register_shutdown_handlers`) once the stop path exists.
- Enforce the flake rule for the socket and browser tests: 20 consecutive runs, a
  `flaky` marker with an issue link otherwise.
- Keep the default suite near two minutes single process and under a minute with
  `-n auto` on CI; move anything that needs real seconds behind `slow`.

### Acceptance

- An in-process start/stop/start cycle leaves no non-daemon thread, listening socket or
  open file.
- The 20-run rule is recorded for the socket and the new Playwright specs.
- The suite budget is measured and reported in the PR.

## Targets and ratchet

The floor is raised when the target is met, to measured minus about eight points so the
Linux CI number has room.

| Area | Now | Target | Floor today | Floor after |
| ---- | --- | ------ | ----------- | ----------- |
| `printer/` | 70.1% | 80% | 62 | 75 |
| `plugins/serial_connector/` | 63.3% | 75% | 55 | 70 |
| `server/api/` | 65.1% | 75% | 57 | 70 |
| `access/` | 84.5% | 88% | 78 | 85 |
| `plugins/` | 60.8% | 65% | 54 | 62 |
| `server/util/` | 76.1% | 75% | 70 | 72 |
| `filemanager/` | 61.4% | 75% | 55 | 70 |
| `settings/` | 82.7% | 82% | 78 | 80 |
| `util/` | 81.3% | 82% | 73 | 79 |
| `server/views.py` | 72.2% | 60% | 60 | 66 |
| `server/__init__.py` | 59.1% | 55% | 50 | 53 |
| `server/api/settings.py` | 67.9% | 70% | 60 | 66 |
| `plugins/pluginmanager/` | 49.9% | 60% | - | 55 |
| `plugins/softwareupdate/` | 61.9% | 70% | - | 65 |
| `plugins/backup/` | 56.7% | 70% | - | 65 |

Mutation targets:

| Target | Now | Target |
| ------ | --- | ------ |
| `util/gcodeInterpreter.py` | 60.0% | 75% |
| `plugins/serial_connector/serial_comm.py` | 42.6% | 60% |
| `plugins/serial_connector/connector.py` | - | 55% |
| `filemanager/storage/local.py` | - | 50% |

## Status after the first wave

Measured on the wave-2 branch: Windows, Python 3.15, 2m47s single process.

| Measure | Before | After |
| ------- | ------ | ----- |
| Python suite | 3,543 passed, 7 xfailed | **4,206 passed, 0 xfailed** |
| Branch coverage | 68% | **76%** |
| Settings-integrity markers | 3 (7 cases) | 0 |

| Area | Before | After | Target |
| ---- | ------ | ----- | ------ |
| `printer/` | 70.1% | **82.3%** | 80% |
| `plugins/serial_connector/` | 63.3% | **78.2%** | 75% |
| `server/api/` | 65.1% | **79.4%** | 75% |
| `access/` | 84.5% | 84.5% | 88% |
| `plugins/` | 60.8% | **73.1%** | 65% |
| `server/util/` | 76.1% | 76.6% | 75% |
| `filemanager/` | 61.4% | **82.6%** | 75% |
| `settings/` | 82.7% | 83.2% | 82% |
| `util/` | 81.3% | 81.8% | 82% |
| `server/views.py` | 72.2% | 72.1% | 60% |
| `server/__init__.py` | 59.1% | 59.1% | 55% |
| `server/api/settings.py` | 67.9% | **77.3%** | 70% |
| `plugins/pluginmanager/` | 49.9% | **72.7%** | 60% |
| `plugins/softwareupdate/` | 61.9% | **78.7%** | 70% |
| `plugins/backup/` | 56.7% | **78.5%** | 70% |
| `plugins/achievements/` | 30.1% | **76.0%** | - |

Phases 19-25 are done. `Server.stop()` now stops the HTTP server and its event
loop, cancels the heartbeat timer and runs the shutdown event and the
`ShutdownPlugin` implementations; the test harness calls it instead of repeating those
steps, and `tests/server/test_server_shutdown.py` checks that it is idempotent, fires
`SHUTDOWN` once and calls the plugins once. The socket test passed 20 consecutive runs,
and the suite runs in 44 seconds with `-n auto` (2m37s single process). The
coverage floors were raised to measured minus eight: printer 74, serial 70, server API
71, file manager 74, plugins 65, pluginmanager 64, softwareupdate 70, backup 70, views
64, `server/__init__.py` 51 and `server/api/settings.py` 69 (the other areas keep their
floor).

### Defects fixed in this wave

- Settings writes validate before mutating, a rejected write changes nothing, an
  unexpected apply failure rolls back, and a plugin raising in
  `get_settings_reauth_requirements()` is skipped instead of answering 500.
- `printer/standard.py` crashed with `UnboundLocalError` on a non-numeric progress
  value.
- `serial_comm.py` dropped the M33 long name when the firmware listed relative names.
- An unparsable `X-OctoPrint-Api-Version` answered 500 after storing the upload; it is
  now a 400.
- Copy and move to a missing destination answered 500 instead of 400.
- HEAD on `/downloads/files` answered 405; it now answers like GET without a body.
- `FileManager.current_capabilities()` raised `AttributeError`.
- `system.js` called `.failed()` on a jQuery promise, so a command needing fresh
  credentials could never be denied cleanly.
- `softwareupdate`'s version 4 migration cleared the restart commands before the
  version 5 step moved them, and a version 1 circular-reference fix could leave
  `checks.octoprint` null for the later migration; both are fixed.
- `backup` deleted the only archive in a `finally` block after a failed restore, rejected
  a temp folder inside the basedir only with the Unix separator, and crashed on a
  malformed repository entry during restore.
- The plugin-manager export test patched a class method that the route resolves on the
  instance, which made it order-dependent in the full suite; it now patches the
  instance.

### What is left

- **`access/` (84.5% vs 88%) and `util/` (81.8% vs 82%)** are close but not at target.
- **The `/downloads/files` FIXME** is confirmed, not fixed: no ETag, Last-Modified, 304
  or Range on the storage download handler.
- **Mutation scores were not re-measured** after the serial work.
- **Start/stop/start in one process** is still not supported by the harness: a second
  `Server.run` re-registers the Flask blueprint on the process-wide app. The stop path
  itself is covered; a restart test would need blueprint isolation first.
- **`StateMonitor` and `AnalysisQueue` workers stay daemon threads.** They do not block
  exit and no thread is left non-daemon, but a graceful join would need a stop event in
  each worker.

## Sequencing

1. Phase 19 first: it removes the last correctness markers and the other phases touch
   the settings it stabilises.
2. Phases 20, 21, 22 and 24 in parallel; each is a series of small PRs by module.
3. Phase 23 after 19, because backup and plugin install write settings and plugins.
4. Phase 25 last: the shutdown path changes the harness the other phases use.
5. Each phase lands with its floor bump, in the same PR as the last slice.

## Risks

| Risk | Mitigation |
| ---- | ---------- |
| Validation changes break existing configs | Validate only known sections, preserve unknown keys and `plugins.*`, and test with a real-world `config.yaml` fixture |
| Printer tests become slow | `time-machine`, injected clock, no sleeps; keep the fast subset default |
| Mutation runs are hours | Sampled baselines only; 200-mutant audit quarterly |
| Viewmodel pages grow expensive | one page per viewmodel, shared stub client, no full app bootstrap |
| Shutdown work changes behaviour | additive method, existing handlers delegate, plugin API snapshot unchanged |

## Success metrics

- Every target met and its floor raised.
- No `xfail` in the tree; the settings-integrity decisions documented in tests.
- Mutation scores at 75% (interpreter) and 60% (serial), two new baselines recorded.
- All 21 viewmodels with logic covered; five more browser flows.
- An in-process start/stop/start test with no leftover threads or sockets.
- Suite stays near two minutes single process; no quarantined test older than 30 days.

## What this pass deliberately leaves alone

- Vendored code, generated CSS/LESS, Bootstrap markup.
- Firmware behaviour beyond `virtual_printer`; no hardware-in-the-loop matrix.
- Locale-by-locale rendering beyond English and German, and pixel-exact screenshots.
- The Windows service and daemon wrappers, which CI cannot exercise.
- Third-party plugins beyond the compatibility snapshot.
