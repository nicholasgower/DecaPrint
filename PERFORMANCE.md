# DecaPrint vs OctoPrint: performance

DecaPrint is a drop-in fork of OctoPrint: the same plugin API, the same data
directory, the same G-code. This document measures what DecaPrint does faster,
on one machine, with both implementations running the same harness.

**Short version** (details and caveats below):

| Task | OctoPrint | DecaPrint | Difference |
| --- | ---: | ---: | ---: |
| Analyze a 100,000-line G-code file | 417 ms | **20 ms** (native) | **21x faster** |
| Re-list a 1,000-file library | 833 ms | **9.4 ms** | **88x faster** |
| First listing of that library | 832 ms | **102 ms** | **8.2x faster** |
| `GET /api/files` (400 files) | 370 ms | **3.7 ms** | **99x faster** |
| Fetch one file's metadata | 48.8 ms | **2.3 ms** | **21x faster** |
| `GET /api/settings` | 30.9 ms | **20.0 ms** | **1.5x faster** |
| Nine core requests during UI boot | 1.21 s | **0.45 s** | **2.7x faster** |
| Look up one leaf setting | 11.1 µs | **0.61 µs** | **18x faster** |

All numbers are medians on the machine described under [Method](#method). On a
different machine the milliseconds change, and so do the ratios: the listing
figures in particular depend on how expensive path resolution is on the host
(see [Caveats](#caveats)).

## What makes it faster

DecaPrint's `dev` branch carries four pieces of work that touch the hot paths.
None of them changes the plugin API, the file format or the REST API.

1. **Cached settings lookups** (`perf(cache)`). `Settings.get` on a leaf path
   used to rescan every key in the configuration chain and never cache the
   "no children here" result. DecaPrint caches empty prefix lists and resolved
   immutable leaves, invalidated by a generation counter on every write.
2. **Cached storage paths and file scans** (`perf(cache)`).
   `LocalFileStorage` memoizes `sanitize_name`, `sanitize_path` and `sanitize`,
   drops the path caches on mutation and after 60 s, and stops walking the
   whole subtree when a caller only needs one level. The G-code viewer's
   `search_through_file` result is cached by path, term, modification time and
   size.
3. **A native G-code analyzer** (`feat(native)`). The analysis loop is ported to
   Rust, now Blood, behind the existing `GcodeInterpreter` API. When the extension is not
   built, or an analysis asks for throttling, the Python interpreter runs
   exactly as before.
4. **A lighter UI boot** (`perf(requests)`). Conditional `304` answers for
   revalidation, single-file metadata resolved without listing its folder,
   plugin notices refreshed in the background, a session cookie only when the
   session changed, and identical in-flight GETs coalesced in the client.

## Method

- **DecaPrint**: `dev` at `2e7b3ccfd` (2026-12-09).
- **OctoPrint**: `dev` at `525cae7`, the upstream commit DecaPrint's
  `upstream/dev` tracked at measurement time.
- **Runtime**: Python 3.15.2 with the dependency set of the installed OctoPrint
  checkout. Either tree is selected by putting its `src` directory first on
  `PYTHONPATH`; the same interpreter and packages serve both runs.
- **Machine**: Windows 11 Education 10.0.26300, 13th Gen Intel Core i7-13700K,
  24 logical processors, 63.8 GB RAM, local SSD.
- **Harness**: [`tools/perf/upstream_compare.py`](tools/perf/upstream_compare.py).
  Both sides run the same code; it builds its own fixtures and imports only
  APIs that exist in both trees.
- **Samples**: in-process workloads run at least 5 timed repetitions each
  (usually 15-200) after a warmup, and report the median. The HTTP runs start
  a fresh server, warm each endpoint with 5 requests, then take 40 samples and
  report the median. Three complete HTTP runs per implementation, and the table
  uses the median of the three run medians.
- **Fairness**: both servers use a fresh basedir, an identical `config.yaml`,
  the same bundled plugins, a local admin login, no external network, and the
  same 8 x 50-file upload library. Listing responses were checked to return the
  same number of entries (8 folders) on both sides.
- **Drift check**: a fixed pure-Python calibration loop measured 406 µs on
  OctoPrint and 409 µs on DecaPrint, so the two run sets are directly
  comparable and no cross-machine normalization was needed.

## Results

### G-code analysis

The 100,000-line fixture mixes `G1` moves, `G2` arcs and layer changes, like a
mid-sized print.

| | Median | vs OctoPrint |
| --- | ---: | ---: |
| OctoPrint, Python analyzer | 417 ms | baseline |
| DecaPrint, Python analyzer | 442 ms | no change (within noise) |
| DecaPrint, native analyzer | **19.8 ms** | **21x faster** |

The native and Python backends are compared against each other by
`tests/util/test_gcode_native.py` (its 21 tests pass, including the ones that
compare both backends on the fixtures and on a real file), so the speed does not
come from skipping work. The native path is used whenever an analysis does not
request throttling, which by default includes the high-priority pass for a
freshly uploaded file.
It is built for Linux x86-64/ARM64/ARMv7 and Windows x86-64/x86/ARM64; on other
platforms the Python analyzer runs as before.

### File and folder listings

This is where the improvement is largest, because a listing used to resolve the
same paths repeatedly through `os.path.realpath`.

| Workload | OctoPrint | DecaPrint | Difference |
| --- | ---: | ---: | ---: |
| First listing, 1,000 files (cold caches) | 832 ms | 102 ms | 8.2x |
| Repeat listing, 1,000 files | 833 ms | 9.4 ms | 88x |
| `GET /api/files/local?recursive=true&force=true` | 403 ms | 19.0 ms | 21x |
| `GET /api/files/local/folder00` (50 files) | 378 ms | 40.0 ms | 9.5x |
| `GET /api/files/local/folder00/part00.gcode` | 48.8 ms | 2.3 ms | 21x |

A cold first scan is still 8x faster. The repeat number is larger because the
path and sanitization caches are warm; `force=true` deliberately throws the
file-list cache away, and even then the request is 21x faster.

### Settings and the HTTP API

| Endpoint | OctoPrint | DecaPrint | Difference |
| --- | ---: | ---: | ---: |
| `GET /api/settings` | 30.9 ms | 20.0 ms | 1.5x |
| `GET /api/version` | 2.4 ms | 2.0 ms | 1.2x |
| `GET /api/connection` | 5.4 ms | 4.3 ms | 1.2x |
| `GET /api/job` | 2.1 ms | 1.6 ms | 1.3x |
| `GET /api/languages` | 2.3 ms | 1.8 ms | 1.3x |
| `GET /api/system/commands` | 2.5 ms | 1.7 ms | 1.5x |

The settings payload is only 1.5x faster even though a single leaf lookup is
18x faster: most of `/api/settings` is JSON encoding a large document, not
reading values. Every request still benefits from the faster lookups, which is
why the small endpoints are roughly 15-30% faster as well.

### Serial temperature parsing

| Workload | OctoPrint | DecaPrint | Difference |
| --- | ---: | ---: | ---: |
| 10,000 temperature lines | 34.0 ms | 26.2 ms | 1.3x |

A small side effect of calling the compiled temperature pattern directly
instead of re-entering the regex engine on every line. Serial lines arrive at
tens per second, so this is a cleanup, not a headline.

### UI boot and startup

| | OctoPrint | DecaPrint | Difference |
| --- | ---: | ---: | ---: |
| Nine core requests, fetched sequentially | 1.21 s | 0.45 s | 2.7x |
| Start to a usable `/api/settings` | 8.3-10.7 s | 7.9-8.0 s | no regression |

The boot bundle fetches the document and the eight core API endpoints the single
page application needs; at 1.21 s the OctoPrint boot spends most of its time in
`/api/files`. Startup is dominated by plugin and server setup. The upstream
spread is wide and its fastest run was 8.3 s, close to DecaPrint's 7.9 s, so read
that row as "no regression", not a win.

## What did not change

These paths were measured to make sure the caches did not cost anything
elsewhere:

| Workload | OctoPrint | DecaPrint |
| --- | ---: | ---: |
| G-code parameter parse | 0.17 µs | 0.17 µs |
| Event dispatch, 32 subscribers | 22.6 µs | 22.0 µs |
| Plugin hook dispatch, 16 plugins | 18.8 µs | 18.8 µs |
| Calibration loop | 406 µs | 409 µs |

Everything in that table is parity: the caches and the native backend did not
cost anything on the paths they do not touch.

## Caveats

- **One machine, one run set.** The absolute numbers are only valid here; the
  ratios are only indicative elsewhere. Publish the machine and the commits if
  you quote them.
- **Windows amplifies the listing win.** `os.path.realpath` is much more
  expensive on this Windows install than on a typical Linux host, and the
  listing benchmark calls it per entry. The change removes the repeated work on
  every host, but the multiplier depends on how expensive path resolution is
  there; the cold-scan number (8.2x) is the more conservative guide, and you
  should measure your own host before quoting a figure.
- **The Python analyzer is unchanged.** The 417 vs 442 ms difference is within
  run noise; DecaPrint's speed comes from the native backend, not from a faster
  Python loop.
- **Upload time was not measured end to end.** OctoPrint at `525cae7` rejects
  multipart uploads on Windows: its upload handler compares an absolute path
  built with `/` against one built with the platform separator. DecaPrint fixes
  that (so its upload endpoint works), but to keep the comparison identical the
  analysis number above is measured on the interpreter directly rather than
  through an upload.
- **The native backend is optional.** If the extension is missing, built for
  another ABI, or fails, DecaPrint falls back to the Python interpreter and the
  analysis column collapses to the Python row.
- **Warm caches are not cheating.** A real server keeps one storage object and
  one settings object for its lifetime; the cold row is the first listing after
  the storage object is created, and the warm rows are every listing after it.

## Reproduce

The harness is in [`tools/perf/upstream_compare.py`](tools/perf/upstream_compare.py).
Point `PYTHONPATH` at a tree, run a mode, repeat with the other tree:

```bash
# in-process workloads
PYTHONPATH=/path/to/decaprint/src python tools/perf/upstream_compare.py \
    inproc --label decaprint --out inproc-decaprint.json
PYTHONPATH=/path/to/octoprint/src python tools/perf/upstream_compare.py \
    inproc --label octoprint --out inproc-octoprint.json

# a real server from that tree
PYTHONPATH=/path/to/decaprint/src python tools/perf/upstream_compare.py \
    http --label decaprint --src /path/to/decaprint/src --port 5221 \
    --out http-decaprint.json
```

Set `OCTOPRINT_GCODE_BACKEND=python` or `native` to choose the analyzer; the
default is `auto`, which uses the native extension when it is installed.
`jq` or a short script over the two JSON files gives the comparison table.

The repository's own regression suite covers the same paths:
`pytest tests/performance -o addopts="" -m performance --benchmark-only`.
