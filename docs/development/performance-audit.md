# Performance audit: 2026-12-08

Status: snapshot of `dev` at `10f685ecd`, measured on one machine. The absolute
numbers will differ elsewhere; the purpose of this document is the ranking of
causes and the follow-up work, not a permanent baseline. The benchmark suite and
the nightly comparison are the permanent regression gate (see
[Performance benchmarks](performance.rst)).

## Method

- Machine: Windows 11 Education 10.0.26300, 13th Gen Intel Core i7-13700K, 24
  logical processors, 63.8 GB RAM.
- Python 3.15.2, editable install of this checkout.
- `task test-performance`: 16 benchmarks, calibration-normalized, with warmup
  and at least five rounds.
- `python tools/perf/audit.py --html <dir>`: pyinstrument at a 1 ms sampling
  interval plus a cProfile cumulative pass for each workload. Profiler overhead
  is visible in absolute times but not in the call ranking.
- Workloads: 100,000-line G-code analysis, 100,000 settings gets on a leaf path,
  50,000 serial temperature lines, a 20x50 storage tree, and 20 requests each to
  `/api/settings`, `/api/files` and `/api/printer` through the in-process app.

## Baseline

| Benchmark | Mean |
| --- | ---: |
| G-code analysis, 100k lines | 424 ms |
| G-code parameter parse | 0.2 us |
| Serial temperature stream, 100 lines | 381 us |
| Settings get, leaf path | 11.6 us |
| File storage listing, 20x50 | 38.9 ms |
| Event dispatch, 32 subscribers | 25.7 us |
| Printer commands, 100 dispatches | 88.5 us |
| Plugin hook dispatch, 16 plugins | 21.8 us |
| REST `/api/settings` | 5.29 ms |
| REST `/api/files` | 1.86 ms |
| REST `/api/printer` | 472 us |
| REST upload | 12.5 ms |
| SockJS fan-out, 32 clients | 165 us |
| Startup (imports + init + Server) | 1.77 s |

## Findings, ranked by expected impact

### 1. Settings lookups rescan every key for leaf paths

`Settings.get` on a leaf path spends most of its time in
`HierarchicalChainMap._cached_prefixed_keys`
(`src/octoprint/settings/__init__.py:287`). The method only stores the result
when the prefix has children:

```python
keys = [k for k in self._chainmap.keys() if k.startswith(prefix)]
if keys:
    self._prefixed_keys[prefix] = keys
return self._prefixed_keys.get(prefix, [])
```

A leaf such as `server.port` produces an empty list, so the negative result is
never cached. Every subsequent get scans every key in the map again.

Evidence:

- 100,005 gets: 21,601,080 `KeysView.__iter__` calls, 21,501,075
  `str.startswith` calls. `_cached_prefixed_keys` alone is 3.36 s of 7.62 s
  under cProfile.
- `/api/settings` calls settings getters about 159 times per request; in the
  REST profile it is 0.45 s of 1.14 s across 20 requests.

Recommendation: cache empty lists too (or store a sentinel), and keep relying on
`_invalidate_prefixed_keys` for invalidation. The existing invalidation removes
ancestor and descendant prefixes, so it already covers setting a value under a
previously empty prefix. Add a regression test for writing to an empty prefix
and reading it back.

Expected impact: most of the 3.4 s in the settings workload and roughly a third
of `/api/settings` latency. It also touches every request that reads settings.

Update 2026-12-09: the negative cache landed, together with a resolved-value cache
in `Settings._get_value` for immutable leaves. Entries are tagged with a generation
counter that `HierarchicalChainMap` bumps on every mutation (set, delete, overlay
insert/delete, `top_map` replacement), so a write cannot leave a stale value behind.
`Settings.get` on a leaf path drops from **2.7 µs to 0.63 µs** (4.2x) and the
`/api/settings` payload reuses the cached leaves. While wiring the invalidation it
turned out that a scalar `set_by_path` never invalidated the prefix cache when it
added a new leaf, so a previously empty parent stayed cached as empty; both setters
now invalidate unconditionally. The file type tree (`full_extension_tree`) is cached
per plugin manager as well, which removes a plugin hook round trip from every
`get_file_type` and `valid_file_type` call during a listing.

