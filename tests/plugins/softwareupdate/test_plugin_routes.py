"""Blueprint route preconditions and responses of the software update plugin."""

import inspect
import json

import flask
import pytest

import octoprint.plugins.softwareupdate as softwareupdate_module
from octoprint.access.permissions import Permissions
from octoprint.plugins.softwareupdate import exceptions


class FakePermission:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def can(self):
        return self.allowed


@pytest.fixture
def routes(make_update_plugin, monkeypatch):
    plugin = make_update_plugin()
    for key in (
        "PLUGIN_SOFTWAREUPDATE_CHECK",
        "PLUGIN_SOFTWAREUPDATE_UPDATE",
        "PLUGIN_SOFTWAREUPDATE_CONFIGURE",
    ):
        monkeypatch.setitem(Permissions.permissions, key, FakePermission())
    plugin._storage_info = {
        "python": {"total": 100, "free": 50, "used": 50},
        "plugins": {"total": 100, "free": 40, "used": 60},
        "temp": None,
    }
    plugin._environment_versions = {"python": "3.15.2", "pip": "24.0"}
    plugin._version_cache_timestamp = 1234
    return plugin


def call_route(plugin, name, **kwargs):
    func = getattr(plugin, name)
    func = getattr(func, "__func__", func)
    return inspect.unwrap(func)(plugin, **kwargs)


@pytest.fixture
def plugin(routes):
    return routes


def request(method, path, **kwargs):
    app = flask.Flask(__name__)
    app.config["BABEL_DEFAULT_LOCALE"] = "en"
    from flask_babel import Babel

    Babel(app)
    return app.test_request_context(path, method=method, **kwargs)


def test_check_reports_update_possible(plugin, monkeypatch):
    information = {"myplugin": {"updateAvailable": True}}
    calls = []

    def versions(check_targets=None, force=False):
        calls.append((check_targets, force))
        return information, True, True

    monkeypatch.setattr(plugin, "get_current_versions", versions)

    with request("GET", "/check?targets=myplugin&force=true"):
        response = call_route(plugin, "check_for_update")

    data = response.get_json()
    assert calls == [(["myplugin"], True)]
    assert data["status"] == "updatePossible"
    assert data["information"] == information
    assert data["timestamp"] == 1234
    assert [entry["name"] for entry in data["storage"]["free"]] == [
        "Python package installation folder",
        "Plugin folder",
    ]
    assert data["environment"]["supported"] is True
    assert {v["name"] for v in data["environment"]["versions"]} == {
        "Python",
        "pip",
        "setuptools",
    }


def test_check_without_targets_checks_all(plugin, monkeypatch):
    calls = []
    monkeypatch.setattr(
        plugin,
        "get_current_versions",
        lambda check_targets=None, force=False: (
            calls.append(check_targets) or ({}, True, False)
        ),
    )

    with request("GET", "/check"):
        response = call_route(plugin, "check_for_update")

    assert calls == [None]
    assert response.get_json()["status"] == "updateAvailable"


def test_check_reports_update_in_progress(plugin, monkeypatch):
    plugin._update_in_progress = True
    monkeypatch.setattr(plugin, "get_current_versions", lambda **kwargs: ({}, True, True))

    with request("GET", "/check"):
        response = call_route(plugin, "check_for_update")

    assert response.get_json()["status"] == "inProgress"


def test_check_reports_configuration_error(plugin, monkeypatch):
    def broken(**kwargs):
        raise exceptions.ConfigurationInvalid("bad config")

    monkeypatch.setattr(plugin, "get_current_versions", broken)

    with request("GET", "/check"), pytest.raises(Exception) as exc:
        call_route(plugin, "check_for_update")

    assert getattr(exc.value, "code", None) == 500


