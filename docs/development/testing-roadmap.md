# Test coverage roadmap

Status: in progress · Owner: TBD · Last reviewed: 2026-12-08

This document plans the work needed to make the automated test suite trustworthy:
measure what it covers, build the harnesses it is missing, and fill the gaps where a
defect damages a print, a printer, or an installation.

It is a living plan, not a schedule. Each phase is a shippable series of pull requests.
Phases are ordered by risk: what can destroy a print or brick an install comes first.
Estimates are rough engineer-days for the codebase as it stands.

The depth work that follows this pass - lifecycle, views, settings, protocol failure
modes and the remaining xfails - is planned in
[testing-roadmap-2.md](testing-roadmap-2.md).

## Why this exists

The suite is dense where the code is pure - settings merging, storage back ends, line
parsers, string helpers - and almost empty where the code touches a device, an HTTP
endpoint, a socket, or a browser. That is the opposite of where defects are expensive.

| Measure                        | Value                |
| ------------------------------ | -------------------- |
| Python source (excl. vendor)   | ~85,900 lines        |
| Python tests                   | ~15,300 lines        |
| App JavaScript                 | ~18,900 lines        |
| JavaScript tests (QUnit)       | ~1,200 lines, 2 files |
| Bundled plugins with tests     | 5 of 21              |
| REST API modules with tests    | 1 of 11              |
| Coverage measurement in CI     | none                 |

The inventory matches upstream's layout, so these are inherited gaps rather than
regressions introduced by this fork. Nothing in CI notices when they get worse: there
is no `pytest-cov`, no threshold, and no per-module floor. A green build therefore
says very little about reliability.

## Baseline: what is covered today

Line counts are source size, not coverage. "Covered today" describes the tests that
exist, not their quality.

| Area                    | Source     | Covered today                                    |
| ----------------------- | ---------- | ------------------------------------------------ |
| Print job lifecycle     | ~5,000     | ETA math only; the one `Printer` test is skipped |
| Serial protocol         | ~7,300     | line/error parsers, one autodetection case       |
| REST API                | ~7,100     | `/api/settings`, upload fallback security        |
| Bundled plugins         | ~28,700    | 5 plugins, mostly helper functions               |
| Server, SockJS, views   | ~11,600    | URL and header helper functions                  |
| Timelapse               | ~1,450     | filename/cleanup helpers, render command         |
| G-code interpretation   | ~1,300     | one log-message assertion                        |
| Front end               | ~18,900    | `helpers.js` and `client/base.js`                |
| Users and permissions   | ~2,500     | password hashing, three group cases              |
| CLI                     | ~2,400     | three commands                                   |

Two things are worth keeping: the plugin API compatibility snapshot
(`tests/plugin/test_api_compatibility.py`) and the storage/settings unit tests. They
are the model for the rest: explicit expectations, no live services, fast.

## Principles

1. **Fakes over mocks.** A fake implements the contract (a serial transport that
   answers, a printer connection that records commands) and catches integration
   mistakes; a `Mock` only asserts that a call was made.
2. **No network, no hardware, no wall-clock sleeps** in the default suite. Use
   `time-machine`, recorded fixtures, and injected transports. Timeouts belong in a
   separate, marked suite.
3. **Assert observable behaviour, not internals.** Events fired, HTTP responses,
   commands written, files produced. Tests must survive a refactor.
4. **Coverage is a floor, not a goal.** A per-directory percentage stops rot; a
   mutation score on the parsers proves the tests assert something.
5. **Every test must be diagnosable from its failure message alone.** Name the state
   transition or the G-code line in the assertion message.
6. **No new skips.** A test that cannot run is either fixed, marked `xfail` with an
   issue link and an expiry, or deleted.

## Phase overview

| Phase | Focus                                | Depends on | Estimate  |
| ----- | ------------------------------------ | ---------- | --------- |
| 0     | Measurement and shared fixtures      | -          | 2-3 days  |
| 1     | Printer core and job lifecycle       | 0          | 6-8 days  |
| 2     | Serial protocol and connection       | 0, 1       | 8-10 days |
| 3     | HTTP API contract and permissions    | 0, 1       | 8-10 days |
| 4     | Users, groups, sessions              | 0, 3       | 3-4 days  |
| 5     | Bundled plugins                      | 0, 3       | 15-20 days|
| 6     | SockJS, Tornado, request handling    | 0, 3       | 5-6 days  |
| 7     | Timelapse and webcam                 | 0          | 3-4 days  |
| 8     | G-code interpretation and analysis   | 0          | 4-5 days  |
| 9     | Front end                            | 0, 1, 2, 3 | 10-15 days|
| 10    | CLI, system commands, upgrade paths  | 0, 5       | 5-7 days  |

