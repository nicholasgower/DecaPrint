#!/usr/bin/env python3
"""Profile the performance workloads with pyinstrument.

Run ``task profile`` or ``python tools/perf/audit.py``. Pass workload names to
profile only some of them, for example ``python tools/perf/audit.py gcode``.
"""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "performance"))

import workloads  # ty: ignore[unresolved-import]
from pyinstrument import Profiler

import octoprint.filemanager
from octoprint.filemanager.storage.local import LocalFileStorage
from octoprint.plugins.serial_connector.serial_comm import parse_temperature_line
from octoprint.settings import Settings
from octoprint.util.gcodeInterpreter import GcodeInterpreter


def profile_gcode(directory: Path) -> None:
    path = workloads.write_gcode(directory / "performance.gcode")
    for _ in range(3):
        interpreter = GcodeInterpreter(incl_layers=True)
        interpreter.load(str(path))
        interpreter.get_result()


def profile_serial(directory: Path) -> None:
    lines = workloads.TEMPERATURE_LINES * 10
    for _ in range(50):
        current = 0
        for line in lines:
            current, _ = parse_temperature_line(line, current)


def profile_storage(directory: Path) -> None:
    with (
        mock.patch.object(octoprint.filemanager, "valid_file_type", return_value=True),
        mock.patch.object(
            octoprint.filemanager,
            "get_file_type",
            return_value=["machinecode", "gcode"],
        ),
    ):
        base = workloads.create_storage_tree(directory / "storage")
        storage = LocalFileStorage(str(base), create=True)
        for _ in range(5):
            storage.list_storage_entries(recursive=True, force_refresh=True)


def profile_settings(directory: Path) -> None:
    settings = Settings(basedir=str(directory / "basedir"))
    for _ in range(100_000):
        settings.get(["server", "port"])


WORKLOADS = {
    "gcode": profile_gcode,
    "serial": profile_serial,
    "storage": profile_storage,
    "settings": profile_settings,
}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Profile the performance workloads with pyinstrument."
    )
    parser.add_argument(
        "workloads",
        nargs="*",
        choices=list(WORKLOADS),
        help="Workloads to profile. Defaults to all of them.",
    )
    parser.add_argument(
        "--html",
        type=Path,
        default=None,
        metavar="DIR",
        help="Write one HTML report per workload to this directory.",
    )
    args = parser.parse_args()

    selected = args.workloads or list(WORKLOADS)

    with tempfile.TemporaryDirectory(prefix="decaprint-perf-") as temporary:
        directory = Path(temporary)
        for name in selected:
            profiler = Profiler(interval=0.001)
            with profiler:
                WORKLOADS[name](directory)

            print(f"\n## {name}\n")
            print(profiler.output_text(unicode=True, color=False))

            if args.html:
                args.html.mkdir(parents=True, exist_ok=True)
                target = args.html / f"{name}.html"
                profiler.write_html(str(target))
                print(f"wrote {target}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
