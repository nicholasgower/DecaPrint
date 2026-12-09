"""The native wheel check compares a wheel's tag with the binary it contains.

A cross-compiled wheel can carry the right tag and the wrong machine code, because
the tag comes from the Python interpreter, not from the build backend. The script
reads the executable header instead - see ``docs/development/native-gcode.md``.

The script lives under ``tools/``, which is not a package, so it is loaded by file
path. Every fixture builds a small wheel under ``tmp_path``; nothing is downloaded
and no real wheel is inspected.
"""

from __future__ import annotations

import importlib.util
import struct
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "ci" / "check_native_wheels.py"


@pytest.fixture(scope="module")
def checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_native_wheels", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def elf(machine: int, little_endian: bool = True) -> bytes:
    data = bytearray(64)
    data[0:4] = b"\x7fELF"
    data[4] = 2
    data[5] = 1 if little_endian else 2
    data[18:20] = struct.pack("<H" if little_endian else ">H", machine)
    return bytes(data)


def pe(machine: int) -> bytes:
    data = bytearray(128)
    data[0:2] = b"MZ"
    data[0x3C:0x40] = struct.pack("<I", 64)
    data[64:68] = b"PE\0\0"
    data[68:70] = struct.pack("<H", machine)
    return bytes(data)


def macho(cpu: int) -> bytes:
    return struct.pack("<II", 0xFEEDFACF, cpu) + bytes(8)


def wheel(tmp_path, tag, binary=None, member="octoprint/util/_gcode_core.abi3.so"):
    path = tmp_path / f"octoprint-1.0-cp311-abi3-{tag}.whl"
    with zipfile.ZipFile(path, "w") as archive:
        if binary is not None:
            archive.writestr(member, binary)
    return path


@pytest.mark.parametrize(
    ("tag", "binary", "detail"),
    [
        ("manylinux_2_28_x86_64", elf(62), "elf machine 0x3e"),
        ("manylinux_2_28_i686", elf(3), "elf machine 0x3"),
        ("manylinux_2_31_armv7l", elf(40), "elf machine 0x28"),
        ("musllinux_1_2_aarch64", elf(183), "elf machine 0xb7"),
        ("manylinux_2_28_aarch64", elf(183, little_endian=False), "elf machine 0xb7"),
        ("macosx_10_13_x86_64", macho(0x01000007), "macho machine 0x1000007"),
        ("macosx_11_0_arm64", macho(0x0100000C), "macho machine 0x100000c"),
        ("win_amd64", pe(0x8664), "pe machine 0x8664"),
        ("win32", pe(0x14C), "pe machine 0x14c"),
        ("win_arm64", pe(0xAA64), "pe machine 0xaa64"),
    ],
)
def test_matching_binary_passes(checker, tmp_path, tag, binary, detail):
    path = wheel(tmp_path, tag, binary)
    assert checker.check(path) == f"octoprint/util/_gcode_core.abi3.so is {detail}"


@pytest.mark.parametrize(
    ("tag", "binary"),
    [
        # a cross-compile that silently kept the host architecture
        ("win_arm64", pe(0x8664)),
        ("manylinux_2_28_aarch64", elf(62)),
        ("manylinux_2_28_i686", elf(62)),
        ("macosx_11_0_arm64", macho(0x01000007)),
        ("win32", elf(3)),
    ],
)
def test_wrong_binary_fails(checker, tmp_path, tag, binary):
    with pytest.raises(SystemExit) as exc:
        checker.check(wheel(tmp_path, tag, binary))
    assert "the tag promises" in str(exc.value)


def test_universal_wheel_has_no_extension(checker, tmp_path):
    assert checker.check(wheel(tmp_path, "any")) == "pure Python"


def test_universal_wheel_with_extension_fails(checker, tmp_path):
    path = wheel(tmp_path, "any", elf(62), member="octoprint/util/_gcode_core.py")
    with pytest.raises(SystemExit) as exc:
        checker.check(path)
    assert "universal wheel contains" in str(exc.value)


def test_platform_wheel_without_extension_fails(checker, tmp_path):
    with pytest.raises(SystemExit) as exc:
        checker.check(wheel(tmp_path, "win_amd64"))
    assert "expected one" in str(exc.value)


def test_unrepaired_linux_wheel_fails(checker, tmp_path):
    path = wheel(tmp_path, "linux_x86_64", elf(62))
    with pytest.raises(SystemExit) as exc:
        checker.check(path)
    assert "OCTOPRINT_BUILD_NATIVE=0" in str(exc.value)


def test_main_reports_every_wheel(checker, tmp_path, capsys):
    wheel(tmp_path, "win_amd64", pe(0x8664))
    wheel(tmp_path, "win_arm64", pe(0x8664))

    assert checker.main([str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "ok   octoprint-1.0-cp311-abi3-win_amd64.whl" in output
    assert "FAIL octoprint-1.0-cp311-abi3-win_arm64.whl" in output
    assert "1 of 2 wheels verified" in output


def test_main_without_wheels_fails(checker, tmp_path):
    assert checker.main([str(tmp_path)]) == 1
