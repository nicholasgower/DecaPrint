"""Reusable test doubles.

The doubles implement the contract of the object they replace and record what
happened, so tests can assert on observable behaviour instead of on mock calls.

Importing this package also fixes the import order for ``octoprint.printer``:
it and ``octoprint.filemanager.storage`` import each other, and importing the
file manager first breaks the cycle the way the application's entry point does.
Without it, a test that imports ``octoprint.printer.standard`` first fails with
a partially initialized module.
"""

import octoprint.filemanager  # noqa: F401
import octoprint.printer  # noqa: F401

from .events import RecordingEventManager
from .plugins import RecordingPluginManager
from .serial import FakeSerial
from .serial_trace import TraceSerial, load_trace

__all__ = [
    "FakeSerial",
    "RecordingEventManager",
    "RecordingPluginManager",
    "TraceSerial",
    "load_trace",
]
