# Test coverage roadmap, fourth pass

Status: in progress - Owner: TBD - Last reviewed: 2026-12-14

This follows [testing-roadmap-3.md](testing-roadmap-3.md). The first three passes
measured the inherited suite, filled its breadth and raised the floors. This pass is
about something narrower: the fork's own feature and performance work changed a number
of OctoPrint code paths, and the tests that should prove the old behavior still holds
were written around those changes rather than through them.

The rule for this pass is simple: **a fork change is not done until a test pins the
inherited behavior it displaced**, not just the new behavior it added.

## Why this pass exists

The fork point with upstream is `7cb41bbf` (2026-12-07). Since then `dev` has 11 `feat`
commits and six `perf` commits. Most of them added their own tests, so the features are
not the gap. The gap is the old contract at the edge of each change:

- the native G-code backend added a parallel analyzer but dropped a public
  `GcodeInterpreter.load(..., throttle=...)` behavior on the native path;
- the file-list performance work rewrote the `/api/files` depth, ETag and
  single-entry lookup paths;
- the settings, storage, extension-tree and scan caches introduced invalidation
  contracts that did not exist before;
- the DecaPrint/OctoPrint switch and the nightly source change how the software update
  plugin builds the inherited OctoPrint check;
- the development login bypass changed the default login loader;
- `Server.stop()` replaced the atexit closure.

The last measured state (testing-roadmap-3, 2026-12-08, before the newest commits) is
still the best guide to where inherited behavior is thinnest:

| Area                  | Last measured | Target |
| --------------------- | ------------- | ------ |
| `printer/`            | 70.1%         | 80%    |
| `serial_connector/`   | 63.3%         | 75%    |
| `server/api/`         | 65.1%         | 75%    |
| `filemanager/`        | 61.4%         | 75%    |
| `plugins/`            | 60.8%         | 65%    |
| `plugins/pluginmanager/` | 49.9%      | 60%    |
| `plugins/softwareupdate/` | 61.9%     | 70%    |
| `server/__init__.py`  | 59.1%         | 55%    |

This pass does not chase the global number. It targets the changed edges and raises the
floor only after the characterization tests are in place.

## Principles

1. **Assert the old observable.** A test for a fork change must fail if the inherited
   behavior changes, even when the new feature still works.
2. **Test the boundary, not the implementation.** Cache tests assert what a caller can
   observe after a mutation or after the TTL, not that a dictionary was filled.
3. **A regression test is a fix.** A test that demonstrates a defect and a matching code
   change ship together; no new `xfail` and no skipped marker.
4. **No new wall-clock sleeps.** TTLs are injected, never waited on; the one browser
   preload test uses a short explicit timer because the behavior itself is a timer.
5. **One finding, one commit.** Each phase below is a small PR or a path-limited commit.

## Phase overview

| Phase | Focus | Changed by | Depends on |
| ----- | ----- | ---------- | ---------- |
| 26 | Native backend contract | `06245d162` | - |
| 27 | Storage sanitization caches | `b488db560`, `bac97fc97` | - |
| 28 | Files API depth and revalidation | `1b1797f4a`, `5c476c757` | - |
| 29 | Settings value cache | `b488db560` | - |
| 30 | Server stop path | `6d55115d4` | - |
| 31 | Development login bypass | `bc084d283` | - |
| 32 | File browser viewmodel | `1b1797f4a`, `163649f63` | 28 |
| 33 | Software update inherited path | `1a9806ce3`, `0591397e4` | - |
| 34 | Remaining caches and session | `b488db560`, `5c476c757` | - |

Phases 26-29 and 31-33 are independent. Phase 32 follows 28 because it asserts the API
shape the viewmodel consumes.

## Phase 26 - Native backend contract

**Goal:** the Python interpreter remains the reference, and a public `load()` call
behaves the same whether or not the extension is installed.

### Work

- Add a characterization test for `GcodeInterpreter.load(..., throttle=...)`: the
  argument must still call the callback per line, or the native path must step aside.
  `src/octoprint/cli/analysis.py` passes this callback from
  `gcodeAnalysis.throttle_normalprio`, so ignoring it also removes the analysis
  throttle on production wheels.
- Compare both backends for the non-default `load()` arguments: `speedx`, `speedy`,
  `offsets`, `max_extruders`, `g90_extruder` and `bed_z`.
- Compare both backends on CRLF input, invalid UTF-8 and a missing final newline; the
  Python path opens with `errors="replace"` and `newline=""`.
