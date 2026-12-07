"""Tests for slicing profile management."""

import os

import pytest
from _fakes.events import RecordingEventManager

import octoprint.events
import octoprint.plugin
import octoprint.slicing
from octoprint.slicing import SlicingManager, TemporaryProfile
from octoprint.slicing.exceptions import (
    ProfileAlreadyExists,
    SlicerNotConfigured,
    UnknownProfile,
    UnknownSlicer,
)


class FakeSlicer:
    def __init__(self, identifier="mock", configured=True):
        self._identifier = identifier
        self.configured = configured
        self.profiles = {}
        self.by_file = {}
        self.saved = []
        self.default_profile = octoprint.slicing.SlicingProfile(
            identifier, "default", {"layer_height": 0.2}
        )

    def get_slicer_properties(self):
        return {"type": self._identifier, "name": "Mock", "same_device": True}

    def is_slicer_configured(self):
        return self.configured

    def get_slicer_default_profile(self):
        return self.default_profile

    def get_slicer_profile(self, path):
        name = os.path.splitext(os.path.basename(path))[0]
        if name in self.by_file:
            return self.by_file[name]
        if name in self.profiles:
            return self.profiles[name]
        raise UnknownProfile(self._identifier, name)

    def get_slicer_profiles(self, path):
        return dict(self.profiles)

    def get_slicer_profiles_lastmodified(self, path):
        return 1234.5

    def save_slicer_profile(self, path, profile, allow_overwrite=True, overrides=None):
        name = os.path.splitext(os.path.basename(path))[0]
        if name in self.profiles and not allow_overwrite:
            raise ProfileAlreadyExists(self._identifier, name)
        self.saved.append((path, profile, overrides))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("profile\n")
        self.by_file[name] = profile
        self.profiles[profile.name] = profile


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}
        self.saved = False

    def get(self, path, defaults=None):
        node = self.values
        for part in path:
            if not isinstance(node, dict) or part not in node:
                return defaults
            node = node[part]
        return node

    def set(self, path, value):
        node = self.values
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value

    def save(self, force=False):
        self.saved = True


class StubPluginManager:
    def __init__(self, slicers):
        self.slicers = slicers

    def get_implementations(self, *types):
        if octoprint.plugin.SlicerPlugin in types:
            return self.slicers
        return []


@pytest.fixture
def setup(tmp_path, monkeypatch):
    slicer = FakeSlicer()
    settings = FakeSettings({"slicing": {"defaultProfiles": {}}})
    events = RecordingEventManager()

    monkeypatch.setattr(octoprint.slicing, "settings", lambda: settings)
    monkeypatch.setattr(
        octoprint.slicing.octoprint.plugin,
        "plugin_manager",
        lambda: StubPluginManager([slicer]),
    )
    monkeypatch.setattr(octoprint.events, "eventManager", lambda: events)

    manager = SlicingManager(str(tmp_path / "profiles"), None)
    manager.initialize()
    return manager, slicer, settings, events


def test_registered_and_configured_slicers(setup):
    manager, slicer, _, _ = setup

    assert manager.registered_slicers == ["mock"]
    assert manager.configured_slicers == ["mock"]
    assert manager.slicing_enabled

    slicer.configured = False
    assert manager.configured_slicers == []
    assert not manager.slicing_enabled


def test_get_slicer_unknown(setup):
    manager, _, _, _ = setup

    with pytest.raises(UnknownSlicer):
        manager.get_slicer("unknown")


def test_get_slicer_not_configured(setup):
    manager, slicer, _, _ = setup
    slicer.configured = False

    with pytest.raises(SlicerNotConfigured):
        manager.get_slicer("mock")

    assert manager.get_slicer("mock", require_configured=False) is slicer


def test_save_profile_from_dict(setup):
    manager, slicer, settings, events = setup

    profile = manager.save_profile("mock", "my profile", {"layer_height": 0.3})

    assert profile.data == {"layer_height": 0.3}
    assert slicer.saved[-1][2] is None
    assert events.names() == [octoprint.events.Events.SLICING_PROFILE_ADDED]
    # first profile becomes the default
    assert settings.values["slicing"]["defaultProfiles"]["mock"] == "my profile"
    assert settings.saved


def test_save_profile_overwrites_and_reports_modification(setup):
    manager, slicer, _, events = setup

    slicer.profiles["existing"] = octoprint.slicing.SlicingProfile(
        "mock", "existing", {"a": 1}
    )
    path = manager.get_profile_path("mock", "existing")
    open(path, "w").close()

    manager.save_profile("mock", "existing", {"a": 2})

    assert os.path.exists(path)
    assert events.names() == [octoprint.events.Events.SLICING_PROFILE_MODIFIED]


def test_save_profile_respects_allow_overwrite(setup):
    manager, slicer, _, _ = setup
    slicer.profiles["existing"] = octoprint.slicing.SlicingProfile(
        "mock", "existing", {"a": 1}
    )

    with pytest.raises(ProfileAlreadyExists):
        manager.save_profile("mock", "existing", {"a": 2}, allow_overwrite=False)


