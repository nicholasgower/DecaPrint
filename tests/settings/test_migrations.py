"""Tests for the config.yaml migrations performed by :class:`Settings`.

Each test writes an old ``config.yaml`` into a temporary basedir, lets
:class:`~octoprint.settings.Settings` migrate it on load, and then inspects both
the in-memory config and the persisted file.
"""

from unittest import mock

import pytest
import yaml

import octoprint.plugin
import octoprint.settings
from octoprint import init_settings_plugin_config_migration_and_cleanup
from octoprint.schema.config import DEFAULT_TERMINAL_FILTERS

OLD_TEMPERATURE_FILTER = (
    r"(Send: (N\d+\s+)?M105)|"
    r"(Recv:\s+(ok\s+([PBN]\d+\s+)*)?([BCLPR]|T\d*):-?\d+)"
)


class SettingsLoader:
    """Write a config.yaml into one basedir and load it as Settings."""

    def __init__(self, basedir):
        self.basedir = basedir

    def write(self, config):
        self.basedir.mkdir(exist_ok=True)
        path = self.basedir / "config.yaml"
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return path

    def __call__(self, config=None):
        if config is not None:
            self.write(config)
        return octoprint.settings.Settings(basedir=str(self.basedir))


@pytest.fixture
def settings_factory(tmp_path):
    return SettingsLoader(tmp_path / "basedir")


def test_reverse_proxy_config_migrated(settings_factory):
    settings = settings_factory({"server": {"baseUrl": "/octoprint", "scheme": "https"}})

    reverse_proxy = settings.config["server"]["reverseProxy"]
    assert reverse_proxy["prefixFallback"] == "/octoprint"
    assert reverse_proxy["schemeFallback"] == "https"
    assert "baseUrl" not in settings.config["server"]
    assert "scheme" not in settings.config["server"]


def test_printer_parameters_migrated_to_default_profile(settings_factory):
    settings = settings_factory(
        {
            "printerParameters": {
                "movementSpeed": {"x": 3000, "y": 2000},
                "numExtruders": 2,
                "extruderOffsets": [{"x": 1, "y": 2}, {"x": 3}],
                "bedDimensions": {"x": 220, "y": 210, "circular": False},
                "unknownKey": 5,
            }
        }
    )

    profile = settings.config["printerProfiles"]["defaultProfile"]
    assert profile["axes"]["x"]["speed"] == 3000
    assert profile["axes"]["y"]["speed"] == 2000
    assert profile["extruder"]["count"] == 2
    assert profile["extruder"]["offsets"] == [[1, 2]]
    assert profile["volume"]["formFactor"] == "rectangular"
    assert profile["volume"]["width"] == 220
    assert profile["volume"]["depth"] == 210

    # migrated keys are gone, unrelated ones survive
    assert settings.config["printerParameters"] == {"unknownKey": 5}


@pytest.mark.xfail(
    strict=True,
    reason="the guard checks 'invertAxes' but the migration reads 'invertedAxes', "
    "so invertedAxes alone is never migrated",
)
def test_printer_parameters_inverted_axes_migrated(settings_factory):
    settings = settings_factory({"printerParameters": {"invertedAxes": {"x": True}}})

    profile = settings.config["printerProfiles"]["defaultProfile"]
    assert profile["axes"]["x"]["inverted"] is True


def test_gcode_scripts_migrated_to_files(settings_factory):
    settings = settings_factory(
        {
            "scripts": {
                "gcode": {
                    "beforePrintStart": "G28\n{disable_steppers}",
                    "afterPrintDone": "M84",
                }
            }
        }
    )

    assert settings.config == {}
    script_folder = settings_factory.basedir / "scripts" / "gcode"
    assert (script_folder / "beforePrintStart").read_text(encoding="utf-8") == (
        "G28\nM84"
    )
    assert (script_folder / "afterPrintDone").read_text(encoding="utf-8") == "M84"


def test_serial_features_migrated_both_ways(settings_factory):
    settings = settings_factory(
        {
            "feature": {
                "waitForStartOnConnect": True,
                "alwaysSendChecksum": True,
                "autoUppercaseBlacklist": ["X"],
            },
            "serial": {
                "waitForStartOnConnect": False,
                "autoUppercaseBlacklist": ["M117"],
            },
        }
    )

    # feature flags move to the serial tree, an existing serial value wins
    assert settings.config["serial"]["alwaysSendChecksum"] is True
    assert settings.config["serial"]["waitForStartOnConnect"] is False
    assert "waitForStartOnConnect" not in settings.config["feature"]
    # serial flag moves to the feature tree, the existing feature value wins
    assert "autoUppercaseBlacklist" not in settings.config["serial"]
    # the old blacklist spelling ends up in the new feature blocklist
    assert settings.config["feature"]["autoUppercaseBlocklist"] == ["X"]


