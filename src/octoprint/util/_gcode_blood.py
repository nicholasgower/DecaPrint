"""ctypes binding for the optional Blood G-code analyzer in ``blood/``.

Only :mod:`octoprint.util._native` may use this module. :func:`load` opens the
shared library, and fails with an ``ImportError`` or ``OSError`` when there is
none for this machine.

The library never touches the file system: it pulls the file through a ``read``
callback and hands its result back as one flat array of doubles, so no memory
changes owner between the two sides.
"""

import ctypes
import os
import sys

#: Matches ``ABI_VERSION`` in ``blood/gcode_ffi/abi.blood``.
ABI_VERSION = 1

#: Matches ``octoprint.util._native.API_VERSION``.
API_VERSION = 6

_SUFFIX = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")
LIBRARY = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "gcode_blood" + _SUFFIX
)

# 0 is what an export that trapped returns.
_OK, _ABORTED = 1, 2

_Doubles = ctypes.POINTER(ctypes.c_double)
_Read = ctypes.CFUNCTYPE(ctypes.c_int64, ctypes.c_void_p, ctypes.c_size_t)
_Progress = ctypes.CFUNCTYPE(None, ctypes.c_double)
_LineDone = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_uint64, ctypes.c_uint64)
_Abort = ctypes.CFUNCTYPE(ctypes.c_int32)
_Result = ctypes.CFUNCTYPE(None, _Doubles, ctypes.c_size_t)


_analyze = None


class Aborted(Exception):
    """The abort callback asked the analyzer to stop."""


def load():
    """Open the library; :func:`analyze` needs this to have succeeded."""
    global _analyze
    if not os.path.isfile(LIBRARY):
        raise ImportError(f"{LIBRARY} is not installed")
    library = ctypes.CDLL(LIBRARY)
    try:
        abi_version = library.gcode_blood_abi_version
        function = library.gcode_blood_analyze
    except AttributeError as exc:
        raise ImportError(f"{LIBRARY} is not the G-code analyzer") from exc

    abi_version.argtypes = []
    abi_version.restype = ctypes.c_uint64
    version = abi_version()
    if version != ABI_VERSION:
        raise ImportError(f"{LIBRARY} speaks ABI {version}, expected {ABI_VERSION}")

    function.argtypes = [
        _Doubles,
        ctypes.c_size_t,
        ctypes.c_uint64,
        ctypes.c_bool,
        ctypes.c_bool,
        ctypes.c_uint64,
        _Read,
        _Progress,
        _LineDone,
        _Abort,
        _Result,
    ]
    function.restype = ctypes.c_uint64
    _analyze = function


def analyze(
    path,
    *,
    speed_x=6000.0,
    speed_y=6000.0,
    speed_z=200.0,
    offsets=None,
    max_extruders=10,
    g90_extruder=False,
    bed_z=0.0,
    incl_layers=False,
    progress=None,
    throttle=None,
    abort=None,
):
    """Analyze ``path`` and return the aggregate dict ``GcodeInterpreter`` adopts."""
    numbers = [speed_x, speed_y, speed_z, bed_z]
    for x, y in offsets or ():
        numbers += (x, y)

    # An exception cannot cross the library, so the first one is kept, the run
    # is stopped, and it is raised again below.
    errors = []
    results = []

    def on_read(buffer, size):
        try:
            return file.readinto((ctypes.c_char * size).from_address(buffer))
        except BaseException as exc:
            errors.append(exc)
            return -1

    def on_progress(fraction):
        try:
            progress(fraction)
        except Exception:
            # The Python interpreter ignores these as well.
            pass

    def on_line_done(line_number, read_bytes):
        try:
            throttle(line_number, read_bytes)
            return 1
        except BaseException as exc:
            errors.append(exc)
            return 0

    def on_abort():
        try:
            return 1 if abort() else 0
        except Exception:
            return 1

    def on_result(values, size):
        try:
            results.append(values[:size])
        except BaseException as exc:
            errors.append(exc)

    with open(path, "rb", buffering=0) as file:
        status = _analyze(
            (ctypes.c_double * len(numbers))(*numbers),
            len(numbers),
            max_extruders,
            g90_extruder,
            incl_layers,
            os.fstat(file.fileno()).st_size,
            _Read(on_read),
            _Progress(on_progress) if progress is not None else _Progress(),
            _LineDone(on_line_done) if throttle is not None else _LineDone(),
            _Abort(on_abort) if abort is not None else _Abort(),
            _Result(on_result),
        )

    if errors:
        raise errors[0]
    if status == _ABORTED:
        raise Aborted()
    if status != _OK or not results:
        raise RuntimeError(f"the Blood G-code analyzer failed with status {status}")
    return _unpack(results[0])


def _unpack(values):
    """The inverse of ``flatten`` in ``blood/gcode_ffi/abi.blood``."""
    tools = int(values[22])
    layers = 23 + 2 * tools
    return {
        "total_time": values[0],
        "filament_diameter": values[1],
        "print": tuple(values[2:8]),
        "travel": tuple(values[8:14]),
        "peak_feedrate": {
            "x": values[14],
            "y": values[15],
            "z": values[16],
            "e": values[17],
            "reference": {"x": values[18], "y": values[19], "z": values[20]},
            "movesAboveReference": int(values[21]),
        },
        "extrusion_length": values[23 : 23 + tools],
        "extrusion_volume": values[23 + tools : layers],
        "layers": [
            {
                "z": values[at],
                "commands": int(values[at + 1]),
                "bounds": tuple(values[at + 2 : at + 8]),
                "time": values[at + 8],
                "filepos": int(values[at + 9]),
            }
            for at in range(layers, len(values), 10)
        ],
    }
