# Native G-code backend

G-code analysis (`GcodeInterpreter.load`) is the most expensive single operation in the
core. DecaPrint ships an optional native implementation in Rust that runs the same
analysis 15–25 times faster and produces the same numbers. This page describes how it
is built, when it is used, and how to work on it.

The design and the plan behind it are in
[`native-gcode-roadmap.md`](native-gcode-roadmap.md); the crate-level notes are in
[`rust/README.md`](../../rust/README.md).

## When it runs

`GcodeInterpreter.load` asks the boundary module `octoprint.util._native` whether a
usable extension is installed. If it is, the native analyzer produces the aggregates
and the interpreter adopts them; if it is not, or the native run fails, the Python
interpreter runs instead. The result shape, the progress callback and the abort
semantics are unchanged either way.

| Environment variable      | Effect                                                   |
| ------------------------- | -------------------------------------------------------- |
| `OCTOPRINT_GCODE_BACKEND` | `auto` (default), `python` or `native`                   |
| `OCTOPRINT_BUILD_NATIVE`  | `0` / `1` force the build off or on for a source install |

The extension is imported lazily, on the first analysis, never at server startup.

## Distribution

The published artifacts are:

- the universal `py3-none-any` wheel, which contains only the Python backend;
- `cp311-abi3` wheels, which contain the extension and install on Python 3.11 through
  3.15, for:

  | Platform            | Wheel tag                | Notes                              |
  | ------------------- | ------------------------ | ---------------------------------- |
  | Linux x86-64        | `manylinux_2_28_x86_64`  |                                    |
  | Linux x86           | `manylinux_2_28_i686`    |                                    |
  | Linux ARM64         | `manylinux_2_28_aarch64` |                                    |
  | Linux ARMv7         | `manylinux_2_31_armv7l`  | Raspberry Pi OS Bullseye and newer |
  | Linux musl x86-64   | `musllinux_1_2_x86_64`   | Alpine and other musl distros      |
  | Linux musl ARM64    | `musllinux_1_2_aarch64`  |                                    |
  | macOS Intel         | `macosx_10_13_x86_64`    |                                    |
  | macOS Apple silicon | `macosx_11_0_arm64`      |                                    |
  | Windows x86-64      | `win_amd64`              |                                    |
  | Windows x86         | `win32`                  |                                    |
  | Windows ARM64       | `win_arm64`              |                                    |

- the sdist, which builds the extension on a supported target when cargo is available
  and otherwise builds the pure Python package.

pip prefers the platform wheel when it matches the machine. Everything else — armv6
(Pi Zero/1), 32-bit ARM with a glibc older than 2.31, FreeBSD and unsupported
architectures — installs the universal wheel or builds the sdist and keeps the Python
backend.

The nightly build publishes the universal wheel and the nine non-macOS platform wheels;
the macOS pair ships with releases only.

Every wheel is checked before it is uploaded. `tools/ci/check_native_wheels.py` reads the
executable header of the bundled `_gcode_core` extension and compares its machine type
with the wheel tag, which catches a cross-compiled wheel that carries the right tag and
the wrong code, and `cibuildwheel` runs `abi3audit` on each of them. The build and release
jobs run the same check, and the distribution job builds its wheel with
`OCTOPRINT_BUILD_NATIVE=0` so it stays `py3-none-any`. The seven wheels
whose dependencies resolve to wheels — both glibc and both musl Linux wheels, both macOS
wheels and Windows x86-64 — also install the wheel into a clean venv and import the
backend. The other four are not import-tested: 32-bit x86 has no wheels for several
dependencies, the ARMv7 wheel is built under QEMU where installing them from source is
too slow, and the Windows ARM64 wheel is cross-compiled on an x64 runner.

Termux has no wheel and builds from the sdist; see `rust/README.md`.

## Working on it

```bash
task native-test        # cargo test, including the port of the Python test suite
task native-lint        # cargo fmt --check and cargo clippy -D warnings
task native-build       # release build
pytest tests/util/test_gcode_native.py
```

`tests/util/test_gcode_native.py` compares both backends on the fixture corpus and on
`tests/filemanager/_files/bp_case.gcode`; it skips when the extension is not
installed, so a Python-only checkout still runs the suite.

Linear moves must match the Python interpreter exactly. Arcs are compared with a
1e-9 tolerance because `atan2` is provided by the platform libm and can differ in the
last bit between systems.

## Intentional differences

- Throttling. The native path finishes in tens of milliseconds and ignores
  `gcodeAnalysis.throttle_normalprio` / `throttle_highprio`; the Python backend still
  honours them.
- Logging. Out-of-range tool and offset warnings are only emitted by the Python
  backend.
- Memory. The native reader streams line by line and never holds the file.