@pytest.mark.parametrize(
    ("setup", "code", "description"),
    [
        (
            lambda plugin: setattr(
                plugin, "_get_throttled", lambda: {"current_issue": True}
            ),
            409,
            "throttled",
        ),
        (
            lambda plugin: setattr(plugin, "_environment_supported", False),
            409,
            "not supported",
        ),
        (
            lambda plugin: setattr(plugin, "_storage_sufficient", False),
            409,
            "free disk space",
        ),
    ],
)
def test_perform_update_refusals(plugin, setup, code, description):
    setup(plugin)

    with (
        request(
            "POST",
            "/update",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"targets": ["myplugin"]}),
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "perform_update")

    assert getattr(exc.value, "code", None) == code
    assert description in exc.value.description


def test_perform_update_requires_json(plugin):
    with (
        request("POST", "/update", headers={"Content-Type": "text/plain"}),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "perform_update")

    assert getattr(exc.value, "code", None) == 400


def test_perform_update_rejects_invalid_json(plugin):
    with (
        request(
            "POST",
            "/update",
            headers={"Content-Type": "application/json"},
            data="{not json",
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "perform_update")

    assert getattr(exc.value, "code", None) == 400


def test_perform_update_queues_while_printing(plugin):
    plugin._printer.printing = True
    plugin._queued_updates = {"targets": ["other"], "force": True}

    with request(
        "POST",
        "/update",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"targets": ["myplugin"]}),
    ):
        body, status = call_route(plugin, "perform_update")

    assert status == 202
    assert sorted(body.get_json()["queued"]) == ["myplugin", "other"]


def test_perform_update_starts_updates(plugin, monkeypatch):
    calls = []
    monkeypatch.setattr(
        plugin,
        "perform_updates",
        lambda targets=None, force=False: (
            calls.append((targets, force)) or (["myplugin"], {"myplugin": "My Plugin"})
        ),
    )

    with request(
        "POST",
        "/update",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"targets": ["myplugin"], "force": True}),
    ):
        response = call_route(plugin, "perform_update")

    assert calls == [(["myplugin"], True)]
    assert response.get_json() == {
        "order": ["myplugin"],
        "checks": {"myplugin": "My Plugin"},
    }


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda plugin: setattr(plugin, "_update_in_progress", True), 409),
        (lambda plugin: setattr(plugin._printer, "printing", True), 409),
        (lambda plugin: setattr(plugin, "_environment_supported", False), 409),
        (lambda plugin: setattr(plugin, "_storage_sufficient", False), 409),
        (lambda plugin: setattr(plugin._connectivity_checker, "online", False), 409),
    ],
)
def test_switch_source_refusals(plugin, monkeypatch, setup, code):
    monkeypatch.setattr(softwareupdate_module.sys, "platform", "linux")
    setup(plugin)

    with (
        request(
            "POST",
            "/switch",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"source": "octoprint"}),
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "switch_source")

    assert getattr(exc.value, "code", None) == code


def test_switch_source_refuses_on_windows(plugin, monkeypatch):
    monkeypatch.setattr(softwareupdate_module.sys, "platform", "win32")

    with (
        request(
            "POST",
            "/switch",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"source": "octoprint"}),
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "switch_source")

    assert getattr(exc.value, "code", None) == 409
    assert "Windows" in exc.value.description


@pytest.mark.parametrize(
    ("source", "installed", "code"),
    [
        ("nonsense", "decaprint", 400),
        ("decaprint", "decaprint", 409),
    ],
)
def test_switch_source_rejects_unknown_or_installed(
    plugin, monkeypatch, source, installed, code
):
    monkeypatch.setattr(softwareupdate_module.sys, "platform", "linux")
    monkeypatch.setattr(
        softwareupdate_module.sources, "installed_source", lambda: installed
    )

    with (
        request(
            "POST",
            "/switch",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"source": source}),
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "switch_source")

    assert getattr(exc.value, "code", None) == code


