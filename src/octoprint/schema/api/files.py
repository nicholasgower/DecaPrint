from typing import Union

from pydantic import Field

from octoprint.schema import BaseModel, BaseModelExtra
from octoprint.schema.api.job import ApiJobValidation


class ApiAnalysisVolume(BaseModel):
    minX: float
    """Minimum X"""
    minY: float
    """Minimum Y"""
    minZ: float
    """Minimum Z"""
    maxX: float
    """Maximum X"""
    maxY: float
    """Maximum Y"""
    maxZ: float
    """Maximum Z"""


class ApiAnalysisDimensions(BaseModel):
    width: float
    """Width (X axis)"""
    height: float
    """Height (Z axis)"""
    depth: float
    """Depth (Y axis)"""


class ApiAnalysisFilamentUse(BaseModel):
    length: float | None = None
    """Length of used filament"""
    volume: float | None = None
    """Volume of used filament"""
    weight: float | None = None
    """Weight of used filament"""


class ApiAnalysisReferenceSpeeds(BaseModel):
    x: float
    """Reference speed of the X axis in mm/min"""
    y: float
    """Reference speed of the Y axis in mm/min"""
    z: float
    """Reference speed of the Z axis in mm/min"""


class ApiAnalysisFeedrate(BaseModel):
    x: float
    """Peak commanded speed of the X axis in mm/min"""
    y: float
    """Peak commanded speed of the Y axis in mm/min"""
    z: float
    """Peak commanded speed of the Z axis in mm/min"""
    e: float
    """Peak commanded speed of the extruder in mm/min"""
    movesAboveReference: int = 0
    """Number of moves that exceed the reference axis speeds"""
    reference: ApiAnalysisReferenceSpeeds | None = None
    """Reference axis speeds the analysis compared the moves against"""


class ApiEntryAnalysis(BaseModelExtra):
    printingArea: ApiAnalysisVolume | None = None
    """Bounding box of coordinates where extrusion happened"""
    dimensions: ApiAnalysisDimensions | None = None
    """Size of the bounding box where extrusion happened"""
    travelArea: ApiAnalysisVolume | None = None
    """Bounding box of coordinates where movement happened"""
    travelDimensions: ApiAnalysisDimensions | None = None
    """Size of the bounding box where movement happened"""
    estimatedPrintTime: float | None = None
    """Estimated print time in minutes"""
    filament: dict[str, ApiAnalysisFilamentUse] = {}
    """Estimated filament use, mapping tool to stats"""
    peakFeedrate: ApiAnalysisFeedrate | None = None
    """Peak commanded feedrate per axis"""


class ApiEntryLastPrint(BaseModel):
    success: bool
    """Whether the print was successful or not"""
    date: float
    """When the print happened"""
    printerProfile: str | None = None
    """Used printer profile"""
    printTime: float | None = None
    """Print duration"""


class ApiEntryPrints(BaseModel):
    success: int = 0
    """Number of successful prints"""
    failure: int = 0
    """Number of failed prints"""
    last: ApiEntryLastPrint | None = None
    """Information about the last print"""


class ApiEntryStatistics(BaseModelExtra):
    averagePrintTime: dict[str, float] = {}
    """Average print time of this item per printer profile"""
    lastPrintTime: dict[str, float] = {}
    """Last print time of this item per printer profile"""


class ApiStorageEntry(BaseModelExtra):
    name: str
    """Internal name"""
    display: str
    """Display name"""
    origin: str
    """Storage this item belongs to"""
    path: str
    """Path of item in storage"""
    user: str | None = None
    """User who created the item"""

    date: int | None = None
    """Last modification date of entry"""
    size: int | None = None
    """Size of entry in bytes"""

    type_: str = Field(serialization_alias="type")
    """Entry type, possible values are currently ``folder``, ``machinecode`` & ``model``"""
    typePath: list[str]
    """Full type path"""

    prints: ApiEntryPrints | None = None
    """Print stats"""

    lastPrinted: int | None = None
    """**DecaPrint exclusive**. Unix timestamp of the most recent successful print
    completion of this file or, for a folder, of its newest successfully printed
    descendant, or ``null`` if nothing has completed successfully yet. Failed and
    cancelled prints update ``prints`` but never this field."""

    favourite: bool = False
    """**DecaPrint exclusive**. Whether the file is marked as a favourite. Always
    ``false`` for folders."""

    refs: dict[str, str] = {}
    """
    Other URLs related to this item.

    Currently supported:

    * ``resource``: The HTTP resource that represents the file or folder (so, a URL).
    * ``download``: The download URL for the file. Never present for folders. Also not present
      if the parent storage of the file doesn't support ``read_file``. Never present for folders.
    * ``model``: The model from which this file was generated, if known. Never present for folders.
    """


class ApiStorageFolder(ApiStorageEntry):
    children: list[Union["ApiStorageFile", "ApiStorageFolder"]] = []
    """Folder contents (files & other folders)"""

    type_: str = Field("folder", serialization_alias="type")
    """Always ``folder`` for folders"""
    typePath: list[str] = ["folder"]
    """Always ``["folder"]`` for folders"""


class ApiStorageFile(ApiStorageEntry):
    gcodeAnalysis: ApiEntryAnalysis | None = None
    """GCODE analysis result"""

    statistics: ApiEntryStatistics | None = None
    """Print statistics"""


