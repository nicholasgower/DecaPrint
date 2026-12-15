"""Coverage for health check internals that inspect the running instance.

Individual checks are exercised with mocked subprocess/disk/network inputs and
the plugin orchestration is checked for result shape, filtering, logging and
settings updates.
"""

import datetime
import logging
import shutil
from types import SimpleNamespace
from unittest import mock

import flask
import pytest
import requests
from packaging.version import parse

import octoprint.plugins.health_check as health_check_module
from octoprint.access.permissions import Permissions
from octoprint.plugin import PluginSettings
from octoprint.plugins.health_check import HealthCheckPlugin
from octoprint.plugins.health_check.checks import (
    OK_RESULT,
    CheckResult,
    HealthCheck,
    Result,
)
from octoprint.plugins.health_check.checks import octoprint_freshness as freshness_module
from octoprint.plugins.health_check.checks import python_eol as python_eol_module
from octoprint.plugins.health_check.checks.filesystem_storage import (
    FilesystemStorageCheck,
)
from octoprint.plugins.health_check.checks.octoprint_freshness import (
    OctoPrintFreshnessCheck,
)
from octoprint.plugins.health_check.checks.only_admins import OnlyAdminsCheck
from octoprint.plugins.health_check.checks.python_eol import PythonEolHealthCheck


class FakeSettings:
    def __init__(self, data=None):
        self.data = data if data is not None else {}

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


def make_settings(**overrides):
    data = {
        "checks": {
            "filesystem_storage": {"issue_threshold": 95, "warning_threshold": 85},
            "python_eol": {"url": None, "ttl": 0, "fallback": {}},
        },
        "disabled": [],
        "ignore_info_results": False,
        "ignore_warning_results": False,
        "check_interval": 0,
    }
    data.update(overrides)
    return FakeSettings(data)


def make_plugin(settings=None):
    instance = HealthCheckPlugin()
    instance._identifier = "health_check"
    instance._settings = settings or make_settings()
    instance._plugin_manager = mock.MagicMock()
    instance._plugin_manager.get_hooks.return_value = {}
    instance._logger = logging.getLogger("tests.health_check_edges")
    instance._checks = {}
    return instance


class FakeRepeatedTimer:
    instances = []

    def __init__(self, interval, function, run_first=False):
        self.interval = interval
        self.function = function
        self.run_first = run_first
        self.started = False
        FakeRepeatedTimer.instances.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def allow_check(monkeypatch):
    monkeypatch.setitem(
        Permissions.permissions, "PLUGIN_HEALTH_CHECK_CHECK", FakePermission(True)
    )


@pytest.fixture
def plugin(settings_manager):
    instance = HealthCheckPlugin()
    instance._identifier = "health_check"
    instance._settings = PluginSettings(
        settings_manager, "health_check", defaults=instance.get_settings_defaults()
    )
    instance._plugin_manager = mock.MagicMock()
    instance._plugin_manager.get_hooks.return_value = {}
    instance._logger = mock.MagicMock()
    instance._checks = {}
    return instance


def test_initialize_starts_background_timer_for_positive_interval(monkeypatch):
    settings = make_settings(check_interval=15)
    instance = make_plugin(settings)
    instance._initialize_checks = mock.Mock()
    FakeRepeatedTimer.instances = []
    monkeypatch.setattr(health_check_module, "RepeatedTimer", FakeRepeatedTimer)

    instance.initialize()

    instance._initialize_checks.assert_called_once_with()
    assert len(FakeRepeatedTimer.instances) == 1
    timer = FakeRepeatedTimer.instances[0]
    assert timer.interval == 15 * 60
    assert timer.function == instance._background_check
    assert timer.run_first is True
    assert timer.started is True
    assert instance._background_check_timer is timer


@pytest.mark.parametrize("interval", [0, -1])
def test_initialize_skips_timer_for_non_positive_interval(monkeypatch, interval):
    settings = make_settings(check_interval=interval)
    instance = make_plugin(settings)
    instance._initialize_checks = mock.Mock()
    repeated_timer = mock.Mock()
    monkeypatch.setattr(health_check_module, "RepeatedTimer", repeated_timer)

    instance.initialize()

    repeated_timer.assert_not_called()
    assert instance._background_check_timer is None


def test_check_all_logs_exception_and_keeps_other_results(caplog):
    instance = make_plugin()
    instance._logger = logging.getLogger("tests.health_check_errors")
    instance._checks = {
        "failing": FakeCheck("failing", error=ValueError("broken check")),
        "ok": FakeCheck("ok"),
    }

    with caplog.at_level(logging.ERROR):
        result = instance.check_all()

    assert set(result) == {"ok"}
    assert result["ok"] == OK_RESULT
    assert "Exception while running health check failing" in caplog.text