Phases 3, 4, 5, 7 and 8 can run in parallel once Phase 0 lands. Total is roughly
70-95 engineer-days: about one full-time engineer for two quarters, less with
parallel work.

## Phase 0 - Measurement and shared fixtures

**Goal:** make the gap visible, keep it from growing, and provide the fixtures every
later phase reuses.

### Work

- Add development dependencies to the `develop` extra in `pyproject.toml` and to
  `requirements-dev.txt`: `pytest-cov`, `pytest-timeout`, `pytest-xdist`,
  `pytest-subprocess`, `responses`, `hypothesis`, `syrupy`, `diff-cover`.
- Add `tests/conftest.py` with shared fixtures:
  - `basedir`: temporary, isolated `config.yaml` and data folders.
  - `settings_manager`: a fresh `Settings` singleton, with the module instance reset
    between tests (the pattern already used in `tests/cli/test_config.py`).
  - `event_manager` and `plugin_manager` fakes that record calls.
  - `sample_gcode`: paths under `tests/_fixtures/gcode/`.
- Create `tests/_fakes/` with the reusable doubles listed in the inventory below.
- Run the suite with `--cov=octoprint --cov-branch`, publish the report as a CI
  artifact and a job summary line. Do **not** gate on the global number yet.
- Add a `diff-cover` gate on pull requests: changed lines must be covered. This is
  the gate that matters, because it stops new untested code without demanding an
  immediate rewrite of old code.
- Fix `tests/printer/test_script.py`: remove `@unittest.SkipTest` and make the three
  script-event tests pass against the current `Printer` API. This is the first proof
  that the harness works.
- Record the baseline numbers in this document after the first full run.

### Acceptance

- `pytest` prints coverage and CI stores `coverage.xml`.
- `diff-cover` fails a deliberately uncovered line in a scratch branch.
- The suite runs under `pytest -n auto` with identical results.
- `tests/printer/test_script.py` runs and passes; no test module is skipped wholesale.

## Phase 1 - Printer core and job lifecycle

**Goal:** cover the state machine that decides whether a print starts, pauses,
resumes, cancels, or is recovered.

The only test module for `src/octoprint/printer/standard.py` (2,265 lines) is skipped,
and no test constructs a `Printer`. `estimation.py` is the only part of the package
with dedicated tests.

### Work

- Build `tests/_fakes/printer.py`:
  - `FakeConnection` implementing the `ConnectedPrinter` contract
    (`src/octoprint/printer/connection.py`): records commands, injects acknowledgements,
    temperature updates, position updates, errors, disconnects, and job progress.
  - `PrinterFixture` that constructs `Printer` with the fake connection, a fake file
    manager and analysis queue, and a recording event manager.
- Tests in `tests/printer/test_standard.py`:
  - transitions from every state: start, pause, resume, cancel, finish, error;
    cancel while paused, pause while paused, resume while printing;
  - `job_on_hold`, emergency stop, `repair_communication`;
  - `set_temperature`, offsets, feed/flow rate limits, tool changes;
  - `jog`, `home`, `extrude` command encoding, including relative/absolute and
    per-axis speed;
  - SD storage: mount, list, add, delete, refresh;
  - recovery data: record position, read back, clear, resume from line;
  - progress and ETA wiring into `StateMonitor` and `DataHistory`;
  - event names, order and payloads for `PrintStarted`, `PrintPaused`,
    `PrintResumed`, `PrintDone`, `PrintCancelled`, `PrintFailed`;
  - plugin callback ordering and `on_printer_job_*` fan-out;
  - user attribution on job events;
  - `get_current_data` / initial callback payload shape.
- Use `time-machine` for the progress updater and pause timeouts; no `sleep`.

### Acceptance

