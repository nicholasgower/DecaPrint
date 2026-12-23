# Native G-code backend

G-code analysis (`GcodeInterpreter.load`) is the most expensive single operation in the
core. DecaPrint ships an optional native implementation in Blood that runs the same
analysis about 50 times faster and produces the same numbers. This page describes how it
is built, when it is used, and how to work on it.

The design and the plan behind it are in
[`native-gcode-roadmap.md`](native-gcode-roadmap.md); the package notes are in
[`blood/README.md`](../../blood/README.md).

## When it runs

`GcodeInterpreter.load` asks the boundary module `octoprint.util._native` whether a
usable library is installed. If it is, the native analyzer produces the aggregates
and the interpreter adopts them; if it is not, or the native run fails, the Python
interpreter runs instead. The result shape, the progress callback, the throttle
callback and the abort semantics are unchanged either way.

| Environment variable      | Effect                                                   |
| ------------------------- | -------------------------------------------------------- |
| `OCTOPRINT_GCODE_BACKEND` | `auto` (default), `python` or `native`                   |
| `OCTOPRINT_BUILD_NATIVE`  | `0` / `1` force the build off or on for a source install |

The library is loaded lazily, on the first analysis, never at server startup.

## Distribution

The published artifacts are:

- the universal `py3-none-any` wheel, which contains only the Python backend;
- `py3-none-<platform>` wheels, which contain the library and install on every supported
  Python, because `ctypes` loads it without depending on the CPython ABI:

  | Platform     | Wheel tag                |
  | ------------ | ------------------------ |
  | Linux x86-64 | `manylinux_2_28_x86_64`  |
  | Linux ARM64  | `manylinux_2_28_aarch64` |

- the sdist, which builds the library on Linux x86-64, Linux ARM64 and Windows x86-64 when
  `blood` is on the `PATH`, and otherwise builds the pure Python package.

pip prefers the platform wheel when it matches the machine. Everything else installs the
universal wheel or builds the sdist and keeps the Python backend.

`OCTOPRINT_BUILD_NATIVE=1` turns a missing or failing compiler into an error; without it the
build prints the reason and continues without the library. The build sets `BLOOD_CPU=generic`,
because Blood otherwise targets CPUs with AVX2.

`build.yml` builds the x86-64 wheel (`core`) on every pull request, because the installation tests
wait for it, and the ARM64 wheel (`extra`) only when the diff touches `blood/`,
`tools/ci/install_blood.sh`, the packaging (`setup.py`, `pyproject.toml`, `MANIFEST.in`,
`src/octoprint_setuptools/`) or `.github/workflows/native-wheels.yml`. Mainline, release and
nightly builds build both. `tools/ci/check_native_wheels.py` compares the machine type of the
bundled `gcode_blood` library with the wheel tag, and each wheel is installed into a clean venv
where the backend has to load.

## Before this can merge

The Rust version published eight native wheels. Blood 0.0.19 can replace two of them, so six
platforms fall back to the slower Python backend:

| Platform                       | Blocker in Blood 0.0.19                                            |
| ------------------------------ | ------------------------------------------------------------------ |
| Linux ARMv7 (Raspberry Pi OS 32-bit) | no such compile target                                       |
| Windows x86                    | no such compile target                                             |
| Linux musl x86-64 and ARM64    | musl targets only support static executables                       |
| Windows x86-64                 | the compiler works, but there is no Windows release for CI to install |
| Windows ARM64                  | the same, and cross-compiling it has not been verified             |

Blood also has no formatter yet, CodeQL does not analyze it, and its language and standard
library still change between releases, so `tools/ci/install_blood.sh` pins one version.

## Boundary rules

- `blood/gcode_core` is the analyzer and has no FFI and no capabilities. `blood/gcode_ffi` is the
  C ABI, and `src/octoprint/util/_gcode_blood.py` is its `ctypes` binding.
- `src/octoprint/util/_native.py` is the **only** Python module allowed to import the binding;
  `tests/util/test_gcode_native.py` enforces that and compares both backends. Import it lazily,
  never at server startup.
- `GcodeInterpreter` stays the public API and the reference implementation. Change the Python
  interpreter first, port the change, then extend both test suites. A native result that differs is
  a bug in the native backend.
- Changing the returned dict shape means bumping `API_VERSION` in `_gcode_blood.py` and `_native.py`;
  changing an export or the result array means bumping `ABI_VERSION` in `_gcode_blood.py` and
  `blood/gcode_ffi/abi.blood`.

## Working on it

```bash
task native-test        # blood test, including the port of the Python test suite
task native-lint        # blood check and blood lint
task native-build       # builds the library into src/octoprint/util
pytest tests/util/test_gcode_native.py
```

`tests/util/test_gcode_native.py` compares both backends on the fixture corpus,
the captured Cura output in `tests/_fixtures/gcode/slicers/`, and
`tests/filemanager/_files/bp_case.gcode`; it skips when the library is not
installed, so a Python-only checkout still runs the suite. Set
`OCTOPRINT_GCODE_CORPUS` to a directory of real G-code files to compare those
too, which is how a local library is checked before trusting a new dialect.

Linear moves must match the Python interpreter exactly. Arcs are compared with a
1e-9 tolerance because `atan2` is provided by the platform libm and can differ in the
last bit between systems.

## Intentional differences

- Throttling. The native path calls the caller's throttle callback after every line,
  exactly as the Python interpreter does, so `gcodeAnalysis.throttle_normalprio` /
  `throttle_highprio` and `octoprint analysis gcode --throttle` keep their pacing.
- Abort latency. The native path polls the abort flag before the first line and then
  every 500 lines, rather than after every line; a pre-set abort is always honoured,
  and an abort raised mid-run lands within a batch.
- Logging. Out-of-range tool and offset warnings are only emitted by the Python
  backend.
- Malformed input. A damaged Cura profile and an arc with overflowing coordinates raise in
  Python and are tolerated by the native backend, and Python also accepts non-ASCII digits.
- Memory. The native reader streams line by line and never holds the file.