def test_check_all_skips_checks_disabled_after_initialization():
    settings = make_settings()
    instance = make_plugin(settings)
    check = FakeCheck("late")
    instance._checks = {"late": check}
    settings.data["disabled"] = ["late"]

    assert instance.check_all() == {}
    assert check.calls == []


def test_background_check_logs_issues_and_warnings():
    instance = make_plugin()
    instance._logger = mock.MagicMock()
    instance._checks = {
        "ok": FakeCheck("ok"),
        "info": FakeCheck("info", Result.INFO),
        "warning": FakeCheck("warning", Result.WARNING, {"w": True}),
        "issue": FakeCheck("issue", Result.ISSUE, {"i": True}),
    }

    instance._background_check(force=True)

    instance._logger.warning.assert_called_once()
    message = instance._logger.warning.call_args.args[0]
    assert "Health check detected problems!" in message
    assert "Issues:" in message
    assert "  - issue: {'i': True}" in message
    assert "Warnings:" in message
    assert "  - warning: {'w': True}" in message
    assert "  - ok:" not in message
    assert "  - info:" not in message
    assert all(check.calls == [True] for check in instance._checks.values())


def test_background_check_does_not_log_without_issues_or_warnings():
    instance = make_plugin()
    instance._logger = mock.MagicMock()
    instance._checks = {
        "ok": FakeCheck("ok"),
        "info": FakeCheck("info", Result.INFO),
    }

    instance._background_check()

    instance._logger.warning.assert_not_called()


def test_api_result_shape_hash_and_partial_warning_filter(plugin, allow_check):
    plugin._settings.set(["ignore_warning_results"], True)
    plugin._checks = {
        "ok": FakeCheck("ok"),
        "warning": FakeCheck("warning", Result.WARNING, {"w": True}),
        "info": FakeCheck("info", Result.INFO, {"i": True}),
        "issue": FakeCheck("issue", Result.ISSUE, {"broken": True}),
    }
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/health_check?refresh=false"):
        response = plugin.on_api_get(flask.request)
        data = response.get_json()

    assert set(data["health"]) == {"ok", "info", "issue"}
    for entry in data["health"].values():
        assert set(entry) == {"result", "context", "hash"}
        assert len(entry["hash"]) == 40
    assert data["health"]["issue"]["context"] == {"broken": True}
    assert plugin._checks["issue"].calls == [False]


def test_api_refresh_accepts_numeric_true(plugin, allow_check):
    check = FakeCheck("ok")
    plugin._checks = {"ok": check}
    app = flask.Flask(__name__)

    with app.test_request_context("/api/plugin/health_check?refresh=1"):
        plugin.on_api_get(flask.request)

    assert check.calls == [True]


def test_settings_save_pushes_settings_to_existing_checks(plugin):
    class RecordingCheck(HealthCheck):
        key = "filesystem_storage"

        def __init__(self):
            super().__init__({})
            self.settings_updates = []

        def update_settings(self, settings=None):
            self.settings_updates.append(settings)

    check = RecordingCheck()
    plugin._checks = {check.key: check}

    plugin.on_settings_save({"ignore_info_results": True})

    assert plugin._settings.get_boolean(["ignore_info_results"]) is True
    assert len(check.settings_updates) == 1
    assert check.settings_updates[0]["issue_threshold"] == 95


def test_bundle_report_includes_only_non_ok_context(plugin):
    plugin._checks = {
        "ok": FakeCheck("ok", context={"ignored": True}),
        "warning": FakeCheck("warning", Result.WARNING, {"reason": "soon"}),
    }
    files = plugin.get_additional_bundle_files()
    report = files["plugin_health_check_report.log"]()

    assert "Health Check Report" in report
    assert "- ok: ok" in report
    assert "ignored" not in report
    assert "- warning: warning" in report
    assert "Context:" in report
    assert '"reason": "soon"' in report


def test_health_check_base_update_settings():
    check = HealthCheck()
    assert check.key == "dummy"

    check.update_settings({"a": 1})
    assert check._settings == {"a": 1}

    check.update_settings(None)
    assert check._settings == {}


def test_check_result_serializes_enum_and_context():
    dumped = CheckResult(result=Result.WARNING, context={"x": 1}).model_dump()

    assert dumped["result"] == "warning"
    assert dumped["context"] == {"x": 1}
    assert isinstance(dumped["hash"], str)
    assert len(dumped["hash"]) == 40


