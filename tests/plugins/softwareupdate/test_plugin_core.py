"""Orchestration tests for the software update plugin implementation."""

import sys

import pytest
from _doubles import (
    FakePrinter,
    FakeSettings,
    FakeSystemCommands,
    make_plugin_manager,
)

import octoprint.plugins.softwareupdate as softwareupdate
from octoprint.events import Events
from octoprint.plugins.softwareupdate import exceptions, sources
from octoprint.util.commandline import CommandlineError

SUCCEEDED = "plugin_softwareupdate_update_succeeded"
FAILED = "plugin_softwareupdate_update_failed"


@pytest.fixture(autouse=True)
def plugin_events(monkeypatch):
    monkeypatch.setattr(
        Events, "PLUGIN_SOFTWAREUPDATE_UPDATE_SUCCEEDED", SUCCEEDED, raising=False
    )
    monkeypatch.setattr(
        Events, "PLUGIN_SOFTWAREUPDATE_UPDATE_FAILED", FAILED, raising=False
    )


def messages(plugin, message_type):
    return [
        data
        for _, data in plugin._plugin_manager.messages
        if data.get("type") == message_type
    ]


class FakeChecker:
    def __init__(self, information=None, is_current=True, error=None):
        self.information = information
        self.is_current = is_current
        self.error = error
        self.calls = []

    def get_latest(self, target, check, online=True, credentials=None):
        self.calls.append(
            {
                "target": target,
                "check": check,
                "online": online,
                "credentials": credentials,
            }
        )
        if self.error is not None:
            raise self.error
        return self.information, self.is_current


class FakeUpdater:
    def __init__(self, can=True, error=None):
        self.can = can
        self.error = error
        self.calls = []

    def can_perform_update(self, target, check, online=True):
        if self.error is not None:
            raise self.error
        return self.can

    def perform_update(self, target, check, target_version, **kwargs):
        self.calls.append(
            {"target": target, "check": check, "version": target_version, **kwargs}
        )
        return "ok"


class FakeVersionUpdater:
    def __init__(self, information, available, possible, online=True, error=None):
        self.result = (information, available, possible, online, error)
        self.calls = []

    def __call__(self, target, check, **kwargs):
        self.calls.append((target, check, kwargs))
        return self.result


# ~~ configured checks and source profiles


def test_configured_checks_expand_decaprint_source(make_update_plugin):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {"checks": {"octoprint": {"source": "decaprint", "update_script": "x"}}},
            basefolder=None,
        )
    )
    plugin._get_check_overlays = lambda force=False: {}

    checks = plugin._get_configured_checks()

    check = checks["octoprint"]
    assert check["source"] == "decaprint"
    assert check["type"] == "github_commit"
    assert check["user"] == "nicholasgower"
    assert check["repo"] == "DecaPrint"
    assert check["branch"] == "dev"
    assert check["method"] == "pip"
    assert check["update_script"] == "x"
    assert check["displayName"] == "DecaPrint"


def test_configured_checks_expand_octoprint_source(make_update_plugin):
    plugin = make_update_plugin(
        settings=FakeSettings({"checks": {"octoprint": {"source": "octoprint"}}})
    )
    plugin._get_check_overlays = lambda force=False: {}

    check = plugin._get_configured_checks()["octoprint"]

    assert check["type"] == "github_release"
    assert check["user"] == "OctoPrint"
    assert check["repo"] == "OctoPrint"
    assert check["stable_branch"]["branch"] == "stable"
    assert check["prerelease_branches"][0]["branch"] == "prerelease"


def test_configured_checks_merge_plugin_hooks(make_update_plugin):
    hook_checks = {
        "myplugin": {
            "type": "github_release",
            "user": "someone",
            "repo": "plugin",
            "current": "1.0.0",
        }
    }
    plugin = make_update_plugin(
        plugin_manager=make_plugin_manager(
            hooks={"myplugin": lambda: hook_checks}, enabled_plugins={"myplugin"}
        )
    )
    plugin._get_check_overlays = lambda force=False: {}

    checks = plugin._get_configured_checks()

    assert checks["myplugin"]["type"] == "github_release"
    assert checks["myplugin"]["user"] == "someone"


def test_configured_checks_isolate_broken_hook(make_update_plugin):
    def broken():
        raise RuntimeError("hook failed")

    plugin = make_update_plugin(
        plugin_manager=make_plugin_manager(
            hooks={
                "broken": broken,
                "working": lambda: {"working": {"type": "jsondata"}},
            },
            enabled_plugins={"broken", "working"},
        )
    )
    plugin._get_check_overlays = lambda force=False: {}

    checks = plugin._get_configured_checks()

    assert "broken" not in checks
    assert checks["working"]["type"] == "jsondata"


def test_configured_checks_drop_obsolete_plugin_checks(make_update_plugin):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {"checks": {"gone": {"type": "jsondata", "user": "custom"}}}
        ),
        plugin_manager=make_plugin_manager(
            hooks={"gone": lambda: {"gone": {"type": "jsondata"}}},
            enabled_plugins=set(),
        ),
    )
    plugin._get_check_overlays = lambda force=False: {}

    assert "gone" not in plugin._get_configured_checks()


