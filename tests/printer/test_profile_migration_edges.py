import copy

import pytest

# importing the file manager first avoids a circular import between
# octoprint.printer and octoprint.filemanager.storage
import octoprint.filemanager  # noqa: F401
from octoprint.printer import profile as profile_module
from octoprint.printer.profile import (
    BedFormFactor,
    BedOrigin,
    PrinterProfileManager,
)
from octoprint.util import yaml

DEFAULT_CONNECTION = {
    "connector": None,
    "parameters": {"port": None, "baudrate": None},
}
DEFAULT_TEMPERATURE = {
    "profiles": [],
    "offsets": {"tool0": None, "bed": None, "chamber": None},
}
DEFAULT_SCRIPTS = {"gcode": {"afterPrinterConnected": None}}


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


class ProfileFolder:
    def __init__(self, path, settings):
        self.path = path
        self.settings = settings

    def write_profile(self, identifier, profile):
        path = self.path / f"{identifier}.profile"
        with open(path, "w", encoding="utf-8") as f:
            yaml.save_to_file(profile, file=f, pretty=True)
        return path


@pytest.fixture
def profile_folder(tmp_path, monkeypatch):
    folder = tmp_path / "printerProfiles"
    folder.mkdir()
    fake = FakeProfileSettings(folder)
    monkeypatch.setattr(profile_module, "settings", lambda: fake)
    return ProfileFolder(folder, fake)


def _profile(identifier="test", name="Test"):
    profile = copy.deepcopy(PrinterProfileManager.default)
    profile["id"] = identifier
    profile["name"] = name
    return profile


def _historical_profile(identifier="historical", name="Historical"):
    return {
        "id": identifier,
        "name": name,
        "model": "Old Printer",
        "color": "blue",
        "volume": {
            "width": 200,
            "depth": 150,
            "height": 180,
            "formFactor": BedFormFactor.RECTANGULAR,
        },
        "heatedBed": True,
        "extruder": {
            "count": 1,
            "offsets": [(0, 0)],
            "nozzleDiameter": 0.4,
        },
        "axes": {
            "x": {"speed": 6000, "inverted": False},
            "y": {"speed": 6000, "inverted": False},
            "z": {"speed": 200, "inverted": False},
            "e": {"speed": 300, "inverted": False},
        },
    }


def test_load_migrates_historical_profile_shape(profile_folder, monkeypatch):
    manager = PrinterProfileManager()
    path = profile_folder.write_profile(
        "historical", _historical_profile("historical", "Historical")
    )

    loaded = manager.get("historical")

    assert loaded is not None
    assert loaded["id"] == "historical"
    assert loaded["volume"]["width"] == 200.0
    assert loaded["volume"]["depth"] == 150.0
    assert loaded["volume"]["height"] == 180.0
    assert loaded["volume"]["origin"] == BedOrigin.LOWERLEFT
    assert loaded["volume"]["custom_box"] is False
    assert loaded["heatedChamber"] is False
    assert loaded["extruder"]["sharedNozzle"] is False
    assert loaded["extruder"]["defaultExtrusionLength"] == 5
    assert loaded["extruder"]["offsets"] == [(0.0, 0.0)]
    assert loaded["connection"] == DEFAULT_CONNECTION
    assert loaded["temperature"] == DEFAULT_TEMPERATURE
    assert loaded["scripts"] == DEFAULT_SCRIPTS

    raw = yaml.load_from_file(path=str(path))
    assert raw["volume"]["origin"] == BedOrigin.LOWERLEFT
    assert raw["volume"]["custom_box"] is False
    assert raw["heatedChamber"] is False
    assert raw["extruder"]["sharedNozzle"] is False
    assert raw["extruder"]["defaultExtrusionLength"] == 5
    assert raw["extruder"]["offsets"] == [[0.0, 0.0]]
    assert raw["connection"] == DEFAULT_CONNECTION
    assert raw["temperature"] == DEFAULT_TEMPERATURE
    assert raw["scripts"] == DEFAULT_SCRIPTS

    save_calls = []
    original_save = manager._save_to_path

    def spy_save(*args, **kwargs):
        save_calls.append(args)
        return original_save(*args, **kwargs)

    monkeypatch.setattr(manager, "_save_to_path", spy_save)
    assert manager.get("historical") == loaded
    assert save_calls == []


