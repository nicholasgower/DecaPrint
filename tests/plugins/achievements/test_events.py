"""Achievements event handling: date triggers, counters, rollover and resets."""

import datetime as dt
import json
import logging
import os
from unittest import mock

import pytest
from _fakes.events import RecordingEventManager

import octoprint.plugins.achievements
from octoprint.events import Events
from octoprint.plugin import PluginSettings
from octoprint.plugins.achievements import Achievements


@pytest.fixture(autouse=True)
def register_achievement_events():
    Events.register_event("achievement_unlocked", prefix="plugin_achievements_")


@pytest.fixture
def event_plugin(tmp_path):
    plugin = octoprint.plugins.achievements.AchievementsPlugin()
    plugin._data_folder = str(tmp_path)
    plugin._logger = logging.getLogger("test.achievements")
    plugin._event_bus = RecordingEventManager()
    plugin._file_manager = mock.MagicMock()
    plugin._file_manager.get_lastmodified.return_value = 100
    plugin._file_manager.get_size.return_value = 1024
    plugin._plugin_manager = mock.MagicMock()
    plugin._plugin_manager.plugins = {}
    plugin._user_manager = mock.MagicMock()
    plugin._user_manager.get_all_users.return_value = []
    mocked_settings = mock.MagicMock()
    mocked_settings.get.return_value = None
    mocked_settings.get_boolean.return_value = True
    plugin._settings = PluginSettings(
        mocked_settings, plugin_key="achievements", defaults={}
    )
    plugin._tz = dt.timezone.utc
    plugin._reset_data()
    plugin._reset_current_year_data()
    return plugin


def unlock(plugin):
    return set(plugin._data.achievements)


def test_regular_print_started_counts_weekday(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))  # Wednesday

    event_plugin.on_event(Events.PRINT_STARTED, {})

    assert event_plugin._data.stats.prints_started == 1
    assert event_plugin._data.stats.prints_started_per_weekday[2] == 1
    assert event_plugin._current_year_stats.prints_started == 1
    assert unlock(event_plugin) == set()
    assert event_plugin._pause_counter == 0


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (dt.datetime(2026, 3, 21, 12, 0), Achievements.HAPPY_BIRTHDAY_FOOSEL),
        (dt.datetime(2026, 10, 31, 12, 0), Achievements.SPOOKY),
        (dt.datetime(2026, 12, 10, 12, 0), Achievements.SANTAS_LITTLE_HELPER),
        (dt.datetime(2026, 12, 25, 12, 0), Achievements.HAPPY_BIRTHDAY_OCTOPRINT),
    ],
)
def test_print_started_on_special_dates(event_plugin, time_machine, moment, expected):
    time_machine.move_to(moment)

    event_plugin.on_event(Events.PRINT_STARTED, {})

    assert expected.key in unlock(event_plugin)


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (1, Achievements.NIGHT_OWL),
        (5, Achievements.EARLY_BIRD),
    ],
)
def test_print_started_at_night_or_early(event_plugin, time_machine, hour, expected):
    time_machine.move_to(dt.datetime(2026, 6, 10, hour, 0))

    event_plugin.on_event(Events.PRINT_STARTED, {})

    assert expected.key in unlock(event_plugin)


def test_print_started_on_friday(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 12, 12, 0))  # Friday

    event_plugin.on_event(Events.PRINT_STARTED, {})

    assert Achievements.TGIF.key in unlock(event_plugin)


def test_consecutive_weekend_prints(event_plugin, time_machine):
    # five weekends in a row (prints on both days each weekend)
    start = dt.datetime(2026, 7, 4, 12, 0)
    for offset in range(29):
        time_machine.move_to(start + dt.timedelta(days=offset))
        event_plugin.on_event(Events.PRINT_STARTED, {})

    assert Achievements.WEEKEND_WARRIOR.key in unlock(event_plugin)


