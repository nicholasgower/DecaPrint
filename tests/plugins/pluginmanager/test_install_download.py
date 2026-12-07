import logging
import threading

import requests

import octoprint.plugins.pluginmanager


class FakeSettings:
    def __init__(self, download_timeout=60):
        self.download_timeout = download_timeout

    def get_int(self, path, **kwargs):
        return self.download_timeout


def _plugin(download_timeout=60):
    plugin = octoprint.plugins.pluginmanager.PluginManagerPlugin()
    plugin._settings = FakeSettings(download_timeout)
    plugin._logger = logging.getLogger("test.pluginmanager")
    plugin._install_task = None
    plugin._install_lock = threading.RLock()
    plugin._results = []
    plugin._send_result_notification = (
        lambda action, result, partial=False: plugin._results.append(result)
    )
    return plugin


def test_command_install_uses_configured_download_timeout(monkeypatch):
    calls = {}

    def fake_download(url, folder, **kwargs):
        calls["url"] = url
        calls.update(kwargs)
        raise requests.exceptions.ReadTimeout("read timed out")

    monkeypatch.setattr(octoprint.plugins.pluginmanager, "download_file", fake_download)

    plugin = _plugin(download_timeout=42)
    result = plugin.command_install(url="https://example.com/plugin.zip")

    assert calls == {
        "url": "https://example.com/plugin.zip",
        "connect_timeout": 42,
        "read_timeout": 42,
    }
    assert result["result"] is False
    assert "timed out after 42 seconds" in result["reason"]
    assert "https://example.com/plugin.zip" in result["reason"]
    assert plugin._results == [result]


def test_command_install_reports_connection_error(monkeypatch):
    def fake_download(url, folder, **kwargs):
        raise requests.exceptions.ConnectionError("connection refused")

    monkeypatch.setattr(octoprint.plugins.pluginmanager, "download_file", fake_download)

    result = _plugin().command_install(url="https://example.com/plugin.zip")

    assert result["result"] is False
    assert result["reason"].startswith("Download of https://example.com/plugin.zip")
    assert "could not connect" in result["reason"]


def test_command_install_without_download_timeout_uses_defaults(monkeypatch):
    calls = {}

    def fake_download(url, folder, **kwargs):
        calls.update(kwargs)
        raise requests.exceptions.Timeout("timed out")

    monkeypatch.setattr(octoprint.plugins.pluginmanager, "download_file", fake_download)

    plugin = _plugin()
    plugin._settings.download_timeout = None
    result = plugin.command_install(url="https://example.com/plugin.zip")

    assert calls == {}
    assert "timed out" in result["reason"]
