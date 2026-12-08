# Test coverage roadmap, second pass

Status: in progress · Owner: TBD · Last reviewed: 2026-12-08

This is the follow-up to [testing-roadmap.md](testing-roadmap.md). That pass built the
measurement, the fixtures and a first set of tests for every area; this pass is about
depth. The principles, the fakes and the phase history are in the first document, and
are not repeated here.

## Where the first pass stopped

The first pass met its breadth acceptance: every REST area and 21 of 22 bundled plugin
packages have tests (`plugins/logging` is the exception), and the suite grew from 1,409
passing tests to 3,273 (3,318 including the xfails and the one skip). It did not meet
most of the numeric acceptance criteria. Measured on 2026-12-08 (Windows, Python 3.15,
`--cov=octoprint --cov-branch`; the combined statement+branch figure `coverage report`
prints):

| Area                      | First-pass target | Measured | Status |
| ------------------------- | ----------------- | -------- | ------ |
| `printer/`                | 85%               | 68.9%    | not met |
| `plugins/serial_connector/` | 80%             | 58.8%    | not met |
| `server/api/`             | 80%               | 53.9%    | not met |
| `access/`                 | 80%               | 83.7%    | met     |
| `plugins/`                | 60%               | 57.2%    | not met |
| `plugins/pluginmanager/`  | 75%               | 46.7%    | not met |
| `plugins/softwareupdate/` | 75%               | 61.0%    | not met |
| `plugins/backup/`         | 75%               | 54.6%    | not met |
| `server/util/`            | 70%               | 65.7%    | not met |
| `timelapse.py`            | 70%               | 84.2%    | met     |
| `util/gcodeInterpreter.py` | 90%              | 88.8%    | not met |

The shortfall is not spread evenly. The uncovered edges are concentrated in a handful
of files, and they are the ones that handle failure, process lifecycle and the
configuration surface:

| File                                  | Coverage | Missed edges | Why it matters |
| ------------------------------------- | -------- | ------------ | -------------- |
| `server/views.py`                     | 12.2%    | 952 of 1,084 | HTML routes, login, recovery, plugin assets |
| `server/api/settings.py`              | 18.1%    | 883 of 1,078 | the whole `config.yaml` surface |
| `plugins/serial_connector/connector.py` | 21.6%  | 461 of 588   | connection state machine, autodetect |
| `server/__init__.py`                  | 27.1%    | 1,314 of 1,803 | startup, shutdown, safe mode |
| `plugins/achievements/__init__.py`    | 30.1%    | 466 of 667   | event fan-out, year rollover |
| `plugins/virtual_printer/virtual.py`  | 41.0%    | 1,372 of 2,326 | the device double the serial tests rely on |
| `plugins/pluginmanager/__init__.py`   | 46.5%    | 791 of 1,479 | install/uninstall |
| `plugins/softwareupdate/__init__.py`  | 48.8%    | 939 of 1,834 | the update path that can brick an install |
| `server/util/tornado.py`              | 50.7%    | 777 of 1,576 | uploads, downloads, ETag/gzip |
| `plugins/backup/__init__.py`          | 54.6%    | 539 of 1,186 | restore atomicity |
| `server/api/files.py`                 | 54.7%    | 506 of 1,116 | file operations over HTTP |
| `plugins/serial_connector/serial_comm.py` | 61.0% | 2,001 of 5,127 | the streaming loop |
| `filemanager/storage/local.py`        | 62.0%    | 606 of 1,593 | copy/move/delete and metadata |
| `printer/standard.py`                 | 72.8%    | 423 of 1,557 | job lifecycle edge cases |

Two caveats when reading these numbers:

- **Coverage counts `xfail` bodies as executed.** 43 markers (44 test cases) currently
  demonstrate a defect rather than correct behaviour, so part of the coverage is a
  record of bugs, not a guarantee.
- **Covered is not asserted.** The mutation baseline shows the gap where it matters
  most: `serial_comm.py` is 61% covered but only 42.6% of sampled mutants are killed,
  and `gcodeInterpreter.py` is 88.8% covered at 60.0%. Executing the streaming loop
  line by line is not the same as checking what it sent.

