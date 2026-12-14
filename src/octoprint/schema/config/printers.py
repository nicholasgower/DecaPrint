__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2026 The OctoPrint Project - Released under terms of the AGPLv3 License"

from typing import Any

from octoprint.schema import BaseModel

from .printer_connection import PrinterConnectionConfig


class PrinterWebcamConfig(BaseModel):
    defaultWebcam: str | None = None
    """Name of the webcam provider assigned to this printer for display, or ``null`` to use the global ``webcam.defaultWebcam``."""

    snapshotWebcam: str | None = None
    """Name of the webcam provider assigned to this printer for timelapse snapshots, or ``null`` to use the global ``webcam.snapshotWebcam``."""


class PrinterConfig(BaseModel):
    name: str | None = None
    """Display name of this printer. Defaults to the printer id when not set."""

    connection: PrinterConnectionConfig | None = None
    """
    Connection configuration for this printer. For the default printer, absent means the legacy
    ``printerConnection`` settings are used. For additional printers an explicit ``preferred``
    connector with explicit port/baudrate parameters is required (``AUTO`` detection is only
    supported for the default printer).
    """

    autoconnect: bool | None = None
    """Whether to automatically connect this printer on startup. ``null`` falls back to ``connection.autoconnect``."""

    printerProfile: str | None = None
    """Id of the printer profile assigned to this printer, or ``null`` to use the legacy default/current selection."""

    webcam: PrinterWebcamConfig | None = None
    """Webcam assignment for this printer. Absent fields fall back to the global webcam settings."""

    plugins: dict[str, dict[str, Any]] = {}
    """
    Per-printer plugin settings overlays, keyed by plugin id, e.g. ``serial_connector`` or
    ``classicwebcam``. Each value uses the same shape as that plugin's ``plugins.<id>`` settings
    block and overrides it for this printer only. Absent plugins use the global settings.
    """