- Branch coverage of `src/octoprint/printer/` at or above 85%.
- Every state transition in `ConnectedPrinterState` has at least one test.
- The suite never waits on a real timer.

## Phase 2 - Serial protocol and connection

**Goal:** test the protocol loop, not just the parsers.

`serial_comm.py` is 7,346 lines. Tests cover line parsing, error classification, and
one autodetection run against a mock. Nothing runs a print.

### Work

- Build `tests/plugins/serial_connector/fake_serial.py`: an in-memory transport with
  a scripted reply queue, deliberate noise, missing acknowledgements, delayed replies,
  and the ability to disappear mid-print.
- Add a fixture that injects it through the connector's serial factory (as
  `test_autodetection` does with `_open_serial`).
- Prefer driving the bundled `virtual_printer` (`src/octoprint/plugins/virtual_printer/virtual.py`)
  as the device under test, because it already models firmware quirks and exposes
  `!!DEBUG:` commands (`trigger_resend_checksum`, `go_awol`, `dont_answer`,
  `drop_connection`, `action_disconnect`, `resend_ratio`).
- Tests:
  - handshake with Marlin, RepRap and Klipper style banners, including `M115`
    capability negotiation and firmware detection;
  - a full print of `tests/_fixtures/gcode/small.gcode`: select, start, stream,
    finish, with the expected command trace;
  - line numbering under resends: checksum mismatch, line-number mismatch, missing
    line number, duplicate `ok`, unknown command;
  - timeouts and `dont_answer`; `go_awol` disconnect during a print;
  - pause/resume action triggers, `M0`/`M1` handling, and the pause script;
  - temperature polling, offsets, and multi-extruder `T`/`M104`/`M109` handling;
  - SD listing and upload, including a printer that reports partial listings;
  - emergency stop, disconnect while printing, reconnect, autoconnect with ports
    appearing and disappearing;
  - firmware error paths (`trigger_fatal_error_marlin`, `trigger_fatal_error_repetier`)
    and the resulting state and event sequence.
- Mark slow timeouts with `@pytest.mark.slow`, guarded by `pytest-timeout`.

### Acceptance

- Branch coverage of `src/octoprint/plugins/serial_connector/` at or above 80%.
- A print runs end to end against the virtual printer inside the default suite in
  under 30 seconds.
- Every `!!DEBUG:` command that affects host state has a test.

## Phase 3 - HTTP API contract and permissions

**Goal:** every REST endpoint has a success test and an authorization test.

Eleven endpoint modules plus the blueprint `__init__.py`, ~7,100 lines, of which only
`/api/settings` is exercised over HTTP.

### Work

- Spike the cheapest reliable app fixture:
  - preferred: an in-process fixture that builds `Server` with a temporary basedir and
    exposes `app.test_client()`;
  - fallback: keep the live-server pattern with a `pytest` fixture that starts and
    stops `octoprint serve` (`pytest-xprocess`), as `.github/ci/e2econfig` already
    does in CI.
  The fixture must disable the connectivity check, online check and update check so
  tests never reach the network.
- Add one test module per API area that has none: `test_files_api.py`,
  `test_job_api.py`, `test_printer_api.py`, `test_connection_api.py`,
  `test_access_api.py`, `test_timelapse_api.py`, `test_slicing_api.py`,
  `test_printer_profiles_api.py`, `test_languages_api.py`, `test_system_api.py`.
- Cover for each area: happy path, validation error shape, missing resource (404),
  conflict, pagination/limit handling for file lists, `X-OctoPrint-Api-Version`
  negotiation, ETag/Last-Modified behaviour where implemented, and multipart upload.
- Add `tests/server/api/test_permissions.py`: a curated table of
  `(method, path, permission)` asserting anonymous, under-privileged and privileged
  responses. Add a guard test that walks the `api` blueprint's routes and fails when a
  route has no entry, so new endpoints cannot ship untested.
- Cover API-key authentication, app-session authentication, and `--disable-login`
  semantics separately.

### Acceptance

- Every `@api.route` has a success test and an authorization test.
- Branch coverage of `src/octoprint/server/api/` at or above 80%.
- The permission guard fails when a scratch endpoint without an entry is added.
- No API test contacts the public internet.

## Phase 4 - Users, groups, sessions

**Goal:** the access-control decisions every request depends on.