@pytest.mark.parametrize(
    "value, expected",
    [
        (True, "always"),
        (False, "detect"),
        ("never", "never"),
        ("always", "always"),
    ],
)
def test_resend_without_ok_migrated(settings_factory, value, expected):
    settings = settings_factory({"serial": {"supportResendsWithoutOk": value}})

    assert settings.config["serial"]["supportResendsWithoutOk"] == expected


@pytest.mark.parametrize(
    "block_m0m1, blocked, expected",
    [
        (True, ["M400"], ["M0", "M1", "M400"]),
        (False, ["M0", "M1", "M400"], ["M400"]),
    ],
)
def test_blocked_commands_migrated(settings_factory, block_m0m1, blocked, expected):
    settings = settings_factory(
        {"serial": {"blockM0M1": block_m0m1, "blockedCommands": blocked}}
    )

    assert settings.config["serial"]["blockedCommands"] == expected
    assert "blockM0M1" not in settings.config["serial"]


@pytest.mark.xfail(
    strict=True,
    reason="_migrate_blocked_commands iterates blockedCommands, which raises "
    "TypeError when the stored value is null",
)
def test_blocked_commands_with_null_list_does_not_crash(settings_factory):
    settings = settings_factory({"serial": {"blockM0M1": True, "blockedCommands": None}})

    assert settings.config["serial"]["blockedCommands"] == ["M0", "M1"]


@pytest.mark.parametrize(
    "trusted_downstream, expected_proxies, localhost_still_trusted",
    [
        (["10.0.0.1", "127.0.0.1"], ["10.0.0.1"], True),
        (["10.0.0.1"], ["10.0.0.1"], False),
        ([], None, False),
    ],
)
def test_trusted_proxies_migrated(
    settings_factory, trusted_downstream, expected_proxies, localhost_still_trusted
):
    settings = settings_factory(
        {
            "server": {
                "reverseProxy": {
                    "trustedDownstream": trusted_downstream,
                    "trustedUpstream": ["192.168.1.1"],
                }
            }
        }
    )

    reverse_proxy = settings.config["server"]["reverseProxy"]
    assert reverse_proxy.get("trustedProxies") == expected_proxies
    assert "trustedDownstream" not in reverse_proxy
    assert "trustedUpstream" not in reverse_proxy
    if localhost_still_trusted:
        assert "trustLocalhostProxies" not in reverse_proxy
    else:
        assert reverse_proxy["trustLocalhostProxies"] is False


def test_allowlist_and_blocklist_renamed(settings_factory):
    settings = settings_factory(
        {
            "feature": {"autoUppercaseBlacklist": ["M117"]},
            "server": {"pluginBlacklist": ["bad"]},
        }
    )

    assert settings.config["feature"]["autoUppercaseBlocklist"] == ["M117"]
    assert settings.config["server"]["pluginBlocklist"] == ["bad"]
    assert "autoUppercaseBlacklist" not in settings.config["feature"]
    assert "pluginBlacklist" not in settings.config["server"]


@pytest.mark.parametrize(
    "config",
    [
        {"serial": {"notifySuppressedCommands": "never"}},
        {"plugins": {"serial_connector": {"notifySuppressedCommands": "never"}}},
    ],
)
def test_notify_suppressed_commands_migrated(settings_factory, config):
    settings = settings_factory(config)

    assert settings.config["feature"]["notifySuppressedCommands"] == "never"


def test_gcodeviewer_disabled_migrated(settings_factory):
    settings = settings_factory({"gcodeViewer": {"enabled": False}})

    assert settings.config["plugins"]["_disabled"] == ["gcodeviewer"]
    assert "enabled" not in settings.config["gcodeViewer"]


def test_terminal_filters_migrated(settings_factory):
    settings = settings_factory(
        {
            "terminalFilters": [
                {
                    "name": "Suppress temperature messages",
                    "regex": OLD_TEMPERATURE_FILTER,
                },
                {"name": "Custom", "regex": "foo.*bar"},
            ]
        }
    )

    filters = settings.config["terminalFilters"]
    new_defaults = {f.name: f.regex for f in DEFAULT_TERMINAL_FILTERS}
    assert filters[0]["regex"] == new_defaults["Suppress temperature messages"]
    assert filters[1]["regex"] == "foo.*bar"


