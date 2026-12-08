"""Tests for ``octoprint systeminfo``.

The platform initialization is replaced with fakes so the command can be
tested without network access, plugin loading or a running server.
"""

import os
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import octoprint.settings


class FakeConnectivityChecker:
    def as_dict(self):
        return {
            "enabled": True,
            "online": True,
            "connection_check": "1.1.1.1:53",
            "connection_ok": True,
            "resolution_check": "octoprint.org",
            "resolution_ok": True,
        }


class FakeEnvironmentDetector:
    def __init__(self):
        self.detected = False
        self.environment = {
            "os": {"id": "test", "platform": "TestOS"},
            "python": {"version": "3.11.0"},
        }

    def run_detection(self, notify_plugins=True):
        self.detected = True


class FakePluginManager:
    def __init__(self):
        self.hooks_requested = []

    def get_hooks(self, hook):
        self.hooks_requested.append(hook)
        return {}


@pytest.fixture
def fake_platform(tmp_path, monkeypatch):
    basedir = tmp_path / "basedir"
    basedir.mkdir()
    settings = octoprint.settings.Settings(basedir=str(basedir))
    components = SimpleNamespace(
        settings=settings,
        connectivity=FakeConnectivityChecker(),
        environment=FakeEnvironmentDetector(),
        plugin_manager=FakePluginManager(),
    )

    def fake_init_platform_for_cli(ctx):
        return (
            settings,
            None,
            None,
            None,
            components.connectivity,
            components.plugin_manager,
            components.environment,
        )

    monkeypatch.setattr(
        "octoprint.cli.systeminfo.init_platform_for_cli", fake_init_platform_for_cli
    )
    return components


def test_systeminfo_short_outputs_abridged_info(invoke, fake_platform):
    result = invoke(["systeminfo", "--short"])

    assert result.exit_code == 0
    assert "systeminfo.generator: cli" in result.output
    assert "octoprint.version:" in result.output
    assert "env.os.id: test" in result.output
    assert "connectivity.online: True" in result.output
    assert fake_platform.environment.detected is True


def test_systeminfo_short_includes_last_safe_mode_reason(invoke, fake_platform):
    data_folder = Path(fake_platform.settings.getBaseFolder("data"))
    (data_folder / "last_safe_mode").write_text("manual safe mode\n", encoding="utf-8")

    result = invoke(["systeminfo", "--short"])

    assert result.exit_code == 0
    assert "octoprint.last_safe_mode.reason: manual safe mode" in result.output


def test_systeminfo_writes_zip_bundle(invoke, fake_platform, tmp_path):
    result = invoke(["systeminfo", str(tmp_path)])

    assert result.exit_code == 0
    assert "Writing systeminfo bundle to" in result.output
    assert "Done!" in result.output

    match = re.search(r"octoprint-systeminfo-\d+\.zip", result.output)
    assert match is not None
    bundle = tmp_path / match.group(0)
    assert bundle.is_file()

    with zipfile.ZipFile(bundle) as z:
        assert "systeminfo.txt" in z.namelist()
        content = z.read("systeminfo.txt").decode("utf-8")

    assert "systeminfo.generator: cli" in content
    assert "octoprint.version:" in content
    assert fake_platform.plugin_manager.hooks_requested == [
        "octoprint.systeminfo.additional_bundle_files"
    ]


def test_systeminfo_reports_write_error(invoke, fake_platform, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    result = invoke(["systeminfo", str(blocker)])

    assert result.exit_code == -1
    assert "There was an error writing to" in result.output


def test_get_systeminfo_sets_virtualenv_flag_and_additional_fields(fake_platform):
    from octoprint.cli.systeminfo import get_systeminfo

    info = get_systeminfo(
        fake_platform.environment,
        fake_platform.connectivity,
        fake_platform.settings,
        additional_fields={"systeminfo.generator": "cli"},
    )

    assert info["env.python.virtualenv"] is False
    assert info["systeminfo.generator"] == "cli"
    assert info["env.os.id"] == "test"
    assert os.path.isabs(fake_platform.settings.getBaseFolder("data"))