Update 2026-12-10 (issue #39): the leaf cache made individual settings gets cheap,
but `GET /api/settings` still rebuilt everything per request - and paid for the
plugin settings twice, once in the ETag factory (full `on_settings_load` walk plus
a `repr` hash of the whole effective config) and once in the handler (serial port
scan for the legacy shape, script listing/loading, ~90 permission checks in path
redaction, plugin settings again). The serialized payload is now cached, keyed on
the settings generation, the serving SettingsPlugin implementations, the requesting
user's needs set, the API shape, webcam inclusion and the gcode script files'
name/size/mtime signature; the ETag hashes the same dimensions and no longer
rebuilds plugin settings. The response body is byte-identical to the uncached one
for both API shapes. Benchmark (`test_rest_api[settings]`, this machine):
**2.48 ms -> 0.59 ms mean**. On the Raspberry Pi 4 from issue #39 the uncached
request took 0.6 s during page load, most of it plugin settings, the serial scan
and redaction, all of which now run once per settings change instead of once per
request; the first request after a change still pays the full build. The security
shape of the cache is audit row V29 in `docs/security.md`.

### 2. File storage canonicalizes the same paths repeatedly

`LocalFileStorage` calls `sanitize`/`canonicalize` for each entry and each
recursive folder level (`src/octoprint/filemanager/storage/local.py:966`,
`:987`, `:1085`). Those call `is_sub_path_of` (`src/octoprint/util/paths.py:22`),
which calls `os.path.realpath`.

Evidence: one storage tree of 1,000 files, built and listed five times, makes
9,041 `realpath` calls and 23,562 `nt._getfinalpathname` calls. `realpath`
accounts for 0.78 s of the 1.53 s storage profile; `sanitize`/`canonicalize` are
1.36 s cumulative. The listing benchmark is 38.9 ms per scan.

Recommendation: canonicalize the storage base folder once at construction and
reuse it, and cache the sanitized path per storage entry. Keep a final containment
check for paths that could escape the base, but do not repeat `realpath` for the
same prefix on every entry.

Expected impact: 30-50% off `list_storage_entries`, startup metadata scanning,
and any API call that walks the file tree. Security-sensitive: the check and its
tests must stay.

Update 2026-12-09: the caches landed. `LocalFileStorage` memoizes `sanitize_name`,
`sanitize_path` and `sanitize`, keyed by the input and the `really_universal` flag,
and drops the path caches on every mutation and after a 60 s TTL. The 20x50 listing
benchmark drops from **44.2 ms to about 9 ms** (median 8.7 ms, roughly 5x) with a
warm cache; the first listing is unchanged. `search_through_file` (the G-code viewer's
skip-until scan) memoizes its result by path, term, mtime and size, turning a repeat
scan of `bp_case.gcode` from **22.9 ms into 0.1 ms**. The containment check, its
symlink test, and a new test for a symlink swapped in after caching are in
`tests/filemanager/test_localstorage.py`.

### 3. G-code analysis parses every line several times

Each move line calls `getCodeFloat` separately for X, Y, Z, E and F; arcs add
I, J and R. For 300,000 move lines the cProfile run records 1,548,021
`getCodeFloat` calls, 3,084,030 `str.find` calls and 1.53 million
`MinMax3D.record` calls.

Evidence (cProfile, 6.32 s for three 100k-line analyses):

| Function | Cumulative |
| --- | ---: |
| `_load` | 6.23 s |
| `getCodeFloat` / `getCode` | 1.83 s / 1.55 s |
| `MinMax3D.record` | 1.55 s |
| `_track_layer` | 0.42 s |
| `Vector3D.__sub__` | 0.32 s |

The parameter scan is repeated work on the same line. Recommendation: parse the
parameters once per line into a small dict or tuple and pass that to the move and
arc branches. A secondary, lower-risk change is to skip `MinMax3D.record` when a
coordinate did not change, but that needs care with the travel/print distinction.

Expected impact: 15-25% of analysis time for the single-pass parse. G-code
analysis is the largest absolute cost in the suite, so this looked like the
highest-value code change after the settings cache.

A parse-once implementation was measured while working through the finding. A
single regex pass and a whitespace-split pass ran 63% and 7% slower than the
targeted lookups on the 100k-line workload: `str.find` for the five parameters
that are present is cheaper than tokenizing the whole line. The finding is
therefore not pursued as written; beating the current code needs a different
parser, such as a compiled helper.

### 4. Serial temperature parsing re-enters the regex engine per line

`parse_temperature_line` (`src/octoprint/plugins/serial_connector/serial_comm.py:6786`)
is 8 us per line. The cProfile run shows 50,000 calls to `re.finditer` and 50,000
to `re._compile`, plus `canonicalize_temperatures` (`:6637`) creating a lambda
per call. The pattern lookup hits the regex cache but still pays the lookup and
argument handling on every line.

Recommendation: compile the temperature pattern once at module level and reuse
it, and hoist the `canonicalize_temperatures` callback out of the per-call path.

Expected impact: 10-20% of the parser. The absolute saving is small because
serial lines arrive at tens per second; do it as a cleanup when touching the
serial connector, not as a priority.

## What is already efficient

- Printer command dispatch is about 0.9 us per command; the work there is
  argument handling and a synchronous call into the connector.
- Plugin hook dispatch is about 1.4 us per plugin, including the real
  `time_this` wrappers.
- SockJS fan-out is about 5 us per client, including JSON encoding.
- Event dispatch to 32 subscribers is 25.7 us.
- G-code parameter parsing is 0.2 us per call; the cost is the number of calls,
  not the call itself (see finding 3).
- No accidental quadratic behavior was found: storage scanning is linear in
  entries, G-code analysis is linear in lines, and settings lookups are constant
  apart from the prefix scan in finding 1.

## Follow-up work

Each finding becomes its own pull request with before/after numbers from the
benchmark suite and the profiler:

1. Cache negative prefix lookups in `HierarchicalChainMap` (finding 1).
2. Cache canonical storage paths (finding 2).
3. Parse G-code parameters once per line (finding 3) — **measured negative, not
   pursued**; both parse-once variants were slower than the targeted lookups.
4. Precompile the serial temperature pattern (finding 4, opportunistic).

The first three are worth doing; the fourth is a small cleanup. The benchmark
manifest already covers each path, so the before/after runs use the same tests
that guard the change.

## Plugin timing recorder overhead (issue 36)

Replacing the `time_this` plugin wrappers with the recording wrapper from
`octoprint.plugin.timings` was measured with a targeted `timeit`
microbenchmark (200,000 calls of a trivial function, recorder on, on
2026-12-10): the plain call took 0.022 us, the old `time_this` wrapper
0.267 us and the recording wrapper 0.490 us per call. The recorder therefore
adds about 0.22 us per call on top of the wrapper that already existed,
well inside the low-microsecond budget, so the sampling fallback
(`PluginTimingsRecorder(sample_every=N)`) is not enabled. The full
performance harness was not run for this change.

## Print stalls with several printers in one process (issue 173)

Each connected printer has its own reader, sender and state thread, but all threads of
the process share one interpreter lock. Issue #173 reported that one server with four
printers had rare but long stalls (up to 224 ms) when limited to 0.25 CPU. A stall is
the time a printer's planner is empty in the middle of a print.

Measured on 2026-12-23 in WSL 2 (Ubuntu 24.04, Python 3.12.3): four simulated Marlin
printers on ptys with a 16 move planner and 115200 baud wire time, state polled every
5 s. Two causes were found, neither of them in the streaming itself:

1. The plugin manager downloaded and processed the whole plugin repository on every
   `PRINT_STARTED` event, once per printer and at the same time. It now only does so when
   connectivity returns, as intended, besides startup and requests for the list.
2. Python lets a busy thread keep the lock for 5 ms while others wait. Sending one line
   takes several handovers, so a single busy background thread used up the time between
   lines. The server now lowers the interval to 2 ms (`THREAD_SWITCH_INTERVAL`).

| Scenario | Before: stalls per printer, longest | After |
| --- | ---: | ---: |
| 4 printers, 25% CPU quota set before the prints start (2 runs) | 5 to 6, 90 ms; 1, 67 ms | 0 |
| 4 printers, 75 lines/s, busy background thread | 155 to 163, 99 ms | 0 |
| 1 printer, 75 lines/s, busy background thread | 181, 32 ms | 0 |
| 1 and 4 printers on one CPU core, 75 and 200 lines/s (2 runs each) | not measured in the same session | 0 |

Shorter intervals are not better: with all printers on one core at 200 lines/s, 2 ms gave
4 stalls in three runs, 1 ms up to 85 and 0.5 ms up to 27 per printer in a single run.
At 200 lines/s with a busy background thread the printers still stalled at 1 ms and
0.5 ms; 2 ms was not measured there. A quota below what the printers need in total
(about 15% of a core here for four at 75 lines/s) stalls them in any setup.

## Announcement channel fetch after startup (issue 40)

The announcements view model used to fetch its channel data from every startup
callback: the login/permission callbacks and the connectivity event all ran
from the binding phase, so the request was in the middle of the startup work,
together with the request for the settings. It now queues a single request and
runs it from `onStartupComplete`.

Measured on 2026-12-13 against a throwaway instance
(`tools/dev/isolated-server.ps1`, Edge 159 headless, viewport 1500x1000). The
page records the moment the XHR is started (`XMLHttpRequest.send`) and the
moment `OctoPrint.coreui.startedUp` becomes true, so the ordering does not
depend on runner network latency. Three alternating runs each, request start
relative to startup complete:

| Run | Before | After |
| --- | --- | --- |
| 1 | -141.5 ms | +106.0 ms |
| 2 | -129.4 ms | +105.8 ms |
| 3 | -138.5 ms | +120.3 ms |

Before, the request was issued during startup in every run; after, it is issued
about 110 ms after the interface is up, i.e. roughly 245 ms later in the startup
timeline. Exactly one channel request is sent per load in both cases, so the
deferral adds no duplicate traffic. The visible result (unread badge, priority
notification, reader dialog) is unchanged; the change only moves when the work
happens.

## Reproducing

```bash
python -m venv .venv
pip install -e ".[develop,performance]"
task test-performance
task profile                 # pyinstrument + cProfile for every workload
python tools/perf/audit.py gcode rest --html profiles
```

`--no-cprofile` skips the second pass when only the pyinstrument tree is needed.