def test_load_migrates_circular_volume_origin(profile_folder):
    manager = PrinterProfileManager()
    profile = _historical_profile("circular", "Circular")
    profile["volume"]["width"] = 300
    profile["volume"]["depth"] = 200
    profile["volume"]["formFactor"] = BedFormFactor.CIRCULAR
    path = profile_folder.write_profile("circular", profile)

    loaded = manager.get("circular")

    assert loaded is not None
    assert loaded["volume"]["origin"] == BedOrigin.CENTER
    assert loaded["volume"]["formFactor"] == BedFormFactor.CIRCULAR
    assert loaded["volume"]["width"] == 300.0
    assert loaded["volume"]["depth"] == 300.0
    assert loaded["volume"]["custom_box"] is False

    raw = yaml.load_from_file(path=str(path))
    assert raw["volume"]["origin"] == BedOrigin.CENTER
    assert raw["volume"]["width"] == 300.0
    assert raw["volume"]["depth"] == 300.0


def test_load_migrates_shared_nozzle_profile(profile_folder):
    manager = PrinterProfileManager()
    profile = _historical_profile("shared", "Shared Nozzle")
    profile["extruder"]["sharedNozzle"] = True
    profile["extruder"]["offsets"] = [(0, 0), (20, 10)]
    path = profile_folder.write_profile("shared", profile)

    loaded = manager.get("shared")

    assert loaded is not None
    assert loaded["extruder"]["sharedNozzle"] is True
    assert loaded["extruder"]["offsets"] == [(0.0, 0.0)]
    assert loaded["extruder"]["defaultExtrusionLength"] == 5

    raw = yaml.load_from_file(path=str(path))
    assert raw["extruder"]["sharedNozzle"] is True
    assert raw["extruder"]["offsets"] == [[0.0, 0.0]]


def test_load_does_not_rewrite_shared_nozzle_profile_with_zero_offsets(
    profile_folder, monkeypatch
):
    manager = PrinterProfileManager()
    profile = _profile("shared-stable", "Shared Stable")
    profile["extruder"]["sharedNozzle"] = True
    profile["extruder"]["offsets"] = [(0.0, 0.0)]
    profile_folder.write_profile("shared-stable", profile)

    save_calls = []
    original_save = manager._save_to_path

    def spy_save(*args, **kwargs):
        save_calls.append(args)
        return original_save(*args, **kwargs)

    monkeypatch.setattr(manager, "_save_to_path", spy_save)
    first = manager.get("shared-stable")
    second = manager.get("shared-stable")

    assert first is not None
    assert first["extruder"]["sharedNozzle"] is True
    assert first["extruder"]["offsets"] == [(0.0, 0.0)]
    assert second == first
    assert save_calls == []


@pytest.mark.parametrize(
    ("connection", "temperature", "expected_connection", "expected_temperature"),
    [
        (
            None,
            None,
            DEFAULT_CONNECTION,
            DEFAULT_TEMPERATURE,
        ),
        (
            "garbage",
            "garbage",
            DEFAULT_CONNECTION,
            DEFAULT_TEMPERATURE,
        ),
        (
            {"parameters": "bad"},
            {"offsets": "bad"},
            DEFAULT_CONNECTION,
            DEFAULT_TEMPERATURE,
        ),
        (
            {"connector": "serial"},
            {"profiles": [{"name": "PLA"}], "offsets": {"tool0": 2}},
            {"connector": "serial", "parameters": {"port": None, "baudrate": None}},
            {
                "profiles": [{"name": "PLA", "extruder": 0, "bed": 0, "chamber": 0}],
                "offsets": {"tool0": 2, "bed": None, "chamber": None},
            },
        ),
    ],
)
def test_load_migrates_connection_and_temperature_blocks(
    profile_folder,
    connection,
    temperature,
    expected_connection,
    expected_temperature,
):
    manager = PrinterProfileManager()
    profile = _profile("malformed", "Malformed Legacy")
    profile["connection"] = connection
    profile["temperature"] = temperature
    path = profile_folder.write_profile("malformed", profile)

    loaded = manager.get("malformed")

    assert loaded is not None
    assert loaded["connection"] == expected_connection
    assert loaded["temperature"] == expected_temperature

    raw = yaml.load_from_file(path=str(path))
    assert raw["connection"] == expected_connection
    assert raw["temperature"] == expected_temperature


@pytest.mark.parametrize(
    ("scripts", "expected"),
    [
        (None, DEFAULT_SCRIPTS),
        ("garbage", DEFAULT_SCRIPTS),
        ({"gcode": "bad"}, DEFAULT_SCRIPTS),
        (
            {"gcode": {"afterPrinterConnected": "M117 profile\n"}},
            {"gcode": {"afterPrinterConnected": "M117 profile\n"}},
        ),
        (
            {"afterPrinterConnected": "M117 flat\n"},
            {"gcode": {"afterPrinterConnected": "M117 flat\n"}},
        ),
    ],
)
def test_load_migrates_scripts_block(profile_folder, scripts, expected):
    manager = PrinterProfileManager()
    profile = _profile("scripted", "Scripted")
    profile["scripts"] = scripts
    path = profile_folder.write_profile("scripted", profile)

    loaded = manager.get("scripted")

    assert loaded is not None
    assert loaded["scripts"] == expected
    raw = yaml.load_from_file(path=str(path))
    assert raw["scripts"] == expected


