"""Event reactions and the queued-install timer of the Plugin Manager."""

import pytest

import octoprint.plugins.pluginmanager as pluginmanager_module
from octoprint.events import Events


class FakeTimer:
    def __init__(self, interval, function):
        self.interval = interval
        self.function = function
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


@pytest.fixture
def timers(monkeypatch):
    instances = []

    def factory(interval, function):
        timer = FakeTimer(interval, function)
        instances.append(timer)
        return timer

    monkeypatch.setattr(pluginmanager_module, "RepeatedTimer", factory)
    return instances


@pytest.fixture
def fetched(plugin, monkeypatch):
    calls = []
    monkeypatch.setattr(
        plugin,
        "_fetch_all_data",
        lambda do_async=False, cb=None: calls.append(do_async),
    )
    return calls


def test_print_started_resets_cancel_flag_and_stops_timer(plugin, fetched, timers):
    plugin._queued_installs_abort_timer = FakeTimer(1, lambda: None)
    plugin._print_cancelled = True

    plugin.on_event(Events.PRINT_STARTED, {})

    assert plugin._print_cancelled is False
    assert plugin._queued_installs_abort_timer is None


@pytest.mark.parametrize(
    "event",
    [
        Events.PRINT_STARTED,
        Events.PRINT_DONE,
        Events.PRINT_FAILED,
        Events.MOVIE_DONE,
        Events.USER_LOGGED_IN,
    ],
)
def test_handled_events_do_not_fetch(plugin, fetched, timers, event):
    # processing the whole repository while a print starts can stall the printers
    plugin._settings.global_set(["webcam", "timelapse", "type"], "off")
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]

    plugin.on_event(event, {})

    assert fetched == []


def test_print_done_without_timelapse_starts_timer(plugin, fetched, timers):
    plugin._settings.global_set(["webcam", "timelapse", "type"], "off")
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]

    plugin.on_event(Events.PRINT_DONE, {})

    assert len(timers) == 1
    assert timers[0].started is True
    assert plugin._queued_installs_abort_timer is timers[0]


def test_print_done_without_queued_installs_does_nothing(plugin, fetched, timers):
    plugin._settings.global_set(["webcam", "timelapse", "type"], "off")

    plugin.on_event(Events.PRINT_DONE, {})

    assert timers == []


def test_print_failed_reports_queued_installs(plugin, fetched):
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]

    plugin.on_event(Events.PRINT_FAILED, {})

    plugin._plugin_manager.send_plugin_message.assert_called_once()
    _, notification = plugin._plugin_manager.send_plugin_message.call_args.args
    assert notification["print_failed"] is True
    assert notification["queued"] == plugin._queued_installs
    assert plugin._print_cancelled is True


def test_movie_done_starts_timer_when_idle(plugin, fetched, timers):
    plugin._settings.global_set(["webcam", "timelapse", "type"], "timelapse")
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]

    plugin.on_event(Events.MOVIE_DONE, {})

    assert len(timers) == 1


def test_movie_done_waits_while_printing(plugin, fetched, timers):
    plugin._settings.global_set(["webcam", "timelapse", "type"], "timelapse")
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]
    plugin._printer.is_printing.return_value = True

    plugin.on_event(Events.MOVIE_DONE, {})

    assert timers == []


def test_movie_done_respects_cancelled_print(plugin, fetched, timers):
    plugin._settings.global_set(["webcam", "timelapse", "type"], "timelapse")
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]
    plugin._print_cancelled = True

    plugin.on_event(Events.MOVIE_DONE, {})

    assert timers == []


def test_user_logged_in_reports_queued_installs(plugin, fetched):
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]

    plugin.on_event(Events.USER_LOGGED_IN, {})

    _, notification = plugin._plugin_manager.send_plugin_message.call_args.args
    assert notification["type"] == "queued_installs"
    assert notification["queued"] == plugin._queued_installs


def test_connectivity_gained_fetches_data(plugin, fetched):
    plugin.on_event(Events.CONNECTIVITY_CHANGED, {"new": True})

    assert fetched == [True]


@pytest.mark.parametrize("payload", [None, {}, {"new": False}])
def test_connectivity_lost_does_not_fetch(plugin, fetched, payload):
    plugin.on_event(Events.CONNECTIVITY_CHANGED, payload)

    assert fetched == []


def test_unrelated_event_does_not_fetch(plugin, fetched):
    plugin.on_event("SomethingElse", {})

    assert fetched == []


def test_timer_start_is_idempotent(plugin, timers):
    plugin._queued_installs_timer_start()
    plugin._queued_installs_timer_start()

    assert len(timers) == 1
    assert plugin._timeout_value == 60


def test_timer_stop_cancels_and_reports(plugin, timers):
    plugin._queued_installs = []
    plugin._queued_installs_timer_start()

    plugin._queued_installs_timer_stop()

    assert timers[0].cancelled is True
    assert plugin._queued_installs_abort_timer is None
    notification = plugin._plugin_manager.send_plugin_message.call_args.args[1]
    assert notification["timeout_value"] == -1


def test_timer_stop_without_timer_is_a_noop(plugin):
    plugin._queued_installs_timer_stop()

    plugin._plugin_manager.send_plugin_message.assert_not_called()


def test_timer_task_without_timeout_returns(plugin):
    plugin._timeout_value = None

    plugin._queued_installs_timer_task()

    plugin._plugin_manager.send_plugin_message.assert_not_called()


def test_timer_task_counts_down(plugin, timers):
    plugin._queued_installs = [{"url": "https://example.com/p.zip"}]
    plugin._queued_installs_timer_start()

    plugin._queued_installs_timer_task()

    assert plugin._timeout_value == 59
    notification = plugin._plugin_manager.send_plugin_message.call_args.args[1]
    assert notification["timeout_value"] == 59


def test_timer_task_installs_at_zero(plugin, timers, monkeypatch):
    installs = []
    monkeypatch.setattr(
        plugin,
        "command_install",
        lambda **kwargs: installs.append(kwargs),
    )
    plugin._queued_installs = [{"url": "https://example.com/p.zip", "command": "install"}]
    plugin._queued_installs_timer_start()
    plugin._timeout_value = 1

    plugin._queued_installs_timer_task()

    assert timers[0].cancelled is True
    assert plugin._queued_installs_abort_timer is None
    assert installs == [{"url": "https://example.com/p.zip"}]
    assert plugin._queued_installs == []
