"""Typed sensor readings published through the printer interface.

A plugin publishes entries through ``set_sensors`` and they show up, unchanged, in
``get_sensors``, in ``get_current_data`` and in the push payloads the web UI and other
clients consume. These tests cover that path, the validation that guards it and the
guarantees that keep ``temperature`` untouched.
"""

from __future__ import annotations

import logging
import re
import threading

import pytest
from _fakes.printer import FakeSettings
from frozendict import frozendict

from octoprint.printer import CommonPrinterMixin
from octoprint.schema.api.printer import MAX_SENSORS

HUMIDITY = {
    "value": 41.2,
    "type": "humidity",
    "unit": "%",
    "label": "Enclosure humidity",
}

POWER = {"value": 12.5, "type": "power", "unit": "W"}


def current_payload(printer, printer_callback):
    printer._send_current_data_callbacks(printer._stateMonitor.get_current_data())
    return printer_callback.current_data[-1]


def test_published_sensor_reaches_state_and_accessor(printer):
    printer.set_sensors({"enclosure": HUMIDITY})

    assert printer.get_sensors() == {"enclosure": HUMIDITY}
    assert printer.get_current_data()["sensors"] == {"enclosure": HUMIDITY}


def test_published_sensor_reaches_the_current_push(printer, printer_callback):
    printer.register_callback(printer_callback)
    printer.set_sensors({"enclosure": HUMIDITY})

    assert current_payload(printer, printer_callback)["sensors"] == {
        "enclosure": HUMIDITY
    }


def test_published_sensor_reaches_the_initial_push(printer, printer_callback):
    printer.register_callback(printer_callback)
    printer.set_sensors({"enclosure": HUMIDITY})

    printer.send_initial_callback(printer_callback)

    assert printer_callback.initial_data[-1]["sensors"] == {"enclosure": HUMIDITY}


def test_label_is_omitted_when_not_set(printer):
    printer.set_sensors({"psu": POWER})

    assert printer.get_sensors() == {"psu": POWER}
    assert "label" not in printer.get_sensors()["psu"]


def test_removed_sensor_disappears_from_the_next_push(printer, printer_callback):
    printer.register_callback(printer_callback)
    printer.set_sensors({"enclosure": HUMIDITY})

    assert printer.remove_sensor("enclosure") is True

    assert printer.get_sensors() == {}
    assert current_payload(printer, printer_callback)["sensors"] == {}


def test_removing_an_unknown_sensor_is_false_and_does_not_raise(printer):
    assert printer.remove_sensor("never-published") is False


def test_clear_sensors_removes_everything(printer):
    printer.set_sensors({"enclosure": HUMIDITY, "psu": POWER})

    printer.clear_sensors()

    assert printer.get_sensors() == {}


def test_several_plugins_publish_side_by_side(printer):
    printer.set_sensors({"enclosure-humidity": HUMIDITY})
    printer.set_sensors({"psu-power": POWER})

    printer.set_sensors({"enclosure-humidity": {**HUMIDITY, "value": 42.5}})

    sensors = printer.get_sensors()
    assert set(sensors) == {"enclosure-humidity", "psu-power"}
    assert sensors["enclosure-humidity"]["value"] == 42.5
    assert sensors["psu-power"] == POWER


def test_remove_and_clear_are_global_across_plugins(printer):
    printer.set_sensors({"plugin-a-humidity": HUMIDITY})
    printer.set_sensors({"plugin-b-power": POWER})

    assert printer.remove_sensor("plugin-a-humidity") is True
    assert set(printer.get_sensors()) == {"plugin-b-power"}

    printer.set_sensors({"plugin-a-humidity": HUMIDITY})
    printer.clear_sensors()
    assert printer.get_sensors() == {}


def test_publishing_the_same_id_replaces_the_entry(printer):
    printer.set_sensors({"enclosure": HUMIDITY})
    printer.set_sensors({"enclosure": {**HUMIDITY, "unit": "%", "value": 30.0}})

    assert printer.get_sensors()["enclosure"]["value"] == 30.0