def test_configured_checks_drop_persisted_current_for_release_tracking(
    make_update_plugin,
):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {
                "checks": {
                    "myplugin": {
                        "type": "github_release",
                        "user": "someone",
                        "repo": "plugin",
                        "current": "1.0.0",
                        "displayVersion": "1.0.0",
                    }
                }
            }
        ),
        plugin_manager=make_plugin_manager(
            hooks={
                "myplugin": lambda: {
                    "myplugin": {
                        "type": "github_release",
                        "user": "someone",
                        "repo": "plugin",
                    }
                }
            },
            enabled_plugins={"myplugin"},
        ),
    )
    plugin._get_check_overlays = lambda force=False: {}

    plugin._get_configured_checks()

    assert plugin._settings.get(["checks", "myplugin"]) is None


def test_configured_checks_keep_persisted_current_for_commit_tracking(
    make_update_plugin,
):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {
                "checks": {
                    "myplugin": {
                        "type": "github_commit",
                        "user": "someone",
                        "repo": "plugin",
                        "current": "abc123",
                    }
                }
            }
        ),
        plugin_manager=make_plugin_manager(
            hooks={
                "myplugin": lambda: {
                    "myplugin": {
                        "type": "github_commit",
                        "user": "someone",
                        "repo": "plugin",
                    }
                }
            },
            enabled_plugins={"myplugin"},
        ),
    )
    plugin._get_check_overlays = lambda force=False: {}

    plugin._get_configured_checks()

    assert plugin._settings.get(["checks", "myplugin"]) == {"current": "abc123"}


def test_configured_checks_are_cached(make_update_plugin):
    class CountingSettings(FakeSettings):
        merged_calls = 0

        def get(self, path, incl_defaults=True, merged=False):
            if merged:
                CountingSettings.merged_calls += 1
            return super().get(path, incl_defaults=incl_defaults, merged=merged)

    settings = CountingSettings({"checks": {"octoprint": {"source": "decaprint"}}})
    plugin = make_update_plugin(settings=settings)
    plugin._get_check_overlays = lambda force=False: {}

    plugin._get_configured_checks()
    plugin._get_configured_checks()

    assert CountingSettings.merged_calls == 1


# ~~ populated checks


def test_populated_check_core_release_defaults(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "octoprint",
        {"type": "github_release", "source": "octoprint", "current": "1.2.3"},
    )

    assert result["displayName"] == "OctoPrint"
    assert result["displayVersion"] == "{octoprint_version}"
    assert result["source"] == "octoprint"
    assert result["current"] == softwareupdate.VERSION


def test_populated_check_core_commit_defaults(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "octoprint",
        {"type": "github_commit", "source": "decaprint", "branch": "master"},
    )

    assert result["displayName"] == "DecaPrint"
    assert result["branch"] == "main"
    assert result["current"] == (softwareupdate.REVISION or "unknown")


def test_populated_check_pip_defaults(make_update_plugin):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {"server": {"commands": {"localPipCommand": "/usr/bin/pip"}}}
        )
    )

    result = plugin._populated_check("pip", {"type": "python_checker"})

    assert result["displayName"] == "pip"
    assert result["pip_command"] == "/usr/bin/pip"
    assert result["displayVersion"]


def test_populated_check_regular_target_defaults(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "myplugin",
        {"type": "github_release", "displayName": "My Plugin", "current": "1.0"},
    )

    assert result["displayName"] == "My Plugin"
    assert result["displayVersion"] == "1.0"
    assert result["current"] == "1.0"


