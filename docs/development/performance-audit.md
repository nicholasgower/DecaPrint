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

## Reproducing

```bash
python -m venv .venv
pip install -e ".[develop,performance]"
task test-performance
task profile                 # pyinstrument + cProfile for every workload
python tools/perf/audit.py gcode rest --html profiles
```

`--no-cprofile` skips the second pass when only the pyinstrument tree is needed.