def test_an_invalid_entry_stores_nothing_from_the_call(printer):
    printer.set_sensors({"existing": HUMIDITY})

    with pytest.raises(ValueError):
        printer.set_sensors(
            {
                "valid": {"value": 1, "type": "other", "unit": ""},
                "invalid": {"value": 1, "type": "pressure", "unit": "hPa"},
            }
        )

    assert set(printer.get_sensors()) == {"existing"}


def test_at_most_max_sensors_can_be_published(printer):
    sensors = {
        f"sensor-{index}": {"value": index, "type": "other", "unit": ""}
        for index in range(MAX_SENSORS)
    }
    printer.set_sensors(sensors)

    with pytest.raises(ValueError, match=str(MAX_SENSORS)):
        printer.set_sensors({"one-too-many": {"value": 1, "type": "other", "unit": ""}})

    # replacing an existing id does not count against the cap
    printer.set_sensors({"sensor-0": {"value": 99, "type": "other", "unit": ""}})
    assert printer.get_sensors()["sensor-0"]["value"] == 99.0


def test_get_sensors_returns_a_copy(printer):
    printer.set_sensors({"enclosure": HUMIDITY})

    sensors = printer.get_sensors()
    sensors["enclosure"]["value"] = 99
    sensors["injected"] = {"value": 1, "type": "other", "unit": ""}

    assert printer.get_sensors() == {"enclosure": HUMIDITY}


def test_sensors_survive_a_disconnect(printer):
    printer.set_sensors({"enclosure": HUMIDITY})

    printer.disconnect()

    assert printer.get_sensors() == {"enclosure": HUMIDITY}


def test_temperature_state_is_untouched(printer):
    printer.on_printer_temperature_update({"tool0": (200, 200)})
    before = printer.get_current_temperatures()

    printer.set_sensors({"ambient": {"value": 23.4, "type": "temperature", "unit": "°C"}})

    assert printer.get_current_temperatures() == before
    assert "ambient" not in printer.get_current_temperatures()


def test_concurrent_clear_cannot_leave_the_state_monitor_stale(printer, monkeypatch):
    from octoprint.printer.sensors import SensorRegistry

    snapshot_taken = threading.Event()
    release_snapshot = threading.Event()
    first_call = True
    first_call_lock = threading.Lock()
    original_snapshot = SensorRegistry.snapshot

    def blocking_snapshot(self, *args, **kwargs):
        nonlocal first_call
        result = original_snapshot(self, *args, **kwargs)
        with first_call_lock:
            block = first_call
            first_call = False
        if block:
            snapshot_taken.set()
            assert release_snapshot.wait(5)
        return result

    monkeypatch.setattr(SensorRegistry, "snapshot", blocking_snapshot)

    publisher = threading.Thread(
        target=printer.set_sensors, args=({"enclosure": HUMIDITY},)
    )
    publisher.start()
    remover = None
    try:
        assert snapshot_taken.wait(5)
        remover = threading.Thread(target=printer.clear_sensors)
        remover.start()
        # Without a shared lock the clear finishes while the publisher is paused,
        # and the publisher's older snapshot is then written back to the monitor.
        remover.join(timeout=0.5)
        release_snapshot.set()
        publisher.join(5)
        remover.join(5)
        assert not publisher.is_alive()
        assert not remover.is_alive()
    finally:
        release_snapshot.set()
        publisher.join(5)
        if remover is not None:
            remover.join(5)

    assert printer.get_sensors() == {}
    assert printer.get_current_data()["sensors"] == {}


def test_default_mixin_reports_unsupported_backend(caplog):
    class CustomPrinter(CommonPrinterMixin):
        pass

    custom = CustomPrinter()
    with caplog.at_level(logging.WARNING, logger="octoprint.printer"):
        assert custom.set_sensors({"enclosure": HUMIDITY}) is False
        assert custom.remove_sensor("enclosure") is False
        assert custom.clear_sensors() is False
        assert custom.get_sensors() == {}

    records = [r for r in caplog.records if r.name == "octoprint.printer"]
    assert len(records) == 1
    message = records[0].getMessage()
    assert "CustomPrinter" in message
    assert "set_sensors" in message


