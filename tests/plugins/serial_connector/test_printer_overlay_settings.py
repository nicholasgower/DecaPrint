"""Per-printer serial settings overlay used by ConnectedSerialPrinter."""

from octoprint.plugins.serial_connector.connector import _PrinterOverlaySettings


class FakeBaseSettings:
    def __init__(self, values):
        self.values = values

    def get(self, path, merged=False, asdict=False):
        value = self.values
        for key in path:
            value = value[key]
        return value

    def get_int(self, path, min=None, max=None):
        value = int(self.get(path))
        if min is not None:
            value = max(min, value)
        if max is not None:
            value = min(max, value)
        return value

    def get_float(self, path, min=None, max=None):
        value = float(self.get(path))
        if min is not None:
            value = max(min, value)
        if max is not None:
            value = min(max, value)
        return value

    def get_boolean(self, path):
        return bool(self.get(path))


def make_settings():
    base = FakeBaseSettings(
        {
            "helloCommand": "M115",
            "sdLowerCase": True,
            "ackMax": 4,
            "timeout": {"connection": 2.0},
        }
    )
    overlay = {
        "helloCommand": "M115 B",
        "sdLowerCase": False,
        "ackMax": 99,
        "timeout": {"connection": 9.5},
    }
    return _PrinterOverlaySettings(base, overlay)


def test_overlay_wins_over_base():
    settings = make_settings()

    assert settings.get(["helloCommand"]) == "M115 B"
    assert settings.get_boolean(["sdLowerCase"]) is False
    assert settings.get_int(["ackMax"], max=10) == 10
    assert settings.get_float(["timeout", "connection"]) == 9.5


def test_missing_overlay_keys_fall_back_to_base():
    settings = _PrinterOverlaySettings(
        FakeBaseSettings({"helloCommand": "M115", "exclusive": True}),
        {"sdLowerCase": False},
    )

    assert settings.get(["helloCommand"]) == "M115"
    assert settings.get_boolean(["exclusive"]) is True
    assert settings.get_boolean(["sdLowerCase"]) is False


def test_overlay_merged_dict_get():
    settings = _PrinterOverlaySettings(
        FakeBaseSettings({"timeout": {"connection": 2.0, "sdStatus": 1.0}}),
        {"timeout": {"connection": 5.0}},
    )

    assert settings.get(["timeout"], merged=True) == {
        "connection": 5.0,
        "sdStatus": 1.0,
    }
    assert settings.get(["timeout"]) == {"connection": 5.0}


def test_unknown_attributes_delegate_to_base():
    base = FakeBaseSettings({})
    base.marker = "base-marker"
    settings = _PrinterOverlaySettings(base, {})

    assert settings.marker == "base-marker"
