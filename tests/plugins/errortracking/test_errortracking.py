"""Tests for the bundled Error Tracking plugin.

The plugin must remain completely inert unless the user opted in, and the
``before_send`` callback decides which exceptions reach Sentry.  All outbound
state is represented by a fake ``sentry_sdk`` module.
"""

import sys

import pytest
import requests
import serial

import octoprint.plugin
import octoprint.plugins.errortracking as errortracking


@pytest.fixture(autouse=True)
def upstream_octoprint(monkeypatch):
    # The inherited behaviour tests describe OctoPrint, not DecaPrint.
    monkeypatch.setattr(octoprint, "__decaprint__", False, raising=False)


class FakeSentryScope:
    def __init__(self):
        self.user = None


class FakeSentryModule:
    def __init__(self):
        self.init_calls = []
        self.scope = FakeSentryScope()

    def init(self, *args, **kwargs):
        self.init_calls.append((args, kwargs))

    def get_global_scope(self):
        return self.scope


class NestedSettings:
    """Minimal stand-in for the global Settings manager used at startup."""

    def __init__(self, data=None):
        self.data = data or {}
        self.saved = 0
        self.set_calls = []

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def getBoolean(self, path, defaults=None):
        return bool(self.get(path, defaults))

    def set(self, path, value, defaults=None):
        self.set_calls.append((list(path), value))
        if not path:
            self.data = value
            return
        current = self.data
        for key in path[:-1]:
            current = current.setdefault(key, {})
        current[path[-1]] = value

    def save(self):
        self.saved += 1


class PluginSettings:
    """Stand-in for PluginSettings."""

    def __init__(self, data=None):
        self.data = {
            "enabled": False,
            "enabled_unreleased": False,
            "unique_id": "abc",
            "url_server": "https://sentry.invalid/1",
            "url_coreui": "https://sentry.invalid/2",
        }
        self.data.update(data or {})
        self.cleaned = 0

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def get_boolean(self, path, default=False):
        return bool(self.get(path, default))

    def get_all_data(self):
        return dict(self.data)

    def set(self, path, value):
        if not path:
            self.data.update(value)
            return
        current = self.data
        for key in path[:-1]:
            current = current.setdefault(key, {})
        current[path[-1]] = value

    def clean_all_data(self):
        self.cleaned += 1


class FakePluginInfo:
    def __init__(self, bundled):
        self.bundled = bundled


class FakePluginManager:
    def __init__(self, infos=None):
        self.infos = infos or {}

    def get_plugin_info(self, plugin):
        return self.infos.get(plugin)


@pytest.fixture
def sentry(monkeypatch):
    module = FakeSentryModule()
    monkeypatch.setitem(sys.modules, "sentry_sdk", module)
    monkeypatch.setattr(errortracking, "_enabled", False)
    return module


@pytest.fixture
def enabled_core_settings():
    return NestedSettings(
        {
            "plugins": {
                "errortracking": {
                    "enabled": True,
                    "enabled_unreleased": True,
                    "unique_id": "unique-1",
                    "url_server": "https://sentry.invalid/server",
                }
            }
        }
    )


@pytest.fixture
def plugin_manager(monkeypatch):
    manager = FakePluginManager()
    monkeypatch.setattr(octoprint.plugin, "plugin_manager", lambda: manager)
    return manager


@pytest.fixture
def init_callback(monkeypatch, sentry, enabled_core_settings, plugin_manager):
    monkeypatch.setattr("octoprint.settings.settings", lambda: enabled_core_settings)
    errortracking._enable_errortracking()

    assert len(sentry.init_calls) == 1
    _, kwargs = sentry.init_calls[0]
    return kwargs["before_send"]


# ~~ opt-in gate


def test_is_enabled_requires_both_flags(monkeypatch):
    monkeypatch.setattr(errortracking, "is_released_octoprint_version", lambda: False)
    assert errortracking._is_enabled(False, True) is False
    assert errortracking._is_enabled(True, False) is False
    assert errortracking._is_enabled(True, True) is True


def test_is_enabled_none_on_unreleased_versions(monkeypatch):
    monkeypatch.setattr(errortracking, "is_released_octoprint_version", lambda: False)
    assert errortracking._is_enabled(True, False) is False

    monkeypatch.setattr(errortracking, "is_released_octoprint_version", lambda: True)
    assert errortracking._is_enabled(True, False) is True


