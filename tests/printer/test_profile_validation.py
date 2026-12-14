import copy

import pytest
from _fakes.events import RecordingEventManager

# importing the file manager first avoids a circular import between
# octoprint.printer and octoprint.filemanager.storage
import octoprint.filemanager  # noqa: F401
from octoprint.printer import profile as profile_module
from octoprint.printer.profile import (
    BedFormFactor,
    BedOrigin,
    CouldNotOverwriteError,
    InvalidProfileError,
    PrinterProfileManager,
)
from octoprint.util import yaml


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

    def write_text(self, identifier, content):
        path = self.path / f"{identifier}.profile"
        path.write_text(content, encoding="utf-8")
        return path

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


def _set_path(profile, path, value):
    target = profile
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value


def test_default_box_for_volume_lowerleft_and_center():
    assert PrinterProfileManager._default_box_for_volume(
        {
            "origin": BedOrigin.LOWERLEFT,
            "width": 200.0,
            "depth": 100.0,
            "height": 150.0,
        }
    ) == {
        "x_min": 0.0,
        "x_max": 200.0,
        "y_min": 0.0,
        "y_max": 100.0,
        "z_min": 0.0,
        "z_max": 150.0,
    }
    assert PrinterProfileManager._default_box_for_volume(
        {
            "origin": BedOrigin.CENTER,
            "width": 200.0,
            "depth": 100.0,
            "height": 150.0,
        }
    ) == {
        "x_min": -100.0,
        "x_max": 100.0,
        "y_min": -50.0,
        "y_max": 50.0,
        "z_min": 0.0,
        "z_max": 150.0,
    }


def test_save_partial_profile_fills_defaults_and_sanitizes_id(profile_folder):
    manager = PrinterProfileManager()
    profile = {
        "name": "My Printer!",
        "bogus": True,
        "volume": {"width": 220, "unknown": True},
    }

    saved = manager.save(profile)

    assert saved["id"] == "My_Printer"
    assert saved["name"] == "My Printer!"
    assert "bogus" not in saved
    assert saved["volume"]["width"] == 220.0
    assert saved["volume"]["depth"] == 200.0
    assert "unknown" not in saved["volume"]
    assert saved["connection"] == {
        "connector": None,
        "parameters": {"port": None, "baudrate": None},
    }
    assert saved["temperature"] == {
        "profiles": [],
        "offsets": {"tool0": None, "bed": None, "chamber": None},
    }
    assert manager.exists("My_Printer")


def test_save_without_id_or_name_raises_invalid_profile_error(profile_folder):
    manager = PrinterProfileManager()
    with pytest.raises(InvalidProfileError, match="id or name"):
        manager.save({"model": "No Identifier"})


@pytest.mark.parametrize("identifier", ["bad/name", "bad\\name"])
def test_save_identifier_with_path_separator_is_rejected(profile_folder, identifier):
    manager = PrinterProfileManager()
    profile = _profile(identifier, "Bad")
    with pytest.raises(ValueError, match="must not contain"):
        manager.save(profile)


def test_save_refuses_overwrite_and_allows_update(profile_folder):
    manager = PrinterProfileManager()
    manager.save(_profile("added", "Added"))

    modified = _profile("added", "Changed")
    with pytest.raises(CouldNotOverwriteError):
        manager.save(modified)
    assert manager.get("added")["name"] == "Added"

    saved = manager.save(modified, allow_overwrite=True)
    assert saved["name"] == "Changed"
    assert manager.get("added")["name"] == "Changed"


def test_save_reselects_current_profile(profile_folder):
    manager = PrinterProfileManager()
    manager.save(_profile("active", "Active"))
    assert manager.select("active") is True

    manager.save(_profile("active", "Updated"), allow_overwrite=True)

    current = manager.get_current()
    assert current is not None
    assert current["id"] == "active"
    assert current["name"] == "Updated"


def test_save_make_default_updates_default_profile(profile_folder):
    manager = PrinterProfileManager()
    saved = manager.save(_profile("custom", "Custom"), make_default=True)

    assert saved["id"] == "custom"
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "custom"
    assert profile_folder.settings.set_calls[-1] == (
        ["printerProfiles", "default"],
        "custom",
    )
    assert manager.get_default()["id"] == "custom"