That is the premise of this pass: adding lines to the global percentage would be easy
and mostly worthless. The work below targets the failure paths that are missing, the
assertion strength where it is thin, and the defects the first pass froze as `xfail`.

## Principles for this pass

1. **A test that cannot fail is worse than no test.** Every new module asserts an
   observable (a command trace, an event, a status code, a file on disk), never that a
   function was called.
2. **Start from the failure mode, not from the line.** "What happens when the disk
   fills, the port disappears, the archive is truncated, the plugin raises in
   `on_event`?" produces tests that survive a refactor; "cover line 812" does not.
3. **Mutation-guided where the risk is highest.** Protocol and interpreter work is
   accepted on mutation score, not coverage. A phase that adds tests for
   `serial_comm.py` must show the score move.
4. **The suite stays fast.** The default suite is currently ~2m15s single process.
   Timing is faked with `time-machine`, never slept; anything that needs real seconds
   is marked `slow` and stays out of the default run.
5. **Every phase ends with a floor bump.** No area is left with a target it met but a
   floor it did not (see [Targets and ratchet](#targets-and-ratchet)).
6. **Every `xfail` has an owner and a date.** A marker is a promise to fix, not a
   parking space. The rule for new ones is stricter than the first pass: reason, issue
   and expected removal in the same line of sight.

## Phase overview

| Phase | Focus | Depends on | Estimate |
| ----- | ----- | ---------- | -------- |
| 11 | Process lifecycle, startup failures, safe mode | - | 6-8 days |
| 12 | HTML views, sessions and redirects | 11 | 5-7 days |
| 13 | Settings API and validation | 11 | 4-5 days |
| 14 | Files, uploads and downloads | 11 | 6-8 days |
| 15 | Serial protocol depth and mutation | 14 (upload fixtures only) | 8-10 days |
| 16 | Plugin failure isolation and updates | 11 | 8-10 days |
| 17 | Front end viewmodels and mutating flows | - | 10-14 days |
| 18 | A real socket and an installed-package smoke test | 11 | 4-6 days |

Phases 12-16 are independent of each other once Phase 11 lands; 17 needs nothing from
the backend. Roughly 51-68 engineer-days, less if 12-16 run in parallel.

On top of the phases, the [xfail track](#track-burn-down-the-xfails) runs continuously
and ships as small, independent PRs.

## Phase 11 - Process lifecycle, startup failures, safe mode

**Goal:** prove that a bad configuration, an occupied port, a failing plugin or a
killed process produces a diagnosable failure instead of a bricked instance, and that
shutdown leaves nothing behind.

`server/__init__.py` is 27% covered and 23 `_setup_*` methods exist; no test constructs
`Server`. The package `__init__.py` is at 48%.

### Work

- `tests/_fakes/server.py`: `ServerHarness` - temporary basedir, ephemeral port, checks
  disabled, `Server.run()` in a thread with a stop event, `wait_for_online()`, and a
  teardown that asserts no thread, socket or log handler survived. Use it for a
  handful of smoke tests only; everything else is unit-level so the suite stays fast
  and deterministic.
- `tests/server/test_setup.py`: one test per `_setup_*` method against the existing
  fakes - settings, plugin manager, file manager, timelapse, slicing, access, user
  manager, connectivity and update checks, web assets, start/stop hooks. Assert the
  singletons that get bound and the configuration they read, not just "no exception".
- `tests/server/test_startup_failures.py`: invalid `config.yaml`, `basedir` not
  writable, port already in use, unresolvable host, blocked plugin, missing template
  folder, plugin raising in `initialize`, plugin raising in `on_after_startup`. Each
  asserts the exception type, a message that names the cause, and that no thread or
  listening socket is left behind.
- `tests/server/test_safe_mode.py`: a `.incomplete_startup` marker yields safe mode with
  reason `incomplete_startup`; `server.startOnceInSafeMode`; `ignoreIncompleteStartup`;
  the plugin blocklist in safe mode; `last_safe_mode` written and cleared; the CLI
  reason strings in `cli/server.py`; safe mode loads bundled plugins but not
  third-party ones.
- Shutdown: stop while a print is active, stop while a plugin blocks in
  `on_shutdown`, a second `stop()` is a no-op, daemon stop. Signal handling is POSIX
  only and marked accordingly.

### Acceptance

- `server/__init__.py` at or above 55%, `octoprint/__init__.py` at or above 70%.
- Every startup failure has a test that names the failure and proves the process exits
  non-zero.
- An aborted startup is followed by a test that shows the next start in safe mode with
  the right reason.
- No test opens a real network port except the harness smoke tests; no test sleeps.

## Phase 12 - HTML views, sessions and redirects

**Goal:** every page the user can open has a permission test and an error-path test.

`server/views.py` is 12% covered: 27 `@app.route`s, only exercised indirectly. The API
has a route/permission guard; the HTML side has nothing.

### Work

- A `ViewsApp` fixture extending `tests/_fakes/app.py` with login enabled, users and
  groups, templates and the `g.locale` context; a client that can log in through the
  form and a second client with `session_transaction` for session checks.
- `tests/server/test_views.py`: a table of the 27 routes with (route, permission,
  expected status for anonymous, under-privileged and privileged), and a guard test
  that walks `app.url_map` for non-API rules and fails when a route has no entry - the
  same shape as `tests/server/api/test_permissions.py`.
- Session behaviour: the `redirect` target on login, a non-local redirect refused by
  `validate_local_redirect`, remember-me cookie flags (`HttpOnly`, `SameSite`, `Secure`
  with `server.cookies.secure`), logout clears the cookie, logging in twice does not
  reuse a session, MFA-pending redirect, `--disable-login` semantics.
- Rendering: a plugin-provided template and asset, tab and sidebar registration order,
  `lang` from `g.locale`, a template error rendering the 500 page rather than a
  traceback, a missing plugin asset returning 404, `/cached.gif` and `/robots.txt`.
- First run and recovery: `server.firstRun` renders `/` with the wizard and the
  first-run gate still admits it, `/recovery/` renders in safe mode,
  `/reverse-proxy-test/` and `/rescue/` render.
- Caching: ETag and Last-Modified on the download and asset routes.

### Acceptance

- `server/views.py` at or above 60%.
- The route guard fails when an unlisted view is added.
- No view returns 500 for a malformed path or query string.
- Permission refusals assert the status and that the response does not leak the target.

## Phase 13 - Settings API and validation

**Goal:** no settings write can leave `config.yaml` corrupt or accept a value the
application cannot use.

`server/api/settings.py` is 18% covered and it is the largest configuration surface in
the application. The existing coverage is one live-server module in `tests/http_api/`.

### Work

- `tests/server/api/test_settings_api.py` in process: read defaults, write each
  section, plugin-scoped writes, unknown keys, wrong types with the field path in the
  error, `None` in lists and profiles, `_config_version` after a migration, overlays,
  restart-required flags, API version negotiation, the broadcast and its payload.
- Concurrency: two clients writing different sections do not corrupt the file; a write
  that fails validation leaves `config.yaml` byte-identical (assert the file content,
  not a mock call).
- A section guard generated from the pydantic `Config` model: adding a config section
  without a read and an invalid-write test fails CI.
- Parity with `octoprint config get/set/remove` for the same values.

### Acceptance

- `server/api/settings.py` at or above 70%.
- Every section in the schema has a read and a rejected-write test.
- A failed write never changes the file on disk.

## Phase 14 - Files, uploads and downloads

**Goal:** an upload or download that fails half-way leaves nothing behind and reports
the failure; file operations are atomic and fire the documented events.

`server/util/tornado.py` is 51%, `server/api/files.py` 55%, `filemanager/storage/local.py`
62%. This area already produced a real bug (the Windows path separator in the upload
validator) and two open `xfail`s (path traversal returning 500).

### Work

- Upload matrix: multipart, chunked, resumable, gzip-encoded, plus the upload manager
  integration; an aborted body (client disconnect mid-stream), disk full (injected
  filesystem error), a Windows-locked destination, unicode and long names, duplicate
  names, folder targets, sanitized names, and select/print immediately after upload.
- Download side: ETag and `If-None-Match`, Last-Modified and `If-Modified-Since`,
  Range requests, `Content-Disposition` with unicode names, `.gz` suffixes, the
  `LargeResponseHandler` paths behind the two open `xfail`s, path traversal and hidden
  files.
- File manager: copy and move with recursion and metadata sidecars, delete a folder
  while a job references it, free-space reporting, and the watcher events (added,
  removed, moved, updated) reaching SockJS.
- Storage fallback and the upload storage handler's security path over real requests.

### Acceptance

- `server/util/tornado.py` at or above 70%, `server/api/files.py` and
  `filemanager/storage/local.py` at or above 75%.
- An aborted or rejected upload leaves `uploadtemp` empty.
- Every file mutation fires the documented event with the expected payload.

## Phase 15 - Serial protocol depth and mutation

**Goal:** the streaming loop behaves correctly when the device misbehaves, and the tests
assert the commands that went out, not just the state that ended up.

`serial_comm.py` is 61% covered at 42.6% mutation; `connector.py` is 22% covered. The
first pass proved a print runs; this pass covers the ways a print fails.

### Work

- `tests/plugins/serial_connector/test_debug_commands.py`: a table over the
  `!!DEBUG:` commands (`dont_answer`, `go_awol`, `drop_connection`, `rerequest_last`,
  `prepare_ok`, `resend_ratio`, `trigger_resend_*`, `trigger_missing_*`,
  `trigger_fatal_error_*`, `toggle_klipper_connection`, `action_disconnect`,
  `mintemp_error`, `maxtemp_error`, `start_sd`/`select_sd`/`cancel_sd`, `reset`) and
  the states (idle, printing, paused, error), asserting the command trace, the events,
  and the recovery. A guard test parses `DEBUG_USAGE` and fails when a state-changing
  command has no row, the way the API permission table guards routes.
- Failure sequences end to end: a resend storm under `resend_ratio`, a device that goes
  AWOL mid-print, a disconnect during a pause, `M112` while paused, a queue overflow, an
  `ok` with no pending command, checksum and line-number classification, a
  communication repair, and reconnect with autoconnect while ports appear and vanish.
- `connector.py`: the connection state machine, autodetection, a baud rate change while
  connected, a profile switch, and `connection.close` during a print.
- Timing through `time-machine`; the pause script, timeouts and `sleep_after` never wait
  on a real clock.

### Acceptance

- `plugins/serial_connector/` at or above 75%, `connector.py` at or above 55%.
- Mutation score of `serial_comm.py` at or above 60% on the 50-mutant sample, with a
  200-mutant audit once in the pass.
- Every `!!DEBUG:` command that changes host state has a table row.
- No test sleeps; the suite time does not grow by more than 15 seconds.

## Phase 16 - Plugin failure isolation and updates

**Goal:** a plugin that fails, an install that is interrupted and a restore that is
corrupt all leave the instance in its previous state.

`plugins/` is 57% overall, with pluginmanager at 47%, softwareupdate at 61%, backup at
55% and achievements at 30%. The first pass asked for 75% on the update-critical three
and did not reach it.

### Work

- Hook isolation: one test per hook family in `docs/plugins/hooks.rst` where the plugin
  raises or returns invalid data; assert the exception is recorded, the other plugins
  still run, and the server stays up. Include settings, asset, template, event and API
  hooks.
- `pluginmanager`: an interrupted install, an invalid wheel, a missing dependency, an
  uninstall while enabled, a version conflict, a blocked plugin; assert the plugins
  folder has no partial artifact afterwards.
- `softwareupdate`: an interrupted check (timeout), an interrupted update (killed
  subprocess), a rollback after a failed pip run, a list `pip_command` (open `xfail`),
  concurrent checks, and every check source's failure response.
- `backup`: a corrupt archive, a partial restore with a basedir snapshot before and
  after, permission denied, a plugin backup provider raising, exclude patterns, and a
  backup or restore requested during a print.
- `achievements`: year rollover, a corrupt data file, duplicate events and a mid-run
  disable.

### Acceptance

- `plugins/` at or above 65%, pluginmanager at or above 60%, softwareupdate and backup
  at or above 70%.
- A failed install, update or restore leaves the previous state intact (assert the
  filesystem, not a mock).
- No hook failure brings the server down.

## Phase 17 - Front end viewmodels and mutating flows

**Goal:** the UI is exercised where it decides something, not only where it renders.

QUnit covers `helpers.js`, the client base and `printerstate`. The other 20 viewmodels
and 11 bindings are untested; Playwright covers the print flow, the terminal and the
accessibility scan.

### Work

- QUnit modules with the stub client, starting with the viewmodels that hold logic:
  `files.js`, `temperature.js`, `connection.js`, `settings.js`, `printerprofiles.js`,
  `access.js`, plus the `progressbar`, `toggle`, `togglecontent` and
  `slimscrolledforeach` bindings.
- Playwright flows, each asserting console and page errors empty (reuse the no-error
  fixture): file operations (rename, move, copy, delete, create folder, multi-select),
  temperature set/offset/tool switch, timelapse start/stop/render, plugin manager and
  software update with `page.route` stubs, user and group management, the first-run
  wizard, settings save/reload/restore, and the upload manager.
- Permission-restricted views: a control hidden for a user without `CONTROL` stays
  hidden, and the underlying API still refuses the call (the UI is not the guard).

### Acceptance

- Each viewmodel with branching logic has QUnit tests for that logic.
- Each mutating flow has a Playwright spec; none of them produces a console or page
  error.
- The accessibility baseline lists stay empty.
- The E2E job stays under 10 minutes on the slowest runner.

## Phase 18 - A real socket and an installed-package smoke test

**Goal:** one test observes a state change arrive over a real socket, and the packaged
wheel and sdist are proven to serve the UI, not just to install.

SockJS is unit-tested through stubs; the first pass's "one real socket" acceptance was
not met. `tests/http_api/` exists but is deselected, and the install jobs stop after
`pip install`.

### Work

- `tests/server/test_sockjs_e2e.py` using the Phase 11 harness: connect a websocket
  client, log in, connect the virtual printer, observe a state change and a temperature
  update, assert the payload shape and order, permission-filtered delivery for an
  anonymous and an under-privileged client, backlog replay after reconnect, and a
  plugin-emitted message.
- Run the `http_api` marker in CI against a live server started from the e2e config, so
  header and version negotiation are also covered over a real HTTP stack.
- Installed-package smoke in `install-tests.yml`: after `pip install` of the wheel and
  the sdist, run `octoprint --version`, start with a temporary basedir, fetch `/` and
  `/login/` and assert the template markers and a bundled plugin load. This is the test
  that catches missing package data - templates, translations, bundled plugins - which
  none of the current jobs do.

### Acceptance

- A real state change is observed over a real socket in process.
- The socket test passes 20 consecutive runs before it is enabled in CI.
- The install jobs fail when templates, translations or bundled plugin files are
  missing from the artifact.

## Track: burn down the xfails

The 43 markers are the most concrete work in this plan: each one is a defect that
already has a failing test. They ship as small PRs outside the phase sequence, in this
order.

| Priority | Defect | Markers | Notes |
| -------- | ------ | ------- | ----- |
| 1 | SockJS initial state sends terminal logs without `MONITOR_TERMINAL` | 2 | information leak |
| 2 | `/api/job` checks printer state before the `PRINT` permission | 1 | 409 leaks state, should be 403 |
| 3 | `errortracking` matcher calls `exc.errorgetattr` | 3 | typo, silences all `IOError` handling |
| 4 | `remove_permissions_from_users` iterates dict keys | 1 | permission removal silently does nothing |
| 5 | Settings: `invertedAxes` never migrates, `None` in lists/profiles crashes load | 3 | data loss on upgrade |
| 6 | Traversal paths and duplicate profiles return 500 | 3 | file exposure, wrong status |
| 7 | `G28 Z` homes every axis, arc bounding box, single-move extents, Cura diameter, progress callback aborts load | 5 | wrong analysis output |
| 8 | `LargeResponseHandler` on `None` ETag and `.gz` suffix | 2 | 500 on download |
| 9 | Software update error paths (8) and discovery on 3.15 (3) | 11 | update and discovery failures |
| 10 | CLI exit codes, `jog("z", 5)`, job `plate`, checksum message | 7 | usability and correctness |
| 11 | `ProvidedWebcam`, `conditional()`, `ApiVersioned` header | 5 | snapshot and decorator handling |

Rules:

- One defect per PR, with the fix and the marker removal in the same commit; the strict
  markers turn red the moment the bug is fixed, which is the acceptance signal.
- The three discovery markers stay non-strict because they only fail on Python 3.15.
- No marker may be added without a reason, an owner and a target quarter.

## Targets and ratchet

Coverage targets are the combined statement+branch figure. The floor is set **after**
the target is reached, to measured minus 3 points, so CI never gates on work that has
not landed yet.

| Area | Measured | Floor today | Target | Floor after |
| ---- | -------- | ----------- | ------ | ----------- |
| `printer/` | 68.9% | 60 | 80% | 75 |
| `plugins/serial_connector/` | 58.8% | 50 | 75% | 70 |
| `server/api/` | 53.9% | 45 | 75% | 70 |
| `access/` | 83.7% | 75 | 88% | 83 |
| `plugins/` | 57.2% | 50 | 65% | 62 |
| `server/util/` | 65.7% | 55 | 75% | 70 |
| `filemanager/` | 60.4% | 55 | 75% | 70 |
| `settings/` | 78.4% | 70 | 82% | 78 |
| `util/` | 77.6% | 70 | 82% | 78 |
| `server/views.py` | 12.2% | - | 60% | 55 |
| `server/__init__.py` | 27.1% | - | 55% | 50 |
| `server/api/settings.py` | 18.1% | - | 70% | 65 |

Mutation targets replace coverage targets for the two targets that exist and add two:

| Target | Score today | Target | Sample |
| ------ | ----------- | ------ | ------ |
| `util/gcodeInterpreter.py` | 60.0% | 75% | 50, 200 quarterly |
| `plugins/serial_connector/serial_comm.py` | 42.6% | 60% | 50, 200 quarterly |
| `plugins/serial_connector/connector.py` | - | 55% | 50 |
| `filemanager/storage/local.py` | - | 50% | 50 |

The global floor stays at 55% and `diff-cover` stays at 80%; this pass does not raise
the global number as a goal, because the areas above move it anyway.

## Status after the first wave

Measured 2026-12-08 on the wave-1 branch (`test/p2-wave1`): Windows, Python 3.15,
`--cov=octoprint --cov-branch`, 2m23s single process.

| Measure                  | After the first pass     | After wave 1             |
| ------------------------ | ------------------------ | ------------------------ |
| Python suite             | 3,273 passed, 44 xfailed | 3,543 passed, 7 xfailed  |
| Branch coverage (total)  | 61%                      | 68%                      |
| Original `xfail` markers | 43                       | 0                        |
| New markers              | -                        | 3 (7 cases, settings API) |

| Phase | Status | Where |
| ----- | ------ | ----- |
| 11 | done, except shutdown | `tests/server/test_safe_mode.py`, `test_startup_failures.py`, `test_setup.py`, `test_server_harness.py`; `server/__init__.py` 27% -> 59% |
| 12 | done | `tests/server/test_views.py` (29 routes, permission table + guard, sessions, rendering, 304s); `server/views.py` 12% -> 72% |
| 13 | partly | `tests/server/api/test_settings_api.py` (66 pass, guard, atomicity, broadcast); `server/api/settings.py` 18% -> 68%; three defects remain xfailed (see below) |
| 14 | done | `tests/server/api/test_files_edge_cases.py`, `tests/server/util/test_upload_handlers_extra.py`; upload cleanup on a truncated body fixed |
| 15 | done | `tests/plugins/serial_connector/test_debug_commands.py` (43-row matrix + `DEBUG_USAGE` guard); serial tests 265 -> 309 |
| 16 | done | hook isolation, pluginmanager/backup/softwareupdate/achievements failure tests; three defects fixed |
| 17 | partly | QUnit pages for temperature, connection, files, settings, printerprofiles, access (465 assertions across 10 pages) and the toggle/togglecontent/progressbar/slimscrolledforeach bindings; Playwright flows for file operations, temperature, user/group management and settings persistence |
| 18 | done | `tests/server/test_sockjs_e2e.py` (real websocket), installed-package smoke in `install-tests.yml` |
| xfails | done | all 43 original markers fixed, each with the regression test |

The wave also fixed about ten defects that the new tests found along the way: a
`templatetypes` hook crashing without a `TemplatePlugin`, a single-file plugin left
behind after a failed import, update checks reporting a timeout as `unknown`, a
non-object temperature profile answering 500, folder collisions crashing the sanity
check, an occupied port leaking `OSError` past the CLI, an unknown plugin asset and a
log download answering 500, a truncated upload leaving its temp file, and a JS offset
validation that accepted anything.

### What is left

The remaining work is planned in [testing-roadmap-3.md](testing-roadmap-3.md).

- **Settings API validation (3 markers, 7 cases).** Schema-invalid values are persisted
  with a 200, and a rejected multi-section write leaves the earlier section applied in
  memory until the next save. Both need a validation pass before `_saveSettings`
  mutates the live settings tree.
- **Coverage targets not yet met.** `printer/` 70% (target 80), `serial_connector/`
  63% (75), `server/api/` 65% (75), `plugins/` 61% (65), `filemanager/` 61% (75),
  `server/api/settings.py` 68% (70), pluginmanager 50% (60), softwareupdate 62% (70),
  backup 57% (70).
- **Mutation scores** were not re-measured after the serial work; the next quarterly
  run should show whether the debug matrix moved `serial_comm.py` past 42.6%.
- **Phase 17** covers 6 of the 21 viewmodels and the four logic bindings; the remaining
  viewmodels and the timelapse, plugin-manager, wizard and upload-manager flows are
  open.
- **Shutdown** stays out of reach until `Server` grows a stop path; the harness
  disables the uncancellable heartbeat timer and skips the daemon workers.
- **The 20-run flake rule** was sampled at 5 runs for the socket test.

The floors were raised to match the measurements: printer 62, serial 55, server API
57, access 78, plugins 54, server util 70, settings 78, util 73, the new views floor
60, `server/__init__.py` 50 and `server/api/settings.py` 60. Each sits roughly eight
points below the Windows measurement to leave room for the Linux CI number.

## Sequencing

1. Phase 11 first: the harness and the lifecycle tests are the prerequisite for 12, 14
   and 18, and they remove the biggest single unknown.
2. Phases 12, 13, 14 and 16 in parallel once 11 lands; each one is a series of small
   PRs by file, with its own floor bump.
3. Phase 15 can start immediately (it needs only the Phase 14 upload fixture for the
   SD-print cases), but its mutation work should follow the failure-mode tests.
4. Phase 17 runs in parallel from the start; it does not depend on the backend.
5. Phase 18 last, because it consumes the harness and should not be built twice.
6. The xfail track runs throughout, highest priority first, one PR per defect.

## Risks

| Risk | Mitigation |
| ---- | ---------- |
| A process-level harness is slow and flaky | one harness, four smoke tests; everything else unit-level against fakes |
| The suite outgrows its runtime budget | default run budget, `slow` marker, no wall-clock sleeps |
| Coverage theatre returns | mutation targets and the failure-mode rule, not line counts |
| Fixtures get duplicated | extend `tests/_fakes/`, no parallel harnesses per phase |
| Windows and Linux disagree | POSIX-only marks, CI is Linux, platform tests named as such |
| xfail fixes expand in scope | one defect per PR, priority table, no drive-by refactors |

## Success metrics

- Every target in [Targets and ratchet](#targets-and-ratchet) met, with the floors
  raised afterwards.
- Mutation scores at 75% (interpreter) and 60% (serial), with the two new targets
  measured at least once.
- Zero unlinked `xfail` markers; every one fixed, or carrying an owner and a target
  quarter.
- One real-socket test and the installed-package smoke test green in CI.
- The default suite stays under 3 minutes single process; no quarantined test older
  than 30 days.

## What this pass deliberately leaves alone

- Vendored code (`src/octoprint/vendor/`), generated CSS/LESS and Bootstrap markup.
- Firmware behaviour beyond `virtual_printer`; no hardware-in-the-loop tests.
- Locale-by-locale rendering beyond English and German, and pixel-exact screenshots.
- The Windows service and daemon wrappers, which CI cannot exercise.
- Third-party plugins beyond the compatibility snapshot.