def test_disabled_plugin_does_not_initialise_sentry(monkeypatch, sentry):
    settings = NestedSettings(
        {
            "plugins": {
                "errortracking": {
                    "enabled": False,
                    "enabled_unreleased": True,
                    "unique_id": "abc",
                }
            }
        }
    )
    monkeypatch.setattr("octoprint.settings.settings", lambda: settings)

    errortracking._enable_errortracking()

    assert sentry.init_calls == []
    assert errortracking._enabled is False


def test_unreleased_optin_without_unreleased_flag_is_inert(monkeypatch, sentry):
    monkeypatch.setattr(errortracking, "is_released_octoprint_version", lambda: False)
    settings = NestedSettings(
        {
            "plugins": {
                "errortracking": {
                    "enabled": True,
                    "enabled_unreleased": False,
                    "unique_id": "abc",
                }
            }
        }
    )
    monkeypatch.setattr("octoprint.settings.settings", lambda: settings)

    errortracking._enable_errortracking()

    assert sentry.init_calls == []


def test_enabled_plugin_initialises_sentry(monkeypatch, sentry, enabled_core_settings):
    monkeypatch.setattr("octoprint.settings.settings", lambda: enabled_core_settings)

    errortracking._enable_errortracking()

    assert len(sentry.init_calls) == 1
    args, kwargs = sentry.init_calls[0]
    assert args == ("https://sentry.invalid/server",)
    assert kwargs["release"]
    assert callable(kwargs["before_send"])
    assert sentry.scope.user == {"id": "unique-1"}
    assert errortracking._enabled is True


def test_initialisation_is_idempotent(monkeypatch, sentry, enabled_core_settings):
    monkeypatch.setattr("octoprint.settings.settings", lambda: enabled_core_settings)

    errortracking._enable_errortracking()
    errortracking._enable_errortracking()

    assert len(sentry.init_calls) == 1


def test_unique_id_is_created_and_persisted_when_missing(monkeypatch, sentry):
    settings = NestedSettings(
        {
            "plugins": {
                "errortracking": {
                    "enabled": False,
                    "enabled_unreleased": True,
                    "unique_id": None,
                }
            }
        }
    )
    monkeypatch.setattr("octoprint.settings.settings", lambda: settings)

    errortracking._enable_errortracking()

    assert settings.saved == 1
    assert settings.set_calls[0][0] == ["plugins", "errortracking", "unique_id"]
    assert settings.set_calls[0][1]


def test_existing_unique_id_is_not_rewritten(monkeypatch, sentry, enabled_core_settings):
    monkeypatch.setattr("octoprint.settings.settings", lambda: enabled_core_settings)

    errortracking._enable_errortracking()

    assert enabled_core_settings.set_calls == []
    assert enabled_core_settings.saved == 0


# ~~ before_send filtering


def _event(logger="octoprint.util", plugin=None, callback=None):
    return {
        "logger": logger,
        "extra": {"plugin": plugin, "callback": callback},
    }


def test_before_send_drops_events_without_exception(init_callback):
    assert init_callback(_event(), {}) is None


def test_before_send_drops_keyboard_interrupt(init_callback):
    hint = {"exc_info": (KeyboardInterrupt, KeyboardInterrupt(), None)}
    assert init_callback(_event(), hint) is None


def test_before_send_drops_serial_exceptions_from_comm(init_callback):
    exc = serial.SerialException("gone")
    hint = {"exc_info": (type(exc), exc, None)}

    assert init_callback(_event(logger="octoprint.util.comm"), hint) is None
    # the same exception outside the comm logger is not ignored by the matcher
    assert init_callback(_event(logger="octoprint.other"), hint) is not None


def test_before_send_drops_request_exceptions(init_callback):
    exc = requests.ConnectionError("offline")
    hint = {"exc_info": (type(exc), exc, None)}

    assert init_callback(_event(), hint) is None


def test_before_send_drops_enospc_io_errors(init_callback):
    exc = OSError(28, "No space left on device")
    hint = {"exc_info": (type(exc), exc, None)}

    assert init_callback(_event(), hint) is None


def test_before_send_drops_handled_errors_from_foreign_loggers(init_callback):
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}

    assert init_callback(_event(logger="third.party"), hint) is None


def test_before_send_keeps_handled_errors_from_octoprint(init_callback):
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}
    event = _event(logger="octoprint.util")

    assert init_callback(event, hint) is event


def test_before_send_filters_loggers_of_non_bundled_plugins(
    plugin_manager, init_callback
):
    plugin_manager.infos["thirdparty"] = FakePluginInfo(bundled=False)
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}

    assert init_callback(_event(logger="octoprint.plugins.thirdparty"), hint) is None


