import os

import pytest

import octoprint
import octoprint.plugin
import octoprint.plugin_bisect.inventory as inventory_module
from octoprint.plugin_bisect import state
from octoprint.plugin_bisect.engine import (
    BisectEngine,
    InvalidStateError,
    mark_server_startup_complete,
)


def make_inventory(*ids):
    suspects = [
        {"id": plugin_id, "name": f"Plugin {plugin_id}", "version": "1.0.0"}
        for plugin_id in ids
    ]
    return {"installed": [dict(entry) for entry in suspects], "suspects": suspects}


class FakePluginManager:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.plugin_disabled_list = kwargs.get("plugin_disabled_list")

    def get_hooks(self, name):
        if name == "octoprint.cli.commands":
            return {}
        return {}

    def reload_plugins(self, **kwargs):
        pass


@pytest.fixture
def capture_plugin_manager(monkeypatch):
    captured = {}

    def fake_plugin_manager(**kwargs):
        result = FakePluginManager(**kwargs)
        captured["kwargs"] = kwargs
        captured["manager"] = result
        return result

    monkeypatch.setattr(octoprint.plugin, "plugin_manager", fake_plugin_manager)
    monkeypatch.setattr(
        inventory_module,
        "scan_plugins",
        lambda settings: make_inventory("plugin_a", "plugin_b", "plugin_c", "plugin_d"),
    )
    return captured


def create_session(settings_manager):
    engine = BisectEngine(settings_manager)
    return engine.start_session(), engine


def test_init_pluginsystem_applies_overlay_without_changing_config(
    settings_manager, capture_plugin_manager
):
    settings_manager.set(["plugins", "_disabled"], ["existing"])
    settings_manager.save()
    session, engine = create_session(settings_manager)

    pm = octoprint.init_pluginsystem(settings_manager)

    assert pm.plugin_disabled_list == ["existing", "plugin_a", "plugin_b"]
    assert settings_manager.get(["plugins", "_disabled"]) == ["existing"]

    stored = engine.load_session()
    round_data = state.current_round(stored)
    assert round_data["boot"]["completed"] is False
    assert round_data["boot"]["safe_mode"] is False

    assert mark_server_startup_complete(settings_manager) is True
    result = engine.record_result("bad")
    assert result["finished"] is False
    assert result["round"]["disabled"] == ["plugin_c"]

    # Next startup applies the next round overlay.
    pm2 = octoprint.init_pluginsystem(settings_manager)
    assert pm2.plugin_disabled_list == ["existing", "plugin_c"]
    mark_server_startup_complete(settings_manager)
    result = engine.record_result("good")
    assert result["finished"] is True
    assert result["culprit"]["id"] == "plugin_c"
    assert not os.path.exists(engine.session_path)

    # After the session is cleared, the original config list is used again.
    pm3 = octoprint.init_pluginsystem(settings_manager)
    assert pm3.plugin_disabled_list == ["existing"]


def test_init_pluginsystem_safe_mode_records_invalid_boot(
    settings_manager, capture_plugin_manager
):
    session, engine = create_session(settings_manager)
    pm = octoprint.init_pluginsystem(settings_manager, safe_mode="incomplete_startup")
    assert pm.plugin_disabled_list == []
    stored = engine.load_session()
    round_data = state.current_round(stored)
    assert round_data["boot"]["safe_mode"] is True
    assert round_data["boot"]["safe_mode_reason"] == "incomplete_startup"
    mark_server_startup_complete(settings_manager)
    with pytest.raises(InvalidStateError) as exc:
        engine.record_result("good")
    assert exc.value.code == "safe_mode"


def test_init_pluginsystem_drift_taints_and_skips_overlay(
    settings_manager, capture_plugin_manager
):
    session, engine = create_session(settings_manager)
    settings_manager.set(["plugins", "_disabled"], ["outside"])
    settings_manager.save()

    pm = octoprint.init_pluginsystem(settings_manager)
    assert pm.plugin_disabled_list == ["outside"]
    stored = engine.load_session()
    assert stored["tainted"] is True
    assert stored["taint_details"]["config_disabled_changed"] is True


def test_init_pluginsystem_skips_bisect_boot_when_disabled(
    settings_manager, capture_plugin_manager
):
    session, engine = create_session(settings_manager)
    pm = octoprint.init_pluginsystem(settings_manager, record_bisect_boot=False)
    assert pm.plugin_disabled_list == []
    stored = engine.load_session()
    assert state.current_round(stored)["boot"] is None
