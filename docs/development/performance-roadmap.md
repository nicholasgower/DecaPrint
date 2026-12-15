# Performance audit and regression gate

Status: draft roadmap. No benchmark harness exists yet; this document describes the
intended build-out and is the reference for the follow-up pull requests.

## Context

The project has no performance benchmark suite and no performance job in CI. Runtime
work is currently judged by reading code, by user reports, and by ad-hoc profiling with
`pyinstrument` through `?perfprofile` (see [Request profiling](request-profiling.rst)).

The source tree contains roughly 4,200 functions. A benchmark per function is not
workable: most functions are cold paths, fixture setup would dominate the measurement,
and the unit-test matrix would grow from minutes to hours while producing timings too
noisy to act on. The useful question is narrower:

> Do the paths that dominate real runtime stay fast, and can we see where time goes
> when they do not?

This roadmap answers that with two separate pieces of work:

1. a **one-time audit** that profiles realistic workloads and ranks the findings, and
2. a **permanent regression gate** that detects when those paths get slower.

A test cannot prove a function is "as efficient as it can be". The audit supplies that
evidence through profiles; the gate keeps the result from eroding.

## Goals

- Cover every major subsystem through a small number of representative workloads.
- Detect regressions in hot paths before they reach `dev`.
- Catch accidental complexity blowups, such as a quadratic file listing or an
  unbounded plugin fan-out.
- Produce profiles that attribute cost to individual functions, so optimization work
  starts from evidence.
- Keep the existing `pytest` run and the 5-version unit matrix fast and unchanged.

## Non-goals

- A benchmark for every public function or method.
- Absolute latency guarantees for arbitrary hardware.
- Gating on memory, garbage collector behavior, or frontend timings in the first
  iteration; those are recorded but advisory.
- Replacing request profiling, load testing, or real-printer field measurements.

## Principles

- **Measure first.** Benchmarks are added only after a profile shows the path matters.
- **Cover paths, not functions.** Benchmarking an entry point exercises everything it
  calls; the profiler then attributes cost to the individual functions inside it.
- **Gate change, not optimality.** A green run means nothing got materially slower, not
  that the code is optimal.
- **Machine-independent numbers.** Results are stored as ratios against a calibration
  loop measured in the same run, not as absolute milliseconds.
- **Coverage stays honest.** A reviewed manifest maps each major entry point to a
  benchmark or to a documented exclusion. Deleting a benchmark without updating the
  manifest fails a test.

## Coverage manifest

`tests/performance/manifest.toml` is the reviewed list of major entry points. Each
entry names a subsystem, the public entry point, and either the benchmark that covers
it or an exclusion with a reason. "Major entry point" means:

- the public methods of the core singletons (`PrinterInterface`, `FileManager`,
  `Settings`, `PluginManager`, `EventManager`, `SlicingManager`, `Timelapse`,
  `UserManager`), and
- the HTTP API surface documented under `docs/api`, and
- the startup path from `octoprint.main()` to a served request.

`tests/performance/test_manifest.py` enforces three rules:

1. every listed entry point resolves to a benchmark or a non-empty exclusion reason;
2. every benchmark is claimed by at least one manifest entry;
3. no manifest entry points at a benchmark that no longer exists.

New core entry points are added to the manifest in the pull request that introduces
them. The list is curated, not generated: an AST census would force meaningless
entries for cold helpers.

## Benchmark matrix

| Subsystem | Entry point exercised | What is measured |
| --- | --- | --- |
| G-code analysis | `GcodeInterpreter.load` | lines/s on a generated 100k-line file with arcs and layers; peak memory |
| G-code parsing | `octoprint.util.gcode`, `getCodeFloat`/`getCodeInt` | microseconds per line and per parameter |
| Serial receive loop | `_readline`, `_handle_ok`, `parse_temperature_line` | lines/s through the parser with a synthetic serial stream |
| Printer command path | `Printer.commands` through the queue to callbacks | commands/s and callback fan-out |
| File storage | `list_storage_entries`, `get_metadata`, `analysis_backlog` | milliseconds over a 20x50 storage tree |
| Settings | `Settings.get` on a nested path, `save`, `load` | microseconds per get; milliseconds per save |
| Events | `EventManager.fire`, `_enqueue`, dispatch | events/s with N listeners |
| Plugin hooks | `call_plugin` across N plugins | dispatch overhead per hook |
| REST API | Flask test client on `/api/files`, `/api/printer`, `/api/settings`, upload | p50 and p95 latency |
| SockJS fan-out | `send_message` to N clients | messages/s and cost per client |
| Startup | imports plus `Server` setup on a temporary basedir | seconds to ready |
| Frontend (later) | Playwright marks: initial load, file list render, tab switch | milliseconds per interaction |

Fixtures are generated deterministically at test time (seeded G-code, a temporary
storage tree, a fake plugin set). No large binaries are committed. Each benchmark is
kept under roughly two seconds so the suite stays usable locally.