def test_before_send_keeps_loggers_of_bundled_plugins(plugin_manager, init_callback):
    plugin_manager.infos["bundled"] = FakePluginInfo(bundled=True)
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}
    event = _event(logger="octoprint.plugins.bundled")

    assert init_callback(event, hint) is event


def test_before_send_filters_extra_plugin_of_non_bundled_plugin(
    plugin_manager, init_callback
):
    plugin_manager.infos["thirdparty"] = FakePluginInfo(bundled=False)
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}

    assert init_callback(_event(plugin="thirdparty"), hint) is None


def test_before_send_keeps_unhandled_exceptions(init_callback):
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}
    event = _event(logger="third.party")
    event["exception"] = {"values": [{"mechanism": {"handled": False}}]}

    assert init_callback(event, hint) is event


def test_before_send_returns_event_for_handled_exception(init_callback):
    exc = ValueError("boom")
    hint = {"exc_info": (type(exc), exc, None)}
    event = _event(logger="octoprint.util")
    event["exception"] = {"values": [{"mechanism": {"handled": True}}]}

    assert init_callback(event, hint) is event


# ~~ plugin settings contracts


def test_settings_defaults():
    plugin = errortracking.ErrorTrackingPlugin()
    defaults = plugin.get_settings_defaults()

    assert defaults["enabled"] is False
    assert defaults["enabled_unreleased"] is False
    assert defaults["unique_id"] is None
    assert defaults["url_server"].startswith("https://")


def test_template_vars():
    plugin = errortracking.ErrorTrackingPlugin()
    plugin._settings = PluginSettings(
        {"enabled": True, "enabled_unreleased": True, "unique_id": "abc"}
    )

    assert plugin.get_template_vars() == {
        "enabled": True,
        "unique_id": "abc",
        "url_coreui": "https://sentry.invalid/2",
    }


def test_restricted_paths():
    plugin = errortracking.ErrorTrackingPlugin()
    restricted = plugin.get_settings_restricted_paths()

    assert ["unique_id"] in restricted[
        __import__(
            "octoprint.access.permissions", fromlist=["Permissions"]
        ).Permissions.SETTINGS
    ]
    never = restricted["never"]
    assert ["enabled_unreleased"] in never
    assert ["url_server"] in never
    assert ["url_coreui"] in never


def test_assets_and_templates():
    plugin = errortracking.ErrorTrackingPlugin()
    assert plugin.get_assets()["js"] == ["js/sentry.min.js", "js/errortracking.js"]
    assert {config["type"] for config in plugin.get_template_configs()} == {
        "settings",
        "generic",
    }


def test_settings_save_reenables_tracking_on_transition(monkeypatch):
    plugin = errortracking.ErrorTrackingPlugin()
    plugin._settings = PluginSettings(
        {"enabled": False, "enabled_unreleased": True, "unique_id": "abc"}
    )
    calls = []
    monkeypatch.setattr(errortracking, "_enable_errortracking", lambda: calls.append(1))

    plugin.on_settings_save({"enabled": True})

    assert calls == [1]


def test_settings_save_does_not_reenable_without_transition(monkeypatch):
    plugin = errortracking.ErrorTrackingPlugin()
    plugin._settings = PluginSettings(
        {"enabled": True, "enabled_unreleased": True, "unique_id": "abc"}
    )
    calls = []
    monkeypatch.setattr(errortracking, "_enable_errortracking", lambda: calls.append(1))

    plugin.on_settings_save({"enabled": True})

    assert calls == []


def test_plugin_enable_hook_calls_initialiser(monkeypatch):
    calls = []
    monkeypatch.setattr(errortracking, "_enable_errortracking", lambda: calls.append(1))

    errortracking.__plugin_enable__()

    assert calls == [1]


# ~~ DecaPrint gate


def test_decaprint_rejects_plugin(monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)

    assert errortracking.__plugin_check__() is False


def test_decaprint_never_initialises_sentry(monkeypatch, sentry, enabled_core_settings):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)
    monkeypatch.setattr("octoprint.settings.settings", lambda: enabled_core_settings)

    errortracking._enable_errortracking()

    assert sentry.init_calls == []
    assert errortracking._enabled is False
    assert enabled_core_settings.set_calls == []
    assert enabled_core_settings.saved == 0


def test_decaprint_ignores_enable_flags(monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)

    assert errortracking._is_enabled(True, True) is False


def test_decaprint_enable_hook_is_inert(monkeypatch):
    monkeypatch.setattr(octoprint, "__decaprint__", True, raising=False)
    calls = []
    monkeypatch.setattr(errortracking, "_enable_errortracking", lambda: calls.append(1))

    errortracking.__plugin_enable__()

    assert calls == []
