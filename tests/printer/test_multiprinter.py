"""Multi-printer registry, identity stamping and shared-subsystem isolation."""

from unittest.mock import MagicMock

import pytest
from _fakes.printer import make_job

from octoprint.events import Events
from octoprint.filemanager import FileManager
from octoprint.printer.connection import ConnectedPrinterState
from octoprint.printer.registry import (
    PrinterRegistry,
    printer_storage_key,
    validate_printer_id,
)
from octoprint.printer.standard import _AnalysisPauseCoordinator
from octoprint.schema.config import Config


def test_validate_printer_id_accepts_slugs():
    assert validate_printer_id("default") == "default"
    assert validate_printer_id("prusa-1") == "prusa-1"
    assert validate_printer_id("mk4_2") == "mk4_2"


@pytest.mark.parametrize(
    "printer_id", ["", "Bad Id", "a/b", "a:b", "-leading", "UPPER", None, 42]
)
def test_validate_printer_id_rejects_invalid(printer_id):
    with pytest.raises(ValueError):
        validate_printer_id(printer_id)


def test_registry_resolves_default_and_additional():
    registry = PrinterRegistry()
    default = object()
    additional = object()
    registry.register("default", default)
    registry.register("prusa-1", additional, metadata={"name": "Prusa"})

    assert registry.resolve() is default
    assert registry.resolve("default") is default
    assert registry.resolve("prusa-1") is additional
    assert registry.ids() == ["default", "prusa-1"]
    assert registry.metadata("prusa-1") == {"name": "Prusa"}
    with pytest.raises(KeyError):
        registry.resolve("ghost")


def test_registry_container_and_default_accessors():
    registry = PrinterRegistry()
    default = object()
    registry.register("default", default, metadata={"name": "Main"})

    assert "default" in registry
    assert "ghost" not in registry
    assert len(registry) == 1
    assert registry.default is default
    assert registry.default_id == "default"
    assert registry.metadata() == {"name": "Main"}
    assert registry.metadata("ghost") == {}
    assert registry.all() == [default]


def test_assigned_webcam_name_resolution():
    from octoprint.webcams import _assigned_webcam_name

    class FakeSettings:
        def __init__(self, values):
            self.values = values

        def get(self, path):
            value = self.values
            for key in path:
                value = value[key]
            return value

    settings = FakeSettings(
        {"printers": {"prusa-1": {"webcam": {"snapshotWebcam": "classic_prusa-1"}}}}
    )

    assert (
        _assigned_webcam_name("snapshotWebcam", "prusa-1", settings) == "classic_prusa-1"
    )
    assert _assigned_webcam_name("snapshotWebcam", "default", settings) is None
    assert _assigned_webcam_name("snapshotWebcam", None, settings) is None


def test_timelapse_handlers_ignore_other_printers():
    from octoprint.timelapse import Timelapse

    timelapse = object.__new__(Timelapse)
    timelapse._in_timelapse = False

    # non-default payloads return before touching payload["name"] or timers
    timelapse.on_print_started("PrintStarted", {"printer_id": "prusa-1"})
    timelapse.on_print_started("PrintStarted", {"printer_id": "prusa-1", "name": "x"})
    timelapse.on_print_done("PrintDone", {"printer_id": "prusa-1"})
    timelapse.on_print_resumed("PrintResumed", {"printer_id": "prusa-1"})
    assert timelapse._in_timelapse is False


def test_registry_unregister():
    registry = PrinterRegistry()
    default, additional = object(), object()
    registry.register("default", default)
    registry.register("prusa-1", additional)

    assert registry.unregister("prusa-1") is additional
    assert "prusa-1" not in registry
    with pytest.raises(KeyError):
        registry.unregister("prusa-1")
    with pytest.raises(ValueError):
        registry.unregister("default")


class _FakeSyncPrinter:
    def __init__(self, printer_id):
        self.printer_id = printer_id
        self.connected_with = None
        self.disconnected = False

    def connect(self, connector=None, parameters=None, profile=None):
        self.connected_with = (connector, parameters)

    def disconnect(self):
        self.disconnected = True


def test_sync_printers_from_config_adds_and_removes(monkeypatch):
    import octoprint.server as server_module
    from octoprint.printer.registry import PrinterRegistry
    from octoprint.server.util.printer_resolution import sync_printers_from_config

    registry = PrinterRegistry()
    default_fake = _FakeSyncPrinter("default")
    registry.register("default", default_fake)
    monkeypatch.setattr(server_module, "printers", registry)
    monkeypatch.setattr(server_module, "printer", default_fake)

    desired = {}
    fake_settings = type(
        "FakeSettings", (), {"get": staticmethod(lambda path: desired)}
    )()
    monkeypatch.setattr("octoprint.settings.settings", lambda: fake_settings)

    created = {}

    def factory(printer_id, config):
        printer = _FakeSyncPrinter(printer_id)
        created[printer_id] = printer
        return printer

    triggered = []
    desired["prusa-1"] = {
        "name": "Prusa",
        "autoconnect": True,
        "connection": {
            "preferred": {
                "connector": "serial",
                "parameters": {"port": "VIRTUAL2", "baudrate": 115200},
            }
        },
    }
    sync_printers_from_config(printer_factory=factory, trigger_factory=triggered.append)

    assert registry.ids() == ["default", "prusa-1"]
    assert triggered == [created["prusa-1"]]
    assert created["prusa-1"].connected_with == (
        "serial",
        {"port": "VIRTUAL2", "baudrate": 115200},
    )

    desired.clear()
    sync_printers_from_config(printer_factory=factory, trigger_factory=triggered.append)

    assert registry.ids() == ["default"]
    assert created["prusa-1"].disconnected is True


