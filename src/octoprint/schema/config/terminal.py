__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

from octoprint.schema import BaseModel


class TerminalConfig(BaseModel):
    showTimestamps: bool = False
    """Whether to prefix each new terminal line with a timestamp in ``YYYY-MM-DD HH:MM:SS`` format (the same
    format used by ``serial.log``).

    Timestamps are applied by the server when a line is added to the terminal log and are stored alongside
    the line for as long as it remains in the terminal history, so they survive page reloads and new
    clients. Lines already stored when this is toggled are left unchanged.
    """
