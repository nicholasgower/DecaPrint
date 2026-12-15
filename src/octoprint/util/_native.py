"""Boundary to the optional native G-code analyzer.

This is the only Python module that may import the compiled extension
(``octoprint.util._gcode_core``); ``tests/util/test_gcode_native.py`` enforces
that. Everything else talks to ``GcodeInterpreter`` and cannot tell which
backend ran.

The native backend is an accelerator, never a requirement: a missing extension,
an extension built for another ABI, or a failed native run all fall back to the
Python interpreter.
"""

import logging
import os

_logger = logging.getLogger(__name__)

#: The extension module, as built by ``rust/crates/gcode-py``.
EXTENSION = "octoprint.util._gcode_core"

#: Bumped together with the Rust ``API_VERSION`` when the returned dict, the
#: call signature or the meaning of the returned values changes.
API_VERSION = 5

#: Environment variable that forces a backend: ``auto``, ``python`` or ``native``.
BACKEND_ENV = "OCTOPRINT_GCODE_BACKEND"

_backend = None


class Aborted(Exception):
    """The native analyzer stopped because ``abort()`` was called."""


def _probe():
    """Import the extension once and remember whether it is usable."""
    global _backend
    if _backend is not None:
        return _backend

    try:
        from octoprint.util import _gcode_core as module  # ty: ignore[unresolved-import]
    except (ImportError, OSError):
        # ImportError: not built. OSError: built for another architecture or ABI.
        _backend = False
        return _backend

    version = getattr(module, "API_VERSION", None)
    if version != API_VERSION:
        _logger.warning(
            "Native G-code backend speaks API %r, expected %r; using the Python backend",
            version,
            API_VERSION,
        )
        _backend = False
        return _backend

    _backend = module
    return _backend


def available():
    """Whether a usable native backend is installed."""
    return _probe() is not False


def mode():
    """The requested backend: ``auto``, ``python`` or ``native``."""
    value = os.environ.get(BACKEND_ENV, "auto").strip().lower()
    return value if value in ("auto", "python", "native") else "auto"


def enabled():
    """Whether an analysis should use the native backend."""
    requested = mode()
    if requested == "python":
        return False
    if requested == "native" and not available():
        _logger.warning(
            "%s=native requested but the native G-code backend is not installed; "
            "using the Python backend",
            BACKEND_ENV,
        )
        return False
    return available()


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
    """Run the native analyzer over ``path``.

    Returns the raw aggregate dict described by ``rust/crates/gcode-py``. Raises
    :class:`Aborted` when ``abort()`` fired, and whatever the extension raised
    for anything else; callers own the fallback.
    """
    module = _probe()
    if module is False:
        raise RuntimeError("the native G-code backend is not installed")

    try:
        return module.analyze(
            path,
            speed_x=speed_x,
            speed_y=speed_y,
            speed_z=speed_z,
            offsets=list(offsets) if offsets is not None else None,
            max_extruders=max_extruders,
            g90_extruder=g90_extruder,
            bed_z=bed_z,
            incl_layers=incl_layers,
            progress=progress,
            throttle=throttle,
            abort=abort,
        )
    except module.Aborted as exc:
        raise Aborted() from exc