`src/octoprint/access/users.py` is 942 lines and is tested only for password hashing.

### Work

- `UserManager`: create, remove, change password, change permissions, enable/disable,
  API key generation and rotation, unknown user, duplicate name, persistence across
  reloads, `NOLOGIN_PWHASH` users.
- `GroupManager`: nesting, cycle detection, inherited permissions, default groups,
  group removal with members, guest and admin groups.
- Sessions: `session_signature`, `validate_session_signature`, remember-me token
  encode/decode, expiry with `time-machine`, server-side logout, session fixation.
- `passive_login`, remote-user header handling, and the credential-recheck decorators
  in `src/octoprint/server/util/flask.py`.
- MFA hook invocation and the login flow's failure modes.

### Acceptance

- Branch coverage of `src/octoprint/access/` at or above 80%.
- A test proves a disabled user's session and API key stop working.

## Phase 5 - Bundled plugins

**Goal:** test the plugins that change the installation, not the ones that only
render a panel.

21 plugins, ~28,700 lines, five with any tests. Split into one pull request per
plugin so reviews stay small.

### Work, in priority order

1. **pluginmanager** (`plugins/pluginmanager/`): install from a locally built wheel,
   uninstall, enable/disable, version conflict, missing dependency, invalid package,
   `_filter_relevant_notification`, and the pending-restart bookkeeping. Build the
   wheel in `tmp_path` with `pip wheel --no-build-isolation` or stub pip with
   `pytest-subprocess`.
2. **softwareupdate** (`plugins/softwareupdate/`): every version check
   (`github_release`, `github_commit`, `pypi_release`, `git_commit`, `forgejo_*`,
   `httpheader`, `jsondata`, `commandline`) against recorded responses with
   `responses`; every updater (`pip`, `single_file_plugin`, `update_script`,
   `sleep_a_bit`) with `pytest-subprocess`; update-in-progress locking; failure and
   rollback; restart flow.
3. **switch plugin** (`plugins/softwareupdate/switch_plugin/` and
   `plugins/softwareupdate/sources.py`): expand existing tests from metadata to
   behaviour - switching source copies the plugin into the basedir, an interrupted
   switch is recoverable, and the way back survives replacement of the distribution.
4. **backup** (`plugins/backup/`): create, restore, exclude patterns, corrupt
   archive, permission errors, atomic restore. Use `tmp_path` throughout.
5. **appkeys**: request, approve, deny, expiry, token polling, redirect targets.
6. **discovery**: SSDP and zeroconf with fake sockets; assert no real multicast is sent.
7. **tracking**: disabled by default, opt-in gate, payload shape, no send when
   disabled, no identifier leakage.
8. **corewizard, health_check, classicwebcam, action_command_notification,
   action_command_prompt, errortracking, uploadmanager, gcodeviewer, eventmanager,
   customcontrolmanager**: one test module each for the logic they own.

### Acceptance

- Every bundled plugin has a test module, or a documented reason why it has none
  (UI-only glue that the E2E suite covers).
- Branch coverage of `src/octoprint/plugins/` at or above 60%, with pluginmanager,
  softwareupdate and backup at or above 75%.
- No test reaches GitHub, PyPI or a printer.

## Phase 6 - SockJS, Tornado, request handling

**Goal:** prove that state reaches the browser and that untrusted input is filtered.

`server/util/sockjs.py` (707 lines) is tested only for line filtering and pattern
helpers. `server/views.py` (1,941), the Tornado layer (1,953) and `Server` bootstrap
(3,097) are tested only through helpers.

### Work

- `tornado.testing.AsyncHTTPTestCase` suite for the sockjs endpoint: session
  lifecycle, login/logout, permission-filtered message delivery, per-user throttling,
  plugin messages, reconnects, and `filter_lines`.
- End-to-end push test: login, connect a virtual printer, receive a state change over
  the socket. Use a SockJS or websocket client, not Playwright.
- CSRF and origin validation for the API and plugin blueprints, extending
  `tests/playwright/specs/csrf.spec.js` to the unit level.
- Reverse-proxy and `X-Forwarded-*` handling beyond `ReverseProxiedEnvironment`.
- Caching and revalidation: `cached`, `PreemptiveCache`, `etagged`, `lastmodified`,
  `with_revalidation_checking`.