def test_save_and_remove_trigger_events(profile_folder, monkeypatch):
    import octoprint.events as events_module
    from octoprint.events import Events

    recording = RecordingEventManager()
    monkeypatch.setattr(events_module, "eventManager", lambda: recording)
    manager = PrinterProfileManager()

    profile = _profile("evented", "Evented")
    manager.save(profile, trigger_event=True)
    assert recording.fired == [(Events.PRINTER_PROFILE_ADDED, {"identifier": "evented"})]

    profile["name"] = "Evented Updated"
    manager.save(profile, allow_overwrite=True, trigger_event=True)
    assert recording.fired[-1] == (
        Events.PRINTER_PROFILE_MODIFIED,
        {"identifier": "evented"},
    )

    assert manager.remove("evented", trigger_event=True) is True
    assert recording.fired[-1] == (
        Events.PRINTER_PROFILE_DELETED,
        {"identifier": "evented"},
    )


def test_select_and_remove_rules(profile_folder):
    manager = PrinterProfileManager()

    assert manager.select("missing") is False
    current = manager.get_current()
    assert current is not None
    assert current["id"] == "_default"

    manager.save(_profile("other", "Other"))
    assert manager.select("other") is True
    assert manager.get_current()["id"] == "other"
    assert manager.remove("other") is False

    manager.deselect()
    assert manager.get_current() is None
    assert manager.get_current_or_default()["id"] == "_default"
    assert manager.remove("other") is True
    assert manager.get("other") is None
    assert manager.remove("other") is False
    assert manager.remove("_default") is False

    broken = _profile("broken")
    del broken["axes"]
    profile_folder.write_profile("broken", broken)
    assert manager.select("broken") is False
    assert manager.get_current()["id"] == "_default"


def test_set_default_validates_identifier(profile_folder):
    manager = PrinterProfileManager()
    manager.save(_profile("p1", "Profile One"))
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"

    manager.set_default("missing")
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "_default"

    manager.set_default("p1")
    assert profile_folder.settings.get(["printerProfiles", "default"]) == "p1"
    assert manager.get_default()["id"] == "p1"

    manager.set_default(None)
    assert profile_folder.settings.get(["printerProfiles", "default"]) is None
    assert manager.get_default() == PrinterProfileManager.default


def test_get_default_falls_back_to_builtin_default(profile_folder):
    manager = PrinterProfileManager()
    fake = profile_folder.settings

    fake.set(["printerProfiles", "default"], "missing")
    assert manager.get_default() == PrinterProfileManager.default

    broken = _profile("broken")
    del broken["axes"]
    profile_folder.write_profile("broken", broken)
    fake.set(["printerProfiles", "default"], "broken")
    assert manager.get_default() == PrinterProfileManager.default


def test_load_from_path_missing_and_directory_returns_none(profile_folder):
    manager = PrinterProfileManager()
    missing = profile_folder.path / "missing.profile"
    assert manager._load_from_path(str(missing)) is None

    directory = profile_folder.path / "directory.profile"
    directory.mkdir()
    assert manager._load_from_path(str(directory)) is None
    assert manager.get("directory") is None


@pytest.mark.parametrize("content", ["", "just a string\n", "- first\n- second\n"])
def test_load_from_path_rejects_non_dict_yaml(profile_folder, content):
    manager = PrinterProfileManager()
    path = profile_folder.write_text("broken", content)

    with pytest.raises(InvalidProfileError):
        manager._load_from_path(str(path))
    assert manager.get("broken") is None


def test_load_handles_malformed_yaml_and_keeps_valid_profiles(profile_folder, caplog):
    manager = PrinterProfileManager()
    profile_folder.write_profile("good", _profile("good", "Good"))
    broken_path = profile_folder.write_text("broken", "foo: [unclosed\n")

    with caplog.at_level("WARNING"):
        with pytest.raises(InvalidProfileError):
            manager._load_from_path(str(broken_path))
        assert manager.get("broken") is None
        profiles = manager.get_all()

    assert set(profiles) == {"_default", "good"}
    assert profiles["good"]["name"] == "Good"
    assert manager.get("good")["name"] == "Good"
    assert "broken" in caplog.text