def test_custom_controls_slider_flag_removed(settings_factory):
    settings = settings_factory(
        {
            "controls": [
                {
                    "name": "container",
                    "children": [
                        {
                            "name": "control",
                            "input": [
                                {"name": "with-slider", "slider": False, "default": 1},
                                {"name": "with-slider-true", "slider": True},
                            ],
                        }
                    ],
                }
            ]
        }
    )

    inputs = settings.config["controls"][0]["children"][0]["input"]
    assert inputs[0] == {"name": "with-slider", "default": 1}
    assert inputs[1] == {"name": "with-slider-true", "slider": True}


def test_core_system_commands_migrated(settings_factory):
    settings = settings_factory(
        {
            "system": {
                "actions": [
                    {"action": "restart", "command": "service octoprint restart"},
                    {"action": "reboot", "command": "reboot"},
                    {"action": "shutdown", "command": "poweroff"},
                    {"action": "custom", "command": "echo hi"},
                ]
            }
        }
    )

    commands = settings.config["server"]["commands"]
    assert commands["serverRestartCommand"] == "service octoprint restart"
    assert commands["systemRestartCommand"] == "reboot"
    assert commands["systemShutdownCommand"] == "poweroff"
    assert settings.config["system"]["actions"] == [
        {"action": "custom", "command": "echo hi"}
    ]
    assert (settings_factory.basedir / "config.system_command_migration.yaml").is_file()


def test_unknown_keys_are_preserved(settings_factory):
    settings = settings_factory(
        {
            "server": {"unknownServerKey": 1},
            "customSection": {"foo": "bar", "list": [1, 2, 3]},
        }
    )

    assert settings.config["server"]["unknownServerKey"] == 1
    assert settings.config["customSection"] == {"foo": "bar", "list": [1, 2, 3]}


@pytest.mark.parametrize(
    "value, expected",
    [
        ({}, "detect"),
        (None, "detect"),
        ([], "detect"),
        ("text", "always"),
    ],
)
def test_resend_without_ok_invalid_values_are_coerced(settings_factory, value, expected):
    settings = settings_factory({"serial": {"supportResendsWithoutOk": value}})

    assert settings.config["serial"]["supportResendsWithoutOk"] == expected


def test_invalid_yaml_raises_invalid_yaml(settings_factory):
    settings_factory.basedir.mkdir()
    (settings_factory.basedir / "config.yaml").write_text(
        ": invalid\n\t- yaml\n", encoding="utf-8"
    )

    with pytest.raises(octoprint.settings.InvalidYaml):
        settings_factory()


@pytest.mark.xfail(
    strict=True,
    reason="_migrate_string_temperature_profile_values calls int(None), which raises "
    "TypeError and prevents Settings from loading",
)
def test_temperature_profile_with_null_values_does_not_crash(settings_factory):
    settings = settings_factory(
        {"temperature": {"profiles": [{"name": "PLA", "extruder": None, "bed": 60}]}}
    )

    assert settings.get(["temperature", "profiles"])[0]["bed"] == 60


class DummySettingsPlugin(octoprint.plugin.SettingsPlugin):
    def __init__(self, settings):
        self._identifier = "dummy"
        self._settings = octoprint.plugin.PluginSettings(
            settings, "dummy", defaults={"value": 1}
        )
        self.migrations = []
        self.initialized = False

    def get_settings_defaults(self):
        return {"value": 1}

    def get_settings_version(self):
        return 3

    def on_settings_migrate(self, target, current):
        self.migrations.append((target, current))
        self._settings.set(["value"], 3)

    def on_settings_initialized(self):
        self.initialized = True


@pytest.mark.parametrize(
    "stored, expected_current",
    [
        (None, None),
        (1, 1),
        (3, None),
        ("not-an-int", None),
    ],
)
def test_plugin_settings_migration(settings_factory, stored, expected_current):
    plugin_config = {"value": 1}
    if stored is not None:
        plugin_config["_config_version"] = stored
    settings = settings_factory({"plugins": {"dummy": plugin_config}})

    plugin = DummySettingsPlugin(settings)
    plugin_manager = mock.MagicMock()
    plugin_manager.get_implementations.return_value = [plugin]

    init_settings_plugin_config_migration_and_cleanup(plugin_manager)

    if stored == 3:
        assert plugin.migrations == []
        assert plugin._settings.get(["value"]) == 1
    else:
        assert plugin.migrations == [(3, expected_current)]
        assert settings.get(["plugins", "dummy", "value"]) == 3
        assert plugin._settings.get(["value"]) == 3

    assert plugin.initialized is True
    assert settings.get(["plugins", "dummy", "_config_version"]) == 3

    reloaded = settings_factory()
    assert reloaded.get(["plugins", "dummy", "_config_version"]) == 3
