"""Corrupt statistics files and duplicate achievement triggers."""

import datetime as dt
import json
import logging
import os
import tempfile
from unittest import mock

import pytest
from _fakes.events import RecordingEventManager

import octoprint.plugins.achievements
from octoprint.plugin import PluginSettings
from octoprint.plugins.achievements.achievements import Achievements


@pytest.fixture(autouse=True)
def register_achievement_events():
    """Mirror ``init_custom_events`` which normally runs at server startup."""
    from octoprint.events import Events

    Events.register_event("achievement_unlocked", prefix="plugin_achievements_")


@pytest.fixture()
def initialized_plugin():
    with tempfile.TemporaryDirectory() as basepath:
        plugin = octoprint.plugins.achievements.AchievementsPlugin()
        plugin._data_folder = basepath
        plugin._logger = logging.getLogger(
            "octoprint.plugins.achievements.AchievementsPlugin"
        )

        mocked_settings = mock.MagicMock()
        mocked_settings.get.return_value = None
        plugin._settings = PluginSettings(mocked_settings, plugin_key="achievements")

        yield plugin


@pytest.mark.parametrize("content", ["{not json", '{"stats": "nope"}'])
def test_corrupt_data_file_is_discarded_and_reset(initialized_plugin, content, caplog):
    path = os.path.join(initialized_plugin._data_folder, "data.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

    with caplog.at_level(logging.ERROR):
        initialized_plugin._load_data_file()

    assert initialized_plugin._data.achievements == {}
    assert initialized_plugin._data.stats.prints_started == 0
    assert "Starting with empty data" in caplog.text


def test_corrupt_year_file_is_replaced_with_empty_stats(initialized_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 3, 1, 12, 0))
    path = initialized_plugin._year_path(2026)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")

    stats = initialized_plugin._load_current_year_file()

    assert stats.year == 2026
    assert stats.prints_started == 0
    # the corrupt file was replaced by a readable one
    with open(path, encoding="utf-8") as f:
        assert json.load(f)["prints_started"] == 0


def test_duplicate_achievement_trigger_unlocks_once(initialized_plugin, time_machine):
    time_machine.move_to(dt.datetime(2026, 5, 1, 12, 0))
    initialized_plugin._event_bus = RecordingEventManager()
    initialized_plugin._reset_data()
    initialized_plugin._reset_current_year_data()
    achievement = Achievements.TGIF

    initialized_plugin._trigger_achievement(achievement)
    initialized_plugin._trigger_achievement(achievement)

    assert list(initialized_plugin._data.achievements) == [achievement.key]
    assert initialized_plugin._current_year_stats.achievements == 1
    assert len(initialized_plugin._event_bus) == 1
    assert initialized_plugin._event_bus.names() == [
        "plugin_achievements_achievement_unlocked"
    ]