def test_load_from_path_rejects_profile_missing_required_keys(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("incomplete")
    del profile["axes"]
    path = profile_folder.write_profile("incomplete", profile)

    with pytest.raises(InvalidProfileError):
        manager._load_from_path(str(path))
    assert manager.get("incomplete") is None


def test_get_all_skips_invalid_hidden_directories_and_non_profiles(profile_folder):
    manager = PrinterProfileManager()
    good = _profile("good", "Good")
    profile_folder.write_profile("good", good)

    invalid = _profile("invalid")
    del invalid["axes"]
    profile_folder.write_profile("invalid", invalid)
    profile_folder.write_text("scalar", "not a profile\n")
    profile_folder.write_profile(".hidden", _profile(".hidden", "Hidden"))
    profile_folder.write_text("notes", "remember the milk\n")
    (profile_folder.path / "directory.profile").mkdir()

    profiles = manager.get_all()
    assert set(profiles) == {"_default", "good"}
    assert profiles["good"]["id"] == "good"
    assert manager.get("invalid") is None
    assert manager.get("scalar") is None


@pytest.mark.parametrize(
    "path",
    [
        ("extruder", "count"),
        ("axes", "x", "speed"),
        ("axes", "y", "speed"),
        ("axes", "z", "speed"),
        ("axes", "e", "speed"),
    ],
)
def test_save_rejects_invalid_integer_fields(profile_folder, path):
    manager = PrinterProfileManager()
    profile = _profile("bad-int")
    _set_path(profile, path, "not-an-int")
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


@pytest.mark.parametrize(
    "path",
    [
        ("volume", "width"),
        ("volume", "depth"),
        ("volume", "height"),
        ("extruder", "nozzleDiameter"),
    ],
)
def test_save_rejects_invalid_float_fields(profile_folder, path):
    manager = PrinterProfileManager()
    profile = _profile("bad-float")
    _set_path(profile, path, "not-a-float")
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


@pytest.mark.parametrize(
    "path",
    [
        ("axes", "x", "inverted"),
        ("axes", "y", "inverted"),
        ("axes", "z", "inverted"),
        ("axes", "e", "inverted"),
        ("extruder", "sharedNozzle"),
        ("heatedBed",),
        ("heatedChamber",),
    ],
)
def test_save_rejects_unhashable_boolean_fields(profile_folder, path):
    manager = PrinterProfileManager()
    profile = _profile("bad-bool")
    _set_path(profile, path, ["yes"])
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


def test_save_converts_boolean_like_values(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("bools")
    profile["axes"]["x"]["inverted"] = "yes"
    profile["axes"]["y"]["inverted"] = "no"
    profile["axes"]["z"]["inverted"] = 1
    profile["axes"]["e"]["inverted"] = 0
    profile["extruder"]["sharedNozzle"] = "true"
    profile["heatedBed"] = "false"
    profile["heatedChamber"] = "1"

    saved = manager.save(profile)

    assert saved["axes"]["x"]["inverted"] is True
    assert saved["axes"]["y"]["inverted"] is False
    assert saved["axes"]["z"]["inverted"] is True
    assert saved["axes"]["e"]["inverted"] is False
    assert saved["extruder"]["sharedNozzle"] is True
    assert saved["heatedBed"] is False
    assert saved["heatedChamber"] is True


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("volume", "width"), 0),
        (("volume", "width"), -5),
        (("volume", "depth"), 0),
        (("volume", "height"), 10000),
        (("volume", "height"), 99999),
    ],
)
def test_save_rejects_out_of_range_volume_dimensions(profile_folder, path, value):
    manager = PrinterProfileManager()
    profile = _profile("bad-volume")
    _set_path(profile, path, value)
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


@pytest.mark.parametrize("count", [0, -1, 100])
def test_save_rejects_out_of_range_extruder_count(profile_folder, count):
    manager = PrinterProfileManager()
    profile = _profile("bad-count")
    profile["extruder"]["count"] = count
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


def test_save_accepts_boundary_volume_and_extruder_values(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("boundaries")
    profile["volume"]["width"] = 1
    profile["volume"]["depth"] = 9999
    profile["volume"]["height"] = 100
    profile["extruder"]["count"] = 99

    saved = manager.save(profile)
    assert saved["volume"]["width"] == 1.0
    assert saved["volume"]["depth"] == 9999.0
    assert saved["extruder"]["count"] == 99


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("volume", "formFactor"), "hexagonal"),
        (("volume", "origin"), "upperleft"),
    ],
)
def test_save_rejects_invalid_form_factor_and_origin(profile_folder, path, value):
    manager = PrinterProfileManager()
    profile = _profile("bad-bed")
    _set_path(profile, path, value)
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


