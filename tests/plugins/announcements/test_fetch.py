"""Channel fetching of the Announcements plugin.

A fetch walks the configured channels, uses the cache unless forced, and asks
the connectivity checker whether the network may be used. The checker is
consulted once per fetch, not once per channel.
"""

from unittest import mock

import pytest

from octoprint.plugins.announcements import AnnouncementPlugin


@pytest.fixture
def plugin():
    instance = AnnouncementPlugin()
    instance._logger = mock.MagicMock()
    instance._connectivity_checker = mock.MagicMock()

    settings = {
        ("enabled_channels",): ["stable"],
        ("forced_channels",): [],
    }
    instance._settings = mock.MagicMock()
    instance._settings.get.side_effect = lambda path, **kwargs: settings.get(tuple(path))
    return instance


def channel_configs(*keys):
    return {key: {"url": f"https://example.com/{key}.xml"} for key in keys}


def test_cached_channel_does_not_touch_the_network(plugin):
    plugin._get_channel_configs = mock.Mock(return_value=channel_configs("stable"))
    plugin._get_channel_data_from_cache = mock.Mock(return_value={"feed": "cached"})
    plugin._get_channel_data_from_network = mock.Mock()

    result = plugin._fetch_all_channels()

    assert result == {"stable": {"feed": "cached"}}
    plugin._get_channel_data_from_network.assert_not_called()
    plugin._connectivity_checker.check_immediately.assert_not_called()


def test_connectivity_is_checked_once_per_fetch(plugin):
    plugin._settings.get.side_effect = lambda path, **kwargs: {
        ("enabled_channels",): ["one", "two"],
        ("forced_channels",): [],
    }.get(tuple(path))

    plugin._get_channel_configs = mock.Mock(return_value=channel_configs("one", "two"))
    plugin._get_channel_data_from_cache = mock.Mock(return_value=None)
    plugin._get_channel_data_from_network = mock.Mock(
        side_effect=lambda key, config: {"feed": key}
    )
    plugin._connectivity_checker.check_immediately.return_value = True

    result = plugin._fetch_all_channels()

    assert result == {"one": {"feed": "one"}, "two": {"feed": "two"}}
    plugin._connectivity_checker.check_immediately.assert_called_once()


def test_offline_fetch_skips_the_network(plugin):
    plugin._get_channel_configs = mock.Mock(return_value=channel_configs("stable"))
    plugin._get_channel_data_from_cache = mock.Mock(return_value=None)
    plugin._get_channel_data_from_network = mock.Mock()
    plugin._connectivity_checker.check_immediately.return_value = False

    result = plugin._fetch_all_channels()

    assert result == {}
    plugin._get_channel_data_from_network.assert_not_called()


def test_forced_fetch_bypasses_the_cache(plugin):
    plugin._get_channel_configs = mock.Mock(return_value=channel_configs("stable"))
    plugin._get_channel_data_from_cache = mock.Mock(return_value={"feed": "cached"})
    plugin._get_channel_data_from_network = mock.Mock(return_value={"feed": "network"})
    plugin._connectivity_checker.check_immediately.return_value = True

    result = plugin._fetch_all_channels(force=True)

    assert result == {"stable": {"feed": "network"}}
    plugin._get_channel_data_from_cache.assert_not_called()
    plugin._get_channel_data_from_network.assert_called_once()


def test_channels_that_are_not_enabled_or_have_no_url_are_skipped(plugin):
    plugin._get_channel_configs = mock.Mock(
        return_value={
            "notenabled": {"url": "https://example.com/notenabled.xml"},
            "nourl": {"ttl": 1000},
            "stable": {"url": "https://example.com/stable.xml"},
        }
    )
    plugin._get_channel_data_from_cache = mock.Mock(return_value=None)
    plugin._get_channel_data_from_network = mock.Mock(return_value={"feed": "network"})
    plugin._connectivity_checker.check_immediately.return_value = True

    result = plugin._fetch_all_channels()

    assert result == {"stable": {"feed": "network"}}
    plugin._get_channel_data_from_network.assert_called_once()
