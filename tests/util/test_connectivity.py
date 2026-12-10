import logging
import time
from types import SimpleNamespace

import pytest

import octoprint.util
import octoprint.util.connectivity as connectivity


class FakeRepeatedTimer:
    """Records creation instead of starting a thread."""

    instances = []

    def __init__(self, interval, function, run_first=False):
        self.interval = interval
        self.function = function
        self.run_first = run_first
        self.started = False
        self.cancelled = False
        FakeRepeatedTimer.instances.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def env(monkeypatch):
    state = {
        "reachable": True,
        "resolved": ["192.0.2.1"],
        "reachable_results": None,
        "sleeps": [],
    }
    calls = {"reachable": [], "resolve": []}

    def server_reachable(host, port=None):
        calls["reachable"].append((host, port))
        if state["reachable_results"] is not None:
            return state["reachable_results"].pop(0)
        return state["reachable"]

    def resolve_host(name):
        calls["resolve"].append(name)
        return state["resolved"]

    FakeRepeatedTimer.instances = []
    monkeypatch.setattr(octoprint.util, "RepeatedTimer", FakeRepeatedTimer)
    monkeypatch.setattr(connectivity, "server_reachable", server_reachable)
    monkeypatch.setattr(connectivity, "resolve_host", resolve_host)
    # Patch the module's reference, not time.sleep itself: patching the global
    # function would also record sleeps from unrelated threads in this process.
    monkeypatch.setattr(
        connectivity, "time", SimpleNamespace(sleep=state["sleeps"].append)
    )
    return state, calls


def make_checker(**kwargs):
    params = {"interval": 10, "host": "example.com", "port": 443}
    params.update(kwargs)
    return connectivity.ConnectivityChecker(**params)


def test_unrelated_sleeps_are_not_recorded(env):
    state, _ = env

    # the checker's sleeps are fake, everyone else's are real and unrecorded
    time.sleep(0.01)

    assert state["sleeps"] == []


def test_disabled_means_online_without_checking(env):
    state, calls = env

    checker = make_checker(enabled=False)

    assert checker.online
    assert checker.check_immediately()
    assert calls == {"reachable": [], "resolve": []}
    assert FakeRepeatedTimer.instances == []


def test_enabled_starts_repeated_check(env):
    checker = make_checker()

    assert len(FakeRepeatedTimer.instances) == 1
    timer = FakeRepeatedTimer.instances[0]
    assert timer.started
    assert timer.interval == 10
    assert timer.run_first
    assert checker.check_immediately()


def test_reachable_and_resolvable_is_online(env):
    state, calls = env
    checker = make_checker(name="example.com")

    assert checker.check_immediately()

    assert checker.online
    assert calls["reachable"] == [("example.com", 443)]
    assert calls["resolve"] == ["example.com"]
    assert checker.as_dict() == {
        "online": True,
        "enabled": True,
        "connection_ok": True,
        "connection_check": "example.com:443",
        "resolution_ok": True,
        "resolution_check": "example.com",
    }


def test_unreachable_is_offline_after_three_attempts(env):
    state, calls = env
    state["reachable"] = False
    changes = []
    checker = make_checker(
        on_change=lambda *args, **kwargs: changes.append((args, kwargs))
    )

    assert not checker.check_immediately()

    assert len(calls["reachable"]) == 3
    # no sleep after the last attempt: it would only delay the offline verdict
    assert state["sleeps"] == [1.0, 1.0]
    assert not checker.online
    # the checker starts offline when enabled, so staying offline is no change
    assert changes == []


def test_unresolvable_name_is_offline(env):
    state, _ = env
    state["resolved"] = []
    checker = make_checker(name="unresolvable.invalid")

    assert not checker.check_immediately()
    assert not checker.as_dict()["resolution_ok"]
    assert checker.as_dict()["resolution_check"] == "unresolvable.invalid"


def test_transient_failure_recovers(env):
    state, calls = env
    state["reachable_results"] = [False, False, True]
    changes = []
    checker = make_checker(
        on_change=lambda old, new, **kwargs: changes.append((old, new))
    )

    assert checker.check_immediately()

    assert state["sleeps"] == [1.0, 1.0]
    assert len(calls["reachable"]) == 3
    assert checker.online
    assert changes == [(False, True)]


def test_change_is_only_reported_when_state_changes(env):
    changes = []
    checker = make_checker(
        on_change=lambda old, new, **kwargs: changes.append((old, new))
    )

    checker.check_immediately()
    checker.check_immediately()

    assert changes == [(False, True)]


def test_force_offline_wins_over_reachable(env):
    changes = []
    checker = make_checker(
        force_offline=True,
        on_change=lambda old, new, **kwargs: changes.append((old, new)),
    )

    assert not checker.check_immediately()
    assert checker.forced_offlined
    assert changes == []


def test_disabling_restores_online_and_cancels_timer(env):
    changes = []
    checker = make_checker(
        on_change=lambda old, new, **kwargs: changes.append((old, new))
    )
    checker.check_immediately()
    timer = FakeRepeatedTimer.instances[0]
    changes.clear()

    checker.enabled = False

    assert timer.cancelled
    assert checker.online
    assert changes == []
    assert checker.check_immediately()
    assert not checker.enabled


def test_reenabling_starts_a_new_timer(env):
    checker = make_checker()
    checker.enabled = False
    checker.enabled = True

    assert len(FakeRepeatedTimer.instances) == 2
    assert FakeRepeatedTimer.instances[0].cancelled
    assert FakeRepeatedTimer.instances[1].started


def test_setters_update_attributes(env):
    checker = make_checker()

    checker.host = "other.example"
    checker.port = 8080
    checker.name = "resolver.example"
    checker.interval = 5

    assert checker.host == "other.example"
    assert checker.port == 8080
    assert checker.name == "resolver.example"
    assert checker.interval == 5


def test_logging_reports_state(env, caplog):
    checker = make_checker(name="example.com")

    with caplog.at_level(logging.INFO):
        checker.check_immediately()
        checker.log_details()
        checker.log_full_report()

    assert "Connecting to example.com:443 is working" in caplog.text
    assert "Resolving example.com is working" in caplog.text
    assert "Connectivity state is currently: online" in caplog.text


def test_logging_detail_when_offline(env, caplog):
    state, _ = env
    state["reachable"] = False
    checker = make_checker()

    with caplog.at_level(logging.INFO):
        checker.check_immediately()
        checker.log_details()

    # staying offline is not a change, so only the detail line is logged
    assert "Connectivity changed" not in caplog.text
    assert "Connecting to example.com:443 is not working" in caplog.text
