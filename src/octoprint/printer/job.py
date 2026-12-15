import datetime
import uuid
from typing import Literal

from pydantic import Field, field_validator

from octoprint.schema import BaseModel


class DurationEstimate(BaseModel):
    estimate: float
    source: str | None = None


class FilamentEstimate(BaseModel):
    length: float | None = None
    volume: float | None = None
    weight: float | None = None


class JobValidation(BaseModel):
    state: Literal["ok", "incomplete", "unverifiable"] = "unverifiable"
    markers: list[str] = []


class PrintJob(BaseModel):
    storage: str
    path: str
    plate: int = 1
    display: str
    size: int = 0
    date: datetime.datetime | None = None
    owner: str | None = None
    duration_estimate: DurationEstimate | None = None
    filament_estimate: dict[str, FilamentEstimate] = {}
    path_on_disk: str | None = None
    validation: JobValidation | None = None

    params: dict | None = None

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), frozen=True)
    """Unique id of this job, a random UUID4 created with the job object"""

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        try:
            parsed = uuid.UUID(value)
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("id must be a canonical UUID4") from exc
        if parsed.version != 4 or parsed.variant != uuid.RFC_4122 or str(parsed) != value:
            raise ValueError("id must be a canonical UUID4")
        return value

    def __str__(self):
        return f"{self.storage}:{self.path}"

    def __eq__(self, value):
        if isinstance(value, PrintJob):
            return self.storage == value.storage and self.path == value.path
        if isinstance(value, str):
            return str(self) == value
        return NotImplemented


class UploadJob(PrintJob):
    pass


class JobProgress(BaseModel):
    job: PrintJob
    progress: float
    pos: int
    elapsed: float
    cleaned_elapsed: float
    left_estimate: float | None = None
    source: str | None = None
    """Origin of ``progress``: ``file`` if derived from the file position, ``printer`` if
    supplied by the printer/connector (e.g. via M73), or ``None`` if the connector did not
    say. A missing or unknown source is treated as ``file`` when resolving
    ``job.progress.source``; a plugin-supplied override is reported there as
    ``plugin:<identifier>``.
    """