def test_switch_source_installs_plugin_and_starts_update(plugin, monkeypatch):
    monkeypatch.setattr(softwareupdate_module.sys, "platform", "linux")
    monkeypatch.setattr(
        softwareupdate_module.sources, "installed_source", lambda: "decaprint"
    )
    plugin._ensure_switch_plugin = lambda: (True, "ok")
    monkeypatch.setattr(
        plugin, "perform_updates", lambda targets=None, force=False: (["octoprint"], {})
    )

    with request(
        "POST",
        "/switch",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"source": "octoprint"}),
    ):
        response = call_route(plugin, "switch_source")

    assert plugin._settings.get(["checks", "octoprint"]) == {"source": "octoprint"}
    assert response.get_json()["order"] == ["octoprint"]


def test_switch_source_reports_plugin_install_failure(plugin, monkeypatch):
    monkeypatch.setattr(softwareupdate_module.sys, "platform", "linux")
    monkeypatch.setattr(
        softwareupdate_module.sources, "installed_source", lambda: "decaprint"
    )
    plugin._ensure_switch_plugin = lambda: (False, "not writable")

    with (
        request(
            "POST",
            "/switch",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"source": "octoprint"}),
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "switch_source")

    assert getattr(exc.value, "code", None) == 409
    assert "not writable" in exc.value.description


def test_cancel_queued_subset_and_timer(plugin):
    class Timer:
        cancelled = False

        def cancel(self):
            self.cancelled = True

    timer = Timer()
    plugin._queued_updates = {"targets": ["a", "b"], "force": True}
    plugin._queued_updates_abort_timer = timer

    with request(
        "POST",
        "/update/queued",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"command": "cancel", "targets": ["a"]}),
    ):
        body, status = call_route(plugin, "cancel_queued")

    assert status == 202
    assert body.get_json()["queued"] == ["b"]
    assert timer.cancelled is False

    with request(
        "POST",
        "/update/queued",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"command": "cancel"}),
    ):
        body, status = call_route(plugin, "cancel_queued")

    assert body.get_json()["queued"] == []
    assert timer.cancelled is True
    assert plugin._queued_updates_abort_timer is None


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ("{not json", 400),
        (json.dumps({"command": "nonsense"}), 400),
    ],
)
def test_cancel_queued_rejects_bad_requests(plugin, payload, code):
    with (
        request(
            "POST",
            "/update/queued",
            headers={"Content-Type": "application/json"},
            data=payload,
        ),
        pytest.raises(Exception) as exc,
    ):
        call_route(plugin, "cancel_queued")

    assert getattr(exc.value, "code", None) == code


def test_configure_update_sets_channel_and_disabled(plugin, monkeypatch):
    checks = {
        "myplugin": {
            "type": "github_release",
            "displayName": "My Plugin",
            "stable_branch": {"branch": "stable"},
            "prerelease_branches": [{"branch": "devel"}],
        }
    }
    monkeypatch.setattr(plugin, "_get_configured_checks", lambda: checks)

    with request(
        "POST",
        "/configure",
        headers={"Content-Type": "application/json"},
        data=json.dumps(
            {
                "myplugin": {"channel": "devel", "disabled": "true"},
                "unknown": {"disabled": "true"},
            }
        ),
    ):
        response = call_route(plugin, "configure_update")

    assert response[1] == 204
    assert plugin._settings.get(["checks", "myplugin"]) == {
        "prerelease": True,
        "prerelease_channel": "devel",
        "disabled": True,
    }
    assert plugin._settings.saved >= 1


def test_configure_update_ignores_unknown_check_type(plugin, monkeypatch):
    def broken(target, check):
        raise exceptions.UnknownCheckType()

    monkeypatch.setattr(plugin, "_get_configured_checks", lambda: {"broken": {}})
    monkeypatch.setattr(plugin, "_populated_check", broken)

    with request(
        "POST",
        "/configure",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"broken": {"disabled": "true"}}),
    ):
        response = call_route(plugin, "configure_update")

    assert response[1] == 204
    assert plugin._settings.get(["checks", "broken"]) is None
