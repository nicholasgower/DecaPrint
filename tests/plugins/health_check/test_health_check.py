"""Tests for the bundled health check plugin.

The plugin owns the orchestration of checks: registration, filtering by the
disabled list, the plugin hook for additional checks, aggregation of results and
the SimpleApi response.  The individual checks are tested where they contain
pure logic; checks that inspect the running instance are exercised through
fakes so the tests stay independent of the host machine.
"""

import logging
import sys
import types

import flask
import pytest
from packaging.version import parse
from werkzeug.exceptions import Forbidden

from octoprint.access.permissions import Permissions
from octoprint.plugins.health_check import HealthCheckPlugin
from octoprint.plugins.health_check.checks import (
    OK_RESULT,
    CheckResult,
    HealthCheck,
    Result,
)
from octoprint.plugins.health_check.checks.gtt_unusable import GttUnusableCheck
from octoprint.plugins.health_check.checks.octoprint_freshness import (
    _latest_per_minor,
    _newer_versions,
)
from octoprint.plugins.health_check.checks.plugin_timings import PluginTimingsCheck


class FakeSettings:
    def __init__(self, data=None):
        self.data = data or {}

    def _lookup(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def get(self, path, defaults=None, merged=False, asdict=False):
        try:
            return self._lookup(path)
        except (KeyError, TypeError):
            return defaults

    def get_boolean(self, path, default=False):
        value = self.get(path, default)
        return bool(value)

    def get_int(self, path, default=0):
        value = self.get(path, default)
        return int(value) if value is not None else default


class FakeCheck(HealthCheck):
    def __init__(self, key, result=Result.OK, context=None, error=None):
        super().__init__({})
        self.key = key
        self._result = result
        self._context = context or {}
        self._error = error
        self.calls = []

    def perform_check(self, force=False):
        self.calls.append(force)
        if self._error is not None:
            raise self._error
        return CheckResult(result=self._result, context=self._context)


class FakePermission:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


class FakePluginManager:
    def __init__(self, hooks=None):
        self.hooks = hooks or {}

    def get_hooks(self, hook):
        return self.hooks.get(hook, {})


@pytest.fixture
def settings():
    return FakeSettings(
        {
            "checks": {
                "filesystem_storage": {"issue_threshold": 95, "warning_threshold": 85},
                "python_eol": {
                    "url": "https://example.invalid/eol",
                    "ttl": 3600,
                    "fallback": {},
                },
            },
            "disabled": [],
            "ignore_info_results": False,
            "ignore_warning_results": False,
            "check_interval": 0,
        }
    )


@pytest.fixture
def plugin(settings):
    instance = HealthCheckPlugin()
    instance._settings = settings
    instance._plugin_manager = FakePluginManager()
    instance._logger = logging.getLogger("tests.health_check")
    instance._identifier = "health_check"
    instance._checks = {}
    return instance


@pytest.fixture
def allow_check(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_HEALTH_CHECK_CHECK", FakePermission(True)
    )


@pytest.fixture
def deny_check(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_HEALTH_CHECK_CHECK", FakePermission(False)
    )


# ~~ CheckResult / shared helpers


def test_check_result_defaults_to_ok():
    result = CheckResult()
    assert result.result == Result.OK.value
    assert result.context == {}


def test_check_result_hash_is_stable_and_context_sensitive():
    first = CheckResult(result=Result.WARNING, context={"a": 1})
    second = CheckResult(result=Result.WARNING, context={"a": 1})
    changed = CheckResult(result=Result.WARNING, context={"a": 2})

    assert first.hash == second.hash
    assert first.hash != changed.hash
    assert set(first.model_dump()) == {"result", "context", "hash"}


def test_base_health_check_returns_ok():
    assert HealthCheck().perform_check() is not None
    assert HealthCheck().perform_check().result == Result.OK.value
    assert OK_RESULT.result == Result.OK.value


def test_newer_versions_filters_prereleases_and_older_versions():
    versions = [parse(x) for x in ("1.0.0", "1.1.0", "1.1.1", "1.2.0rc1", "1.2.0")]

    assert [str(x) for x in _newer_versions(parse("1.1.0"), versions)] == [
        "1.2.0",
        "1.1.1",
    ]


def test_latest_per_minor_picks_highest_patch():
    versions = [parse(x) for x in ("1.0.0", "1.0.1", "1.0.2", "1.1.0", "1.1.1")]

    assert [str(x) for x in _latest_per_minor(versions)] == ["1.1.1", "1.0.2"]


def test_gtt_unusable_reports_info_when_tool_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "gcode_thumbnail_tool", None)

    result = GttUnusableCheck().perform_check()

    assert result.result == Result.INFO.value
    assert "exc" in result.context


