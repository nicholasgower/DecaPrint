# Native G-code backend: Rust roadmap

> **Superseded on this branch.** The Rust analyzer described here was replaced by one
> written in Blood; see [`native-gcode.md`](native-gcode.md). The measurements and the
> reasoning are kept as the record of the Rust version.

Status: implemented, 2026-12-09. Phases 0-4 landed together. The measurements and the
resulting layout are recorded under [What landed](#what-landed). This document is the
reference for follow-up work; it is a plan, not a schedule.

## Context

G-code analysis is the largest CPU cost in the core. `GcodeInterpreter.load` reads a
file line by line, parses parameters with five `str.find` lookups per move, tracks a
bounding box, sums move and extrusion time, and records layer bounds. On the audit
machine (Windows 11, i7-13700K, CPython 3.15.2) the generated fixture from
`tests/performance/workloads.py` — 100,000 moves, 2,000 arcs, 250 layers, 4.5 MB —
takes **410 ms**; reading and iterating the same file without parsing takes **10 ms**.
So 97% of the time is per-line Python work, and the same file on a Raspberry Pi 4 or a
Pi Zero 2 costs seconds, once per upload, before the print time and filament estimate
appear.

Two cheaper options were measured and are not pursued:

- **Parse once per line** was measured while writing
  [`performance-audit.md`](performance-audit.md) finding 3: a single regex pass and a
  whitespace-split pass ran 63% and 7% *slower* than the targeted lookups.
- **A NumPy fast path** was evaluated in December 2026 and rejected. Only the numeric
  inner part of the loop is array-shaped (~20% of the time); the parse, the state
  machine and the dispatch are per-line string work. A bulk C-level regex extraction
  over the whole file measured 150 ms against 179 ms for the current per-line lookups,
  so even the fastest string primitive available to NumPy is only 16% cheaper than
  what Python already does, and restructuring the loop to feed arrays would make the
  win come from the restructuring rather than from NumPy.

Rust addresses the actual bottleneck: it removes the interpreter overhead per line,
which is where the time goes. A faithful port is expected to land at 10–20x; a
single-pass tokenizer at 20–40x. Phase 0 measures this before anything is committed,
because the plan is only worth its distribution cost if the number is real.

The native code is **optional by design and never the only implementation**. The
Python interpreter stays in the tree, stays the reference for parity, and remains the
fallback on every platform without a published binary. The frozen plugin API is
unaffected: `octoprint.util.gcodeInterpreter` keeps its classes, signatures and result
shape.

## What landed

Phase 0 cleared its gate comfortably. On the audit machine, over the 100k-line fixture
from `tests/performance/workloads.py` with layers enabled:

| Backend             | Mean    | Result                                        |
| ------------------- | ------- | --------------------------------------------- |
| Python              | 404 ms  | reference                                     |
| Rust (`gcode-core`) | 18.6 ms | bit-identical: time, extrusion, areas, layers |

That is **21.7x**; `bp_case.gcode` (56k lines, 250 layers) goes from 198 ms to 7.7 ms,
**25.7x**. The parity tests compare `total_time` exactly and every aggregate with a
1e-9 tolerance, which passes with exact equality on this machine.

What exists now:

- `rust/crates/gcode-core` (analyzer, 34 integration tests ported from the Python
  suite, 8 unit tests) and `rust/crates/gcode-py` (the PyO3 binding), with
  `rust-toolchain.toml`, `Cargo.lock` and `rust/README.md`.
- `src/octoprint/util/_native.py` as the only Python module that imports the
  extension, and the backend switch in `GcodeInterpreter.load`.
- `tests/util/test_gcode_native.py`: parity on the fixtures and `bp_case.gcode`, the
  fallback on native failure, the abort path, and the boundary guards.
- Packaging: `setuptools-rust` in `setup.py` with `py_limited_api` and `optional`, the
  sdist manifest, the universal wheel kept alongside the platform wheels.
- CI: the `native-wheels` job (cibuildwheel, `cp311-abi3`, eight wheels: Linux
  x86-64/ARM64/ARMv7 on glibc, musl x86-64/ARM64 and Windows x86-64/x86/ARM64),
  `tools/ci/check_native_wheels.py` comparing each wheel's
  tag with the machine type of the binary it contains, the `native-tests` job (including
  `cargo check` for the armv6 and Android source-build targets), `cargo-deny` in the
  security workflow, the install tests selecting the platform wheel and asserting the
  backend, and the abi3 wheel installed on 3.15.
- `task native-build`, `native-test`, `native-lint`, `native-example`; `cargo fmt` and
  `cargo clippy` as prek hooks.

Eight `cp311-abi3` wheels are published: Linux x86-64, ARM64 and ARMv7 on glibc, musl
x86-64 and ARM64, and Windows x86-64, x86 and ARM64. macOS, Termux and armv6 stay on
the universal wheel or the sdist (piwheels covers armv6); 32-bit x86 Linux, FreeBSD
and unsupported architectures fall back to the universal wheel.

## Goals

- Make upload-time analysis at least an order of magnitude faster on the four
  supported targets, without changing a single number in the result.
- Keep the native and Python implementations in strict separation, so the Rust side
  can be built, tested and reviewed without Python, and the Python side can be read
  without Rust.
- Ship it as an optional accelerator: a machine with no binary and no toolchain keeps
  working exactly as today.
- Keep the analysis result byte-identical, including print time, filament, bounds and
  layers, because those feed the UI, the ETA and the "does it fit" check.

## Non-goals

- Replacing the serial receive path, the printer state machine, or the G-code viewer.
  Serial lines arrive at tens per second and parsing costs 3 µs each.
- Accelerating anything outside `GcodeInterpreter.load`.
- armv6 (Pi Zero/1), FreeBSD and architectures without a published wheel in the first
  iteration. They keep the universal wheel and the Python path.
- A published Android wheel. Termux builds from sdist; that is the supported route.
- Changing the result schema, the metadata format, or any event payload.

## Supported targets

| Target          | Cargo triple                    | Artifact tag                          | Built by                            |
| --------------- | ------------------------------- | ------------------------------------- | ----------------------------------- |
| x86-64 Linux    | `x86_64-unknown-linux-gnu`      | `cp311-abi3-manylinux_2_28_x86_64`    | cibuildwheel, manylinux_2_28        |
| ARM64 Linux     | `aarch64-unknown-linux-gnu`     | `cp311-abi3-manylinux_2_28_aarch64`   | native `ubuntu-24.04-arm` runner    |
| ARMv7 Linux     | `armv7-unknown-linux-gnueabihf` | `cp311-abi3-manylinux_2_31_armv7l`    | cibuildwheel + QEMU, manylinux_2_31 |
| musl x86-64     | `x86_64-unknown-linux-musl`     | `cp311-abi3-musllinux_1_2_x86_64`     | cibuildwheel, musllinux_1_2         |
| musl ARM64      | `aarch64-unknown-linux-musl`    | `cp311-abi3-musllinux_1_2_aarch64`    | native `ubuntu-24.04-arm` runner    |
| Windows x86-64  | `x86_64-pc-windows-msvc`        | `cp311-abi3-win_amd64`                | cibuildwheel on `windows-latest`    |
| Windows x86     | `i686-pc-windows-msvc`          | `cp311-abi3-win32`                    | cibuildwheel on `windows-latest`    |
| Windows ARM64   | `aarch64-pc-windows-msvc`       | `cp311-abi3-win_arm64`                | cross-compiled on `windows-latest`  |
| ARM64 Android   | `aarch64-linux-android`         | none; documented source build         | `cargo check` in CI                 |
| everything else | —                               | `py3-none-any` (today's wheel), sdist | existing `build` job                |

`abi3-py311` keeps this to one wheel per platform, installable on Python 3.11 through
3.15. The repository's range stays 3.11–3.15. Pull requests build Linux x86-64, Linux
ARM64, Linux ARMv7 and Windows x86-64; the full matrix runs on mainline and release.

## Architecture

The native side lives in `rust/` and touches Python through exactly one module.

```text
rust/
  rust-toolchain.toml          # pinned compiler, shared by CI and contributors
  Cargo.toml                   # workspace
  Cargo.lock                   # committed; every build uses --locked
  README.md                    # build, test, support policy, Termux recipe
  crates/
    gcode-core/                # pure Rust, no PyO3, #![forbid(unsafe_code)]
      src/{lib,parse,interpret,cura}.rs
      tests/                   # cargo test, no Python installed
    gcode-py/                  # PyO3 glue, ~100 lines
      src/lib.rs

src/octoprint/util/_native.py            # the only Python file that imports it
src/octoprint/util/gcodeInterpreter.py   # public API unchanged, backend switch
```

### The three contracts

**Data.** `gcode-py` exposes one function:

```text
analyze(path, opts, progress_cb, throttle_cb, abort_cb) -> dict
```

`opts` carries `speed_x`, `speed_y`, `speed_z`, `offsets`, `max_extruders`,
`g90_extruder`, `bed_z`. The returned dict is flat and primitive: total time in minutes,
per-extruder extrusion length and volume, filament diameter, print and travel min/max
tuples, the peak commanded feedrate per axis and for E (with its reference speeds and a
count of moves above them), and, when requested,
`[{"z", "commands", "bounds", "time", "filepos"}]`. No Rust types leak, no buffers are
shared, no NumPy is involved.

The facade (`GcodeInterpreter.load`) assigns those aggregates into the existing
`MinMax3D`/`Vector3D` attributes. `get_result()`, `dimensions`, `layers`,
`printing_area`, `travel_area` and `peak_feedrate` therefore keep their exact shape, and
plugins that subclass or call the interpreter cannot tell which backend ran.

**Version.** Both sides carry `API_VERSION`. A mismatch logs once at `warning` and
falls back to Python. A stale extension is never half-used.

**Failure.** A panic is caught at the FFI boundary (`panic = "unwind"` plus
`catch_unwind`) and turned into a Python exception. An unsupported construct returns a
typed error and the facade re-runs that file with the Python interpreter, logging once
and incrementing a counter that the parity job asserts is zero on the corpus. A killed
subprocess stays today's failure mode: the queue retries.

### Invariants and the tests that hold them

| Invariant                                       | Enforced by                                               |
| ----------------------------------------------- | --------------------------------------------------------- |
| `gcode-core` never depends on PyO3 or Python    | `cargo tree` check in CI, `#![forbid(unsafe_code)]`       |
| Only `_native.py` names the extension module    | pytest walks `src/octoprint` and fails on any other match |
| The extension is never loaded at server startup | `import octoprint.server` leaves it out of `sys.modules`  |
| Result shape is unchanged                       | existing `tests/util/test_gcode_interpreter.py`           |
| Plugin API snapshot unchanged                   | `tests/plugin/test_api_compatibility.py`                  |

Backend selection is `OCTOPRINT_GCODE_BACKEND=auto|python|native`, defaulting to
`auto`. The analysis subprocess inherits the variable, so a debugging session can
force one path without editing settings. No config schema entry is added: this is a
diagnostic switch, not a user preference.

### Behaviour differences that are intentional

- **Throttling.** The native path calls the caller's throttle callback after every
  line, as the Python interpreter does, so `gcodeAnalysis.throttle_normalprio` /
  `throttle_highprio` and the CLI's `--throttle` keep their pacing. The CLI's
  `PROGRESS:` contract is preserved by calling the progress callback every 1,000 lines
  and once with 100 at the end.
- **Abort.** In-process callers (`abort()`) are honoured through the `abort_cb`
  callback, which is polled before the first line and then every 500 lines and raises
  `AnalysisAborted` with the existing `reenqueue` flag. The queue's process kill
  remains the path for the subprocess.
- **Memory.** The Rust reader streams line by line; it does not hold the file.

## Packaging and distribution

The repository publishes one universal wheel today. That stays, and the native wheels
are added alongside it:

- `setup.py` gains a `RustExtension` for `octoprint.util._gcode_core` with
  `binding="PyO3"`, `py_limited_api=True` and `optional=True`. `optional` is what
  preserves sdist installs: no cargo, or a broken toolchain, means a warning and the
  Python path instead of a failed install.
- Native builds are enabled by default only on the supported targets, decided from
  `sysconfig.get_platform()`. Elsewhere they are opt-in with
  `OCTOPRINT_BUILD_NATIVE=1`, so only binaries that CI has built and tested are used
  by default.
- The `py3-none-any` wheel is built with the extension disabled. PyPI accepts it next
  to the platform wheels, and pip prefers the specific wheel within the same version.
  armv6, FreeBSD and unsupported architectures therefore install exactly what they
  installed before, and a Linux host below a wheel's glibc floor falls back the same
  way.
- `MANIFEST.in` includes `rust/Cargo.toml`, `rust/Cargo.lock`,
  `rust/rust-toolchain.toml` and `rust/crates/**/*.rs`, so the sdist can build the
  extension. Builds fetch crates from crates.io under `--locked`, like any PEP 517
  build; offline builders are documented, not served with a vendored tree.
- `.github/workflows/build.yml` gains a `native-wheels` job (cibuildwheel,
  `CIBW_BUILD=cp311-*`, manylinux_2_28 for both Linux architectures, `win_amd64`)
  that drops its wheels into the same `dist` artifact as `build-dist`. The existing
  publish jobs already upload everything in `dist/`.
- `.github/workflows/install-tests.yml` needs a fix regardless of this work:
  `wheel=$(ls dist/*.whl | head -n1)` becomes nondeterministic with several wheels.
  It must select by tag, and a 3.15 job must install the abi3 wheel and assert the
  extension imports — abi3 has to be proven at the top of the range, not on the
  interpreter that built it.
- Termux has no wheel: its platform tag never matches PyPI wheels and it builds from
  sdist anyway. A `cargo check --target aarch64-linux-android` job plus a
  `rust/README.md` recipe (`pkg install rust`, `pip install --no-binary octoprint`) is
  the supported form.

## Quality gates

- **Parity.** `tests/util/test_gcode_native.py` runs both backends over
  `tests/_fixtures/gcode/*`, the captured Cura 5.12 output in
  `tests/_fixtures/gcode/slicers/`, `tests/filemanager/_files/bp_case.gcode` and, when
  `OCTOPRINT_GCODE_CORPUS` names a directory, every real file in it. Linear fixtures
  must match exactly; arcs are allowed 1e-9 because `atan2` differs between libms, not
  between implementations. The test skips when the extension is absent, and the
  committed corpus stays small; OrcaSlicer, PrusaSlicer and BambuStudio output is
  compared through the external corpus rather than checked in.
- **Fallback.** The Python suite runs once with `OCTOPRINT_GCODE_BACKEND=python` and
  once with `native` on Linux, so neither implementation rots.
- **Performance.** A `native_vs_python` benchmark and manifest entry under
  `tests/performance/`, so `task test-performance` covers the thing being bought.
- **Rust hygiene.** `cargo test`, `cargo clippy --locked --all-targets -- -D warnings`
  and `cargo fmt --check` are prek hooks (the toolchain file supplies the pin), the
  `native-tests` job runs `cargo test`, and `cargo deny check advisories bans` runs in
  `.github/workflows/security.yml`.
- **Coverage.** The Python side of the change is small and covered by the parity and
  fallback tests; the `diff-cover` gate applies as usual.

## Phases

Each phase is a shippable series of pull requests with its own gates.

### Phase 0: spike

A throwaway branch implementing the move, arc and mode subset against
`bp_case.gcode`. Not merged. Acceptance: at least 10x on the 100k-line fixture
(≤ 40 ms against 410 ms) and identical aggregates for the implemented subset. If it
comes in below 5x, stop and record the numbers in this document instead of continuing.

### Phase 1: the core crate

`rust/crates/gcode-core` with the full semantics: G0/G1 and G2/G3 bounds, G90/G91,
G92, G28 including bare axis flags, G20/G21, M82/M83, M207/M208, M218 offsets, M605
duplication, tool changes, firmware retract, layer tracking, Cura profile comments
(`base64` + `miniz_oxide`, both pure Rust) and filament diameter comments. Acceptance:
`cargo test` on x86-64 Linux and Windows and on aarch64 Linux; `cargo check` for
`aarch64-linux-android`; `cargo tree` shows no PyO3; clippy and fmt clean; the
semantics list is written down in `rust/README.md`.

### Phase 2: the differential harness

An `analyze` example binary plus `tests/util/test_gcode_native.py` that feeds it the
corpus and compares against CPython. This lands **before any FFI**, so parity is
provable while the binding is still absent. Acceptance: a `native-parity` CI job on
x86-64 and aarch64 Linux is green over the fixtures and the corpus, and the tolerance
policy is documented.

### Phase 3: binding and facade

`gcode-py`, `src/octoprint/util/_native.py`, the backend switch in
`GcodeInterpreter.load`, the import-confinement tests and the fallback matrix.
Acceptance: the full suite is green in both backend modes on Linux, `import
octoprint.server` does not load the extension, and the plugin API snapshot is
untouched.

### Phase 4: packaging and release

The wheels job, the universal wheel alongside it, the install-test fix, `task
native-build` / `native-test` / `native-lint`, prek hooks, the security row, the docs
page, and the performance entry. Acceptance: one release produces the sdist, the
universal wheel and the abi3 wheels; every artifact installs and starts a server in
`install-tests`; the extension imports on 3.11 and 3.15; `task pre-commit` and
`task security` are green.

## Security

The change adds a new surface, and `docs/security.md` §6 needs a row for it in the same
pull request: native code loaded in-process, an FFI boundary, a new dependency tree
(PyO3, `memchr`, `miniz_oxide`, `base64`) and a build path that executes `cargo`
during `pip install`. Mitigations to record:

- `#![forbid(unsafe_code)]` in the core crate; `unsafe` exists only in the generated
  PyO3 glue.
- `panic = "unwind"` with `catch_unwind` at the boundary, so a bug is a Python
  exception rather than a process abort.
- `overflow-checks = true` in the release profile, and a bound on bytes buffered.
- `Cargo.lock` committed, `--locked` in every build, `cargo deny` in `task security`.
- Licences checked against AGPL-3.0-or-later compatibility.

## Risks and mitigations

| Risk                                                    | Mitigation                                                                    |
| ------------------------------------------------------- | ----------------------------------------------------------------------------- |
| Semantic drift in `total_time`, filament or bounds      | Parity corpus lands before the FFI; any mismatch blocks                       |
| `optional=True` hides a broken native build             | CI asserts importability after a wheel install; strict flag on release builds |
| libm differences for arcs on other platforms            | Exact for linear, 1e-9 tolerance for arcs, documented                         |
| Source installs now reach crates.io                     | `--locked`, documented vendoring for offline builders                         |
| Pi Zero/1 (armv6) has no wheel and uses the Python path | Accepted; piwheels builds it from the sdist, and the sdist is compile-checked |
| Cargo becomes a requirement for contributors            | Optional build, `task native-*` documented, Python path always available      |

## Open questions

- Whether `cp311-abi3` covers all of 3.11–3.15 with the PyO3 release we pin, or
  whether the extension needs a per-minor build after all. Phase 3 answers this with
  an install on 3.15.
- Whether the universal wheel should be built with the extension when the build host
  supports it, instead of always disabled. Keeping it disabled makes the fallback
  deterministic.
- Whether the parity corpus should be committed or generated from slicer profiles in
  CI. Committed fixtures are reviewable; generated ones are larger and fresher.

## Reproducing

```bash
cargo test --manifest-path rust/Cargo.toml --locked
cargo clippy --manifest-path rust/Cargo.toml --locked --all-targets -- -D warnings

# the reference result, and the same file through the analysis CLI
pytest tests/util/test_gcode_interpreter.py
python -m octoprint analysis gcode tests/filemanager/_files/bp_case.gcode

# force one backend for the whole suite
OCTOPRINT_GCODE_BACKEND=python pytest tests/util/test_gcode_native.py
OCTOPRINT_GCODE_BACKEND=native pytest tests/util/test_gcode_native.py
```

## Follow-up work

- armv6 wheels via piwheels; the other targets already have a published wheel.
- Flipping the in-process default to Python if the corpus ever shows a class of file
  the native path cannot reproduce.
- Revisiting the throttle settings so the Python backend is not penalised by defaults
  that were chosen for a slower implementation.
