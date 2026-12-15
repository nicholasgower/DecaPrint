from __future__ import annotations

import re
from typing import Annotated

from pydantic import ConfigDict, Field, field_validator, model_validator

from octoprint.schema import BaseModel

#: Sensor types a plugin may publish. Closed list: an unknown type is rejected.
SENSOR_TYPES = (
    "temperature",
    "humidity",
    "light_level",
    "power",
    "air_quality",
    "switch",
    "other",
)

#: Units accepted for each sensor type. ``None`` means any short unit is accepted.
SENSOR_UNITS: dict[str, frozenset[str] | None] = {
    "temperature": frozenset(["°C", "C", "°F", "F", "K"]),
    "humidity": frozenset(["%"]),
    "light_level": frozenset(["lx", "%"]),
    "power": frozenset(["W", "kW"]),
    "air_quality": frozenset(["ppm", "ppb", "µg/m³", "index"]),
    "switch": frozenset([""]),
    "other": None,
}

#: At most this many sensors may be published at once.
MAX_SENSORS = 64

#: Longest accepted sensor id, i.e. the key in the published mapping.
MAX_SENSOR_ID_LENGTH = 64

#: Longest accepted sensor label.
MAX_SENSOR_LABEL_LENGTH = 128

#: Longest accepted unit string.
MAX_SENSOR_UNIT_LENGTH = 16

CONTROL_CHARS_PATTERN = re.compile(r"[\x00-\x1f\x7f]")


class ApiSensor(BaseModel):
    """
    A typed sensor reading published by a plugin.

    **DecaPrint exclusive**
    """

    model_config = ConfigDict(extra="forbid")

    value: Annotated[float, Field(strict=True, allow_inf_nan=False)]
    """Current reading of the sensor as a plain number, e.g. ``41.2``. Booleans, numeric
    strings, ``NaN`` and infinity are rejected."""
    type: str
    """Kind of sensor. One of ``temperature``, ``humidity``, ``light_level``, ``power``,
    ``air_quality``, ``switch`` or ``other``."""
    unit: str
    """Unit of ``value``. Which units are accepted depends on ``type``: temperature accepts
    ``°C``, ``C``, ``°F``, ``F`` and ``K``; humidity ``%``; light level ``lx`` and ``%``;
    power ``W`` and ``kW``; air quality ``ppm``, ``ppb``, ``µg/m³`` and ``index``; a switch
    has no unit (empty string); ``other`` accepts any unit up to 16 characters."""
    label: str | None = None
    """Optional human readable name for display, e.g. ``Enclosure humidity``. Omitted from
    the response when unset."""

    @field_validator("type")
    @classmethod
    def _validate_type(cls, value):
        if value not in SENSOR_TYPES:
            raise ValueError(
                f"unknown sensor type {value!r}, must be one of {', '.join(SENSOR_TYPES)}"
            )
        return value

    @field_validator("unit")
    @classmethod
    def _validate_unit(cls, value):
        if len(value) > MAX_SENSOR_UNIT_LENGTH:
            raise ValueError(
                f"unit must be at most {MAX_SENSOR_UNIT_LENGTH} characters long"
            )
        if CONTROL_CHARS_PATTERN.search(value):
            raise ValueError("unit must not contain control characters")
        return value

    @field_validator("label")
    @classmethod
    def _validate_label(cls, value):
        if value is None:
            return None
        if len(value) > MAX_SENSOR_LABEL_LENGTH:
            raise ValueError(
                f"label must be at most {MAX_SENSOR_LABEL_LENGTH} characters long"
            )
        if CONTROL_CHARS_PATTERN.search(value):
            raise ValueError("label must not contain control characters")
        return value

    @model_validator(mode="after")
    def _validate_combination(self):
        allowed_units = SENSOR_UNITS.get(self.type)
        if allowed_units is not None and self.unit not in allowed_units:
            raise ValueError(
                f"unit {self.unit!r} is not valid for sensor type {self.type!r}, "
                f"must be one of "
                f"{', '.join(repr(unit) for unit in sorted(allowed_units))}"
            )
        if self.type == "switch" and self.value not in (0.0, 1.0):
            raise ValueError("a switch sensor's value must be 0 or 1")
        return self
