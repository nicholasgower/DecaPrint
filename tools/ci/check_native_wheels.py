#!/usr/bin/env python3
"""Verify that every wheel in a wheelhouse contains a binary for the tag it claims.

A wheel's platform tag comes from the Python interpreter it was built with, not
from the binary the build backend produced, so a cross-compiled wheel can carry
the right tag and the wrong machine code. This reads the executable header of
the bundled ``_gcode_core`` extension and compares it with the tag, and checks
that the universal wheel carries no extension at all.

Usage::

    python tools/ci/check_native_wheels.py wheelhouse

Exits non-zero and names every wheel that does not match.
"""

from __future__ import annotations

import argparse
import struct
import sys
import zipfile
from pathlib import Path

#: Path of the extension inside the wheel, without the platform suffix.
EXTENSION = "octoprint/util/_gcode_core"

ELF_MACHINES = {
    "x86_64": 62,
    "i686": 3,
    "aarch64": 183,
    "armv7l": 40,
    "ppc64le": 21,
    "s390x": 22,
    "riscv64": 243,
}

PE_MACHINES = {
    "win32": 0x14C,
    "win_amd64": 0x8664,
    "win_arm64": 0xAA64,
}

MACHO_CPUS = {
    "x86_64": 0x01000007,
    "arm64": 0x0100000C,
}


def wheel_platform(wheel: Path) -> str:
    """The platform tag of a wheel file name, e.g. ``manylinux_2_28_x86_64``."""
    return wheel.name[: -len(".whl")].split("-")[-1].split(".")[0]


def _arch(platform: str, table: dict[str, int]) -> int:
    """The machine constant for the architecture a platform tag ends with."""
    for arch, machine in table.items():
        if platform.endswith("_" + arch):
            return machine
    raise SystemExit(f"unsupported platform tag {platform!r}")


def expected_machine(wheel: Path) -> tuple[str, int] | None:
    """The (format, machine) pair the wheel's platform tag promises, or None."""
    platform = wheel_platform(wheel)
    if platform == "any":
        return None
    if platform.startswith(("manylinux", "musllinux")):
        return ("elf", _arch(platform, ELF_MACHINES))
    if platform.startswith("macosx"):
        return ("macho", _arch(platform, MACHO_CPUS))
    if platform in PE_MACHINES:
        return ("pe", PE_MACHINES[platform])
    if platform.startswith("linux_"):
        raise SystemExit(
            f"{wheel.name}: unrepaired Linux wheel, the distribution build has to run"
            " with OCTOPRINT_BUILD_NATIVE=0"
        )
    raise SystemExit(f"{wheel.name}: unsupported platform tag {platform!r}")


def _elf_machine(data: bytes) -> int:
    order = "<" if data[5] == 1 else ">"
    return struct.unpack(order + "H", data[18:20])[0]


def _pe_machine(data: bytes) -> int:
    (offset,) = struct.unpack("<I", data[0x3C:0x40])
    if data[offset : offset + 4] != b"PE\0\0":
        raise SystemExit("not a PE image")
    return struct.unpack("<H", data[offset + 4 : offset + 6])[0]


def _macho_machine(data: bytes) -> int:
    (magic,) = struct.unpack("<I", data[:4])
    if magic in (0xFEEDFACF, 0xFEEDFACE):
        order = "<"
    elif magic in (0xCFFAEDFE, 0xCEFAEDFE):
        order = ">"
    else:
        raise SystemExit("not a Mach-O image")
    return struct.unpack(order + "I", data[4:8])[0]


def read_machine(data: bytes) -> tuple[str, int]:
    """The (format, machine) pair of an executable image, from its header."""
    if data[:4] == b"\x7fELF":
        return ("elf", _elf_machine(data))
    if data[:2] == b"MZ":
        return ("pe", _pe_machine(data))
    return ("macho", _macho_machine(data))


def check(wheel: Path) -> str:
    """A one line description of the wheel, or raise SystemExit with the problem."""
    with zipfile.ZipFile(wheel) as archive:
        members = [
            name
            for name in archive.namelist()
            if name.startswith(EXTENSION) and not name.endswith("/")
        ]
        expected = expected_machine(wheel)
        if expected is None:
            if members:
                raise SystemExit(f"universal wheel contains {', '.join(members)}")
            return "pure Python"
        if len(members) != 1:
            raise SystemExit(f"expected one {EXTENSION} extension, found {len(members)}")
        data = archive.read(members[0])

    actual = read_machine(data)
    if actual != expected:
        raise SystemExit(
            f"{members[0]} is {actual[0]} machine 0x{actual[1]:x},"
            f" the tag promises {expected[0]} machine 0x{expected[1]:x}"
        )
    return f"{members[0]} is {actual[0]} machine 0x{actual[1]:x}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("wheelhouse", type=Path, help="directory with the wheels")
    args = parser.parse_args(argv)

    wheels = sorted(args.wheelhouse.glob("*.whl"))
    if not wheels:
        print(f"no wheels in {args.wheelhouse}", file=sys.stderr)
        return 1

    failed = 0
    for wheel in wheels:
        try:
            detail = check(wheel)
        except SystemExit as exc:
            failed += 1
            print(f"FAIL {wheel.name}: {exc}")
        else:
            print(f"ok   {wheel.name}: {detail}")

    print(f"{len(wheels) - failed} of {len(wheels)} wheels verified")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
