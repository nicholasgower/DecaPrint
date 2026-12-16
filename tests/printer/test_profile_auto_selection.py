"""Automatic printer profile selection from a connector-reported identifier."""

import logging
from types import SimpleNamespace

import pytest
from _fakes.printer import FakeConnection

# importing the file manager first avoids a circular import between
# octoprint.printer and octoprint.filemanager.storage
import octoprint.filemanager  # noqa: F401
from octoprint.events import Events
from octoprint.printer import profile as profile_module
from octoprint.printer.connection import ConnectedPrinterState
from octoprint.printer.profile import (
    PrinterProfileManager,
    normalize_printer_identifier,
    profile_printer_identifier,
)
from octoprint.util import yaml

IDENTIFIER = "usb:1A86:7523:1420"


class FakeProfileSettings:
    def __init__(self, folder, data=None, fresh=True):
        self.folder = str(folder)
        self.data = data if data is not None else {}
        self.fresh = fresh
        self.set_calls = []
        self.save_calls = 0

    def getBaseFolder(self, name):
        assert name == "printerProfiles"
        return self.folder

    def checkBaseFolder(self, name):
        assert name == "printerProfiles"
        return self.fresh

    def get(self, path, default=None):
        parts = [path] if isinstance(path, str) else list(path)
        value = self.data
        for part in parts:
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def set(self, path, value):
        parts = [path] if isinstance(path, str) else list(path)
        self.set_calls.append((list(parts), value))
        target = self.data
        for part in parts[:-1]:
            child = target.get(part)
            if not isinstance(child, dict):
                child = {}
                target[part] = child
            target = child
        target[parts[-1]] = value

    def save(self):
        self.save_calls += 1


@pytest.fixture
def profile_env(tmp_path, monkeypatch):
    folder = tmp_path / "printerProfiles"
    folder.mkdir()
    fake = FakeProfileSettings(folder)
    monkeypatch.setattr(profile_module, "settings", lambda: fake)
    manager = PrinterProfileManager()
    return SimpleNamespace(manager=manager, folder=folder, settings=fake)


def _save_profile(manager, identifier, **attributes):
    profile = {"id": identifier, "name": identifier.title()}
    profile.update(attributes)
    return manager.save(profile)


class IdentifyingFakeConnection(FakeConnection):
    """Fake connector that can report identifiers before and after connecting."""

    connector = "test-profile-identity"

    def __init__(self, owner=None, **kwargs):
        self.profile = kwargs.get("profile")
        self.runtime_identifier = kwargs.get("runtime_identifier")
        super().__init__(owner, **kwargs)
        self.connector = "test-profile-identity"

    @classmethod
    def printer_identifier_from_parameters(cls, params):
        return params.get("identifier")

    @property
    def printer_identifier(self):
        return self.runtime_identifier

    def set_printer_profile(self, profile):
        super().set_printer_profile(profile)
        self.profile = profile


def test_identifier_normalization_and_profile_helper():
    assert normalize_printer_identifier("  Usb:1A86  ") == "usb:1a86"
    assert normalize_printer_identifier("") is None
    assert normalize_printer_identifier("   ") is None
    assert normalize_printer_identifier(None) is None
    assert normalize_printer_identifier(42) is None
    assert profile_printer_identifier({"printerIdentifier": " ID "}) == "id"
    assert profile_printer_identifier(None) is None
    assert profile_printer_identifier({"printerIdentifier": None}) is None


def test_default_profile_has_identity_fields(profile_env):
    profile = profile_env.manager.get_default()
    assert profile["printerIdentifier"] is None
    assert profile["autoSelect"] is True


def test_profile_identity_fields_roundtrip(profile_env):
    manager = profile_env.manager
    saved = _save_profile(
        manager,
        "printer-a",
        printerIdentifier=f"  {IDENTIFIER}  ",
        autoSelect=False,
    )
    assert saved["printerIdentifier"] == IDENTIFIER
    assert saved["autoSelect"] is False

    loaded = manager.get("printer-a")
    assert loaded["printerIdentifier"] == IDENTIFIER
    assert loaded["autoSelect"] is False


def test_profile_identity_invalid_values_are_normalized(profile_env):
    manager = profile_env.manager
    saved = _save_profile(
        manager,
        "invalid",
        printerIdentifier=123,
        autoSelect="false",
    )
    assert saved["printerIdentifier"] is None
    assert saved["autoSelect"] is False

    saved = _save_profile(
        manager,
        "empty",
        printerIdentifier="   ",
        autoSelect="yes",
    )
    assert saved["printerIdentifier"] is None
    assert saved["autoSelect"] is True


