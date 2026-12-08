"""Tests for the updaters: pip, single file plugins, update scripts, sleeping."""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import responses
import sarge
from _doubles import FakeSettings

import octoprint.util.pip as pip_util
from octoprint.plugins.softwareupdate import MINIMUM_PIP, exceptions
from octoprint.plugins.softwareupdate.updaters import (
    pip as pip_updater,
)
from octoprint.plugins.softwareupdate.updaters import (
    python_updater,
    single_file_plugin,
    sleep_a_bit,
    update_script,
)
from octoprint.util.commandline import CommandlineError
from octoprint.util.version import get_comparable_version

PLUGIN_URL = "https://example.invalid/plugin.py"


class FakePipCaller:
    def __init__(self, results=None, available=True, version="24.0"):
        self.results = list(results or [(0, ["Successfully installed x"], [])])
        self.available = available
        self.version = get_comparable_version(version)
        self.version_string = version
        self.calls = []

    def execute(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.results.pop(0)


@pytest.fixture(autouse=True)
def clear_pip_state():
    pip_updater._pip_callers.clear()
    yield
    pip_updater._pip_callers.clear()


# ~~ pip


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("22.2", False),
        (MINIMUM_PIP, True),
        ("24.0", True),
    ],
)
def test_pip_can_perform_update_checks_version(monkeypatch, version, expected):
    caller = FakePipCaller(version=version)
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)

    assert pip_updater.can_perform_update("target", {"pip": "x"}, online=True) is expected


def test_pip_can_perform_update_requires_pip_key(monkeypatch):
    monkeypatch.setattr(
        pip_updater, "_get_pip_caller", lambda command=None: FakePipCaller()
    )

    assert pip_updater.can_perform_update("target", {}, online=True) is False


def test_pip_can_perform_update_offline(monkeypatch):
    monkeypatch.setattr(
        pip_updater, "_get_pip_caller", lambda command=None: FakePipCaller()
    )

    assert pip_updater.can_perform_update("target", {"pip": "x"}, online=False) is False
    assert (
        pip_updater.can_perform_update(
            "target", {"pip": "x", "offline": True}, online=False
        )
        is True
    )


def test_pip_can_perform_update_without_caller(monkeypatch):
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: None)

    assert pip_updater.can_perform_update("target", {"pip": "x"}) is False


def test_pip_install_arguments_and_environment(monkeypatch, tmp_path):
    caller = FakePipCaller()
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)
    log = []

    result = pip_updater.perform_update(
        "target",
        {
            "pip": "myplugin=={target_version}",
            "pip_cwd": str(tmp_path),
            "dependency_links": True,
        },
        "1.2.3",
        log_cb=lambda lines, prefix=None, stream=None: log.append((lines, stream)),
    )

    assert result == "ok"
    assert len(caller.calls) == 1
    args, kwargs = caller.calls[0]
    assert args == (
        "--disable-pip-version-check",
        "install",
        "myplugin==1.2.3",
        "--process-dependency-links",
    )
    assert kwargs["cwd"] == str(tmp_path)
    assert "PYTHONWARNINGS" in kwargs["env"]


def test_pip_install_uses_target_placeholder(monkeypatch):
    caller = FakePipCaller()
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)

    pip_updater.perform_update("target", {"pip": "{target}-{target_version}"}, "1.2.3")

    assert caller.calls[0][0][2] == "1.2.3-1.2.3"


def test_pip_force_reinstall(monkeypatch):
    caller = FakePipCaller(
        results=[
            (0, ["Successfully installed x"], []),
            (0, ["Successfully installed x"], []),
        ]
    )
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)

    pip_updater.perform_update("target", {"pip": "x", "force_reinstall": True}, "1.2.3")

    assert len(caller.calls) == 2
    assert caller.calls[1][0][-3:] == (
        "--ignore-installed",
        "--force-reinstall",
        "--no-deps",
    )


def test_pip_already_installed_forces_reinstall(monkeypatch):
    caller = FakePipCaller(
        results=[
            (0, ["Requirement already satisfied: x"], []),
            (0, ["Successfully installed x"], []),
        ]
    )
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)
    messages = []

    pip_updater.perform_update(
        "target",
        {"pip": "x"},
        "1.2.3",
        log_cb=lambda lines, prefix=None, stream=None: messages.extend(lines),
    )

    assert len(caller.calls) == 2
    assert any("Forcing a reinstall" in message for message in messages)