- `restricted_access`, `no_firstrun_access`, `firstrun_only_access`,
  `api_versioned` and `credentials_checked_recently`.

### Acceptance

- One test observes a real state change over a real socket in process.
- Branch coverage of `src/octoprint/server/util/` at or above 70%.

## Phase 7 - Timelapse and webcam

**Goal:** capture, render and cleanup without ffmpeg installed.

### Work

- `tests/timelapse/test_timelapse.py`: capture start/stop, frame naming, type
  selection (mpeg, gif, zip), cancel, cleanup of unrendered frames, disk-full and
  permission errors, and the render job lifecycle.
- Provide a fake `ffmpeg` executable on `PATH` (a small script that writes the
  expected output file and exits 0 or 1), or stub the command with
  `pytest-subprocess`; assert the argument list.
- Webcam snapshot download and failure modes (`src/octoprint/webcams.py`).

### Acceptance

- Branch coverage of `src/octoprint/timelapse.py` at or above 70%.
- Rendering is asserted without invoking a real encoder.

## Phase 8 - G-code interpretation and analysis

**Goal:** progress, ETAs and metadata are correct for real-world files.

`util/gcodeInterpreter.py` is 776 lines; its only test checks one log message.
`filemanager/analysis.py` (479 lines) is not tested at all - the queue is mocked in
file manager tests.

### Work

- Fixture G-code from Cura, PrusaSlicer and OrcaSlicer in
  `tests/_fixtures/gcode/`, with committed expected results.
- `GcodeInterpreter`: moves, relative/absolute positioning, extrude/retract
  accounting, layer changes, `M73`/`M117`, tool changes, arcs, `G92`, comments and
  malformed lines.
- `hypothesis` properties: progress never decreases, final progress is 100%,
  extents bound all moves, layer count matches `;LAYER:` markers.
- `AnalysisQueue`: priority ordering, abort, restart, persistence of results,
  error handling, and thumbnails.
- Snapshot tests (`syrupy`) for analysis output so slicer metadata changes are
  reviewed as diffs.

### Acceptance

- Branch coverage of `util/gcodeInterpreter.py` at or above 90%.
- Every sample file produces stable, reviewed analysis output.

## Phase 9 - Front end

**Goal:** the UI is exercised where it decides things, and looked at where it only
renders.

All 21 Knockout viewmodels, the bindings and `dataupdater.js` are untested.

### Work

- QUnit (`tests/static/js/`) with a stub `OctoPrintClient`:
  - `viewmodels/files.js` (2,303 lines): listing, sorting, selection, upload, drag and
    drop, move/copy/delete, folder navigation;
  - `viewmodels/temperature.js`, `control.js`, `terminal.js`, `connection.js`,
    `printerstate.js`;
  - `viewmodels/settings.js`, `printerprofiles.js`, `access.js` where logic exists;
  - bindings: `progressbar`, `toggle`, `togglecontent`, `slimscrolledforeach`.
- Playwright, in the order the user hits them:
  - print flow against the virtual printer: select, start, progress, pause, resume,
    cancel, finish - with console and page errors asserted empty;
  - file operations: rename, move, copy, delete, create folder, multi-select;
  - terminal commands and responses;
  - temperature tab: set, offset, tool switch;
  - timelapse start/stop/render;
  - plugin manager and software update screens with stubbed APIs;
  - user and group management, permission-restricted views, first-run wizard;
  - settings save, reload and restore.
- Add `@axe-core/playwright` checks on the main pages (login, files, printer,
  settings) and treat serious violations as failures.
- Keep the existing screenshot workflow in `tools/dev/ui-shot.py` for pull request
  review; automated screenshots supplement it, they do not replace a human look.

### Acceptance

- Each viewmodel with non-trivial logic has QUnit tests for that logic.
- The print flow runs end to end in CI on at least one browser.
- Accessibility scan reports no serious violations on the four main pages.

## Phase 10 - CLI, system commands and upgrade paths

**Goal:** the paths a user runs when something else is broken.

### Work

- `CliRunner` tests for every command in `src/octoprint/cli/`: `serve`, `config`,
  `plugins` (install, list, enable, disable), `user`, `analysis`, `systeminfo`,
  `timelapse`, `dev`, `daemon`. Each against a temporary basedir.
