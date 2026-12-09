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

| Environment variable       | Effect                                              |
| -------------------------- | --------------------------------------------------- |
| `OCTOPRINT_GCODE_BACKEND`  | `auto` (default), `python` or `native`              |
| `OCTOPRINT_BUILD_NATIVE`   | `0` / `1` force the build off or on for a source install |

The extension is imported lazily, on the first analysis, never at server startup.

## Distribution

The published artifacts are:

- the universal `py3-none-any` wheel, which contains only the Python backend;
- `cp311-abi3` wheels for x86-64 Linux, ARM64 Linux and x86-64 Windows, which contain
  the extension and install on Python 3.11 through 3.15;
- the sdist, which builds the extension on a supported target when cargo is available
  and otherwise builds the pure Python package.

pip prefers the platform wheel when it matches the machine, so Linux and Windows get
the native backend and macOS or 32-bit ARM install exactly what they installed before.
A source build without Rust succeeds with a warning.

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
