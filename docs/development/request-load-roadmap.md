# HTTP request load roadmap

Status: implemented 2026-12-09, with the deferred items listed under Status below.
Based on one browser capture of the UI boot on a live DecaPrint host (2026-12-06).
The stages below are ordered by measured impact, and each change was judged against
a capture from `tools/dev/request-capture.py`.

Related: [Performance benchmarks](performance.rst),
[Performance audit](performance-audit.md),
[Request profiling](request-profiling.rst).

## Progress

Implemented, in four stages. A local reference point: one warm load of the e2e
fixture set is 79 requests, 334 ms of summed handler time and 540 ms wall clock;
the 65-request capture that started this work came from a different host and
plugin set, so capture that host again before comparing.

**Stage 0, harness.** `tools/dev/request-capture.py` records a HAR, redacts
credentials and writes a summary: request count, per-endpoint `app;dur`, wall
clock, concurrency, status counts, cached responses and duplicate URLs. It
discards a warm-up load (the same boot measured 3,177 ms cold and 334 ms warm),
`--loads 2` records a reload in the same context, which is where the 304s appear,
and `--max-requests` / `--max-app-ms` turn it into a budget gate. Storage seeding
is not automated; point it at an instance whose uploads folder is populated.

**Stage 1, cache correctness.**

- Validators are compared weak and strong, so a client revalidating with the
  validator it was given gets a 304 that repeats the ETag and carries
  `Cache-Control: private, max-age=0, must-revalidate`.
- `If-Modified-Since` alone answers 304 before the etag factory runs.
- A single file's metadata resolves the entry directly: 83 ms to 3.1 ms,
  independent of the number of siblings.
- The plugin manager refreshes stale notices in a background thread; an explicit
  `?refresh=true` is the only path that waits.
- The session cookie is only written when the session changed. The cause of the
  per-response rotation was that `passive_login` runs on every permission check;
  it now skips `login_user` when the request already runs as that user and writes
  the `usersession` keys only when their values differ. A second request to an
  authenticated endpoint carries no `Set-Cookie`.

**Stage 2, client request diet.**

- `OctoPrintClient` shares identical in-flight GETs between callers, with an
  opt-in TTL (`{cache: milliseconds}`) for sequential repeats. Callers with their
  own jQuery callbacks are excluded, as are non-GET methods.
- Access groups and users are fetched when the settings dialog is shown, and the
  timelapse data when its tab is shown, instead of during startup. The fixture
  boot dropped from 82 to 79 requests; on the captured host the same three
  requests took about 50 ms.
- `/downloads/files/...` now emits a weak `ETag` and answers `If-None-Match` with
  a 304, so the G-code viewer's second fetch of the same file transfers no body
  (a 1.16 MB download in the original capture).

**Stage 3, request shape and transport.**

- `docs/configuration/reverse-proxy.rst` documents Caddy and nginx profiles that
  terminate HTTP/2 and keep HTTP/1.1 upstream.
- `?depth=` and top-level listings without `children` are deferred: a
  depth-limited listing still pays the recursive hash that validates it, because
  `_create_etag` hashes the whole tree. The change needs a depth-scoped validator
  first or it moves cost instead of removing it.
- A batch boot endpoint is declined. Coalescing, revalidation and the TTL removed
  the requests it would have merged.

**Stage 4, keep it that way.**

- `net;dur` in `Server-Timing` reports the time a handler spent in outbound
  requests; wired into the software update check (297 ms of upstream time on a
  forced check) and available to plugins as `measure_outbound_request`.
- The startup rule is documented for plugin authors in
  [the view model callbacks](../plugins/viewmodels.rst): fetch on tab or settings
  show, and never call a remote service inside a startup request.
- `tests/playwright/specs/request-budget.spec.js` asserts the advisory boot
  budget, and the capture tool's `--max-*` flags do the same outside CI.

Still open, and why:

- The `/api/settings` GET is still refetched every boot: the external
  *uicustomizer* plugin POSTs to the same URL at startup, and a successful POST
  invalidates the cached GET (RFC 9110 section 9.3.3). The rule is documented; the
  plugin is not ours.
- A folder detail still lists its parent, so it stays proportional to the folder's
  siblings. Files, the frequent case, are constant time.
- Third-party plugins that fetch everything at startup (`announcements` alone is
  1.3 s in the local set) are covered by the documented rule, not by code here.

## Why this exists

Performance work so far looks at the cost of server-side functions
([Performance audit](performance-audit.md)) and at keeping those costs from eroding
([Performance benchmarks](performance.rst)). Neither sees what the browser actually
asks for. A HAR export does, and it shows that the dominant cost of loading the UI is
not any single handler but the number of requests and the fact that most of them are
for views nobody opened.

The cheapest optimisation is to stop issuing the request. That is what this roadmap
plans, in the order that removes the most work per unit of risk.

## The capture

One UI load, visible tab `#tab_plugin_resource_monitor`, 65 requests, `onLoad` at
1.36 s but the last response at 10.2 s.

| Measure | Value |
| --- | --- |
| Requests | 65 |
| Summed `Server-Timing: app;dur` | 21.7 s |
| Cumulative `blocked` | ~30 s |
| Payload (`content.size`) | 3.0 MB |
| Last response | 10.2 s |