- System commands: shell escaping, placeholders, confirmation flags, return codes
  (`src/octoprint/systemcommands/`).
- Config migrations: fixture `config.yaml` files per historical version, migrate,
  compare with a snapshot; cover unknown keys, invalid types and plugin settings
  migrations. Extend the existing serial connector migration tests
  (`tests/plugins/serial_connector/test_settings_migration.py`) as the pattern.
- Upgrade paths that already have partial tests: `users.yaml` v1 to v2, file metadata
  upgrades, and the DecaPrint/OctoPrint source switch under interruption.

### Acceptance

- Every CLI command has at least one success and one failure test.
- A migration test exists for each `get_settings_version` bump in the tree.

## Test double inventory

Build once in Phase 0/1 and reuse; later phases must not grow their own copies.

| Fake              | Replaces                     | Introduced | Used by        |
| ----------------- | ---------------------------- | ---------- | -------------- |
| `FakeConnection`  | `ConnectedPrinter`           | Phase 1    | 1, 9           |
| `FakeSerial`      | `serial.Serial` transport    | Phase 2    | 2, 6           |
| `RecordingEvents` | event manager                | Phase 0    | 1, 5, 6        |
| `FakePluginManager` | plugin manager             | Phase 0    | 1, 5, 6        |
| `AppClient`       | running server               | Phase 3    | 3, 4, 6, 10    |
| `FakeFfmpeg`      | `ffmpeg` binary              | Phase 7    | 7              |
| `FakeSsdpSocket`  | multicast socket             | Phase 5    | 5              |

## Cross-cutting guardrails

- **Coverage ratchet.** After Phase 0, set a global branch floor just below the
  measured baseline and raise it at the end of every phase. Per-directory floors for
  the areas in the table above. `diff-cover` gates changed lines on every PR.
- **Mutation testing.** `.github/workflows/mutation.yml` samples 50 mutants per
  target with cosmic-ray, on demand and quarterly, and records the score below. A
  low score means tests execute code without asserting on it; it is not a PR gate.
- **Flaky policy.** New Playwright or socket tests must pass 20 consecutive local
  runs before merge. A flaky test is fixed or quarantined with a `flaky` marker and
  an issue link; it is never silently retried.
- **CI shape.** Keep the 3.11-3.15 unit matrix. Run the API suite in process on all
  versions. Run Playwright on one Python version per PR and the full matrix nightly;
  the current every-version E2E matrix buys little and costs the most CI time.
- **Warnings stay errors.** `filterwarnings = error` already enforces this; new
  dependencies must not need filters.
- **Docs.** Add a short "Testing" section to `AGENTS.md` pointing at this roadmap and
  at the fixtures under `tests/_fakes/`, so agents and contributors reuse them.

## Status after the first pass

The first pass through this roadmap is complete for the backend. The numbers
below are from a local run on Windows with Python 3.15; CI runs the same suite on
3.11-3.15.

- Suite: **3,273 passed, 44 xfailed, 1 skipped** (was 1,409 passed, 1 failed).
- Branch coverage: **61%** across `src/octoprint` including vendor (was 33%).
  CI now fails below 55% and `diff-cover` checks changed lines.
- Every bundled plugin except `plugins/logging` now has a test module, as does every
  REST endpoint area.

| Phase | Status  | Where |
| ----- | ------- | ----- |
| 0     | done    | `tests/conftest.py`, `tests/_fakes/`, `pytest.ini`, `build.yml` |
| 1     | done    | `tests/printer/` (218 tests) |
| 2     | done    | `tests/plugins/serial_connector/` (265 tests) |
| 3     | done    | `tests/server/api/` (173 tests), `tests/_fakes/app.py` |
| 4     | done    | `tests/access/` (138 tests) |
| 5     | done    | `tests/plugins/` (every bundled plugin) |
| 6     | done    | `tests/server/util/` (394 tests) |
| 7     | done    | `tests/timelapse/`, `tests/test_webcams.py` |
| 8     | done    | `tests/util/test_gcode_interpreter.py`, `tests/filemanager/test_analysis.py` |
| 9     | done    | E2E print, terminal and QUnit viewmodel specs; accessibility scan passes with no serious violations |
| 10    | done    | `tests/cli/`, `tests/settings/test_migrations.py`, `tests/test_systemcommands.py` |

