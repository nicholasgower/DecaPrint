#!/usr/bin/env python3
"""Profile the performance workloads with pyinstrument and cProfile.

Run ``task profile`` or ``python tools/perf/audit.py``. Pass workload names to
profile only some of them, for example ``python tools/perf/audit.py gcode``.
"""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import cProfile
import io
import os
import pstats
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tests" / "performance"))

import workloads  # ty: ignore[unresolved-import]
from pyinstrument import Profiler

import octoprint.filemanager
from octoprint.filemanager.storage.local import LocalFileStorage
from octoprint.plugins.serial_connector.serial_comm import parse_temperature_line
from octoprint.settings import Settings
from octoprint.util.gcodeInterpreter import GcodeInterpreter


def profile_gcode(directory: Path) -> None:
    # Profile the Python interpreter, which is still the reference and the
    # fallback; the native backend is measured by tests/performance.
    os.environ["OCTOPRINT_GCODE_BACKEND"] = "python"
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


_REST_CLIENT = None


def profile_rest(directory: Path) -> None:
    global _REST_CLIENT
    if _REST_CLIENT is None:
        from _fakes.app import ApiClient, build_app  # ty: ignore[unresolved-import]

        application = build_app(directory / "basedir")
        _REST_CLIENT = ApiClient(
            client=application.app.test_client(), application=application
        )

    client = _REST_CLIENT
    for _ in range(20):
        client.get("/api/settings")
        client.get("/api/files")
        client.get("/api/printer")


WORKLOADS = {
    "gcode": profile_gcode,
    "serial": profile_serial,
    "storage": profile_storage,
    "settings": profile_settings,
    "rest": profile_rest,
}


def cprofile_report(func, directory: Path, limit: int = 15) -> str:
    profiler = cProfile.Profile()
    profiler.enable()
    func(directory)
    profiler.disable()

    stream = io.StringIO()
    stats = pstats.Stats(profiler, stream=stream).strip_dirs()
    stats.sort_stats("cumulative").print_stats(limit)
    return stream.getvalue()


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
    parser.add_argument(
        "--no-cprofile",
        action="store_true",
        help="Skip the cProfile pass and only run pyinstrument.",
    )
    args = parser.parse_args()

    selected = args.workloads or list(WORKLOADS)

    with tempfile.TemporaryDirectory(prefix="decaprint-perf-") as temporary:
        directory = Path(temporary)
        for name in selected:
            profiler = Profiler(interval=0.001)
            with profiler:
                WORKLOADS[name](directory)

            print(f"\n## {name} (pyinstrument)\n")
            print(profiler.output_text(unicode=True, color=False))

            if not args.no_cprofile:
                print(f"\n## {name} (cProfile, cumulative)\n")
                print(cprofile_report(WORKLOADS[name], directory))

            if args.html:
                args.html.mkdir(parents=True, exist_ok=True)
                target = args.html / f"{name}.html"
                profiler.write_html(str(target))
                print(f"wrote {target}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