class ClearStatisticsResponse(ApiStorageFile):
    """The file entry returned after its print statistics were cleared.

    It is the same entry :ref:`the file details route
    <sec-api-fileops-retrievefileinfo>` returns: ``prints`` is gone because the
    history it was derived from was removed and the ``statistics`` maps are
    empty, while ``gcodeAnalysis``, the file itself and every other field are
    unchanged.
    """


class ApiAddedEntry(BaseModel):
    name: str
    """Internal name"""
    display: str
    """Display name"""
    origin: str
    """Storage this item belongs to"""
    path: str
    """Path of item in storage"""
    refs: dict[str, str] = {}
    """
    Other URLs related to this item.

    Currently supported:

    * ``resource``: The HTTP resource that represents the file or folder (so, a URL)
    * ``download``: The download URL for the file. Never present for folders. Also not present
      if the parent storage of the file doesn't support ``read_file``.
    * ``model``: The model from which this file was generated, if known. Never present for folders.
    """


class ApiStorageUsage(BaseModel):
    free: int
    """Free space on storage, in bytes"""

    total: int
    """Total space on storage, in bytes"""


class ApiStorageData(BaseModelExtra):
    key: str
    """Storage key"""

    name: str
    """Storage name"""

    capabilities: dict[str, bool]
    """Storage capabilities"""

    files: list[ApiStorageFile | ApiStorageFolder]
    """Files and folders on storage"""

    usage: ApiStorageUsage | None = None
    """Usage information about storage"""


ReadGcodeFilesResponse = dict[str, ApiStorageData]


class ReadGcodeFilesResponse_pre_2_0_0(BaseModel):
    files: list[ApiStorageFile | ApiStorageFolder]
    """List of files and folders from all storages"""
    free: int
    """Free space on local storage in bytes"""
    total: int
    """Total space on local storage in bytes"""


ReadGcodeFilesForOriginResponse = ApiStorageData


class ReadGcodeFilesForOriginResponse_pre_2_0_0(BaseModel):
    files: list[ApiStorageFile | ApiStorageFolder]
    """List of files and folders from storage"""
    free: int | None = None
    """Free space on storage in bytes, if available"""
    total: int | None = None
    """Total space on storage in bytes, if available"""


class UploadResponse(BaseModel):
    file: ApiAddedEntry | None = None
    """
    (File only) Information regarding the file that was just uploaded.
    """
    folder: ApiAddedEntry | None = None
    """(Folder only) Information regarding the folder that was just created"""
    done: bool
    """
    Whether any file processing after upload has already finished (``true``) or not, e.g.
    due to first needing to perform a slicing step (``false``).

    Clients may use this information to direct progress displays related to the upload.
    Always ``true`` for folders.
    """
    effectiveSelect: bool | None = None
    """
    (File only) Whether the file that was just uploaded was selected for printing (``true``)
    or not (``false``). If this is ``false`` but was requested to be ``true`` in the upload request,
    the user lacked permissions, the printer was not operational or already printing and thus
    the request could not be fulfilled.
    """
    effectivePrint: bool | None = None
    """
    (File only) Whether the file that was just uploaded was started on the printer (``true``)
    or not (``false``). If this is ``false`` but was requested to be ``true`` in the upload request,
    the user lacked permissions, the printer was not operational or already printing and thus
    the request could not be fulfilled.
    """
    validation: ApiJobValidation | None = None
    """**DecaPrint exclusive**. Completeness check of the uploaded file when it was selected or printed"""


class ChunkedUploadResponse(BaseModel):
    uploadId: str
    """Id of the chunked upload, to be sent with the following chunks."""
    offset: int
    """Offset in the resulting file at which the next chunk is expected."""
    done: bool = False
    """Whether the upload is complete. Always ``false`` while chunks are still being accepted."""


class UploadResponse_pre_2_0_0(BaseModel):
    files: dict[str, ApiAddedEntry] | None = None
    """
    (File only) Information regarding the file that was just uploaded, mapped by the storage that it was uploaded to.
    Will only ever contain a single entry.
    """
    validation: ApiJobValidation | None = None
    """**DecaPrint exclusive**. Completeness check of the uploaded file when it was selected or printed"""
    folder: ApiAddedEntry | None = None
    """(Folder only) Information regarding the folder that was just created"""
    done: bool
    """
    Whether any file processing after upload has already finished (``true``) or not, e.g.
    due to first needing to perform a slicing step (``false``).

    Clients may use this information to direct progress displays related to the upload.
    Always ``true`` for folders.
    """
    effectiveSelect: bool | None = None
    """
    (File only) Whether the file that was just uploaded was selected for printing (``true``)
    or not (``false``). If this is ``false`` but was requested to be ``true`` in the upload request,
    the user lacked permissions, the printer was not operational or already printing and thus
    the request could not be fulfilled.
    """
    effectivePrint: bool | None = None
    """
    (File only) Whether the file that was just uploaded was started on the printer (``true``)
    or not (``false``). If this is ``false`` but was requested to be ``true`` in the upload request,
    the user lacked permissions, the printer was not operational or already printing and thus
    the request could not be fulfilled.
    """
