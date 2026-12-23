__license__ = "GNU Affero General Public License http://www.gnu.org/licenses/agpl.html"
__copyright__ = "Copyright (C) 2022 The OctoPrint Project - Released under terms of the AGPLv3 License"

from pydantic import Field

from octoprint.schema import BaseModel


class FilesConfig(BaseModel):
    completenessCheck: bool = True
    """
    Whether to check the tail of a selected G-code file for an end-of-file marker
    before allowing a print to start.

    A truncated file usually still parses, so the print starts and stops mid-move
    without running the slicer's end script. The check looks at the last
    :py:attr:`tailWindowBytes` of G-code. Comments and blank lines at the end of the
    file, such as the configuration PrusaSlicer and OrcaSlicer append, are skipped
    first; at most 1 MiB is searched for the last command, and a file with more
    trailing comments than that is not checked.

    A file is also complete if those trailing comments contain a footer that the
    slicer writes after the end script. The footers of PrusaSlicer, SuperSlicer,
    Slic3r, OrcaSlicer, Bambu Studio, Cura, Simplify3D, ideaMaker, KISSlicer and
    Kiri:Moto are recognized.
    """

    endOfFileMarkers: list[str] = ["M2", "M30", "M84"]
    """
    G-code commands that count as an end-of-file marker.

    A selected file whose tail contains none of these commands and that has no
    known slicer footer is reported as
    ``incomplete`` and a start is refused unless it is forced. The default covers
    the usual slicer end scripts; set a command your slicer actually emits, or an
    empty list to disable the check without touching
    :py:attr:`completenessCheck`.
    """

    tailWindowBytes: int = Field(4096, ge=1, le=1048576)
    """
    Number of bytes of G-code, counted back from the last command in the file,
    that are searched for an end-of-file marker, between 1 byte and 1 MiB (1048576 bytes). A little extra (at most
    4 KiB) is read to complete the first line when the window starts in the
    middle of one.
    """
