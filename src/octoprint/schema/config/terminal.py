__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

from octoprint.schema import BaseModel


class TerminalConfig(BaseModel):
    showTimestamps: bool = False
    """Whether to prefix each new terminal line with a timestamp in ``YYYY-MM-DD HH:MM:SS`` format (the same
    format used by ``serial.log``).

    Timestamps are applied by the browser when a line is received, so they show the client-side ingestion
    time rather than the exact server-side arrival time; ``serial.log`` remains the authoritative source
    for exact arrival times. Lines already displayed when this is toggled are left unchanged.
    """