def test_populated_check_regular_target_without_versions(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check("myplugin", {"type": "github_release"})

    assert result["displayName"] == "myplugin"
    assert result["displayVersion"] == "unknown"
    assert result["current"] is None


def test_populated_check_requires_type(make_update_plugin):
    with pytest.raises(exceptions.UnknownCheckType):
        make_update_plugin()._populated_check("myplugin", {})


@pytest.mark.parametrize(
    ("check_type", "expected_type", "expected_forge"),
    [
        ("codeberg_release", "forgejo_release", "codeberg"),
        ("codeberg_commit", "forgejo_commit", "codeberg"),
    ],
)
def test_populated_check_codeberg_aliases(
    make_update_plugin, check_type, expected_type, expected_forge
):
    result = make_update_plugin()._populated_check(
        "myplugin", {"type": check_type, "user": "u", "repo": "r"}
    )

    assert result["type"] == expected_type
    assert result["forge"] == expected_forge


def test_populated_check_prerelease_forces_inequality_compare(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "myplugin",
        {"type": "github_release", "current": "1.10.0rc1", "pip": "x"},
    )

    assert result["force_base"] is False
    assert result["release_compare"] == "python_unequal"


def test_populated_check_prerelease_channel_sets_update_branch(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "myplugin",
        {
            "type": "github_release",
            "current": "1.10.0rc1",
            "prerelease": True,
            "prerelease_channel": "next",
            "pip": "x",
        },
    )

    assert result["update_branch"] == "next"


def test_populated_check_stable_switch_sets_update_branch(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "myplugin",
        {
            "type": "github_release",
            "current": "1.10.0rc1",
            "stable_branch": {"branch": "stable"},
            "pip": "x",
        },
    )

    assert result["update_branch"] == "stable"


def test_populated_check_update_script_forces_exact_version(make_update_plugin):
    plugin = make_update_plugin()

    result = plugin._populated_check(
        "myplugin",
        {
            "type": "github_release",
            "current": "1.10.0rc1",
            "update_script": "update",
            "stable_branch": {"branch": "stable"},
        },
    )

    assert result["force_exact_version"] is True
    assert result["release_compare"] == "python_unequal"


def test_populated_check_sets_pip_command_from_settings(make_update_plugin):
    plugin = make_update_plugin(
        settings=FakeSettings(
            {"server": {"commands": {"localPipCommand": "/usr/bin/pip"}}}
        )
    )

    result = plugin._populated_check("myplugin", {"type": "github_release", "pip": "x"})

    assert result["pip_command"] == "/usr/bin/pip"


# ~~ single target version check


def direct_check(**overrides):
    check = {"type": "github_commit", "current": "abc123"}
    check.update(overrides)
    return check


def information(value="new"):
    return {"local": {"name": "old", "value": "old"}, "remote": {"value": value}}


def test_get_current_version_detects_update(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checker = FakeChecker(information(), is_current=False)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater(can=True))

    result = plugin._get_current_version("myplugin", direct_check())

    assert result == (information(), True, True, True, None)
    assert checker.calls[0]["target"] == "myplugin"
    assert plugin._version_cache["myplugin"]["available"] is True
    assert plugin._version_cache_dirty is True


def test_get_current_version_incompatible_target_is_not_available(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    monkeypatch.setattr(
        plugin, "_get_version_checker", lambda t, c: FakeChecker(information(), False)
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    _, available, possible, _, _ = plugin._get_current_version(
        "myplugin", direct_check(compatible=False)
    )

    assert available is False
    assert possible is False


def test_get_current_version_disabled_target_is_recorded(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    monkeypatch.setattr(
        plugin, "_get_version_checker", lambda t, c: FakeChecker(information(), False)
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    plugin._get_current_version("myplugin", direct_check(disabled=True))

    assert plugin._version_cache["myplugin"]["disabled"] is True


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (exceptions.NetworkError(), "network"),
        (exceptions.ApiCheckError(500, "boom"), "api"),
        (exceptions.RateLimitCheckError("slow down"), "ratelimit"),
        (exceptions.UnknownCheckType(), "unknown_check"),
        (ValueError("bad data"), "unknown"),
    ],
)
def test_get_current_version_maps_errors(
    make_update_plugin, monkeypatch, error, expected
):
    plugin = make_update_plugin()
    monkeypatch.setattr(
        plugin, "_get_version_checker", lambda t, c: FakeChecker(error=error)
    )

    _, available, possible, _, actual = plugin._get_current_version(
        "myplugin", direct_check()
    )

    assert available is False
    assert possible is False
    assert actual == expected


def test_get_current_version_cannot_check_offline(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checker = FakeChecker(error=exceptions.CannotCheckOffline())
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)

    info, available, possible, online, error = plugin._get_current_version(
        "myplugin", direct_check()
    )

    assert info["needs_online"] is True
    assert available is False
    assert possible is False
    assert online is True
    assert error is None


def test_get_current_version_updater_error_is_reported(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    monkeypatch.setattr(
        plugin, "_get_version_checker", lambda t, c: FakeChecker(information(), True)
    )
    monkeypatch.setattr(
        plugin,
        "_get_updater",
        lambda t, c: FakeUpdater(error=RuntimeError("cannot update")),
    )

    _, _, possible, _, error = plugin._get_current_version("myplugin", direct_check())

    assert possible is False
    assert error == "update"


def test_get_current_version_uses_cache(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checker = FakeChecker(information(), True)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    first = plugin._get_current_version("myplugin", direct_check())
    second = plugin._get_current_version("myplugin", direct_check())

    assert second == first
    assert len(checker.calls) == 1


def test_get_current_version_force_bypasses_cache(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checker = FakeChecker(information(), True)
    monkeypatch.setattr(plugin, "_get_version_checker", lambda t, c: checker)
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    plugin._get_current_version("myplugin", direct_check())
    plugin._get_current_version("myplugin", direct_check(), force=True)

    assert len(checker.calls) == 2


def test_get_current_version_windows_core_is_not_updatable(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    monkeypatch.setattr(
        plugin, "_get_version_checker", lambda t, c: FakeChecker(information(), False)
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())
    monkeypatch.setattr(sys, "platform", "win32")

    _, _, possible, _, error = plugin._get_current_version(
        "octoprint", {"type": "github_release", "current": "1.0"}
    )

    assert possible is False
    assert error == "windows"


@pytest.mark.xfail(
    strict=True,
    reason="_get_current_version persists the current commit and then does "
    "`del self._version_cache[target]` before the entry exists, so the first "
    "check of a commit target with current=None is reported as an unknown error",
)
def test_get_current_version_persists_initial_commit(make_update_plugin, monkeypatch):
    settings = FakeSettings()
    plugin = make_update_plugin(settings=settings)
    monkeypatch.setattr(
        plugin,
        "_get_version_checker",
        lambda t, c: FakeChecker(information("def456"), True),
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda t, c: FakeUpdater())

    _, _, _, _, error = plugin._get_current_version(
        "myplugin", direct_check(current=None)
    )

    assert error is None
    assert settings.get(["checks", "myplugin", "current"]) == "def456"


# ~~ assembled version information


def versioned_check(target, **overrides):
    check = {
        "type": "github_release",
        "displayName": target,
        "displayVersion": ("{octoprint_version}" if target == "octoprint" else "1.0.0"),
        "current": "1.0.0",
    }
    check.update(overrides)
    return check


def setup_versions(plugin, monkeypatch, results, checks):
    monkeypatch.setattr(plugin, "_get_configured_checks", lambda: checks)
    monkeypatch.setattr(plugin, "_get_check_overlays", lambda force=False: {})
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: None)

    def fake(target, check, **kwargs):
        return results[target]

    monkeypatch.setattr(plugin, "_get_current_version", fake)


def test_get_current_versions_assembles_information(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checks = {
        "octoprint": versioned_check(
            "octoprint", source="decaprint", displayName="DecaPrint"
        ),
        "myplugin": versioned_check("myplugin", release_notes="Release {target_version}"),
    }
    results = {
        "octoprint": (information("1.0.0"), True, True, True, None),
        "myplugin": (information("2.0.0"), False, False, True, None),
    }
    setup_versions(plugin, monkeypatch, results, checks)
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")
    monkeypatch.setattr(sys, "platform", "linux")
    plugin._version_cache_dirty = True

    information_result, available, possible = plugin.get_current_versions()

    assert available is True
    assert possible is True
    target = information_result["octoprint"]
    assert target["updateAvailable"] is True
    assert target["updatePossible"] is True
    assert target["displayName"] == "DecaPrint"
    assert target["displayVersion"] == softwareupdate.VERSION
    assert target["online"] is True
    assert target["error"] is None
    assert target["source"] == {
        "installed": "decaprint",
        "selected": "decaprint",
        "target": "octoprint",
        "label": "OctoPrint",
        "switchable": True,
    }
    assert information_result["myplugin"]["releaseNotes"] == "Release 2.0.0"
    assert information_result["myplugin"]["updateAvailable"] is False


def test_get_current_versions_pending_source_switch_counts_as_update(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    checks = {"octoprint": versioned_check("octoprint", source="octoprint")}
    results = {"octoprint": (information("1.0.0"), False, True, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")

    information_result, available, _ = plugin.get_current_versions()

    assert available is True
    assert information_result["octoprint"]["updateAvailable"] is True
    assert information_result["octoprint"]["source"]["selected"] == "octoprint"
    assert information_result["octoprint"]["source"]["target"] == "octoprint"


def test_get_current_versions_switch_not_possible_while_printing(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin(printer=FakePrinter(printing=True))
    checks = {"octoprint": versioned_check("octoprint", source="octoprint")}
    results = {"octoprint": (information("1.0.0"), False, True, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")

    information_result, _, _ = plugin.get_current_versions()

    assert information_result["octoprint"]["source"]["switchable"] is False


def test_get_current_versions_switch_not_possible_on_windows(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    checks = {"octoprint": versioned_check("octoprint", source="octoprint")}
    results = {"octoprint": (information("1.0.0"), False, True, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")
    monkeypatch.setattr(sys, "platform", "win32")

    information_result, _, _ = plugin.get_current_versions()

    assert information_result["octoprint"]["source"]["switchable"] is False


def test_get_current_versions_unsupported_environment_disables_possible(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    plugin._environment_supported = False
    checks = {"myplugin": versioned_check("myplugin")}
    results = {"myplugin": (information("2.0.0"), True, True, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)

    information_result, _, possible = plugin.get_current_versions()

    assert information_result["myplugin"]["updatePossible"] is False
    assert possible is False


def test_get_current_versions_disabled_check_does_not_trigger_update(
    make_update_plugin, monkeypatch
):
    plugin = make_update_plugin()
    checks = {"myplugin": versioned_check("myplugin", disabled=True)}
    results = {"myplugin": (information("2.0.0"), True, True, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)

    information_result, available, _ = plugin.get_current_versions()

    assert available is False
    assert information_result["myplugin"]["updateAvailable"] is True
    assert information_result["myplugin"]["disabled"] is True


def test_get_current_versions_release_channels(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checks = {
        "myplugin": versioned_check(
            "myplugin",
            stable_branch={"branch": "stable", "name": "Stable"},
            prerelease_branches=[{"branch": "next", "name": "Candidates"}],
            prerelease_channel="next",
        )
    }
    results = {"myplugin": (information("2.0.0"), False, False, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)

    information_result, _, _ = plugin.get_current_versions()

    assert information_result["myplugin"]["releaseChannels"] == {
        "available": [
            {"name": "Stable", "channel": "stable"},
            {"name": "Candidates", "channel": "next"},
        ],
        "current": "next",
        "stable": "stable",
    }


def test_get_current_versions_skips_checks_without_type(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checks = {"broken": {}, "missing": {"displayName": "x"}}
    setup_versions(plugin, monkeypatch, {}, checks)

    information_result, available, possible = plugin.get_current_versions()

    assert information_result == {}
    assert available is False
    assert possible is False


def test_get_current_versions_saves_dirty_cache(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    checks = {"myplugin": versioned_check("myplugin")}
    results = {"myplugin": (information("2.0.0"), False, False, True, None)}
    setup_versions(plugin, monkeypatch, results, checks)
    saved = []
    monkeypatch.setattr(plugin, "_save_version_cache", lambda: saved.append(True))
    plugin._version_cache_dirty = True

    plugin.get_current_versions()

    assert saved == [True]


# ~~ update scheduling and locking


def update_check(name, **overrides):
    check = {"type": "github_release", "displayName": name, "method": "update_script"}
    check.update(overrides)
    return check


def test_perform_updates_puts_core_and_pip_first(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    checks = {
        "zplugin": update_check("Z"),
        "pip": {"type": "python_checker", "displayName": "pip"},
        "octoprint": update_check("OctoPrint"),
        "aplugin": update_check("A"),
    }
    plugin._get_configured_checks = lambda: checks

    order, check_data = plugin.perform_updates(force=True)

    assert order[0] == "pip"
    assert order[1] == "octoprint"
    assert sorted(order) == ["aplugin", "octoprint", "pip", "zplugin"]
    assert check_data == {
        "octoprint": "OctoPrint",
        "pip": "pip",
        "aplugin": "A",
        "zplugin": "Z",
    }
    thread = fake_threads.instances[-1]
    assert thread.started is True
    assert thread.daemon is False
    assert thread.args[1] == order
    assert thread.args[2] is True


def test_perform_updates_filters_requested_targets(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    plugin._get_configured_checks = lambda: {
        "octoprint": update_check("OctoPrint"),
        "aplugin": update_check("A"),
    }

    order, _ = plugin.perform_updates(targets=["octoprint", "unknown"])

    assert order == ["octoprint"]


def test_perform_updates_unsupported_environment(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    plugin._environment_supported = False
    plugin._get_configured_checks = lambda: {"x": update_check("X")}

    assert plugin.perform_updates() == ([], {})
    assert fake_threads.instances == []


def test_perform_updates_insufficient_storage(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    plugin._storage_sufficient = False
    plugin._get_configured_checks = lambda: {"x": update_check("X")}

    assert plugin.perform_updates() == ([], {})
    assert fake_threads.instances == []


def test_perform_updates_ignores_unusable_checks(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    plugin._get_configured_checks = lambda: {
        "broken": {},
        "working": update_check("Working"),
    }

    order, check_data = plugin.perform_updates()

    assert order == ["working"]
    assert check_data == {"working": "Working"}


# ~~ update worker


def run_worker(plugin, checks, targets, force=False):
    plugin._update_worker(checks, targets, force)


def test_update_worker_success(make_update_plugin):
    plugin = make_update_plugin()
    plugin._perform_update = lambda target, check, force, credentials=None: (
        False,
        ("success", "ok"),
    )

    run_worker(plugin, {"myplugin": {"displayName": "My Plugin"}}, ["myplugin"])

    assert messages(plugin, "success")
    assert plugin._update_in_progress is False
    assert plugin._settings.saved >= 1


def test_update_worker_restarts_server(make_update_plugin):
    system = FakeSystemCommands(server_restart=True)
    plugin = make_update_plugin(system_commands=system)
    plugin._perform_update = lambda target, check, force, credentials=None: (
        False,
        ("success", "ok"),
    )

    run_worker(
        plugin,
        {"myplugin": {"displayName": "My Plugin", "restart": "octoprint"}},
        ["myplugin"],
    )

    restarting = messages(plugin, "restarting")
    assert restarting[0]["data"]["restart_type"] == "octoprint"
    assert system.calls == ["server"]


def test_update_worker_manual_restart_without_command(make_update_plugin):
    plugin = make_update_plugin(system_commands=FakeSystemCommands(server_restart=False))
    plugin._perform_update = lambda target, check, force, credentials=None: (
        False,
        ("success", "ok"),
    )

    run_worker(
        plugin,
        {"myplugin": {"displayName": "My Plugin", "restart": "octoprint"}},
        ["myplugin"],
    )

    assert messages(plugin, "restart_manually")


def test_update_worker_restart_failure(make_update_plugin):
    plugin = make_update_plugin(system_commands=FakeSystemCommands(server_restart=True))
    plugin._perform_update = lambda target, check, force, credentials=None: (
        False,
        ("success", "ok"),
    )

    def fail_restart(restart_type):
        raise exceptions.RestartFailed()

    plugin._perform_restart = fail_restart

    run_worker(
        plugin,
        {"myplugin": {"displayName": "My Plugin", "restart": "octoprint"}},
        ["myplugin"],
    )

    assert messages(plugin, "restart_failed")


def test_update_worker_environment_restart_wins(make_update_plugin):
    system = FakeSystemCommands(server_restart=True, system_restart=True)
    plugin = make_update_plugin(system_commands=system)
    plugin._perform_update = lambda target, check, force, credentials=None: (
        False,
        ("success", "ok"),
    )

    run_worker(
        plugin,
        {
            "first": {"displayName": "First", "restart": "octoprint"},
            "second": {"displayName": "Second", "restart": "environment"},
        },
        ["first", "second"],
    )

    assert messages(plugin, "restarting")[0]["data"]["restart_type"] == "environment"
    assert system.calls == ["system"]


def test_update_worker_error_skips_cache(make_update_plugin):
    plugin = make_update_plugin()
    plugin._perform_update = lambda target, check, force, credentials=None: (
        True,
        ("failed", ("out", "err")),
    )
    saved = []
    plugin._save_version_cache = lambda: saved.append(True)

    run_worker(plugin, {"myplugin": {"displayName": "My Plugin"}}, ["myplugin"])

    assert messages(plugin, "error")[0]["data"]["results"] == {
        "myplugin": ("failed", ("out", "err"))
    }
    assert saved == []
    assert messages(plugin, "success") == []


def test_update_worker_sets_lock_during_update(make_update_plugin):
    plugin = make_update_plugin()
    observed = []

    def perform(target, check, force, credentials=None):
        observed.append(plugin._update_in_progress)
        return False, ("success", "ok")

    plugin._perform_update = perform

    run_worker(plugin, {"myplugin": {"displayName": "My Plugin"}}, ["myplugin"])

    assert observed == [True]
    assert plugin._update_in_progress is False


def test_update_worker_skips_disabled_and_incompatible(make_update_plugin):
    plugin = make_update_plugin()
    performed = []
    plugin._perform_update = (
        lambda target, check, force, credentials=None: performed.append(target)
        or (False, ("success", "ok"))
    )

    run_worker(
        plugin,
        {
            "disabled": {"displayName": "Disabled", "enabled": False},
            "incompatible": {"displayName": "Incompatible", "compatible": False},
            "enabled": {"displayName": "Enabled"},
        },
        ["disabled", "incompatible", "enabled"],
    )

    assert performed == ["enabled"]


def test_update_worker_releases_lock_on_unexpected_error(make_update_plugin):
    plugin = make_update_plugin()

    def explode(target, check, force, credentials=None):
        raise RuntimeError("boom")

    plugin._perform_update = explode

    with pytest.raises(RuntimeError):
        run_worker(plugin, {"myplugin": {"displayName": "My Plugin"}}, ["myplugin"])

    assert plugin._update_in_progress is False
    assert plugin._settings.saved >= 1


def test_update_worker_ignores_unknown_targets(make_update_plugin):
    plugin = make_update_plugin()

    run_worker(plugin, {}, ["unknown"])

    assert messages(plugin, "success")[0]["data"]["results"] == {}
    assert messages(plugin, "error") == []
    assert plugin._update_in_progress is False


# ~~ single update


def update_information(value="new"):
    return {
        "local": {"name": "old", "value": "old"},
        "remote": {"name": value, "value": value},
    }


def prepare_single_update(plugin, monkeypatch, available=True, possible=True):
    updater = FakeUpdater()
    monkeypatch.setattr(
        plugin,
        "_get_current_version",
        lambda target, check, **kwargs: (
            update_information(),
            available,
            possible,
            True,
            None,
        ),
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda target, check: updater)
    plugin._version_cache["myplugin"] = {"hash": "x"}
    return updater


single_check = {
    "type": "github_commit",
    "current": "old",
    "method": "update_script",
    "update_script": "update",
    "displayName": "My Plugin",
}


def test_perform_update_success(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch)

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert error is False
    assert result == ("success", "ok")
    assert [call["version"] for call in updater.calls] == ["new"]
    assert messages(plugin, "updating")[0]["data"]["target"] == "myplugin"
    assert plugin._event_bus.names() == [SUCCEEDED]
    assert plugin._update_log[-1]["success"] is True
    assert plugin._settings.loads >= 1
    assert plugin._settings.get(["checks", "myplugin", "current"]) == "new"
    assert "myplugin" not in plugin._version_cache


def test_perform_update_already_current(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch, available=False)

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert (error, result) == (False, None)
    assert updater.calls == []
    assert plugin._update_log[-1]["text"] == "Target is already up to date"


def test_perform_update_force_runs_when_current(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch, available=False)

    error, result = plugin._perform_update("myplugin", dict(single_check), True)

    assert result == ("success", "ok")
    assert updater.calls[0]["force"] is True


def test_perform_update_not_possible(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch, possible=False)

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert (error, result) == (False, None)
    assert updater.calls == []
    assert "missing information" in plugin._update_log[-1]["text"]


def test_perform_update_incompatible_information(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = FakeUpdater()
    info = update_information()
    info["compatible"] = False
    monkeypatch.setattr(
        plugin,
        "_get_current_version",
        lambda target, check, **kwargs: (info, True, True, True, None),
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda target, check: updater)

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert (error, result) == (False, None)
    assert updater.calls == []
    assert plugin._update_log[-1]["text"] == "Update is incompatible"


def test_perform_update_unknown_updater(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    prepare_single_update(plugin, monkeypatch)
    monkeypatch.setattr(plugin, "_get_updater", lambda target, check: None)
    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert (error, result) == (False, None)
    failed = messages(plugin, "update_failed")
    assert failed[0]["data"]["reason"] == "Unknown update type"
    assert plugin._event_bus.names() == []


def test_perform_update_offline_updater(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch)
    updater.perform_update = lambda *args, **kwargs: (_ for _ in ()).throw(
        exceptions.CannotUpdateOffline()
    )

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert (error, result) == (False, None)
    assert messages(plugin, "update_failed")[0]["data"]["reason"] == (
        "No internet connection"
    )


def test_perform_update_updater_error(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch)
    updater.perform_update = lambda *args, **kwargs: (_ for _ in ()).throw(
        exceptions.UpdateError("boom", ("out", "err"))
    )

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert error is True
    assert result == ("failed", ("out", "err"))
    assert messages(plugin, "update_failed")[0]["data"]["reason"] == ("out", "err")
    assert plugin._event_bus.names() == [FAILED]
    assert plugin._update_log[-1]["success"] is False
    assert plugin._settings.get(["checks", "myplugin", "current"]) is None
    assert "myplugin" in plugin._version_cache


def test_perform_update_ignorable_error_is_not_fatal(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch)
    updater.perform_update = lambda *args, **kwargs: (_ for _ in ()).throw(
        RuntimeError("boom")
    )

    error, result = plugin._perform_update(
        "myplugin", dict(single_check, ignorable=True), False
    )

    assert error is False
    assert result == ("failed", None)


def test_perform_update_unexpected_error(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = prepare_single_update(plugin, monkeypatch)
    updater.perform_update = lambda *args, **kwargs: (_ for _ in ()).throw(
        RuntimeError("boom")
    )

    error, result = plugin._perform_update("myplugin", dict(single_check), False)

    assert error is True
    assert result == ("failed", None)
    assert messages(plugin, "update_failed")[0]["data"]["reason"] == "unknown"


def test_perform_update_forces_source_switch(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = FakeUpdater()
    info = update_information("1.0.0")
    monkeypatch.setattr(
        plugin,
        "_get_current_version",
        lambda target, check, **kwargs: (info, False, True, True, None),
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda target, check: updater)
    monkeypatch.setattr(sources, "installed_source", lambda: "octoprint")

    check = {
        "type": "github_commit",
        "source": "decaprint",
        "branch": "dev",
        "method": "update_script",
        "update_script": "update",
        "displayName": "DecaPrint",
    }
    plugin._version_cache["octoprint"] = {"hash": "x"}

    error, result = plugin._perform_update("octoprint", check, False)

    assert result == ("success", "ok")
    assert updater.calls[0]["force"] is True


def test_perform_update_same_source_is_not_forced(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    updater = FakeUpdater()
    info = update_information("1.0.0")
    monkeypatch.setattr(
        plugin,
        "_get_current_version",
        lambda target, check, **kwargs: (info, False, True, True, None),
    )
    monkeypatch.setattr(plugin, "_get_updater", lambda target, check: updater)
    monkeypatch.setattr(sources, "installed_source", lambda: "decaprint")

    check = {
        "type": "github_commit",
        "source": "decaprint",
        "branch": "dev",
        "method": "update_script",
        "update_script": "update",
        "displayName": "DecaPrint",
    }

    error, result = plugin._perform_update("octoprint", check, False)

    assert (error, result) == (False, None)
    assert updater.calls == []


# ~~ updater selection and restart handling


def test_get_update_method_prefers_explicit_method(make_update_plugin):
    plugin = make_update_plugin()

    assert plugin._get_update_method("t", {"method": "sleep_a_bit", "pip": "x"}) == (
        "sleep_a_bit"
    )


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        ({"update_script": "x"}, "update_script"),
        ({"pip": "x"}, "pip"),
        ({"python_updater": object()}, "python_updater"),
    ],
)
def test_get_update_method_infers_from_check(make_update_plugin, check, expected):
    assert make_update_plugin()._get_update_method("t", check) == expected


def test_get_update_method_validates(make_update_plugin):
    plugin = make_update_plugin()

    with pytest.raises(exceptions.UnknownUpdateType):
        plugin._get_update_method("t", {"pip": "x"}, valid_methods=("update_script",))

    with pytest.raises(exceptions.UnknownUpdateType):
        plugin._get_update_method("t", {})


def test_get_updater_returns_module(make_update_plugin):
    plugin = make_update_plugin()

    assert plugin._get_updater("t", {"method": "pip"}).__name__ == (
        "octoprint.plugins.softwareupdate.updaters.pip"
    )


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        ({"restart": "octoprint"}, "octoprint"),
        ({"restart": "environment"}, "environment"),
        ({"pip": "x"}, "octoprint"),
        ({"method": "single_file_plugin"}, "octoprint"),
        ({"method": "update_script"}, None),
    ],
)
def test_get_restart_type(make_update_plugin, check, expected):
    assert make_update_plugin()._get_restart_type(check) == expected


def test_has_restart_command(make_update_plugin):
    plugin = make_update_plugin(
        system_commands=FakeSystemCommands(server_restart=True, system_restart=False)
    )

    assert plugin._has_restart_command("octoprint") is True
    assert plugin._has_restart_command("environment") is False
    assert plugin._has_restart_command("unknown") is False


def test_perform_restart_uses_system_commands(make_update_plugin):
    system = FakeSystemCommands(server_restart=True, system_restart=True)
    plugin = make_update_plugin(system_commands=system)

    plugin._perform_restart("octoprint")
    plugin._perform_restart("environment")

    assert system.calls == ["server", "system"]


def test_perform_restart_wraps_commandline_error(make_update_plugin):
    system = FakeSystemCommands()

    def explode():
        raise CommandlineError(1, ["out"], ["err"])

    system.perform_server_restart = explode
    plugin = make_update_plugin(system_commands=system)

    with pytest.raises(exceptions.RestartFailed):
        plugin._perform_restart("octoprint")


# ~~ events and queued updates


class FakeTimer:
    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


def test_on_event_print_started_stops_queued_timer(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    timer = FakeTimer()
    plugin._queued_updates_abort_timer = timer
    plugin._print_cancelled = True

    plugin.on_event(Events.PRINT_STARTED, {})

    assert timer.cancelled is True
    assert plugin._queued_updates_abort_timer is None
    assert plugin._print_cancelled is False
    assert len(fake_threads.instances) == 1


def test_on_event_print_done_starts_queued_updates(make_update_plugin, fake_threads):
    plugin = make_update_plugin(
        settings=FakeSettings({"webcam": {"timelapse": {"type": "off"}}})
    )
    plugin._queued_updates["targets"] = ["myplugin"]
    started = []
    plugin._queued_updates_timer_start = lambda: started.append(True)

    plugin.on_event(Events.PRINT_DONE, {})

    assert started == [True]


def test_on_event_print_done_waits_for_timelapse(make_update_plugin, fake_threads):
    plugin = make_update_plugin(
        settings=FakeSettings({"webcam": {"timelapse": {"type": "timelapse"}}})
    )
    plugin._queued_updates["targets"] = ["myplugin"]
    started = []
    plugin._queued_updates_timer_start = lambda: started.append(True)

    plugin.on_event(Events.PRINT_DONE, {})

    assert started == []


def test_on_event_print_failed_reports_queued_updates(make_update_plugin, fake_threads):
    plugin = make_update_plugin()
    plugin._queued_updates["targets"] = ["myplugin"]

    plugin.on_event(Events.PRINT_FAILED, {})

    queued = messages(plugin, "queued_updates")
    assert queued[0]["data"] == {
        "print_failed": True,
        "targets": ["myplugin"],
    }
    assert plugin._print_cancelled is True


def test_on_event_movie_done_starts_queued_updates(make_update_plugin, fake_threads):
    plugin = make_update_plugin(
        settings=FakeSettings({"webcam": {"timelapse": {"type": "timelapse"}}})
    )
    plugin._queued_updates["targets"] = ["myplugin"]
    started = []
    plugin._queued_updates_timer_start = lambda: started.append(True)

    plugin.on_event(Events.MOVIE_DONE, {})

    assert started == [True]


def test_on_event_movie_done_respects_cancelled_print(make_update_plugin, fake_threads):
    plugin = make_update_plugin(
        settings=FakeSettings({"webcam": {"timelapse": {"type": "timelapse"}}})
    )
    plugin._queued_updates["targets"] = ["myplugin"]
    plugin._print_cancelled = True
    started = []
    plugin._queued_updates_timer_start = lambda: started.append(True)

    plugin.on_event(Events.MOVIE_DONE, {})

    assert started == []


@pytest.mark.parametrize(
    ("payload", "expected_threads"),
    [
        ({"new": False}, 0),
        ({"new": True}, 1),
        (None, 0),
    ],
)
def test_on_event_connectivity_changed(
    make_update_plugin, fake_threads, payload, expected_threads
):
    plugin = make_update_plugin()

    plugin.on_event(Events.CONNECTIVITY_CHANGED, payload)

    assert len(fake_threads.instances) == expected_threads


def test_on_event_ignores_unrelated_events(make_update_plugin, fake_threads):
    plugin = make_update_plugin()

    plugin.on_event("SomethingElse", {})

    assert fake_threads.instances == []


def test_queued_timer_task_runs_updates_at_zero(make_update_plugin):
    plugin = make_update_plugin()
    plugin._queued_updates = {"targets": ["myplugin"], "force": True}
    plugin._timeout_value = 1
    plugin._queued_updates_abort_timer = FakeTimer()
    performed = []
    plugin.perform_updates = lambda targets, force: performed.append((targets, force))

    plugin._queued_updates_timer_task()

    assert performed == [(["myplugin"], True)]
    assert plugin._queued_updates == {"targets": [], "force": True}


def test_queued_timer_task_counts_down(make_update_plugin):
    plugin = make_update_plugin()
    plugin._timeout_value = 3
    plugin._queued_updates = {"targets": ["myplugin"], "force": False}

    plugin._queued_updates_timer_task()

    assert plugin._timeout_value == 2
    assert messages(plugin, "queued_updates")[0]["data"]["timeout_value"] == 2
