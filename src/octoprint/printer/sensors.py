"""
The shared registry for typed sensor readings published by plugins.

A plugin publishes readings through :func:`octoprint.printer.PrinterInterface.set_sensors`
and removes them again through ``remove_sensor`` or ``clear_sensors``. This module holds
the validation and the storage behind those methods, so the HTTP API, the push socket and
:func:`octoprint.printer.PrinterInterface.get_sensors` all see the same data.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping

from octoprint.schema.api.printer import (
    CONTROL_CHARS_PATTERN,
    MAX_SENSOR_ID_LENGTH,
    MAX_SENSORS,
    ApiSensor,
)

__all__ = [
    "MAX_SENSORS",
    "MAX_SENSOR_ID_LENGTH",
    "SensorRegistry",
    "validate_sensor_id",
    "validate_sensor_entry",
]


def validate_sensor_id(sensor_id):
    """
    Validates a sensor id, which is the key of the published mapping.

    Ids are matched exactly and case-sensitively. Only ids that cannot be represented
    safely are rejected; nothing is trimmed or rewritten.

    Raises:
        ValueError: if ``sensor_id`` is not a non-empty string, is too long or contains
            control characters
    """
    if not isinstance(sensor_id, str):
        raise ValueError(f"sensor id must be a string, got {type(sensor_id).__name__}")
    if not sensor_id.strip():
        raise ValueError("sensor id must not be empty")
    if len(sensor_id) > MAX_SENSOR_ID_LENGTH:
        raise ValueError(
            f"sensor id must be at most {MAX_SENSOR_ID_LENGTH} characters long"
        )
    if CONTROL_CHARS_PATTERN.search(sensor_id):
        raise ValueError("sensor id must not contain control characters")
    return sensor_id


def validate_sensor_entry(sensor_id, entry):
    """
    Validates a single sensor entry and returns its normalized form.

    The result is the entry as it is stored and published, with an unset ``label``
    omitted rather than set to ``None``.

    Raises:
        ValueError: if the id or the entry is invalid, with the id in the message
    """
    validate_sensor_id(sensor_id)
    if not isinstance(entry, Mapping):
        raise ValueError(
            f"sensor {sensor_id!r} must be a mapping, got {type(entry).__name__}"
        )
    try:
        sensor = ApiSensor.model_validate(dict(entry))
    except ValueError as exc:
        raise ValueError(f"sensor {sensor_id!r} is invalid: {exc}") from exc
    return sensor.model_dump(exclude_none=True)


class SensorRegistry:
    """
    Thread safe storage for the published sensors of one printer.

    ``set_many`` merges complete entries into the registry, so several plugins can publish
    side by side. A call is atomic: when one entry is invalid nothing from that call is
    stored. Publishing an id that already exists replaces its entry. The ids are global to
    the printer and not namespaced per plugin, so the last writer wins and ``clear`` drops
    every plugin's readings.
    """

    def __init__(self, max_sensors=MAX_SENSORS):
        self._max_sensors = max_sensors
        self._lock = threading.Lock()
        self._sensors = {}

    def set_many(self, sensors):
        """
        Merges ``sensors`` into the registry.

        Arguments:
            sensors (Mapping): sensor ids mapped to complete entries, each with ``value``,
                ``type`` and ``unit`` and optionally ``label``

        Raises:
            ValueError: if ``sensors`` is not a mapping, one entry is invalid or the
                number of sensors would exceed the cap
        """
        if not isinstance(sensors, Mapping):
            raise ValueError(
                f"sensors must be a mapping of sensor id to entry, got "
                f"{type(sensors).__name__}"
            )

        validated = {
            sensor_id: validate_sensor_entry(sensor_id, entry)
            for sensor_id, entry in sensors.items()
        }

        with self._lock:
            new_ids = validated.keys() - self._sensors.keys()
            if len(self._sensors) + len(new_ids) > self._max_sensors:
                raise ValueError(
                    f"at most {self._max_sensors} sensors can be published at once"
                )
            self._sensors.update(validated)

    def remove(self, sensor_id):
        """
        Removes the sensor named ``sensor_id``.

        Returns:
            (bool) ``True`` if the sensor existed and was removed, ``False`` otherwise
        """
        validate_sensor_id(sensor_id)
        with self._lock:
            return self._sensors.pop(sensor_id, None) is not None

    def clear(self):
        """Removes every published sensor."""
        with self._lock:
            self._sensors.clear()

    def snapshot(self, dict_factory=dict):
        """
        Returns a copy of the current sensors, safe to hand to a callback or a response.

        Arguments:
            dict_factory (callable): constructor used for the entries, so the printer can
                build them with the same dict type it uses for the rest of its state

        Returns:
            (dict) sensor ids mapped to entries
        """
        with self._lock:
            return {
                sensor_id: dict_factory(entry)
                for sensor_id, entry in self._sensors.items()
            }