def test_pip_failure_raises_update_error(monkeypatch):
    caller = FakePipCaller(results=[(1, ["some output"], ["some error"])])
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)

    with pytest.raises(exceptions.UpdateError) as exc:
        pip_updater.perform_update("target", {"pip": "x"}, "1.2.3")

    assert exc.value.data == (["some output"], ["some error"])


def test_pip_egg_problem_is_retried(monkeypatch):
    egg_output = ["/x/foo.egg: No such file or directory"]
    caller = FakePipCaller(
        results=[
            (1, egg_output, []),
            (0, ["Successfully installed x"], []),
        ]
    )
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)

    assert pip_updater.perform_update("target", {"pip": "x"}, "1.2.3") == "ok"
    assert len(caller.calls) == 2


def test_pip_egg_problem_retry_failure(monkeypatch):
    egg_output = ["/x/foo.egg: No such file or directory"]
    caller = FakePipCaller(results=[(1, egg_output, []), (1, egg_output, [])])
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: caller)

    with pytest.raises(exceptions.UpdateError):
        pip_updater.perform_update("target", {"pip": "x"}, "1.2.3")


def test_pip_unavailable_raises(monkeypatch):
    monkeypatch.setattr(pip_updater, "_get_pip_caller", lambda command=None: None)

    with pytest.raises(exceptions.UpdateError) as exc:
        pip_updater.perform_update("target", {"pip": "x"}, "1.2.3")

    assert str(exc.value) == "Can't run pip"


def test_pip_offline_raises(monkeypatch):
    with pytest.raises(exceptions.CannotUpdateOffline):
        pip_updater.perform_update("target", {"pip": "x"}, "1.2.3", online=False)


@pytest.mark.xfail(
    strict=True,
    reason="_get_pip_caller uses the command as dict key; a list pip_command "
    "(accepted by create_pip_caller) raises TypeError: unhashable type list",
)
def test_pip_list_command_is_supported(monkeypatch):
    monkeypatch.setattr(
        pip_updater, "create_pip_caller", lambda command=None: FakePipCaller()
    )

    assert pip_updater.can_perform_update(
        "target", {"pip": "x", "pip_command": ["python", "-m", "pip"]}
    )


def test_pip_runs_real_commandline(fake_process, monkeypatch):
    """Pip is stubbed at the process boundary, not at the caller boundary."""
    monkeypatch.setattr(sarge, "Popen", subprocess.Popen)
    pip_util._cache["version"].clear()
    pip_util._cache["setup"].clear()

    fake_process.register_subprocess(
        ["fake-pip", "--version"], stdout=["pip 24.0 from /x"]
    )
    fake_process.register_subprocess(
        ["fake-pip", "install", "."],
        stdout=[
            "PIP_INSTALL_DIR=/tmp/site",
            "PIP_VIRTUAL_ENV=False",
            "PIP_WRITABLE=True",
        ],
    )
    fake_process.register_subprocess(
        ["fake-pip", "--disable-pip-version-check", "install", "target==1.2.3"],
        stdout=["Successfully installed target"],
    )

    result = pip_updater.perform_update(
        "target",
        {"pip": "target=={target_version}", "pip_command": "fake-pip"},
        "1.2.3",
    )

    assert result == "ok"
    assert list(fake_process.calls) == [
        ["fake-pip", "--version"],
        ["fake-pip", "install", "."],
        ["fake-pip", "--disable-pip-version-check", "install", "target==1.2.3"],
    ]


# ~~ single_file_plugin


class RecordingTemporaryDirectory(tempfile.TemporaryDirectory):
    created = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        RecordingTemporaryDirectory.created.append(self.name)


@pytest.fixture
def single_file_env(monkeypatch, tmp_path):
    settings = FakeSettings(basefolder=tmp_path)
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    monkeypatch.setattr(single_file_plugin, "settings", lambda: settings)
    RecordingTemporaryDirectory.created = []
    monkeypatch.setattr(
        single_file_plugin.tempfile, "TemporaryDirectory", RecordingTemporaryDirectory
    )
    return settings, plugins