def test_only_admins_check(monkeypatch):
    import octoprint.server

    class FakeUser:
        def __init__(self, active, admin):
            self.is_active = active
            self.admin = admin

        def has_permission(self, permission):
            return self.admin

    class FakeUserManager:
        def __init__(self, users):
            self.users = users

        def get_all_users(self):
            return self.users

    check = OnlyAdminsCheck()

    monkeypatch.setattr(
        octoprint.server,
        "userManager",
        FakeUserManager([FakeUser(True, True)]),
    )
    only_admins = check.perform_check()
    assert only_admins.result == Result.INFO.value
    assert only_admins.context == {}

    monkeypatch.setattr(
        octoprint.server,
        "userManager",
        FakeUserManager([FakeUser(True, True), FakeUser(True, False)]),
    )
    with_operator = check.perform_check()
    assert with_operator.result == Result.OK.value

    monkeypatch.setattr(
        octoprint.server,
        "userManager",
        FakeUserManager([FakeUser(True, True), FakeUser(False, False)]),
    )
    only_active_admin = check.perform_check()
    assert only_active_admin.result == Result.INFO.value


@pytest.mark.parametrize(
    "used,free,expected_result,expected_percent",
    [
        (50, 50, Result.OK, 50.0),
        (90, 10, Result.WARNING, 90.0),
        (97, 3, Result.ISSUE, 97.0),
        (0, 0, Result.OK, 0.0),
    ],
)
def test_filesystem_storage_check_thresholds_and_zero_usable(
    monkeypatch, used, free, expected_result, expected_percent
):
    import octoprint.settings

    class FakeCoreSettings:
        def getBaseFolder(self, folder, **kwargs):
            return "/fake/folder"

    monkeypatch.setattr(octoprint.settings, "settings", lambda: FakeCoreSettings())
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda path: SimpleNamespace(used=used, free=free, total=used + free),
    )
    check = FilesystemStorageCheck({"issue_threshold": 95, "warning_threshold": 85})

    result = check.perform_check()

    assert result.result == expected_result.value
    assert result.context
    assert set(result.context.values()) == {expected_percent}


def test_python_eol_offline_uses_fallback_and_caches(monkeypatch):
    import octoprint.server

    connectivity = SimpleNamespace(online=False)
    monkeypatch.setattr(octoprint.server, "connectivityChecker", connectivity)
    request = mock.Mock(side_effect=AssertionError("must not touch network"))
    monkeypatch.setattr(requests, "get", request)
    fallback = {"3.15": {"date": "2030-01-01", "last_octoprint": "2.0.*"}}
    check = PythonEolHealthCheck(
        {"url": "https://example.invalid/eol", "ttl": 3600, "fallback": fallback}
    )

    first = check._get_eol_data()
    second = check._get_eol_data()

    assert first == fallback
    assert second == fallback
    request.assert_not_called()


def test_python_eol_fetches_online_data_and_supports_force(monkeypatch):
    import octoprint.server

    connectivity = SimpleNamespace(online=True)
    monkeypatch.setattr(octoprint.server, "connectivityChecker", connectivity)
    response = mock.Mock()
    response.json.return_value = {"3.15": {"date": "2030-01-01"}}
    get = mock.Mock(return_value=response)
    monkeypatch.setattr(requests, "get", get)
    fallback = {"3.15": {"date": "2030-01-01"}}
    check = PythonEolHealthCheck(
        {"url": "https://example.invalid/eol", "ttl": 3600, "fallback": fallback}
    )

    result = check._get_eol_data()
    assert result == response.json.return_value
    assert get.call_count == 1
    response.raise_for_status.assert_called_once()
    request_args, request_kwargs = get.call_args
    assert request_args[0] == "https://example.invalid/eol"
    assert request_kwargs["timeout"] == (3.05, 7)
    assert "OctoPrint/" in request_kwargs["headers"]["User-Agent"]

    response.json.return_value = {"3.16": {"date": "2031-01-01"}}
    result = check._get_eol_data(force=True)
    assert result == {"3.16": {"date": "2031-01-01"}}
    assert get.call_count == 2


def test_python_eol_network_failure_uses_fallback(monkeypatch):
    import octoprint.server

    connectivity = SimpleNamespace(online=True)
    monkeypatch.setattr(octoprint.server, "connectivityChecker", connectivity)
    response = mock.Mock()
    response.raise_for_status.side_effect = RuntimeError("http error")
    monkeypatch.setattr(requests, "get", mock.Mock(return_value=response))
    fallback = {"3.15": {"date": "2030-01-01"}}
    check = PythonEolHealthCheck(
        {"url": "https://example.invalid/eol", "ttl": 3600, "fallback": fallback}
    )

    assert check._get_eol_data() == fallback


def test_python_eol_missing_settings_returns_none(monkeypatch):
    import octoprint.server

    monkeypatch.setattr(
        octoprint.server, "connectivityChecker", SimpleNamespace(online=False)
    )
    check = PythonEolHealthCheck(
        {"url": "https://example.invalid/eol", "ttl": None, "fallback": {}}
    )

    assert check._get_eol_data() is None


