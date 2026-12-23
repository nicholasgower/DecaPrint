"""A source build compiles the native library only where Blood can.

`setup.py` decides that from `sysconfig.get_platform()`. `platform.machine()` is not
good enough: 32-bit Python on 64-bit Windows reports AMD64, so the build would put a
win_amd64 binary into a win32 wheel. See ``docs/development/native-gcode.md``.
"""

from __future__ import annotations

import importlib.util
import sys
import sysconfig
from pathlib import Path
from types import ModuleType

import pytest

SETUP = Path(__file__).resolve().parents[1] / "setup.py"


@pytest.fixture(scope="module")
def setup_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("octoprint_setup", SETUP)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("sys_platform", "platform_tag", "expected"),
    [
        ("linux", "linux-x86_64", True),
        ("linux", "linux-aarch64", True),
        ("linux", "linux-armv7l", False),
        ("win32", "win32", False),
        ("win32", "win-amd64", True),
        ("win32", "win-arm64", False),
        ("linux", "linux-ppc64le", False),
        ("linux", "linux-s390x", False),
        ("linux", "linux-riscv64", False),
        ("freebsd14", "freebsd-14-1-amd64", False),
        ("darwin", "macosx-10.9-universal2", False),
    ],
)
def test_native_target_detection(
    setup_module, monkeypatch, sys_platform, platform_tag, expected
):
    monkeypatch.delenv("OCTOPRINT_BUILD_NATIVE", raising=False)
    monkeypatch.setattr(sys, "platform", sys_platform)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: platform_tag)
    assert setup_module.native_build_requested() is expected


@pytest.mark.parametrize(("setting", "expected"), [("0", False), ("1", True)])
def test_environment_override(setup_module, monkeypatch, setting, expected):
    monkeypatch.setenv("OCTOPRINT_BUILD_NATIVE", setting)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "linux-ppc64le")
    assert setup_module.native_build_requested() is expected


def _broken_compiler(monkeypatch, setup_module):
    def run(*args, **kwargs):
        raise FileNotFoundError("blood")

    monkeypatch.setattr(setup_module.subprocess, "run", run)


def test_a_missing_compiler_keeps_the_python_backend(setup_module, monkeypatch, tmp_path):
    _broken_compiler(monkeypatch, setup_module)
    monkeypatch.delenv("OCTOPRINT_BUILD_NATIVE", raising=False)
    monkeypatch.setattr(setup_module, "native_build_requested", lambda: True)

    assert setup_module.build_native_library(str(tmp_path)) is False
    assert list(tmp_path.iterdir()) == []


def test_a_missing_compiler_fails_an_explicit_native_build(
    setup_module, monkeypatch, tmp_path
):
    _broken_compiler(monkeypatch, setup_module)
    monkeypatch.setenv("OCTOPRINT_BUILD_NATIVE", "1")

    with pytest.raises(FileNotFoundError):
        setup_module.build_native_library(str(tmp_path))