@responses.activate
def test_single_file_plugin_installs_file(single_file_env):
    settings, plugins = single_file_env
    responses.add(responses.GET, PLUGIN_URL, body="PLUGIN = True\n")

    result = single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")

    assert result == "ok"
    assert (plugins / "plugin.py").read_text() == "PLUGIN = True\n"
    assert len(RecordingTemporaryDirectory.created) == 1


@responses.activate
def test_single_file_plugin_cleans_temporary_directory(single_file_env):
    responses.add(responses.GET, PLUGIN_URL, body="PLUGIN = True\n")

    single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")

    created = Path(RecordingTemporaryDirectory.created[0])
    assert not created.exists()


@responses.activate
def test_single_file_plugin_cleans_up_after_download_failure(single_file_env):
    responses.add(responses.GET, PLUGIN_URL, status=404)

    with pytest.raises(exceptions.NetworkError):
        single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")

    created = Path(RecordingTemporaryDirectory.created[0])
    assert not created.exists()


@responses.activate
def test_single_file_plugin_cleans_up_after_copy_failure(single_file_env, monkeypatch):
    _, plugins = single_file_env
    responses.add(responses.GET, PLUGIN_URL, body="PLUGIN = True\n")
    monkeypatch.setattr(
        single_file_plugin.shutil,
        "copy",
        lambda src, dst: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(exceptions.UpdateError):
        single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")

    created = Path(RecordingTemporaryDirectory.created[0])
    assert not created.exists()
    assert list(plugins.iterdir()) == []


@responses.activate
def test_single_file_plugin_rejects_non_python_file(single_file_env):
    _, plugins = single_file_env
    responses.add(responses.GET, "https://example.invalid/plugin.txt", body="hello")

    with pytest.raises(exceptions.UpdateError) as exc:
        single_file_plugin.perform_update(
            "target", {"url": "https://example.invalid/plugin.txt"}, "1.0"
        )

    assert "not a python file" in str(exc.value)
    assert list(plugins.iterdir()) == []


@pytest.mark.xfail(
    strict=True,
    reason="single_file_plugin logs `logger.exception(message, None)`, so the "
    "None is treated as a format argument and logging raises TypeError instead "
    "of the intended UpdateError",
)
@responses.activate
def test_single_file_plugin_rejects_unparsable_python(single_file_env):
    _, plugins = single_file_env
    responses.add(responses.GET, PLUGIN_URL, body="def (\n")

    with pytest.raises(exceptions.UpdateError) as exc:
        single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")

    assert "Could not parse" in str(exc.value)
    assert list(plugins.iterdir()) == []


@responses.activate
def test_single_file_plugin_download_error(single_file_env):
    responses.add(responses.GET, PLUGIN_URL, status=404)

    with pytest.raises(exceptions.NetworkError):
        single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")


@responses.activate
def test_single_file_plugin_copy_error(single_file_env, monkeypatch):
    responses.add(responses.GET, PLUGIN_URL, body="PLUGIN = True\n")

    def fail_copy(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(single_file_plugin.shutil, "copy", fail_copy)

    with pytest.raises(exceptions.UpdateError) as exc:
        single_file_plugin.perform_update("target", {"url": PLUGIN_URL}, "1.0")

    assert "Could not copy" in str(exc.value)


def test_single_file_plugin_requires_url(single_file_env):
    with pytest.raises(exceptions.ConfigurationInvalid):
        single_file_plugin.perform_update("target", {}, "1.0")


def test_single_file_plugin_offline():
    with pytest.raises(exceptions.CannotUpdateOffline):
        single_file_plugin.perform_update(
            "target", {"url": PLUGIN_URL}, "1.0", online=False
        )


def test_single_file_plugin_can_perform_update_offline():
    assert single_file_plugin.can_perform_update("target", {}, online=True) is True
    assert single_file_plugin.can_perform_update("target", {}, online=False) is False
    assert (
        single_file_plugin.can_perform_update("target", {"offline": True}, online=False)
        is True
    )


# ~~ update_script


class RecordingCaller:
    def __init__(self, failures=None):
        self.calls = []
        self.failures = failures or {}

    def checked_call(self, command, cwd=None):
        self.calls.append((command, cwd))
        if command in self.failures:
            raise self.failures[command]
        return 0, [], []


@pytest.fixture
def script_caller(monkeypatch):
    caller = RecordingCaller()
    monkeypatch.setattr(update_script, "_get_caller", lambda log_cb=None: caller)
    return caller


def test_update_script_formats_placeholders(script_caller, tmp_path):
    result = update_script.perform_update(
        "target",
        {
            "update_script": "run {python} {folder} {target} {branch} {force}",
            "update_folder": str(tmp_path),
            "update_branch": "next",
            "force_exact_version": True,
        },
        "1.2.3",
    )

    assert result == "ok"
    command, cwd = script_caller.calls[0]
    assert command == (f"run {sys.executable} {tmp_path} 1.2.3 next true")
    assert cwd == str(tmp_path)


def test_update_script_defaults_branch_and_force(script_caller, tmp_path):
    update_script.perform_update(
        "target",
        {"update_script": "run {branch} {force}", "checkout_folder": str(tmp_path)},
        "1.2.3",
    )

    assert script_caller.calls[0][0] == "run  false"
    assert script_caller.calls[0][1] == str(tmp_path)


def test_update_script_runs_pre_and_post_scripts(script_caller, tmp_path):
    update_script.perform_update(
        "target",
        {
            "update_script": "update",
            "update_folder": str(tmp_path),
            "pre_update_script": "pre",
            "post_update_script": "post",
        },
        "1.2.3",
    )

    assert [call[0] for call in script_caller.calls] == ["pre", "update", "post"]


def test_update_script_ignores_pre_and_post_failures(monkeypatch, tmp_path):
    caller = RecordingCaller(
        failures={
            "pre": CommandlineError(1, ["pre out"], ["pre err"]),
            "post": CommandlineError(2, ["post out"], ["post err"]),
        }
    )
    monkeypatch.setattr(update_script, "_get_caller", lambda log_cb=None: caller)

    result = update_script.perform_update(
        "target",
        {
            "update_script": "update",
            "update_folder": str(tmp_path),
            "pre_update_script": "pre",
            "post_update_script": "post",
        },
        "1.2.3",
    )

    assert result == "ok"
    assert [call[0] for call in caller.calls] == ["pre", "update", "post"]


def test_update_script_failure_raises_update_error(monkeypatch, tmp_path):
    caller = RecordingCaller(failures={"update": CommandlineError(3, ["out"], ["err"])})
    monkeypatch.setattr(update_script, "_get_caller", lambda log_cb=None: caller)

    with pytest.raises(exceptions.UpdateError) as exc:
        update_script.perform_update(
            "target",
            {
                "update_script": "update",
                "update_folder": str(tmp_path),
                "post_update_script": "post",
            },
            "1.2.3",
        )

    assert exc.value.data == (["out"], ["err"])
    assert [call[0] for call in caller.calls] == ["update"]


def test_update_script_requires_folder(tmp_path):
    with pytest.raises(exceptions.ConfigurationInvalid):
        update_script.perform_update(
            "target",
            {"update_script": "update", "update_folder": str(tmp_path / "missing")},
            "1.2.3",
        )


def test_update_script_can_perform_update(tmp_path):
    existing = {"update_script": "update", "update_folder": str(tmp_path)}

    assert update_script.can_perform_update("target", existing) is True
    assert (
        update_script.can_perform_update(
            "target", {"update_script": "update", "update_folder": "/does/not/exist"}
        )
        is False
    )
    assert (
        update_script.can_perform_update(
            "target", {"update_script": "update"}, online=False
        )
        is False
    )


def test_update_script_can_use_checkout_folder(tmp_path):
    check = {"update_script": "update", "checkout_folder": str(tmp_path)}

    assert update_script.can_perform_update("target", check) is True


def test_update_script_runs_external_process(fake_process, monkeypatch):
    monkeypatch.setattr(sarge, "Popen", subprocess.Popen)
    fake_process.register_subprocess(["fake-update"], stdout=["updated"])

    result = update_script.perform_update(
        "target",
        {"update_script": "fake-update", "update_folder": str(tempfile.gettempdir())},
        "1.2.3",
    )

    assert result == "ok"
    assert list(fake_process.calls) == [["fake-update"]]


@pytest.mark.xfail(
    strict=True,
    reason="update_script.perform_update calls the check dict, "
    "`check('offline', False)`, so offline mode raises TypeError instead of "
    "CannotUpdateOffline",
)
def test_update_script_offline_raises_cannot_update_offline(tmp_path):
    with pytest.raises(exceptions.CannotUpdateOffline):
        update_script.perform_update(
            "target",
            {"update_script": "update", "update_folder": str(tmp_path)},
            "1.2.3",
            online=False,
        )


# ~~ sleep_a_bit


def test_sleep_a_bit_logs_and_sleeps(monkeypatch):
    clock = {"now": 0.0}
    recorded = []

    def record(lines, prefix=None, stream=None):
        for line in lines:
            recorded.append({"line": line, "prefix": prefix, "stream": stream})

    monkeypatch.setattr(sleep_a_bit.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(
        sleep_a_bit.time,
        "sleep",
        lambda duration: clock.__setitem__("now", clock["now"] + duration),
    )

    result = sleep_a_bit.perform_update("target", {"duration": 12}, "1.0", log_cb=record)

    assert result is None
    assert [entry["line"] for entry in recorded] == [
        "12.0s left...",
        "7.0s left...",
        "2.0s left...",
    ]
    assert all(entry["stream"] == "output" for entry in recorded)


def test_sleep_a_bit_default_duration(monkeypatch):
    clock = {"now": 0.0}
    sleeps = []
    messages = []

    monkeypatch.setattr(sleep_a_bit.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(
        sleep_a_bit.time,
        "sleep",
        lambda duration: (
            sleeps.append(duration),
            clock.__setitem__("now", clock["now"] + duration),
        ),
    )

    sleep_a_bit.perform_update(
        "target",
        {},
        "1.0",
        log_cb=lambda lines, prefix=None, stream=None: messages.extend(lines),
    )

    assert sleeps == [5, 5, 5, 5, 5, 5]
    assert len(messages) == 6
    assert messages[0] == "30.0s left..."


def test_sleep_a_bit_can_always_update():
    assert sleep_a_bit.can_perform_update("target", {}) is True
    assert sleep_a_bit.can_perform_update("target", {}, online=False) is True


# ~~ python_updater


class PluginUpdater:
    def __init__(self, result="ok"):
        self.result = result
        self.calls = []

    def perform_update(self, target, check, target_version, **kwargs):
        self.calls.append((target, check, target_version, kwargs))
        return self.result


class LegacyPluginUpdater:
    def __init__(self):
        self.calls = []

    def perform_update(self, target, check, target_version):
        self.calls.append((target, check, target_version))
        return "ok"


def test_python_updater_can_perform_update_requires_implementation():
    assert python_updater.can_perform_update("target", {}) is False
    assert python_updater.can_perform_update("target", {"python_updater": None}) is False
    assert (
        python_updater.can_perform_update("target", {"python_updater": object()}) is False
    )
    assert (
        python_updater.can_perform_update("target", {"python_updater": PluginUpdater()})
        is True
    )
    assert (
        python_updater.can_perform_update(
            "target", {"python_updater": PluginUpdater()}, online=False
        )
        is False
    )
    assert (
        python_updater.can_perform_update(
            "target", {"python_updater": PluginUpdater(), "offline": True}, online=False
        )
        is True
    )


def test_python_updater_delegates_with_keywords():
    updater = PluginUpdater("updated")
    log_cb = object()

    result = python_updater.perform_update(
        "target",
        {"python_updater": updater},
        "1.2.3",
        log_cb=log_cb,
        online=True,
        force=True,
    )

    assert result == "updated"
    assert updater.calls == [
        (
            "target",
            {"python_updater": updater},
            "1.2.3",
            {"log_cb": log_cb, "online": True, "force": True},
        )
    ]


def test_python_updater_supports_legacy_signature():
    updater = LegacyPluginUpdater()

    result = python_updater.perform_update("target", {"python_updater": updater}, "1.2.3")

    assert result == "ok"
    assert updater.calls == [("target", {"python_updater": updater}, "1.2.3")]


@pytest.mark.xfail(
    strict=True,
    reason="python_updater.perform_update calls the check dict, "
    "`check('offline', False)`, so offline mode raises TypeError instead of "
    "CannotUpdateOffline",
)
def test_python_updater_offline_raises_cannot_update_offline():
    with pytest.raises(exceptions.CannotUpdateOffline):
        python_updater.perform_update(
            "target", {"python_updater": PluginUpdater()}, "1.2.3", online=False
        )