def test_print_started_with_undervoltage(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._get_throttled = lambda: {"current_undervoltage": True}

    event_plugin.on_event(Events.PRINT_STARTED, {})

    assert Achievements.WHAT_COULD_POSSIBLY_GO_WRONG.key in unlock(event_plugin)


def test_print_done_counts_and_short_print(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._data.stats.prints_finished = 9

    event_plugin.on_event(
        Events.PRINT_DONE,
        {"origin": "local", "path": "/x.gcode", "time": 5 * 60},
    )

    assert event_plugin._data.stats.prints_finished == 10
    assert event_plugin._current_year_stats.prints_finished == 1
    assert event_plugin._data.stats.longest_print_duration == 5 * 60
    assert event_plugin._data.state.prints_today == 1
    assert Achievements.ONE_SMALL_STEP_FOR_MAN.key in unlock(event_plugin)
    assert Achievements.THE_MANUFACTURER_I.key in unlock(event_plugin)
    assert Achievements.SPRINT.key in unlock(event_plugin)
    assert Achievements.MARATHON.key not in unlock(event_plugin)


def test_print_done_long_print_and_total_duration(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._data.stats.print_duration_finished = 404 * 60 * 60

    event_plugin.on_event(
        Events.PRINT_DONE,
        {"origin": "local", "path": "/x.gcode", "time": 25 * 60 * 60},
    )

    assert Achievements.MARATHON.key in unlock(event_plugin)
    assert Achievements.HALF_MARATHON.key in unlock(event_plugin)
    assert Achievements.ACHIEVEMENT_NOT_FOUND.key in unlock(event_plugin)


def test_same_file_printed_five_times(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._data.state.file_last_print = "local:/x.gcode:100"
    event_plugin._data.state.consecutive_prints_of_same_file = 4

    event_plugin.on_event(
        Events.PRINT_DONE,
        {"origin": "local", "path": "/x.gcode", "time": 60},
    )

    assert event_plugin._data.state.consecutive_prints_of_same_file == 5
    assert Achievements.MASS_PRODUCTION.key in unlock(event_plugin)


def test_ten_prints_in_one_day(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._data.state.date_last_print = "2026-06-10"
    event_plugin._data.state.prints_today = 9

    event_plugin.on_event(
        Events.PRINT_DONE,
        {"origin": "local", "path": "/x.gcode", "time": 60},
    )

    assert event_plugin._data.state.prints_today == 10
    assert Achievements.CANT_GET_ENOUGH.key in unlock(event_plugin)


@pytest.mark.parametrize("event", [Events.PRINT_FAILED, Events.PRINT_CANCELLED])
def test_failed_or_cancelled_print(event_plugin, time_machine, event):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))

    event_plugin.on_event(event, {"time": 120, "progress": 99.0})

    assert event_plugin._data.stats.print_duration_total == 120
    assert event_plugin._data.state.prints_cancelled_today == 1
    assert Achievements.ALL_BEGINNINGS_ARE_HARD.key in unlock(event_plugin)
    assert Achievements.SO_CLOSE.key in unlock(event_plugin)


def test_ten_consecutive_cancelled_prints(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._data.state.consecutive_prints_cancelled_today = 9

    event_plugin.on_event(Events.PRINT_CANCELLED, {"time": 10, "progress": 5.0})

    assert Achievements.ONE_OF_THOSE_DAYS.key in unlock(event_plugin)


def test_ten_pauses_in_one_print(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._pause_counter = 9

    event_plugin.on_event(Events.PRINT_PAUSED, {})

    assert Achievements.HANG_IN_THERE.key in unlock(event_plugin)


def test_file_added_and_removed(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin._data.stats.files_uploaded = 999
    event_plugin._data.stats.files_deleted = 999
    event_plugin._file_manager.get_size.return_value = 600 * 1024 * 1024

    event_plugin.on_event(
        Events.FILE_ADDED, {"operation": "add", "storage": "local", "path": "/x"}
    )
    event_plugin.on_event(Events.FILE_REMOVED, {"operation": "remove"})

    assert event_plugin._data.stats.files_uploaded == 1000
    assert event_plugin._data.stats.files_deleted == 1000
    assert Achievements.THE_COLLECTOR_III.key in unlock(event_plugin)
    assert Achievements.HEAVY_CHONKER.key in unlock(event_plugin)
    assert Achievements.CLEAN_HOUSE_III.key in unlock(event_plugin)


def test_file_event_with_unrelated_operation_is_ignored(event_plugin, time_machine):
    time_plugin = event_plugin
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))

    time_plugin.on_event(Events.FILE_ADDED, {"operation": "copy"})
    time_plugin.on_event(Events.FILE_REMOVED, {"operation": "move"})

    assert time_plugin._data.stats.files_uploaded == 0
    assert time_plugin._data.stats.files_deleted == 0


def test_folder_added(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))

    event_plugin.on_event(Events.FOLDER_ADDED, {})

    assert Achievements.THE_ORGANIZER.key in unlock(event_plugin)


def test_backup_and_plugin_events(event_plugin, time_machine, monkeypatch):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    monkeypatch.setattr(
        Events, "PLUGIN_BACKUP_BACKUP_CREATED", "backup_created", raising=False
    )
    monkeypatch.setattr(
        Events,
        "PLUGIN_PLUGINMANAGER_INSTALL_PLUGIN",
        "install_plugin",
        raising=False,
    )
    monkeypatch.setattr(
        Events,
        "PLUGIN_PLUGINMANAGER_UNINSTALL_PLUGIN",
        "uninstall_plugin",
        raising=False,
    )
    event_plugin._plugin_manager.plugins = {"a": object(), "b": object()}

    event_plugin.on_event("backup_created", {})
    event_plugin.on_event("install_plugin", {"from_repo": True})
    event_plugin.on_event("uninstall_plugin", {})

    assert Achievements.BETTER_SAFE_THAN_SORRY.key in unlock(event_plugin)
    assert Achievements.ADVENTURER.key in unlock(event_plugin)
    assert event_plugin._data.stats.plugins_installed == 1
    assert event_plugin._data.stats.plugins_uninstalled == 1
    assert event_plugin._data.stats.most_plugins == 2


def test_plugin_install_not_from_repo_is_tinkerer(
    event_plugin, time_machine, monkeypatch
):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    monkeypatch.setattr(
        Events,
        "PLUGIN_PLUGINMANAGER_INSTALL_PLUGIN",
        "install_plugin",
        raising=False,
    )

    event_plugin.on_event("install_plugin", {"from_repo": False})

    assert Achievements.TINKERER.key in unlock(event_plugin)
    assert Achievements.ADVENTURER.key not in unlock(event_plugin)


def test_year_rollover_creates_a_new_file(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 12, 31, 23, 0))
    event_plugin._current_year_stats.prints_started = 3
    event_plugin._write_current_year_file()
    time_machine.move_to(dt.datetime(2027, 1, 1, 0, 5))

    stats = event_plugin._current_year_stats

    assert stats.year == 2027
    assert stats.prints_started == 0
    assert os.path.exists(event_plugin._year_path(2026))
    assert os.path.exists(event_plugin._year_path(2027))
    with open(event_plugin._year_path(2026), encoding="utf-8") as f:
        assert json.load(f)["prints_started"] == 3
    assert set(event_plugin._available_years()) == {2026, 2027}


def test_reset_mid_print_keeps_event_handling_consistent(event_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 6, 10, 12, 0))
    event_plugin.on_event(Events.PRINT_STARTED, {})
    # simulate the plugin being disabled and reset while the job is running
    event_plugin._reset_data()
    event_plugin._reset_current_year_data()

    event_plugin.on_event(
        Events.PRINT_DONE,
        {"origin": "local", "path": "/x.gcode", "time": 60},
    )

    assert event_plugin._data.stats.prints_finished == 1
    assert event_plugin._current_year_stats.prints_finished == 1
    assert event_plugin._data.stats.prints_started == 0
    assert os.path.exists(event_plugin._data_path)
    assert os.path.exists(event_plugin._year_path(2026))