def test_gtt_unusable_reports_ok_when_tool_is_installed(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "gcode_thumbnail_tool", types.ModuleType("gcode_thumbnail_tool")
    )

    result = GttUnusableCheck().perform_check()

    assert result.result == Result.OK.value
    assert result.context == {}


class FakeTimingsManager:
    def __init__(self, timings):
        self._timings = timings

    def get_plugin_timings(self):
        return {"window": {}, "timings": self._timings}


def test_plugin_timings_check_reports_slow_plugin_as_info(monkeypatch):
    slow = {
        "plugin": "slow_plugin",
        "name": "some.hook",
        "count": 3,
        "last_ms": 150.0,
        "p50_ms": 140.0,
        "p95_ms": 150.0,
        "max_ms": 150.0,
    }
    monkeypatch.setattr(
        "octoprint.plugin.plugin_manager", lambda: FakeTimingsManager([slow])
    )

    result = PluginTimingsCheck({"threshold_ms": 100}).perform_check()

    assert result.result == Result.INFO.value
    assert result.context == {"threshold_ms": 100.0, "plugins": [slow]}


def test_plugin_timings_check_is_ok_below_threshold(monkeypatch):
    fast = {
        "plugin": "fast_plugin",
        "name": "some.hook",
        "count": 3,
        "last_ms": 1.0,
        "p50_ms": 1.0,
        "p95_ms": 2.0,
        "max_ms": 2.0,
    }
    monkeypatch.setattr(
        "octoprint.plugin.plugin_manager", lambda: FakeTimingsManager([fast])
    )

    result = PluginTimingsCheck({"threshold_ms": 100}).perform_check()

    assert result.result == Result.OK.value
    assert result.context == {}


def test_plugin_timings_check_is_ok_without_plugin_manager(monkeypatch):
    def no_manager():
        raise ValueError("not initialized")

    monkeypatch.setattr("octoprint.plugin.plugin_manager", no_manager)

    result = PluginTimingsCheck().perform_check()

    assert result.result == Result.OK.value


# ~~ registration and filtering


def test_initialize_registers_default_checks(plugin):
    plugin._initialize_checks()

    assert set(plugin._checks) == {
        "octoprint_freshness",
        "python_eol",
        "filesystem_storage",
        "only_admins",
        "gtt_unusable",
        "event_handlers_shell",
        "plugin_timings",
    }
    assert plugin._checks["filesystem_storage"]._settings == {
        "issue_threshold": 95,
        "warning_threshold": 85,
    }


def test_initialize_skips_disabled_checks(plugin, settings):
    settings.data["disabled"] = ["filesystem_storage", "gtt_unusable"]

    plugin._initialize_checks()

    assert "filesystem_storage" not in plugin._checks
    assert "gtt_unusable" not in plugin._checks
    assert "only_admins" in plugin._checks


def test_initialize_registers_checks_from_plugin_hook(plugin):
    class HookCheck(HealthCheck):
        key = "plugin_check"

    plugin._plugin_manager = FakePluginManager(
        {
            "octoprint.plugin.health_check.get_additional_checks": {
                "myplugin": lambda: [HookCheck]
            }
        }
    )

    plugin._initialize_checks()

    assert "plugin_check" in plugin._checks


def test_initialize_ignores_disabled_plugin_checks(plugin, settings):
    class HookCheck(HealthCheck):
        key = "plugin_check"

    settings.data["disabled"] = ["plugin_check"]
    plugin._plugin_manager = FakePluginManager(
        {
            "octoprint.plugin.health_check.get_additional_checks": {
                "myplugin": lambda: [HookCheck]
            }
        }
    )

    plugin._initialize_checks()

    assert "plugin_check" not in plugin._checks


def test_initialize_continues_when_hook_raises(plugin, caplog):
    class HookCheck(HealthCheck):
        key = "plugin_check"

    def broken():
        raise RuntimeError("boom")

    plugin._plugin_manager = FakePluginManager(
        {
            "octoprint.plugin.health_check.get_additional_checks": {
                "broken": broken,
                "working": lambda: [HookCheck],
            }
        }
    )

    with caplog.at_level(logging.ERROR):
        plugin._initialize_checks()

    assert "plugin_check" in plugin._checks
    assert "Error while fetching additional health checks from broken" in caplog.text