Most expensive endpoints:

| Request | Calls | Server time | Payload |
| --- | --- | --- | --- |
| `/plugin/announcements/channels` | 1 | 5,796 ms | 7 KB |
| `/api/files/local/<file>` | 6 | 4,464 ms | 62 KB |
| `/api/files?recursive=true` | 2 (1 aborted) | 3,598 ms | 176 KB |
| `/plugin/pluginmanager/plugins` | 1 | 1,387 ms | 11 KB |
| `POST /api/settings` | 1 | 1,275 ms | 27 KB |
| `/api/plugin/file_check` | 1 | 1,121 ms | 0.1 KB |
| `SpoolManager/loadSpoolsByQuery` | 8 | 979 ms | 9 KB |
| `GET /api/settings` | 1 | 705 ms | 27 KB |
| `marlingcodedocumentation` | 2 | 82 ms | 336 KB |

Method note: the export's `bodySize` is not wire size. For most entries it equals
`content.size + headersSize` (98 + 474 = 572, 167,680 + 886 = 168,566), so the summary
tool must use payload sizes and `Server-Timing`, never `bodySize`. Only the two G-code
downloads carry a genuine compressed size.

## Scope

In scope:

- the HTTP responses the server emits (validators, cache headers, session cookies and
  their effect on caching);
- the core JavaScript client's request behaviour;
- how the bundled plugins load their data;
- documented deployment guidance for HTTP/2.

Out of scope:

- third-party plugin internals. The rule goes in the plugin docs and the capture
  measures the result; their code is not ours to change.
- frontend rendering cost and JavaScript parse time.
- server-side function micro-optimisation. That is the
  [performance audit](performance-audit.md)'s job; this roadmap only removes calls.
- HTTP/2 termination inside Tornado.

## Principles

- **Remove, then cache, then compress, then parallelise.** A request that is never
  sent beats every other improvement.
- **Prove it with the same capture.** No stage closes without before/after numbers
  from the Stage 0 harness, taken on the same machine.
- **The plugin API is frozen.** New lifecycle hooks are additive. `onStartup` keeps
  its meaning for third-party plugins.
- **Every change gets its `docs/security.md` §6 row.** Caching and session changes are
  audited as such, not as cosmetic.
- **Acceptance is a number**, as in the other roadmaps.

## Stage 0: capture harness

Goal: one command, one set of numbers.

- Add `tools/dev/request-capture.py`, next to `ui-shot.py`. It starts an isolated
  server (same basedir semantics as `tools/dev/isolated-server.ps1`), seeds a
  deterministic storage tree (a 1,000-file uploads folder and two ~1 MB G-code files),
  logs in, opens a named tab, and exports the HAR.
- Emit a machine-readable summary next to the HAR: request count, per-endpoint call
  count, payload, summed and per-endpoint `app;dur`, wall clock to the last response,
  the request-time total and a concurrency factor (`blocked` where the browser records
  it), and the set of duplicate URLs.
- Keep the HAR and the summary out of the repository; a pull request quotes the
  summary in its body.
- Discard one warm-up load before the measured one. The first load compiles the
  templates and fills the server's caches: in the smoke run of this harness the
  same boot measured 3,177 ms of handler time cold and 335 ms warm.
- The tool documents the `bodySize` caveat above so the next reader does not repeat
  the mistake.

Acceptance: two consecutive captures report the same request count within ±2 and the
same set of unique URLs; the summary names the five most expensive endpoints.

## Stage 1: make the cache real (core only)

Goal: a repeat visit costs almost nothing. No plugin changes.

1. **Fix validators.** `check_etag` in `src/octoprint/server/util/flask.py` compares
   the computed digest with `request.if_none_match`, but Werkzeug's `ETags` contains
   only strong tags, so the weak `W/"…"` the server hands out and the browser sends
   back can never match. Normalise the comparison or emit strong validators.
2. **Short-circuit revalidation.** `with_revalidation_checking` runs `etag_factory`
   before testing the condition, so `/api/files?recursive=true` hashes the whole tree
   even when the last-modified value already proves nothing changed. Evaluate the
   cheap factory first and return 304 before the expensive one.
3. **One file, one lookup.** `/api/files/<origin>/<path>` falls into
   `_getFileList(..., level=1)` and analyses every sibling before picking the file.
   Resolve the entry with `get_storage_entry` and convert that one entry.
4. **Stop setting the session cookie on every response.**
   `OctoPrintSessionInterface.should_set_cookie` returns true for every non-static
   endpoint, so all 65 responses carry `Set-Cookie` and `Vary: Cookie`.
5. **Plugin manager notices.** Serve from cache and refresh in the background;
   `?refresh=true` stays as the explicit path.
6. **Software update on boot.** Confirm a warm cache never blocks on the network, and
   expose the outbound time as a `net;dur=` component of `Server-Timing`.

Tests: extend `tests/server/util/test_flask_decorators.py` with "weak validator in,
304 out" and "no etag factory call when last-modified matches"; extend
`tests/server/api/test_files_api.py` with the single-entry lookup and a 304 round trip.