def test_registry_rejects_duplicates_and_invalid_ids():
    registry = PrinterRegistry()
    registry.register("default", object())
    with pytest.raises(ValueError):
        registry.register("default", object())
    with pytest.raises(ValueError):
        registry.register("not a slug", object())


def test_printer_storage_key():
    assert printer_storage_key(None) == "printer"
    assert printer_storage_key("default") == "printer"
    assert printer_storage_key("prusa-1") == "printer_prusa-1"


def test_default_config_has_no_additional_printers():
    config = Config()
    assert config.printers == {}
    assert config.feature.printOnAllPrinters is False


def test_recovery_files_are_per_printer():
    manager = object.__new__(FileManager)
    manager._recovery_file = "data/print_recovery_data.yaml"

    assert manager._recovery_file_for(None).endswith("print_recovery_data.yaml")
    assert manager._recovery_file_for("default").endswith("print_recovery_data.yaml")
    assert manager._recovery_file_for("prusa-1").endswith(
        "print_recovery_data.prusa-1.yaml"
    )


def test_analysis_pause_is_refcounted_across_printers():
    queue = MagicMock()
    coordinator = _AnalysisPauseCoordinator(queue)
    first, second = object(), object()

    coordinator.pause_for(first)
    coordinator.pause_for(second)
    queue.pause.assert_called_once()
    queue.resume.assert_not_called()

    coordinator.resume_for(first)
    queue.resume.assert_not_called()

    coordinator.resume_for(second)
    queue.resume.assert_called_once()


def test_non_default_printer_stamps_event_payloads(build_printer, events, file_manager):
    printer = build_printer(printer_id="prusa-1")
    events.clear()

    printer.set_job(make_job())

    selected = events.payloads(Events.FILE_SELECTED)
    assert len(selected) == 1
    assert selected[0]["printer_id"] == "prusa-1"
    assert printer.get_current_data()["printer_id"] == "prusa-1"


def test_default_printer_payloads_stay_unstamped(build_printer, events):
    printer = build_printer()
    events.clear()

    printer.set_job(make_job())

    selected = events.payloads(Events.FILE_SELECTED)
    assert len(selected) == 1
    assert "printer_id" not in selected[0]
    assert "printer_id" not in printer.get_current_data()


def test_non_default_printer_connection_events_are_stamped(build_printer, events):
    from octoprint.printer import FirmwareInformation

    printer = build_printer(printer_id="prusa-1")
    events.clear()

    printer.current_connection.firmware_info = FirmwareInformation(
        name="Fake", data={"version": "1.0"}
    )

    payloads = events.payloads(Events.FIRMWARE_DATA)
    assert len(payloads) == 1
    assert payloads[0] == {
        "name": "Fake",
        "data": {"version": "1.0"},
        "printer_id": "prusa-1",
    }


def test_non_default_printer_events_route_to_own_markings(build_printer, events):
    default = build_printer()
    prusa = build_printer(printer_id="prusa-1")
    events.clear()

    prusa._fire_event(Events.CONNECTED, {"connector": "serial"})
    payload = events.payloads(Events.CONNECTED)[0]
    assert payload["printer_id"] == "prusa-1"

    default_before = list(default.get_markings())
    prusa_before = list(prusa.get_markings())
    default._on_event_Connected(Events.CONNECTED, payload)
    prusa._on_event_Connected(Events.CONNECTED, payload)

    assert list(default.get_markings()) == default_before
    assert len(list(prusa.get_markings())) == len(prusa_before) + 1


def test_non_default_printer_disconnect_payload_is_stamped(build_printer, events):
    printer = build_printer(printer_id="prusa-1")
    printer.current_connection.force_state(ConnectedPrinterState.CLOSED)
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.CLOSED)

    disconnected = events.payloads(Events.DISCONNECTED)
    assert disconnected == [{"connector": "fake", "printer_id": "prusa-1"}]
    assert events.payloads(Events.PRINTER_STATE_CHANGED)[0]["printer_id"] == "prusa-1"