def test_legacy_profile_is_migrated_with_identity_defaults(profile_env):
    folder = profile_env.folder
    profile = {
        "id": "legacy",
        "name": "Legacy",
        "model": "Generic",
        "color": "default",
        "volume": {
            "width": 200,
            "depth": 200,
            "height": 200,
            "formFactor": "rectangular",
            "origin": "lowerleft",
        },
        "heatedBed": True,
        "extruder": {
            "count": 1,
            "offsets": [(0, 1)],
            "nozzleDiameter": 0.5,
        },
        "axes": {
            "x": {"speed": 6000, "inverted": False},
            "y": {"speed": 6000, "inverted": False},
            "z": {"speed": 200, "inverted": False},
            "e": {"speed": 300, "inverted": False},
        },
    }
    path = folder / "legacy.profile"
    with open(path, "w", encoding="utf-8") as f:
        yaml.save_to_file(profile, file=f, pretty=True)

    loaded = profile_env.manager.get("legacy")
    assert loaded["printerIdentifier"] is None
    assert loaded["autoSelect"] is True

    with open(path, encoding="utf-8") as f:
        migrated = yaml.load_from_file(file=f)
    assert migrated["printerIdentifier"] is None
    assert migrated["autoSelect"] is True


def test_find_for_printer_identifier_is_case_insensitive_and_skips_disabled(
    profile_env,
):
    manager = profile_env.manager
    _save_profile(manager, "alpha", printerIdentifier="usb:1a86:7523:1420")
    _save_profile(
        manager,
        "beta",
        printerIdentifier="usb:0403:6001",
        autoSelect=False,
    )

    assert manager.find_for_printer_identifier(" USB:1A86:7523:1420 ")["id"] == "alpha"
    assert manager.find_for_printer_identifier("usb:0403:6001") is None
    assert (
        manager.find_for_printer_identifier("usb:0403:6001", include_disabled=True)["id"]
        == "beta"
    )
    assert manager.find_for_printer_identifier("") is None
    assert manager.find_for_printer_identifier(None) is None
    assert manager.find_for_printer_identifier("usb:FFFF:FFFF") is None


def test_multiple_profiles_with_same_identifier_are_deterministic(profile_env):
    manager = profile_env.manager
    _save_profile(manager, "zeta", printerIdentifier=IDENTIFIER)
    _save_profile(manager, "beta", printerIdentifier=IDENTIFIER)
    assert manager.find_for_printer_identifier(IDENTIFIER)["id"] == "beta"


def test_connect_matching_identifier_selects_profile_before_connect(
    build_printer, profile_env, events
):
    manager = profile_env.manager
    _save_profile(manager, "printer-a", printerIdentifier=IDENTIFIER)
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    printer.connect(
        connector=IdentifyingFakeConnection.connector,
        parameters={"identifier": " USB:1A86:7523:1420 "},
        profile="_default",
    )

    assert manager.get_current()["id"] == "printer-a"
    assert printer.current_connection.profile["id"] == "printer-a"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == [
        {
            "status": "selected",
            "reason": "matched",
            "identifier": "USB:1A86:7523:1420",
            "profile": "printer-a",
            "matchedProfile": "printer-a",
            "connector": IdentifyingFakeConnection.connector,
        }
    ]


def test_connect_unknown_identifier_keeps_profile_and_explains_fallback(
    build_printer, profile_env, events, caplog
):
    manager = profile_env.manager
    _save_profile(manager, "printer-b")
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    with caplog.at_level(logging.INFO):
        printer.connect(
            connector=IdentifyingFakeConnection.connector,
            parameters={"identifier": "usb:DEAD:BEEF"},
            profile="printer-b",
        )

    assert manager.get_current()["id"] == "printer-b"
    assert printer.current_connection.profile["id"] == "printer-b"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == [
        {
            "status": "fallback",
            "reason": "unknown_identifier",
            "identifier": "usb:DEAD:BEEF",
            "profile": "printer-b",
            "matchedProfile": None,
            "connector": IdentifyingFakeConnection.connector,
        }
    ]
    assert "keeping profile printer-b" in caplog.text


def test_connect_unknown_identifier_keeps_default_profile(
    build_printer, profile_env, events
):
    manager = profile_env.manager
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    printer.connect(
        connector=IdentifyingFakeConnection.connector,
        parameters={"identifier": "usb:DEAD:BEEF"},
    )

    assert manager.get_current()["id"] == "_default"
    payload = events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION)[0]
    assert payload["status"] == "fallback"
    assert payload["profile"] == "_default"
    assert payload["matchedProfile"] is None


def test_disabled_auto_select_profile_is_skipped(
    build_printer, profile_env, events, caplog
):
    manager = profile_env.manager
    _save_profile(
        manager,
        "printer-a",
        printerIdentifier=IDENTIFIER,
        autoSelect=False,
    )
    _save_profile(manager, "printer-b")
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    with caplog.at_level(logging.INFO):
        printer.connect(
            connector=IdentifyingFakeConnection.connector,
            parameters={"identifier": IDENTIFIER},
            profile="printer-b",
        )

    assert manager.get_current()["id"] == "printer-b"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == [
        {
            "status": "fallback",
            "reason": "automatic_selection_disabled",
            "identifier": IDENTIFIER,
            "profile": "printer-b",
            "matchedProfile": "printer-a",
            "connector": IdentifyingFakeConnection.connector,
        }
    ]
    assert "automatic_selection_disabled" in caplog.text