Acceptance: every repeated GET answers 304; the six file-detail requests become one
200 plus 304s; a second `/api/files?recursive=true` costs under 100 ms of app time; a
GET that does not touch the session carries no `Set-Cookie`.

Risk: a 304 must stay `private` and must never be shared between users.

## Stage 2: fewer requests from the client

Goal: the boot asks for what is on screen.

1. **Coalesce and cache in the client.** `OctoPrintClient` (`static/js/app/client/`)
   shares one promise between identical in-flight GETs and offers an opt-in short TTL
   per call. Never applies to POST, PUT or DELETE.
2. **Use it on the measured duplicates:** the six `/api/files/local/<file>` calls, the
   eight SpoolManager queries, the two Marlin documentation fetches.
3. **Lazy lifecycle for bundled plugins.** Settings panes fetch on
   `onSettingsBeforeShow`, tabs on `onTabShown`; `onStartup` becomes I/O-free for
   bundled plugins. Third-party plugins are untouched.
4. **One handshake.** The capture shows two SockJS handshakes and two passive logins
   before settings is fetched. Find the trigger and make the boot do it once.
5. **Download once.** The G-code viewer fetches the same 1.16 MB file twice; cache the
   blob and revalidate the download instead.

Acceptance: at most 25 requests at boot; no URL fetched more than once per load; the
visible tab renders before the settings-only endpoints are requested.

Risk: a plugin that reads data in `onStartup` and assumes it has arrived. Do the
bundled plugins first, keep the core contract, and verify with the compat suite.

## Stage 3: request shape and transport

1. **Smaller listings.** `?depth=` for `/api/files`, and top-level listings without
   every folder's `children`; the UI asks when a folder opens.
2. **Decide the batch question.** A `/api/boot` payload only if the Stage 2 capture
   still shows more than about ten requests; otherwise the client cache is enough.
3. **HTTP/2 by proxy.** Document a Caddy or nginx profile that terminates h2 and keeps
   HTTP/1.1 upstream. Six connections and 30 s of cumulative `blocked` is what h2
   removes, and it helps third-party plugins without touching them.

Acceptance: at most six requests in flight, cumulative `blocked` under 2 s, with the
wall-clock target met.

## Stage 4: keep it that way

1. `tests/playwright/specs/request-budget.spec.js` boots the UI and asserts request
   count and summed `app;dur` against budgets. Advisory first, blocking after a stable
   week, matching how the performance gate rolls out.
2. Document the rule in the plugin docs: a GET the UI makes during startup must not do
   outbound network I/O; return cached data and refresh asynchronously.
3. Add the `net;dur=` `Server-Timing` component so a slow plugin handler is
   attributable from a browser capture alone.
4. Link the targets below from the "frontend (later)" row in
   [Performance benchmarks](performance.rst) so the two efforts meet.

## Targets

The table is the projection made from the 65-request capture. Only the local
fixture numbers could be measured after the work, because the captured host and
its plugin set were not available again: one warm load there is 79 requests and
334 ms of summed handler time, down from 82 and 341 ms before the lazy-loading
change. Re-capture the original host to check the projection.

| Metric | Baseline | Stage 1 | Stage 2 | Stage 3 |
| --- | --- | --- | --- | --- |
| Requests at boot | 65 | 65 | ≤ 25 | ≤ 20 |
| Summed app time | 21.7 s | ≤ 16 s | ≤ 6 s | ≤ 5 s |
| Last response | 10.2 s | ≤ 8 s | ≤ 3 s | ≤ 2 s |
| Payload | 3.0 MB | 2.9 MB | ≤ 1.6 MB | ≤ 1.5 MB |

The request-count target assumed that most of the fan-out was core-owned. It is
not: of the 65 requests, about 40 came from third-party plugins that fetch on
startup. The rule for those is documented, the enumeration is not ours to change.

Payload is dominated by the G-code download and is the least important of the four;
the request count and the summed handler time are what the gate should watch.

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Cache changes leak one user's data to another | 304 responses stay `private`; `Vary: Cookie` on authenticated JSON; audit row per change |
| Lazy loading breaks a third-party plugin | Core `onStartup` unchanged; only bundled plugins move; plugin API snapshot stays green |
| Capture varies between runs | Seeded basedir, one machine, fixed tab, accept ±2 requests |
| h2 proxy adds a component operators do not run | Documented profile only, no new required dependency |
| ANN announcements' 5.8 s is not ours to fix | Measure it, report it, and ship the "no outbound I/O in a startup GET" rule |
| Optimising handlers instead of removing calls | Ranking rule: request count first, handler time second |

## Open questions

- Whether a single `/api/boot` payload is worth the API surface, or whether the client
  cache removes enough requests on its own.
- Whether the session cookie can be dropped from `Vary` on unauthenticated routes, or
  whether that is too subtle to be safe.
- Whether the two-handshake boot is a bug in the socket client or a deliberate
  reaction to session rotation; the fix differs.
- Where the request budget test belongs: Playwright (real browser, real HTTP) or a
  lighter in-process check. The former is more honest and slower.