def test_save_profile_invalid_type(setup):
    manager, _, _, _ = setup

    with pytest.raises(ValueError, match="SlicingProfile or a dict"):
        manager.save_profile("mock", "name", "not-a-profile")


def test_save_profile_unknown_slicer(setup):
    manager, _, _, _ = setup

    with pytest.raises(UnknownSlicer):
        manager.save_profile("unknown", "name", {})


def test_load_profile_missing_raises_unknown_profile(setup):
    manager, _, _, _ = setup

    with pytest.raises(UnknownProfile):
        manager.load_profile("mock", "missing")


def test_load_profile_unknown_slicer(setup):
    manager, _, _, _ = setup

    with pytest.raises(UnknownSlicer):
        manager.load_profile("unknown", "missing")


def test_delete_profile_missing_is_noop(setup):
    manager, _, _, events = setup

    manager.delete_profile("mock", "missing")

    assert events.fired == []


def test_delete_profile_requires_name(setup):
    manager, _, _, _ = setup

    with pytest.raises(ValueError, match="name must be set"):
        manager.delete_profile("mock", "")


def test_delete_profile_removes_file_and_fires_event(setup):
    manager, slicer, _, events = setup
    slicer.profiles["existing"] = octoprint.slicing.SlicingProfile("mock", "existing", {})
    path = manager.get_profile_path("mock", "existing")
    open(path, "w").close()

    manager.delete_profile("mock", "existing")

    assert not os.path.exists(path)
    assert events.names() == [octoprint.events.Events.SLICING_PROFILE_DELETED]
    assert events.payloads(octoprint.events.Events.SLICING_PROFILE_DELETED) == [
        {"slicer": "mock", "profile": "existing"}
    ]


def test_set_default_profile_requires_name(setup):
    manager, _, _, _ = setup

    with pytest.raises(ValueError, match="name must be set"):
        manager.set_default_profile("mock", "")


def test_set_default_profile_requires_known_profile(setup):
    manager, _, _, _ = setup

    with pytest.raises(UnknownProfile):
        manager.set_default_profile("mock", "missing")


def test_set_default_profile_persists(setup):
    manager, slicer, settings, _ = setup
    slicer.profiles["existing"] = octoprint.slicing.SlicingProfile("mock", "existing", {})

    manager.set_default_profile("mock", "existing")

    assert settings.values["slicing"]["defaultProfiles"]["mock"] == "existing"
    assert settings.saved


def test_set_default_profile_require_configured(setup):
    manager, slicer, _, _ = setup
    slicer.configured = False

    with pytest.raises(SlicerNotConfigured):
        manager.set_default_profile("mock", "x", require_configured=True)


@pytest.mark.parametrize("name", ["with/slash", "with\\backslash"])
def test_profile_names_must_not_contain_separators(setup, name):
    manager, _, _, _ = setup

    with pytest.raises(ValueError, match="must not contain"):
        manager.get_profile_path("mock", name)


def test_profile_names_are_sanitized(setup):
    manager, _, _, _ = setup

    path = manager.get_profile_path("mock", "my profile!")

    assert os.path.basename(path) == "my_profile.profile"


def test_get_profile_path_must_exist(setup):
    manager, _, _, _ = setup

    with pytest.raises(UnknownProfile):
        manager.get_profile_path("mock", "missing", must_exist=True)


def test_all_profiles_delegates(setup):
    manager, slicer, _, _ = setup
    slicer.profiles["one"] = octoprint.slicing.SlicingProfile("mock", "one", {})

    assert manager.all_profiles("mock") == {"one": slicer.profiles["one"]}


def test_profiles_last_modified(setup):
    manager, _, _, _ = setup

    assert manager.profiles_last_modified("mock") == 1234.5

    with pytest.raises(UnknownSlicer):
        manager.profiles_last_modified("unknown")


def test_temporary_profile_is_cleaned_up(tmp_path):
    calls = []
    profile = octoprint.slicing.SlicingProfile("mock", "default", {"a": 1})

    def save(path, profile, overrides=None):
        calls.append((path, profile, overrides))
        return profile

    temporary = TemporaryProfile(save, profile, overrides={"b": 2})
    with temporary as path:
        assert os.path.exists(path)
        assert calls == [(path, profile, {"b": 2})]

    assert not os.path.exists(path)


def test_default_profile_uses_configured_default(setup):
    manager, slicer, settings, _ = setup
    configured = octoprint.slicing.SlicingProfile("mock", "configured", {"x": 1})
    slicer.profiles["configured"] = configured
    settings.values["slicing"]["defaultProfiles"]["mock"] = "configured"
    open(manager.get_profile_path("mock", "configured"), "w").close()

    assert manager._get_default_profile("mock") is configured


def test_default_profile_falls_back_to_slicer_default(setup):
    manager, slicer, settings, _ = setup
    settings.values["slicing"]["defaultProfiles"]["mock"] = "missing"

    assert manager._get_default_profile("mock") is slicer.default_profile