- Keep the fixture parity, fallback, abort, progress and API-version tests.

### Acceptance

- The throttle test fails when the native path is forced and `load()` still calls it.
- Every `load()` argument has a parity case.
- No test requires the extension; parity tests skip when it is absent.

## Phase 27 - Storage sanitization caches

**Goal:** a cached path never weakens the containment guarantee, and every mutation
drops the cache.

### Work

- Extend the mutation test from `add_folder` to `remove_file`, `remove_folder`,
  `copy_file`, `move_file`, `copy_folder`, `move_folder` and metadata writes.
- Add a cached-child test on POSIX: cache `escape/secret.txt`, replace `escape` with an
  outside symlink, and prove what happens at the TTL boundary. Document the accepted
  60 s window instead of pretending the current parent-only test covers it.
- Assert the cache bound and the `really_universal` key remain independent.

### Acceptance

- Every mutation in `_update_last_activity()` has a test that observes a re-resolved
  path.
- The cached-child behavior at the TTL boundary is pinned explicitly.

## Phase 28 - Files API depth and revalidation

**Goal:** the per-folder listing and the ETag path behave like the old recursive
listing for the callers that still use it.

### Work

- Cover `/api/files/<origin>?path=<folder>`, including a missing folder and a
  traversal attempt.
- Cover nested file metadata and folder metadata with `recursive=false`, and assert the
  folder still returns its immediate children.
- Assert the ETag is scoped to the subpath, changes after a write in that folder, and
  answers a valid `If-None-Match`/`If-Modified-Since` pair with 304 and the repeat
  validators.
- Keep the legacy `/api/files` and `/api/files?recursive=true` expectations.

### Acceptance

- Every query parameter added by `1b1797f4a` has an API-level test.
- A `304` from the files API repeats the ETag and the private cache directive.

## Phase 29 - Settings value cache

**Goal:** a read after any supported mutation is the value a caller would have seen
before the cache existed.

### Work

- Cover typed setters (`setInt`, `setFloat`, `setBoolean`) followed by their typed
  getters.
- Cover `save()`/`load()` and an external file edit followed by `load()`.
- Cover a subtree delete and a write under a previously empty prefix.
- Assert that mutable results (`get(..., merged=True)`, a dict subtree) are not shared
  between callers.

### Acceptance

- Every `Settings` mutation entry point is represented by a read-after-write test.
- A caller cannot mutate another caller's returned dict or list.

## Phase 30 - Server stop path

**Goal:** the shutdown steps that used to live in the atexit closure run exactly once,
from either `stop()` or process exit.

### Work

- Assert the heartbeat timer is alive before `stop()` and cancelled after it.
- Assert `_register_shutdown_handlers()` registers `stop` with `atexit` and still
  installs the SIGTERM handler.
- Add a partial-start case: `stop()` before `run()` and after a failed setup must not
  raise.
- Isolate a raising `ShutdownPlugin` so the daemon pidfile cleanup and the log still
  happen.

### Acceptance

- Shutdown side effects are asserted individually: heartbeat, event, plugins, daemon.
- No test depends on the interpreter's own `atexit` firing.

## Phase 31 - Development login bypass

**Goal:** `--disable-login` is available only in a development setup and changes
nothing when it is off.

### Work

- Assert `Server(disable_login=True)` raises on a release version and before the
  heartbeat is started.
- Assert the default setup still installs `load_user_from_request` and leaves
  `login_bypass_user` as `None`.
- Assert the bypass user is an administrator, and that an explicit API key still loads
  its own user instead of the bypass identity.

### Acceptance

- The release guard is tested at the `Server` boundary, not only in the CLI.
- The flag-off path is asserted independently of the existing login tests.

## Phase 32 - File browser viewmodel

**Goal:** the old browsing behavior survives the per-folder rewrite.

### Work

- QUnit: first open loads one folder; a second open uses the folder cache.
- QUnit: concurrent opens share one request; a failed load leaves the folder
  retryable.
- QUnit: search and the move dialog force the full tree; refresh clears folder, tree
  and preload state.
- QUnit: hover prefetch waits for the delay, is cancelled on leave, and skips loaded or
  in-flight folders.

### Acceptance

- No test opens a real network request; `OctoPrint.files` is stubbed.
- A refresh test asserts the cache is empty and pending preloads are cancelled.

## Phase 33 - Software update inherited path

**Goal:** selecting the OctoPrint source still produces the check the plugin shipped
before the source profiles existed.

### Work