def test_save_normalizes_circular_volume(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("circular")
    profile["volume"]["width"] = 300
    profile["volume"]["depth"] = 200
    profile["volume"]["formFactor"] = BedFormFactor.CIRCULAR
    profile["volume"]["origin"] = BedOrigin.LOWERLEFT

    saved = manager.save(profile)

    assert saved["volume"]["formFactor"] == BedFormFactor.CIRCULAR
    assert saved["volume"]["origin"] == BedOrigin.CENTER
    assert saved["volume"]["width"] == 300.0
    assert saved["volume"]["depth"] == 300.0
    assert saved["volume"]["custom_box"] is False


def test_save_fills_clamps_and_keeps_custom_box(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("custom-box")
    profile["volume"]["custom_box"] = {
        "x_min": -10,
        "x_max": "250",
        "y_min": None,
        "y_max": 150,
        "z_min": -5,
        "z_max": 300,
    }

    saved = manager.save(profile)

    assert saved["volume"]["custom_box"] == {
        "x_min": -10.0,
        "x_max": 250.0,
        "y_min": 0.0,
        "y_max": 200.0,
        "z_min": -5.0,
        "z_max": 300.0,
    }


def test_save_removes_custom_box_matching_default(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("default-box")
    profile["volume"]["custom_box"] = {
        "x_min": 0,
        "y_min": 0,
        "z_min": 0,
        "x_max": 200,
        "y_max": 200,
        "z_max": 200,
    }

    saved = manager.save(profile)
    assert saved["volume"]["custom_box"] is False


def test_save_uses_centered_default_box_for_circular_custom_box(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("circular-box")
    profile["volume"]["width"] = 300
    profile["volume"]["depth"] = 100
    profile["volume"]["formFactor"] = BedFormFactor.CIRCULAR
    profile["volume"]["origin"] = BedOrigin.LOWERLEFT
    profile["volume"]["custom_box"] = {"x_min": -200, "x_max": 200}

    saved = manager.save(profile)

    assert saved["volume"]["custom_box"] == {
        "x_min": -200.0,
        "x_max": 200.0,
        "y_min": -150.0,
        "y_max": 150.0,
        "z_min": 0.0,
        "z_max": 200.0,
    }


@pytest.mark.parametrize("custom_box", [{}, True, False])
def test_save_normalizes_custom_box_edge_shapes(profile_folder, custom_box):
    manager = PrinterProfileManager()
    profile = _profile("box-edge")
    profile["volume"]["custom_box"] = custom_box

    saved = manager.save(profile)

    assert saved["volume"]["custom_box"] is False


@pytest.mark.parametrize("custom_box", [{}, True, False])
def test_load_normalizes_custom_box_edge_shapes(profile_folder, custom_box):
    manager = PrinterProfileManager()
    profile = _profile("box-edge")
    profile["volume"]["custom_box"] = custom_box
    profile_folder.write_profile("box-edge", profile)

    loaded = manager.get("box-edge")

    assert loaded is not None
    assert loaded["volume"]["custom_box"] is False


@pytest.mark.parametrize("value", ["not-a-number", []])
def test_save_rejects_invalid_custom_box_value(profile_folder, value):
    manager = PrinterProfileManager()
    profile = _profile("bad-box")
    profile["volume"]["custom_box"] = {"x_min": value}
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


@pytest.mark.parametrize(
    "offsets",
    [
        [(0, 0, 0)],
        [[0]],
        [[0, "not-a-float"]],
        [[0, None]],
        [5],
        [None],
        [{"x": 0, "y": 0}],
        [0, 0],
        "garbage",
        5,
        None,
    ],
)
def test_save_rejects_invalid_extruder_offsets(profile_folder, offsets):
    manager = PrinterProfileManager()
    profile = _profile("bad-offsets")
    profile["extruder"]["offsets"] = offsets
    with pytest.raises(InvalidProfileError):
        manager.save(profile)


def test_save_converts_extruder_offsets_to_floats(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("offsets")
    profile["extruder"]["offsets"] = [(0, 0), ("10.5", "-20.0")]

    saved = manager.save(profile)

    assert saved["extruder"]["offsets"] == [(0.0, 0.0), (10.5, -20.0)]


def test_save_normalizes_temperature_settings(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("temp-normalized")
    profile["temperature"] = {
        "profiles": [
            None,
            {"name": "", "extruder": 210},
            {"name": "   "},
            {"name": "  PLA  ", "extruder": "210", "bed": None, "chamber": ""},
            {"name": "ABS", "extruder": "hot", "bed": 100},
            {"name": "PETG", "extruder": 240, "bed": 80, "chamber": 40},
        ],
        "offsets": {
            "tool0": "2.5",
            "bed": 3.0,
            "chamber": -4,
            "tool1": 5,
            1: 9,
            "TOOL0": 1,
        },
    }

    saved = manager.save(profile)

    assert saved["temperature"]["profiles"] == [
        {"name": "PLA", "extruder": 210, "bed": 0, "chamber": 0},
        {"name": "ABS", "extruder": 0, "bed": 100, "chamber": 0},
        {"name": "PETG", "extruder": 240, "bed": 80, "chamber": 40},
    ]
    assert saved["temperature"]["offsets"] == {
        "tool0": 2.5,
        "bed": 3,
        "chamber": -4,
    }


def test_save_normalizes_temperature_block_with_bad_containers(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("temp-containers")
    profile["temperature"] = {
        "profiles": "not-a-list",
        "offsets": {"tool0": None, "bed": "", "chamber": "bad", "tool2": 5},
    }

    saved = manager.save(profile)

    assert saved["temperature"] == {
        "profiles": [],
        "offsets": {"tool0": None, "bed": None, "chamber": None},
    }


@pytest.mark.parametrize("temperature", ["garbage", [], None, 42])
def test_save_replaces_non_dict_temperature_block(profile_folder, temperature):
    manager = PrinterProfileManager()
    profile = _profile("temp-block")
    profile["temperature"] = temperature

    saved = manager.save(profile)

    assert saved["temperature"] == {
        "profiles": [],
        "offsets": {"tool0": None, "bed": None, "chamber": None},
    }


def test_save_normalizes_connection_strings(profile_folder):
    manager = PrinterProfileManager()
    profile = _profile("conn-strings")
    profile["connection"] = {
        "connector": "  serial  ",
        "parameters": {"port": "  usb:1A86:7523  ", "baudrate": "115200"},
    }

    saved = manager.save(profile)

    assert saved["connection"] == {
        "connector": "serial",
        "parameters": {"port": "usb:1A86:7523", "baudrate": 115200},
    }


@pytest.mark.parametrize("connection", ["garbage", [], None, 42])
def test_save_replaces_non_dict_connection_block(profile_folder, connection):
    manager = PrinterProfileManager()
    profile = _profile("conn-block")
    profile["connection"] = connection

    saved = manager.save(profile)

    assert saved["connection"] == {
        "connector": None,
        "parameters": {"port": None, "baudrate": None},
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (" serial ", "serial"),
        ("   ", None),
        (123, None),
        (None, None),
    ],
)
def test_save_normalizes_connector(profile_folder, raw, expected):
    manager = PrinterProfileManager()
    profile = _profile("connector")
    profile["connection"]["connector"] = raw
    saved = manager.save(profile)
    assert saved["connection"]["connector"] == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  usb:1  ", "usb:1"),
        ("   ", None),
        (42, None),
        (None, None),
    ],
)
def test_save_normalizes_connection_port(profile_folder, raw, expected):
    manager = PrinterProfileManager()
    profile = _profile("port")
    profile["connection"]["parameters"]["port"] = raw
    saved = manager.save(profile)
    assert saved["connection"]["parameters"]["port"] == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("not-a-number", None),
        (0, None),
        (-1, None),
        (115200, 115200),
        ("115200", 115200),
        (" 250000 ", 250000),
    ],
)
def test_save_normalizes_baudrate(profile_folder, raw, expected):
    manager = PrinterProfileManager()
    profile = _profile("baudrate")
    profile["connection"]["parameters"]["baudrate"] = raw
    saved = manager.save(profile)
    assert saved["connection"]["parameters"]["baudrate"] == expected