# ~~ execution and result aggregation


def test_check_all_collects_results(plugin):
    plugin._checks = {
        "ok": FakeCheck("ok"),
        "warning": FakeCheck("warning", Result.WARNING, {"w": True}),
        "issue": FakeCheck("issue", Result.ISSUE, {"i": True}),
    }

    result = plugin.check_all()

    assert result["ok"].result == Result.OK.value
    assert result["warning"].result == Result.WARNING.value
    assert result["warning"].context == {"w": True}
    assert result["issue"].result == Result.ISSUE.value


def test_check_all_converts_none_to_ok(plugin):
    class NoneCheck(FakeCheck):
        def perform_check(self, force=False):
            return None

    plugin._checks = {"none": NoneCheck("none")}

    result = plugin.check_all()

    assert result["none"] == OK_RESULT


def test_check_all_skips_disabled_and_failing_checks(plugin, settings):
    settings.data["disabled"] = ["disabled"]
    plugin._checks = {
        "disabled": FakeCheck("disabled"),
        "failing": FakeCheck("failing", error=ValueError("nope")),
        "ok": FakeCheck("ok"),
    }

    result = plugin.check_all()

    assert "disabled" not in result
    assert "failing" not in result
    assert "ok" in result


def test_check_all_passes_force_flag(plugin):
    check = FakeCheck("ok")
    plugin._checks = {"ok": check}

    plugin.check_all(force=True)

    assert check.calls == [True]


# ~~ SimpleApi view


def test_api_returns_check_results(plugin, allow_check):
    plugin._checks = {"ok": FakeCheck("ok"), "warning": FakeCheck("w", Result.WARNING)}
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/health_check"):
        response = plugin.on_api_get(flask.request)
        data = response.get_json()

    assert set(data["health"]) == {"ok", "w"}
    assert data["health"]["ok"]["result"] == "ok"
    assert data["health"]["w"]["result"] == "warning"


def test_api_requires_permission(plugin, deny_check):
    plugin._checks = {}
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/health_check"):
        with pytest.raises(Forbidden):
            plugin.on_api_get(flask.request)


def test_api_force_refresh_parameter(plugin, allow_check):
    check = FakeCheck("ok")
    plugin._checks = {"ok": check}
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/health_check?refresh=true"):
        plugin.on_api_get(flask.request)

    assert check.calls == [True]


def test_api_hides_info_and_warning_results_when_configured(
    plugin, allow_check, settings
):
    settings.data["ignore_info_results"] = True
    settings.data["ignore_warning_results"] = True
    plugin._checks = {
        "ok": FakeCheck("ok"),
        "info": FakeCheck("info", Result.INFO),
        "warning": FakeCheck("warning", Result.WARNING),
        "issue": FakeCheck("issue", Result.ISSUE),
    }
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/health_check"):
        data = plugin.on_api_get(flask.request).get_json()

    assert set(data["health"]) == {"ok", "issue"}


def test_api_is_protected(plugin):
    assert plugin.is_api_protected() is True


# ~~ other plugin contracts


def test_additional_permission_definition(plugin):
    definitions = plugin.get_additional_permissions()

    assert len(definitions) == 1
    definition = definitions[0]
    assert definition["key"] == "CHECK"
    assert definition["roles"] == ["check"]


def test_custom_events(plugin):
    assert plugin.register_custom_events() == ["update_healthcheck"]


def test_settings_defaults_and_restricted_paths(plugin):
    defaults = plugin.get_settings_defaults()

    assert defaults["check_interval"] == 60
    assert defaults["disabled"] == []
    assert defaults["checks"]["filesystem_storage"]["issue_threshold"] == 95
    assert defaults["checks"]["plugin_timings"]["threshold_ms"] == 100

    restricted = plugin.get_settings_restricted_paths()
    assert ["disabled"] in restricted["never"]
    assert ["checks", "python_eol"] in restricted["never"]
    assert ["ignore_info_results"] in restricted[Permissions.SETTINGS]


def test_systeminfo_bundle_report(plugin):
    plugin._checks = {
        "ok": FakeCheck("ok"),
        "issue": FakeCheck("issue", Result.ISSUE, {"reason": "broken"}),
    }
    files = plugin.get_additional_bundle_files()
    report = files["plugin_health_check_report.log"]()

    assert "Health Check Report" in report
    assert "- ok: ok" in report
    assert "- issue: issue" in report
    assert "broken" in report