def test_python_eol_perform_check_soon_warning_and_issue(monkeypatch):
    import octoprint.server

    monkeypatch.setattr(
        octoprint.server, "connectivityChecker", SimpleNamespace(online=False)
    )
    monkeypatch.setattr(
        python_eol_module,
        "sys",
        SimpleNamespace(version_info=SimpleNamespace(major=3, minor=15)),
    )
    today = datetime.date.today()

    def make_check(date_value):
        return PythonEolHealthCheck(
            {
                "url": "https://example.invalid/eol",
                "ttl": 3600,
                "fallback": {
                    "3.15": {
                        "date": date_value.isoformat(),
                        "last_octoprint": "2.0.*",
                    }
                },
            }
        )

    warning = make_check(today + datetime.timedelta(days=150)).perform_check()
    assert warning.result == Result.WARNING.value
    assert warning.context["date"] == (today + datetime.timedelta(days=150)).isoformat()
    assert warning.context["soon"] is True
    assert warning.context["last_octoprint"] == "2.0.*"

    issue_date = today - datetime.timedelta(days=1)
    issue = make_check(issue_date).perform_check()
    assert issue.result == Result.ISSUE.value
    assert issue.context["soon"] is False
    assert issue.context["date"] == issue_date.isoformat()

    far_future = make_check(today + datetime.timedelta(days=500)).perform_check()
    assert far_future is None

    unknown_version = PythonEolHealthCheck(
        {
            "url": "https://example.invalid/eol",
            "ttl": 3600,
            "fallback": {"3.1": {"date": today.isoformat()}},
        }
    ).perform_check()
    assert unknown_version is None


def test_octoprint_freshness_reports_warning_with_two_newer_versions(monkeypatch):
    import octoprint.util.version

    monkeypatch.setattr(
        octoprint.util.version,
        "get_octoprint_version",
        lambda **kwargs: parse("1.0.0"),
    )
    monkeypatch.setattr(
        freshness_module,
        "_fetch_versions",
        lambda: [parse(v) for v in ("1.0.0", "1.1.0", "1.1.1", "1.2.0rc1")],
    )
    check = OctoPrintFreshnessCheck()

    result = check.perform_check()

    assert result.result == Result.WARNING.value
    assert result.context == {
        "version": "1.0.0",
        "newer": ["1.1.1", "1.1.0"],
        "latest": ["1.1.1"],
    }


def test_octoprint_freshness_up_to_date_unknown_and_force(monkeypatch):
    import octoprint.util.version

    versions = [parse("1.0.0")]
    fetch = mock.Mock(side_effect=lambda: list(versions))
    monkeypatch.setattr(freshness_module, "_fetch_versions", fetch)
    monkeypatch.setattr(
        octoprint.util.version,
        "get_octoprint_version",
        lambda **kwargs: parse("1.0.0"),
    )
    check = OctoPrintFreshnessCheck()

    assert check.perform_check() is None
    assert fetch.call_count == 1
    assert check.perform_check() is None
    assert fetch.call_count == 1

    versions[:] = [parse(v) for v in ("1.0.0", "1.1.0", "1.1.1")]
    result = check.perform_check(force=True)
    assert result.result == Result.WARNING.value
    assert fetch.call_count == 2

    check = OctoPrintFreshnessCheck()
    fetch.reset_mock()
    monkeypatch.setattr(
        octoprint.util.version,
        "get_octoprint_version",
        lambda **kwargs: parse("0+unknown"),
    )
    assert check.perform_check() is None
    fetch.assert_not_called()


def test_octoprint_freshness_versions_property_is_cached(monkeypatch):
    fetch = mock.Mock(return_value=[parse("1.0.0")])
    monkeypatch.setattr(freshness_module, "_fetch_versions", fetch)
    check = OctoPrintFreshnessCheck()

    first = check.versions
    second = check.versions

    assert first is second
    assert fetch.call_count == 1


def test_fetch_versions_parses_pypi_response_and_propagates_errors(monkeypatch):
    response = mock.Mock()
    response.json.return_value = {"versions": ["1.0.0", "1.1.0rc1"]}
    get = mock.Mock(return_value=response)
    monkeypatch.setattr(requests, "get", get)

    versions = freshness_module._fetch_versions()

    assert [str(v) for v in versions] == ["1.0.0", "1.1.0rc1"]
    assert get.call_args.args[0] == "https://pypi.org/simple/octoprint"
    assert (
        get.call_args.kwargs["headers"]["Accept"] == "application/vnd.pypi.simple.v1+json"
    )
    response.raise_for_status.assert_called_once()

    response.raise_for_status.side_effect = RuntimeError("pypi down")
    with pytest.raises(RuntimeError, match="pypi down"):
        freshness_module._fetch_versions()