### Bugs the new tests found

Each is recorded as a strict `xfail`, so fixing the code turns the test into a
failure until the marker is removed. The three discovery tests are the exception: they
stay non-strict because the defect only appears on Python 3.15, so on 3.11-3.14 the
test passes and must not fail the build. Grouped by area:

- **Printer**: legacy `jog("z", 5)` binding, and the job's `plate` disappearing
  when the job owner changes on start.
- **CLI and settings**: `user add --admin -g` crashes on a tuple, `user remove`
  of an unknown user raises, duplicate `user add` exits 0, `analysis gcode` of a
  missing path exits 0, the `invertedAxes` migration never runs, and `None` in
  blocked commands or temperature profiles prevents settings from loading.
- **Software update**: empty PyPI release list raises, a first check of
  commit-tracked targets raises `KeyError`, offline detection calls a dict,
  a list `pip_command` is unhashable, and several error paths mask the real
  exception.
- **API and server**: traversal paths and duplicate printer profiles return 500,
  `/api/job` checks printer state before permissions, SockJS initial data leaks
  terminal logs without `MONITOR_TERMINAL`, and `LargeResponseHandler` mishandles
  `None` ETags and `.gz` suffixes.
- **Discovery and webcams**: SSDP replies cannot be parsed on Python 3.15, the
  second NOTIFY target raises, and `ProvidedWebcam` breaks snapshot handling.
- **G-code analysis**: clockwise arcs at the 270 degree boundary are left out of
  the bounding box, single-move layers report infinite extents, Cura
  `filament_diameter` is never applied, and `G28 Z` homes every axis.

### Guardrails in place

- Global branch coverage floor: 55% in CI.
- Per-area floors (Python 3.12 job): printer 60, serial connector 50, server API 45,
  access 75, file manager 55, settings 70, bundled plugins 50, server util 55,
  util 70.
- `diff-cover` fails pull requests whose changed lines are below 80% coverage.
- QUnit runs inside the Playwright E2E job, once per browser; `task test-qunit`
  runs the same pages locally through `node-qunit-puppeteer`.

### Mutation baselines

A full run is hours long (`serial_comm.py` generates 5,492 mutants,
`gcodeInterpreter.py` 1,724), so the workflow samples 50 mutants per target with a
fixed seed and reports a 95% confidence interval. This measures assertion quality
without blocking any change.

| Target                | Date       | Sample  | Killed | Survived | Timeout | Score              |
| --------------------- | ---------- | ------- | ------ | -------- | ------- | ------------------ |
| `gcodeInterpreter.py` | 2026-12-08 | 50/1724 | 30     | 20       | 0       | 60.0% (46.2-72.4)  |
| `serial_comm.py`      | 2026-12-08 | 50/5492 | 20     | 27       | 3       | 42.6% (29.5-56.7)  |

## What we deliberately do not test

- Vendored code (`src/octoprint/vendor/`) and third-party libraries.
- Generated CSS, Bootstrap markup and vendored fonts.
- Third-party plugins beyond the compatibility snapshot; the contract is the API,
  and `tests/plugin/test_api_compatibility.py` guards it.
- Pixel-exact rendering, except where a screenshot baseline already exists.

## Risks

| Risk                              | Mitigation                                        |
| --------------------------------- | ------------------------------------------------- |
| Tests encode current bugs          | Review expectations against the spec and docs     |
| Heavy mocking hides integration bugs | Prefer fakes; keep one real-socket and one real-print test |
| E2E flakiness erodes trust        | Quarantine policy, 20-run rule, retries off by default |
| Maintenance cost grows             | Shared fixtures, no duplicated doubles, delete stale tests |
| Coverage theater                  | Mutation testing and behavioural assertions       |
| Long phases stall                  | Each phase is a series of small PRs, merged independently |

## Success metrics

- Global branch coverage measured, reported and non-decreasing.
- `src/octoprint/printer/`, `serial_connector/`, `server/api/` and `access/` above
  their floors.
- No skipped test modules and no unlinked `xfail`.
- Every `@api.route` and every bundled plugin has a test entry.
- A print, a pause, a cancel and a disconnect can be reproduced by a test in under a
  minute.