def test_select_profile_ignores_empty_identifier(build_printer, profile_env, events):
    manager = profile_env.manager
    _save_profile(manager, "printer-a", printerIdentifier=IDENTIFIER)
    manager.select("_default")
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    assert printer._select_profile_for_printer_identifier("   ", connector="test") is None
    assert manager.get_current()["id"] == "_default"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == []


def test_active_print_blocks_automatic_profile_switch(
    build_printer, profile_env, events, caplog
):
    manager = profile_env.manager
    _save_profile(manager, "printer-a", printerIdentifier=IDENTIFIER)
    manager.select("_default")
    printer = build_printer(profile_manager=manager, connect=False)
    printer._state = ConnectedPrinterState.PRINTING
    events.clear()

    with caplog.at_level(logging.WARNING):
        result = printer._select_profile_for_printer_identifier(
            IDENTIFIER, connector="serial"
        )

    assert result is None
    assert manager.get_current()["id"] == "_default"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == [
        {
            "status": "blocked",
            "reason": "active_print",
            "identifier": IDENTIFIER,
            "profile": "_default",
            "matchedProfile": "printer-a",
            "connector": "serial",
        }
    ]
    assert "because a print is active" in caplog.text


def test_runtime_identifier_selects_profile_when_operational(
    build_printer, profile_env, events
):
    manager = profile_env.manager
    _save_profile(manager, "printer-a", printerIdentifier=IDENTIFIER)
    printer = build_printer(
        profile_manager=manager,
        state=ConnectedPrinterState.CONNECTING,
        connection_class=IdentifyingFakeConnection,
    )
    connection = printer.current_connection
    connection.runtime_identifier = IDENTIFIER
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)

    assert manager.get_current()["id"] == "printer-a"
    assert connection.profile["id"] == "printer-a"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == [
        {
            "status": "selected",
            "reason": "matched",
            "identifier": IDENTIFIER,
            "profile": "printer-a",
            "matchedProfile": "printer-a",
            "connector": IdentifyingFakeConnection.connector,
        }
    ]


def test_unknown_identifier_after_connect_keeps_profile(
    build_printer, profile_env, events
):
    manager = profile_env.manager
    _save_profile(manager, "printer-a")
    printer = build_printer(
        profile_manager=manager,
        state=ConnectedPrinterState.CONNECTING,
        connection_class=IdentifyingFakeConnection,
    )
    connection = printer.current_connection
    connection.runtime_identifier = "usb:DEAD:BEEF"
    manager.select("printer-a")
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)

    assert manager.get_current()["id"] == "printer-a"
    payload = events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION)[0]
    assert payload["status"] == "fallback"
    assert payload["reason"] == "unknown_identifier"
    assert payload["profile"] == "printer-a"


def test_invalid_connector_identifier_is_ignored(
    build_printer, profile_env, events, caplog
):
    manager = profile_env.manager
    _save_profile(manager, "printer-a", printerIdentifier=IDENTIFIER)
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    with caplog.at_level(logging.WARNING):
        printer.connect(
            connector=IdentifyingFakeConnection.connector,
            parameters={"identifier": 42},
        )

    assert manager.get_current()["id"] == "_default"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == []
    assert "Ignoring invalid printer identifier" in caplog.text


def test_connector_identifier_error_is_logged_and_ignored(
    build_printer, profile_env, events
):
    class BrokenIdentifierConnection(IdentifyingFakeConnection):
        connector = "test-broken-profile-identifier"

        @classmethod
        def printer_identifier_from_parameters(cls, params):
            raise RuntimeError("broken connector")

    manager = profile_env.manager
    printer = build_printer(profile_manager=manager, connect=False)
    events.clear()

    printer.connect(connector=BrokenIdentifierConnection.connector)

    assert manager.get_current()["id"] == "_default"
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == []


def test_runtime_identifier_error_is_logged_and_ignored(
    build_printer, profile_env, events
):
    class BrokenRuntimeConnection(IdentifyingFakeConnection):
        connector = None

        @property
        def printer_identifier(self):
            raise RuntimeError("broken property")

    manager = profile_env.manager
    printer = build_printer(
        profile_manager=manager,
        state=ConnectedPrinterState.CONNECTING,
        connection_class=BrokenRuntimeConnection,
    )
    events.clear()

    printer.on_printer_state_changed(ConnectedPrinterState.OPERATIONAL)

    assert manager.get_current() is None
    assert events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION) == []


def test_connector_errors_when_updating_profile_are_logged(
    build_printer, profile_env, events
):
    class FailingUpdateConnection(FakeConnection):
        connector = None

        def set_printer_profile(self, profile):
            raise RuntimeError("cannot update profile")

    manager = profile_env.manager
    _save_profile(manager, "printer-a", printerIdentifier=IDENTIFIER)
    manager.select("_default")
    printer = build_printer(profile_manager=manager, connect=False)
    printer._connection = FailingUpdateConnection(printer)
    events.clear()

    result = printer._select_profile_for_printer_identifier(IDENTIFIER, connector="test")

    assert result == "printer-a"
    assert manager.get_current()["id"] == "printer-a"
    assert (
        events.payloads(Events.PRINTER_PROFILE_AUTO_SELECTION)[0]["status"] == "selected"
    )