- Golden test `expand_check({"source": "octoprint"})` plus defaults: `type`, `user`,
  `repo`, `method`, `pip`, `restart`, `update_script`, `stable_branch`,
  `prerelease_branches`.
- Assert an overlay containing an `octoprint` entry cannot change the configured source.
- Keep the migration, switch, nightly and download-name tests as they are.

### Acceptance

- The OctoPrint profile test names every key of the pre-fork default check.
- The core overlay is ignored while third-party checks keep working.

## Phase 34 - Remaining caches and session

**Goal:** close the low-risk gaps without turning this pass into a second breadth pass.

### Work

- `search_through_file`: same-size rewrite with a new mtime, regex results and the
  bound.
- Extension tree: assert `PluginManager.reload_plugins()` invalidates the shared tree,
  or make the public function return a copy.
- Plugin manager notices: a refresh that raises resets the in-flight flag, keeps the
  cached notices and retries on the next read.
- Session cookie: login survives requests that send no `Set-Cookie`, logout still
  clears, and API-key requests never get a session cookie.

### Acceptance

- No global cache outlives a test's fixture.
- The session test uses the real login manager, not only a bare Flask session.

## In-flight branches

These are not on `dev` yet. When they merge, run the same characterization against the
inherited file they touch:

| Branch | Inherited surface |
| ------ | ----------------- |
| `feat/resume-from-gcode-line` | `printer/standard.py`, `serial_comm.py` |
| `feat/upload-compression-and-resume` | `server/api/files.py`, `filemanager` upload path |
| `feat/connection-vidpid-and-profiles` | `serial_comm.py`, `printer/standard.py`, `server/__init__.py` |
| `feat/tab-visibility-and-viewer-stats` | `util/gcodeInterpreter.py` (re-run native parity) |
| `feat/timed-cancel-confirmation` | `server/api/settings.py`, `printerstate.js` |
| `fix/webcam-compat-warning-flood` | `viewmodels/settings.js` |

## Status after the review-driven expansion

Measured on `dev` on 2026-12-14 (Windows, Python 3.15,
`--cov=octoprint --cov-branch`):

| Measure             | Before                         | After                          |
| ------------------- | ------------------------------ | ------------------------------ |
| Python suite        | 4,976 passed, 37 skipped       | 5,493 passed, 37 skipped       |
| Combined coverage   | 76.8%                          | 79.8%                          |
| Statement coverage  | 79.8%                          | 82.6%                          |
| Branch coverage     | 68.1%                          | 71.8%                          |
| QUnit pages         | 22                             | 28 (53 new tests, 264 asserts) |
| Playwright specs    | 23                             | 25                             |

| Area                        | Before | After  | Floor |
| --------------------------- | ------ | ------ | ----- |
| `printer/`                  | 82.5%  | 87.0%  | 79    |
| `printer/profile.py`        | 71.4%  | 95.1%  | -     |
| `plugins/serial_connector/` | 79.4%  | 79.5%  | 71    |
| `plugins/virtual_printer/`  | 54.8%  | 64.5%  | -     |
| `server/api/`               | 79.5%  | 80.3%  | 72    |
| `filemanager/`              | 83.6%  | 84.1%  | 76    |
| `plugins/`                  | 74.4%  | 79.0%  | 71    |
| `server/views.py`           | 73.1%  | 84.8%  | 76    |
| `server/__init__.py`        | 62.2%  | 71.0%  | 63    |
| `cli/`                      | 60.4%  | 72.2%  | 64    |
| `plugins/tracking/`         | 50.4%  | 92.9%  | 84    |
| `plugins/announcements/`    | 49.5%  | 94.4%  | 86    |
| `plugins/health_check/`     | 61.4%  | 96.3%  | 88    |
| `plugins/logging/`          | 36.0%  | 100.0% | 92    |
| `access/`                   | 85.2%  | 85.9%  | 78    |
| `util/`                     | 81.3%  | 82.0%  | 74    |

The floors in `.github/workflows/unit-tests.yml` were raised to roughly the new
measurement minus eight points, and floors were added for `cli/` and the four
previously unguarded plugin packages. `access/` remains below its 88% pass-3 target
at 85.9%. JavaScript line/branch coverage is still not instrumented, and mutation
scores have not been re-measured since the serial and native G-code additions.

## What this pass does not do

- It does not raise the global coverage floor beyond the changes above. The changed
  areas needed the characterization tests first.
- It does not replace the first three roadmaps. The phases there still own the
  breadth and mutation work.
- It does not add a `slow` suite. Everything here runs in the default suite.
