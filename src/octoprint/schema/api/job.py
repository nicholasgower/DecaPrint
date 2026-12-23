from typing import Literal

from octoprint.schema import BaseModel


class ApiJobFile(BaseModel):
    name: str | None = None
    """Internal name of the file being printed"""
    path: str | None = None
    """Path of the file being printed"""
    display: str | None = None
    """Display name of the file being printed"""
    origin: str | None = None
    """Storage of the file being printed"""
    size: int | None = None
    """Size of the file being printed in bytes"""
    date: int | None = None
    """Last modification date of the file being printed as timestamp"""
    upload: bool | None = None
    """Whether this file is currently being uploaded (true) or already available on the storage (false)"""


class ApiJobValidation(BaseModel):
    state: Literal["ok", "incomplete", "unverifiable"]
    """
    Completeness verdict for the selected file: ``ok`` when an end-of-file marker
    or a slicer footer was found in the tail, ``incomplete`` when none was found,
    and ``unverifiable`` when the tail could not be read.
    """
    markers: list[str] = []
    """
    The configured end-of-file markers that were found in the tail, or the slicer
    footers (such as ``EXECUTABLE_BLOCK_END``) if there were none.
    """


class ApiJobInfo(BaseModel):
    file: ApiJobFile
    """File being printed"""
    estimatedPrintTime: float | None = None
    """Estimated print time in seconds, if known"""
    filament: dict[str, dict[str, float | None] | None] | None = None
    """Filament usage information as mapping from printer profile to mappings from tool to used length, if known"""
    user: str | None = None
    """The user who started the job, if known"""
    validation: ApiJobValidation | None = None
    """**DecaPrint exclusive**. Completeness check of the selected file, if available"""
    id: str | None = None
    """**DecaPrint exclusive**. Unique id of the job, a random UUID4 created when the
    job is selected and kept for the lifetime of that job within this server session;
    not persisted across a server restart"""


class ApiJobInfo_pre_2_0_0(ApiJobInfo):
    lastPrintTime: float | None = None
    """The last print time in seconds"""


class ApiProgressInfo(BaseModel):
    completion: float | None = None
    """Completion in percentage, if known"""
    filepos: int | None = None
    """Current file position, if known"""
    printTime: int | None = None
    """Print time so far"""
    printTimeLeft: int | None = None
    """Estimated print time left"""
    printTimeLeftOrigin: str | None = None
    """
    Origin of estimate.

    E.g.:

    * ``linear``: based on a linear approximation of the progress in file in bytes vs time
    * ``analysis``: based on an analysis of the file
    * ``estimate``: calculated estimate after stabilization of linear estimation
    * ``average``: based on the average total from past prints of the same model against the same printer profile
    * ``mixed-analysis``: mixture of ``estimate`` and ``analysis``
    * ``mixed-average``: mixture of ``estimate`` and ``average``
    * ``printer``: estimate by printer
    """
    source: str | None = None
    """
    Origin of the ``completion`` value:

    * ``file``: derived from the current position in the printed file
    * ``printer``: supplied by the printer/connector (e.g. via M73)
    * ``plugin:<identifier>``: supplied by the plugin with that identifier via the
      ``octoprint.printer.progress`` hook

    ``None`` means no source is known, or that the server set ``completion`` itself (for
    example to 100 when the print job is done).

    ``completion`` is the value clients should display; ``filepos`` is for file-relative
    work only and may not agree with ``completion`` when the source is not ``file``.
    """


class ApiJobResponse(BaseModel):
    job: ApiJobInfo
    """Information about the current job"""
    progress: ApiProgressInfo
    """Information about the current job's progress"""
    state: str
    """Current state"""
    error: str | None = None
    """Error, if any"""


class ApiJobResponse_pre_2_0_0(ApiJobResponse):
    job: ApiJobInfo_pre_2_0_0
    """Information about the current job"""