## Measurement methodology

- `pytest-benchmark` provides warmup, repeated rounds, statistics, JSON save/compare,
  and a readable table. It requires pytest 8.1 or newer, which the current pytest 9
  line satisfies.
- A calibration workload (a fixed pure-Python loop) runs first. Every result is stored
  as `workload time / calibration time`. This cancels most runner-speed differences
  between the shared CI machines and a developer laptop.
- Comparisons use the median of several rounds. Fixed-round benchmarks take 200 samples
  (startup 5), set in `tests/performance/policy.py`; automatic benchmarks stop at their
  time cap. Shared runners still vary by 5-15% on CPU-bound work and by 25-60% on
  I/O-bound benchmarks even after calibration and medians.
- Memory and wall-clock measurements with known noise are recorded and reported, but
  never fail a pull request.

## CI design

### Pull requests

A single `performance-smoke` job in `.github/workflows/build.yml` runs the fast subset
(`-m perf_smoke`) on mainline pushes on Python 3.12 only and writes a summary table to
the job summary. It is a blocking job; the regression comparison against the latest
baseline artifact from `dev` runs in `performance.yml`.

The existing unit matrix is untouched: the `performance` marker is excluded in
`pytest.ini` exactly like `http_api`.

### Nightly and manual runs

`.github/workflows/performance.yml` runs the full suite (`-m performance`) on a nightly
schedule and on `workflow_dispatch`, plus on pull requests that touch core paths. It:

- saves `benchmark.json` and the calibration data as artifacts;
- compares against the most recent green baseline from the default branch;
- uploads a `pyinstrument` profile for each workload;
- posts or updates a pull-request comment with the comparison table.

### Baselines and thresholds

The baseline is the latest successful nightly artifact from `dev`, not a committed
JSON file that goes stale between dependency updates. A developer can reproduce the
comparison locally with `task test-performance`.

Thresholds live in `tests/performance/thresholds.toml`:

```toml
mode = "blocking"
regression_pct = 100
min_delta_us = 10
```

The gate became `blocking` after a week of successful nightly runs. A median
regression must exceed both the relative threshold and the absolute-delta floor to
fail the pull request; noisy metrics remain advisory.

The threshold is 2x because calibration normalizes CPU time but not the filesystem.
Disk-bound benchmarks can therefore move further than the CPU-bound ones in the same
run even when the code did not change; the measurements behind the value are in
`tests/performance/thresholds.toml`.

## Phases

### Phase 1: harness, manifest, and smoke coverage

- Add the `performance` and `perf_smoke` markers; exclude `performance` by default.
- Add `pytest-benchmark` to the `develop` extras.
- Add `tests/performance/` with fixtures, the manifest, thresholds, and the manifest
  test.
- Add the first five benchmarks: G-code analysis, serial parsing, storage, settings,
  events.
- Add `task test-performance`, `task test-performance-smoke`, and `task profile`.
- Add the advisory `performance-smoke` CI job.

Acceptance: `task test-performance` runs locally; a plain `pytest` run takes the same
time as before; the smoke job finishes in under three minutes; deleting a benchmark
reds the manifest test.

### Phase 2: remaining coverage and nightly workflow

- Add printer command path, plugin hooks, REST API, SockJS, and startup benchmarks.
- Add `.github/workflows/performance.yml` and the baseline artifact handling.
- Document the comparison and baseline-refresh procedure.

### Phase 3: profiling audit

- Add `tools/perf/audit.py`, which runs the shared workload builders under
  `pyinstrument` and `cProfile`.
- Publish `docs/development/performance-audit.md` with the machine, per-workload
  costs, share of runtime, ranked findings, and recommendations.
- Land each finding as its own follow-up pull request with before/after numbers.

### Phase 4: enable the gate (done)

- Enabled `mode = "blocking"` with a 10 us absolute-delta floor after a week of stable
  nightly baselines, and dropped `continue-on-error` from `performance-smoke`.
- Documented how to tune the threshold and refresh a baseline.

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Shared runners make timings noisy | Calibration ratios, medians, a 2x threshold, and advisory-first rollout |
| Benchmarks become stale or deleted | Manifest test enforces coverage and exclusion reasons |
| Suite slows down developer machines | Each benchmark under ~2 s; full suite opt-in via `task test-performance` |
| Fixtures add large binaries | Generate data deterministically at test time |
| Third-party plugin warnings break `filterwarnings = error` | Run the performance suite on a single Python version and pin `pytest-benchmark` |
| "Optimal" claims outrun the evidence | The audit report, not the gate, is the source for optimization claims |

## Open questions

- Whether the nightly job should run on a self-hosted runner for tighter thresholds
  once real numbers are available.
- Whether startup time should be measured as imports only or as time to the first
  served request; the latter is more user-visible but more environment-dependent.
- Whether frontend timings belong in this suite or in the Playwright suite.