def test_machinecom_stamps_connector_events(monkeypatch):
    from _fakes.events import RecordingEventManager

    import octoprint.plugins.serial_connector.serial_comm as serial_comm

    recorded = RecordingEventManager()
    monkeypatch.setattr(serial_comm, "eventManager", lambda: recorded)

    class StubComm(serial_comm.MachineCom):
        def __del__(self):
            pass

    comm = object.__new__(StubComm)
    comm._printer_id = "prusa-1"
    comm._fire_event(
        Events.CONNECTED,
        {"connector": "serial", "port": "VIRTUAL2", "baudrate": 115200},
    )
    assert recorded.payloads(Events.CONNECTED) == [
        {
            "connector": "serial",
            "port": "VIRTUAL2",
            "baudrate": 115200,
            "printer_id": "prusa-1",
        }
    ]

    comm._printer_id = "default"
    comm._fire_event(Events.DISCONNECTED, {"connector": "serial"})
    assert recorded.payloads(Events.DISCONNECTED) == [{"connector": "serial"}]

    comm._fire_event(Events.Z_CHANGE)
    assert recorded.payloads(Events.Z_CHANGE) == [None]


def test_non_default_printer_records_recovery_with_id(build_printer, file_manager):
    printer = build_printer(printer_id="prusa-1")
    job = make_job(storage="printer_prusa-1", path="benchy.gcode")

    printer.on_printer_record_recovery_position(job, 99)

    file_manager.save_recovery_data.assert_called_once_with(
        "printer_prusa-1", "benchy.gcode", 99, printer_id="prusa-1"
    )


def test_non_default_printer_ignores_other_printers_chart_markings(
    build_printer,
):
    printer = build_printer(printer_id="prusa-1")
    before = list(printer.get_markings())

    printer._on_event_ChartMarked(
        Events.CHART_MARKED,
        {"type": "print", "label": "Start", "printer_id": "other"},
    )
    printer._on_event_ChartMarked(
        Events.CHART_MARKED, {"type": "print", "label": "Start"}
    )

    assert list(printer.get_markings()) == before

    printer._on_event_ChartMarked(
        Events.CHART_MARKED,
        {"type": "print", "label": "Start", "printer_id": "prusa-1"},
    )
    assert len(list(printer.get_markings())) == len(before) + 1


def test_assigned_profile_is_used_for_history(build_printer, profile_manager):
    profile_manager.get.return_value = {"id": "prusa-profile"}
    printer = build_printer(printer_id="prusa-1", printer_profile_id="prusa-profile")

    assert printer._history_profile_id() == "prusa-profile"
    profile_manager.get.assert_called_with("prusa-profile")


def test_connecting_non_default_printer_does_not_select_global_profile(
    build_printer, profile_manager, monkeypatch
):
    from _fakes.printer import FakeConnection

    from octoprint.printer.connection import ConnectedPrinter

    class ConnectableFake(FakeConnection):
        def __init__(self, owner=None, profile=None, **kwargs):
            super().__init__(owner, **kwargs)
            self.connector = "test-multi-connect"
            self._profile = profile

    monkeypatch.setattr(
        ConnectedPrinter,
        "find",
        classmethod(lambda cls, connector: ConnectableFake),
    )
    profiles = {
        "_default": {
            "id": "_default",
            "connection": {"connector": None, "parameters": {}},
        },
        "prusa-profile": {
            "id": "prusa-profile",
            "connection": {"connector": None, "parameters": {}},
        },
    }
    profile_manager.get.side_effect = lambda identifier: profiles.get(identifier)
    profile_manager.get_default.return_value = profiles["_default"]

    printer = build_printer(
        printer_id="prusa-1",
        printer_profile_id="prusa-profile",
        connect=False,
    )

    printer.connect(
        connector="test-multi-connect",
        parameters={"port": "FAKE"},
        profile="prusa-profile",
    )

    profile_manager.select.assert_not_called()
    profile_manager.deselect.assert_not_called()
    assert printer._active_profile_id == "prusa-profile"
    assert printer.current_connection._profile["id"] == "prusa-profile"

    printer._connection = None
    printer.connect(connector="test-multi-connect", parameters={"port": "FAKE"})
    profile_manager.select.assert_not_called()
    assert printer._active_profile_id == "prusa-profile"


def test_shared_coordinator_pauses_queue_until_last_printer_finishes(
    build_printer, analysis_queue
):
    coordinator = _AnalysisPauseCoordinator(analysis_queue)
    first = build_printer(printer_id="one", analysis_coordinator=coordinator)
    second = build_printer(printer_id="prusa-1", analysis_coordinator=coordinator)

    first.on_printer_state_changed(ConnectedPrinterState.PRINTING)
    second.on_printer_state_changed(ConnectedPrinterState.PRINTING)
    analysis_queue.pause.assert_called_once()
    analysis_queue.resume.assert_not_called()

    first.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)
    analysis_queue.resume.assert_not_called()

    second.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)
    analysis_queue.resume.assert_called_once()
