__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

from enum import Enum

from pydantic import Field

from octoprint.schema import BaseModel


class SuppressionNotificationLevelEnum(str, Enum):
    info = "info"
    warn = "warn"
    never = "never"


class FeatureConfig(BaseModel):
    temperatureGraph: bool = True
    """Whether to enable the temperature graph in the UI or not."""

    fanSpeed: bool = False
    """Whether to report the commanded fan speed in the printer state and offer it as an optional
    series in the temperature graph.

    When disabled (the default), the serial connector does not report the fan speed set by
    ``M106``/``M107``, the printer state omits ``fanSpeed`` and the temperature graph hides its
    "Show fan speed" option.
    """

    sdSupport: bool = True
    """Specifies whether support for SD printing and file management should be enabled."""

    keyboardControl: bool = True
    """Whether to enable the keyboard control feature in the control tab."""

    pollWatched: bool = False
    """Whether to actively poll the watched folder (``true``) or to rely on the OS's file system notifications instead (``false``)."""

    modelSizeDetection: bool = True
    """Whether to enable model size detection and warning (``true``) or not (``false``)."""

    rememberFileFolder: bool = False
    """Whether to remember the selected folder on the file manager."""

    printStartConfirmation: bool = False
    """Whether to show a confirmation on print start (``true``) or not (``false``)."""

    printCancelConfirmation: bool = True
    """
    Whether to show a confirmation on print cancelling (``true``) or not (``false``).
    If ``true``, ``printCancelConfirmationAfterMinutes`` and
    ``printCancelConfirmationAfterLayers`` control whether the confirmation can be
    skipped for prints that have just started.
    """

    printCancelConfirmationAfterMinutes: float = Field(0.0, ge=0)
    """
    Only ask for confirmation before cancelling a print once it has been running for at
    least this many minutes. ``0`` disables the time based threshold. If
    ``printCancelConfirmationAfterLayers`` is also ``0``, cancelling always requires
    confirmation. Only has an effect if ``printCancelConfirmation`` is ``true``.
    """

    printCancelConfirmationAfterLayers: int = Field(0, ge=0)
    """
    Only ask for confirmation before cancelling a print once at least this many layers
    have been printed. ``0`` disables the layer based threshold. If the number of
    printed layers is unknown, the time based threshold is used instead, if configured.
    If no threshold can be evaluated, confirmation is always required. Only has an
    effect if ``printCancelConfirmation`` is ``true``.
    """

    uploadOverwriteConfirmation: bool = True
    """Whether to show a confirmation when about to overwrite an uploaded file."""

    fileDeleteConfirmation: bool = True
    """Whether to show a confirmation when about to delete a file."""

    autoUppercaseBlocklist: list[str] = ["M117", "M118", "M707", "M708"]
    """Commands that should never be auto-uppercased when sent to the printer through the Terminal tab."""

    g90InfluencesExtruder: bool = False
    """Whether ``G90``/``G91`` also influence absolute/relative mode of extruders. This is **only** used for filament usage calculation in the GCODE analyser and the bundled GCODE viewer!"""

    enforceReallyUniversalFilenames: bool = False
    """
    Replace all special characters and spaces with text equivalent to make them universally
    compatible. Most OS filesystems work fine with unicode characters, but just in case you can revert
    to the older behaviour by setting this to ``true``.
    """

    enableDragDropUpload: bool = True
    """Enable drag and drop upload overlay"""

    notifySuppressedCommands: SuppressionNotificationLevelEnum = "warn"
    """Whether to notify about any commands suppressed on sending to the printer. `never` will never notify, `warn` only notify on warnings, `info` also on info"""