def test_supported_backend_reports_sensor_operations(printer):
    assert printer.set_sensors({"enclosure": HUMIDITY}) is True
    assert printer.clear_sensors() is True


def test_frozen_dict_mode_applies_to_sensor_entries(build_printer):
    printer = build_printer(
        settings=FakeSettings({("devel", "useFrozenDictForPrinterState"): True})
    )
    printer.set_sensors({"enclosure": HUMIDITY})

    pushed = printer._stateMonitor.get_current_data()["sensors"]
    assert isinstance(pushed["enclosure"], frozendict)
    with pytest.raises(TypeError):
        pushed["enclosure"]["value"] = 99

    assert printer.get_current_data()["sensors"] == {"enclosure": HUMIDITY}


@pytest.mark.parametrize("unit", ["°C", "C", "°F", "F", "K"])
def test_temperature_units_are_accepted(printer, unit):
    printer.set_sensors({"probe": {"value": 21.5, "type": "temperature", "unit": unit}})

    assert printer.get_sensors()["probe"]["unit"] == unit


@pytest.mark.parametrize("value", [0, 1])
def test_switch_sensor_accepts_zero_and_one(printer, value):
    printer.set_sensors({"door": {"value": value, "type": "switch", "unit": ""}})

    assert printer.get_sensors()["door"]["value"] == float(value)


@pytest.mark.parametrize(
    "entry",
    [
        {"value": 1, "type": "pressure", "unit": "hPa"},
        {"value": 41.2, "type": "humidity", "unit": "g/m³"},
        {"value": 1, "type": "other", "unit": "x" * 17},
        {"value": 1, "type": "other", "unit": "", "label": "x" * 129},
        {"value": 1, "type": "other", "unit": "", "label": "bad\x1blabel"},
        {"value": 1, "type": "other", "unit": "bad\x1bunit"},
        {"value": 2, "type": "switch", "unit": ""},
        {"value": True, "type": "light_level", "unit": "lx"},
        {"value": "41.2", "type": "humidity", "unit": "%"},
        {"value": float("nan"), "type": "humidity", "unit": "%"},
        {"value": float("inf"), "type": "humidity", "unit": "%"},
        {"value": 1, "type": "other", "unit": "", "colour": "red"},
        {"value": 1, "type": "humidity"},
        {"value": 1, "type": "humidity", "unit": "%", "label": None, "id": "x"},
    ],
)
def test_invalid_entries_are_rejected(printer, entry):
    with pytest.raises(ValueError):
        printer.set_sensors({"sensor": entry})


@pytest.mark.parametrize(
    "sensor_id",
    [
        "",
        "   ",
        "x" * 65,
        "bad\x00id",
        "bad\nid",
        42,
        None,
    ],
)
def test_invalid_ids_are_rejected(printer, sensor_id):
    with pytest.raises(ValueError):
        printer.set_sensors({sensor_id: HUMIDITY})


def test_ids_are_matched_exactly(printer):
    printer.set_sensors({"Ambient humidity": HUMIDITY})
    printer.set_sensors({"ambient humidity": {**HUMIDITY, "value": 30.0}})

    assert set(printer.get_sensors()) == {"Ambient humidity", "ambient humidity"}


@pytest.mark.parametrize("sensors", [["enclosure"], "enclosure", None])
def test_sensors_must_be_a_mapping(printer, sensors):
    with pytest.raises(ValueError):
        printer.set_sensors(sensors)


def test_error_names_the_sensor(printer):
    with pytest.raises(ValueError, match=re.escape("'enclosure' is invalid")):
        printer.set_sensors({"enclosure": {"value": 2, "type": "switch", "unit": ""}})


@pytest.mark.parametrize("entry", [42, "humidity", None, ["value"]])
def test_entry_must_be_a_mapping(printer, entry):
    with pytest.raises(ValueError, match="must be a mapping"):
        printer.set_sensors({"sensor": entry})
