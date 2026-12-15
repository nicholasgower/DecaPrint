# Native G-code backend (Rust)

This directory holds the Rust G-code analyzer. It is an optional accelerator for
`octoprint.util.gcodeInterpreter`; the Python implementation stays in the tree as the
reference and as the fallback, and the two are compared by
`tests/util/test_gcode_native.py`.

The design and the phased plan are in
[`docs/development/native-gcode-roadmap.md`](../docs/development/native-gcode-roadmap.md).

## Layout

| Path                  | Contents                                                                 |
| --------------------- | ------------------------------------------------------------------------ |
| `crates/gcode-core`   | The analyzer: parsing, the state machine, aggregates. No Python, no PyO3. |
| `crates/gcode-py`     | The PyO3 binding: one function, one exception, one API version.           |
| `rust-toolchain.toml` | The pinned compiler, used by cargo runs inside this directory.            |

`gcode-core` forbids `unsafe` and does not depend on `pyo3`; `cargo tree` in CI checks
that. The only Python module allowed to import the compiled extension is
`src/octoprint/util/_native.py`.

## Commands

```bash
task native-test                       # cargo test
task native-lint                       # cargo fmt --check + cargo clippy -D warnings
task native-build                      # release build of the extension
task native-example -- tests/filemanager/_files/bp_case.gcode --layers
```

The example prints the same aggregates the binding returns, as tab separated
`key<TAB>value` lines, so the differential harness can run before the binding is
present.

## Building the extension into an install

`setup.py` asks `setuptools-rust` for `octoprint.util._gcode_core` with
`py_limited_api=True` and `optional=True`. A source build compiles it only on a
supported target and only when the toolchain is available; everywhere else the build
succeeds without it and the package uses the Python backend.

The supported targets are Linux (x86-64, ARM64 and ARMv7, on glibc and musl) and
Windows (x86-64, x86 and ARM64); CI builds a `cp311-abi3` wheel for each. macOS
installs the universal wheel and runs the Python backend. `OCTOPRINT_BUILD_NATIVE=0` and
`OCTOPRINT_BUILD_NATIVE=1` override the detection.

## Behaviour

The Rust core mirrors `gcodeInterpreter.py`, including its quirks:

- `getCode` reads the first occurrence of a letter and stops at the next space, not at
  the next whitespace.
- An unsupported or malformed value is ignored, never fatal.
- Layer `commands` counts the creating move twice, as the Python version does.
- Cura profile strings are decompressed with a 1 MiB cap; a bomb is treated as "no
  filament diameter" instead of allocating.

Result values are compared with the Python interpreter in CI. Linear moves must match
exactly; arcs are compared with a 1e-9 tolerance because `atan2` comes from the
platform libm.

## Termux

There is no wheel for Android: Termux's platform tag never matches PyPI wheels, so it
builds from the sdist.

```bash
pkg install python rust binutils
pip install --no-binary octoprint octoprint
```

`cargo check --manifest-path rust/Cargo.toml -p gcode-core --target aarch64-linux-android`
is the cross-compile check CI runs; building on the device itself needs no NDK.

## Adding a command

1. Change the Python interpreter first.
2. Port the same change to `crates/gcode-core`.
3. Add a matching test to `crates/gcode-core/tests/interpret.rs` **and** to
   `tests/util/test_gcode_interpreter.py`.
4. If the result dict, the `analyze` signature or the meaning of a result field
   changes, bump `API_VERSION` in `crates/gcode-py/src/lib.rs` and
   `src/octoprint/util/_native.py` together.
