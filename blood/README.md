# Native G-code backend (Blood)

The G-code analyzer, written in [Blood](https://github.com/anomalyco/blood). It is an
optional accelerator for `octoprint.util.gcodeInterpreter`; the Python implementation is
the reference and the fallback, and `tests/util/test_gcode_native.py` compares the two.

**Experimental.** This replaces the Rust analyzer on a long-lived branch to try Blood on
a real component. It is not meant to be merged before Blood is mature; the open points
are listed in [`docs/development/native-gcode.md`](../docs/development/native-gcode.md#before-this-can-merge).

## Layout

| Path                      | Contents                                                              |
| ------------------------- | --------------------------------------------------------------------- |
| `gcode_core`              | The analyzer. No FFI and no capabilities; the outside is a `Host` service. |
| `gcode_core/parse.blood`  | Commands, numbers and axis flags in one line                          |
| `gcode_core/cura.blood`   | Cura profile comments: base64, zlib, a 1 MiB cap                      |
| `gcode_core/geometry.blood` | Bounding boxes, arcs and peak speeds                                |
| `gcode_core/interpret.blood` | The state machine                                                  |
| `gcode_core/run.blood`    | Streaming, progress and abort polling                                 |
| `gcode_ffi`               | The C ABI: two exports, no imported C symbol                          |

`src/octoprint/util/_gcode_blood.py` loads the library with `ctypes`. Python opens the
file and passes a `read` callback, so the library never touches the file system. The
result comes back as one flat array of doubles.

## Commands

```bash
task native-test    # blood test
task native-lint    # blood check and blood lint
task native-build   # builds the library into src/octoprint/util
pytest tests/util/test_gcode_native.py
```

They need Blood 0.0.19 with Clang 16 or newer and lld. `tools/ci/install_blood.sh`
installs the pinned version in CI.

## Behaviour

The analyzer mirrors `gcodeInterpreter.py`, including its quirks: `getCode` reads the
first occurrence of a letter and stops at the next space, `G04` is not `G4`, and the move
that creates a layer counts twice in its `commands`. It differs on purpose where Python
raises or reads something no slicer writes:

- A damaged Cura profile, or one larger than 1 MiB, means "no filament diameter".
- Only ASCII digits are digits.
- An arc whose coordinates overflow gives an infinite time.

## Adding a command

1. Change the Python interpreter and `tests/util/test_gcode_interpreter.py` first.
2. Port the change to `gcode_core` and add a test to `gcode_core/interpret_tests.blood`.
3. If the array from `flatten` or an export changes, bump `ABI_VERSION` in
   `gcode_ffi/abi.blood` and `_gcode_blood.py`. If the dict `_unpack` returns changes,
   bump `API_VERSION` in `_gcode_blood.py` and `_native.py`.