@pytest.mark.parametrize("field", ["volume", "extruder"])
@pytest.mark.parametrize("value", [None, [], "garbage", 42])
def test_load_skips_profile_with_non_dict_block(profile_folder, field, value, caplog):
    manager = PrinterProfileManager()
    profile_folder.write_profile("good", _profile("good", "Good"))
    malformed = _profile("malformed", "Malformed")
    malformed[field] = value
    path = profile_folder.write_profile("malformed", malformed)

    with caplog.at_level("WARNING"):
        assert manager.get("malformed") is None
        profiles = manager.get_all()

    assert set(profiles) == {"_default", "good"}
    assert profiles["good"]["name"] == "Good"
    assert yaml.load_from_file(path=str(path))[field] == value
    assert "Profile malformed is invalid, skipping" in caplog.text


def test_save_migrates_shared_nozzle_offsets(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("shared-save", "Shared Save")
    profile["extruder"]["sharedNozzle"] = True
    profile["extruder"]["offsets"] = [(0, 0), (20, 10)]

    saved = manager.save(profile)

    assert saved["extruder"]["sharedNozzle"] is True
    assert saved["extruder"]["offsets"] == [(0.0, 0.0)]


def test_old_default_profile_from_settings_is_migrated(profile_folder):
    legacy_default = {
        "name": "Migrated Printer",
        "model": "Old Model",
        "volume": {
            "width": 250,
            "depth": 210,
            "height": 190,
            "formFactor": BedFormFactor.RECTANGULAR,
        },
        "heatedBed": False,
    }
    profile_folder.settings.data["printerProfiles"] = {"defaultProfile": legacy_default}

    manager = PrinterProfileManager()

    migrated = manager.get("_default")
    assert migrated is not None
    assert migrated["id"] == "_default"
    assert migrated["name"] == "Migrated Printer"
    assert migrated["model"] == "Old Model"
    assert migrated["volume"]["width"] == 250.0
    assert migrated["volume"]["depth"] == 210.0
    assert migrated["volume"]["height"] == 190.0
    assert migrated["volume"]["origin"] == BedOrigin.LOWERLEFT
    assert migrated["volume"]["custom_box"] is False
    assert migrated["heatedBed"] is False
    assert migrated["heatedChamber"] is False
    assert migrated["connection"] == DEFAULT_CONNECTION
    assert migrated["temperature"] == DEFAULT_TEMPERATURE
    assert migrated["scripts"] == DEFAULT_SCRIPTS

    assert profile_folder.settings.get(["printerProfiles", "defaultProfile"]) is None
    assert (
        ["printerProfiles", "defaultProfile"],
        None,
    ) in profile_folder.settings.set_calls
    assert profile_folder.settings.save_calls >= 1
    assert (profile_folder.path / "_default.profile").is_file()


def test_old_default_profile_migration_selects_migrated_profile_as_default(
    profile_folder,
):
    legacy_default = {"name": "Migrated Printer", "model": "Old Model"}
    profile_folder.settings.data["printerProfiles"] = {"defaultProfile": legacy_default}

    manager = PrinterProfileManager()

    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"
    assert (
        ["printerProfiles", "default"],
        "_default",
    ) in profile_folder.settings.set_calls
    default_profile = manager.get_default()
    assert default_profile["id"] == "_default"
    assert default_profile["name"] == "Migrated Printer"
    assert default_profile["model"] == "Old Model"


def test_old_default_profile_migration_keeps_configured_default(profile_folder):
    custom = _profile("custom", "Custom")
    profile_folder.write_profile("custom", custom)
    profile_folder.settings.data["printerProfiles"] = {
        "default": "custom",
        "defaultProfile": {"name": "Migrated Printer"},
    }

    manager = PrinterProfileManager()

    assert profile_folder.settings.get(["printerProfiles", "default"]) == "custom"
    assert not any(
        path == ["printerProfiles", "default"]
        for path, _ in profile_folder.settings.set_calls
    )
    assert manager.get_default()["id"] == "custom"
    assert manager.get_default()["name"] == "Custom"
    migrated = manager.get("_default")
    assert migrated is not None
    assert migrated["name"] == "Migrated Printer"


def test_old_default_profile_migration_replaces_missing_configured_default(
    profile_folder,
):
    profile_folder.settings.data["printerProfiles"] = {
        "default": "missing",
        "defaultProfile": {"name": "Migrated Printer"},
    }

    manager = PrinterProfileManager()

    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"
    assert manager.get_default()["name"] == "Migrated Printer"


def test_old_default_migration_is_skipped_when_default_profile_exists(profile_folder):
    existing = _profile("_default", "Existing")
    existing["volume"]["width"] = 123
    path = profile_folder.write_profile("_default", existing)
    before = path.read_bytes()

    legacy_default = {"name": "Should Not Overwrite"}
    profile_folder.settings.data["printerProfiles"] = {"defaultProfile": legacy_default}

    manager = PrinterProfileManager()

    loaded = manager.get("_default")
    assert loaded is not None
    assert loaded["name"] == "Existing"
    assert loaded["volume"]["width"] == 123.0
    assert (
        profile_folder.settings.get(["printerProfiles", "defaultProfile"])
        is legacy_default
    )
    assert "id" not in legacy_default
    assert profile_folder.settings.set_calls == []
    assert path.read_bytes() == before


def test_old_default_migration_refuses_non_dict_setting(profile_folder, caplog):
    profile_folder.settings.data["printerProfiles"] = {"defaultProfile": "not-a-profile"}

    with caplog.at_level("WARNING"):
        manager = PrinterProfileManager()

    assert (
        profile_folder.settings.get(["printerProfiles", "defaultProfile"])
        == "not-a-profile"
    )
    assert (
        ["printerProfiles", "defaultProfile"],
        None,
    ) not in profile_folder.settings.set_calls
    default_profile = manager.get("_default")
    assert default_profile is not None
    assert default_profile["name"] == "Default"
    assert "refusing to migrate" in caplog.text


def test_verify_default_keeps_existing_selected_default(profile_folder):
    selected = _profile("selected", "Selected")
    profile_folder.write_profile("selected", selected)
    profile_folder.settings.data["printerProfiles"] = {"default": "selected"}

    manager = PrinterProfileManager()

    assert manager.get_default()["id"] == "selected"
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "selected"
    assert not manager.exists("_default")
    assert profile_folder.settings.set_calls == []


def test_verify_resets_missing_selected_default_to_default_profile(profile_folder):
    existing = _profile("_default", "Existing Default")
    profile_folder.write_profile("_default", existing)
    profile_folder.settings.data["printerProfiles"] = {"default": "missing"}

    manager = PrinterProfileManager()

    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"
    assert (
        ["printerProfiles", "default"],
        "_default",
    ) in profile_folder.settings.set_calls
    assert profile_folder.settings.save_calls >= 1
    assert manager.get_default()["name"] == "Existing Default"


def test_verify_creates_default_when_missing_and_not_fresh(profile_folder):
    profile_folder.settings.fresh = False

    manager = PrinterProfileManager()

    assert manager.exists("_default")
    assert manager.get_default()["id"] == "_default"
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"


def test_verify_creates_default_when_selected_and_default_missing(profile_folder):
    profile_folder.settings.fresh = False
    profile_folder.settings.data["printerProfiles"] = {"default": "missing"}

    manager = PrinterProfileManager()

    assert manager.exists("_default")
    assert manager.get_default()["id"] == "_default"
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"


def test_verify_resets_invalid_selected_default(profile_folder, caplog):
    broken = _profile("broken", "Broken")
    del broken["axes"]
    profile_folder.write_profile("broken", broken)
    profile_folder.settings.data["printerProfiles"] = {"default": "broken"}

    with caplog.at_level("WARNING"):
        manager = PrinterProfileManager()

    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"
    assert manager.exists("_default")
    assert manager.get("_default")["name"] == "Default"
    assert manager.get("broken") is None
    assert "is invalid, resetting to default values" in caplog.text


def test_verify_replaces_invalid_default_profile(profile_folder):
    broken_default = _profile("_default", "Broken Default")
    del broken_default["axes"]
    profile_folder.write_profile("_default", broken_default)
    profile_folder.settings.data["printerProfiles"] = {"default": "missing"}

    manager = PrinterProfileManager()

    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"
    repaired = manager.get("_default")
    assert repaired is not None
    assert repaired["name"] == "Default"


def test_migration_save_failure_does_not_prevent_loading(
    profile_folder, monkeypatch, caplog
):
    manager = PrinterProfileManager()
    path = profile_folder.write_profile("legacy", _historical_profile("legacy", "Legacy"))
    original = path.read_text(encoding="utf-8")

    def fail_save(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(manager, "_save_to_path", fail_save)
    with caplog.at_level("ERROR"):
        loaded = manager.get("legacy")

    assert loaded is not None
    assert loaded["connection"] == DEFAULT_CONNECTION
    assert loaded["temperature"] == DEFAULT_TEMPERATURE
    assert loaded["volume"]["origin"] == BedOrigin.LOWERLEFT
    assert loaded["heatedChamber"] is False
    assert loaded["extruder"]["sharedNozzle"] is False
    assert path.read_text(encoding="utf-8") == original
    assert "ran into exception" in caplog.text
