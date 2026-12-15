#!/usr/bin/env python3
"""Verify the standalone DecaPrint Switch wheel and its metadata.

Usage::

    python tools/ci/check_switch_plugin_wheel.py wheelhouse

Reads the single ``.whl`` in ``wheelhouse`` and checks that it ships the
``octoprint_decaprintswitch`` package with its template and static JS asset,
that the files are byte-identical to the standalone source tree, and that the
wheel name, ``METADATA`` and ``entry_points.txt`` agree with
``standalone/decaprint_switch/pyproject.toml``.
"""

from __future__ import annotations

import argparse
import configparser
import email.parser
import re
import sys
import zipfile
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[2]
DISTRIBUTION = ROOT / "standalone" / "decaprint_switch"
PACKAGE = "octoprint_decaprintswitch"
FILES = (
    "__init__.py",
    "templates/decaprint_switch_settings.jinja2",
    "static/js/decaprint_switch.js",
)


def _normalized_name(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _specifier_set(value: str) -> set[str]:
    return {part.strip() for part in value.split(",") if part.strip()}


def verify_wheel(wheel: Path, distribution: Path = DISTRIBUTION) -> list[str]:
    """Return every mismatch between ``wheel`` and the distribution source."""
    errors: list[str] = []
    project = tomllib.loads((distribution / "pyproject.toml").read_text(encoding="utf-8"))
    metadata_project = project["project"]
    version = metadata_project["version"]
    expected_prefix = f"{_normalized_name(metadata_project['name'])}-{version}-"

    if not wheel.name.lower().startswith(expected_prefix):
        errors.append(
            f"{wheel.name}: name does not start with expected {expected_prefix!r}"
        )
    if not wheel.name.lower().endswith("-py3-none-any.whl"):
        errors.append(f"{wheel.name}: expected a py3-none-any wheel")

    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())

        for relative in FILES:
            member = f"{PACKAGE}/{relative}"
            if member not in names:
                errors.append(f"{wheel.name}: missing {member}")
                continue
            expected_bytes = (distribution / "src" / PACKAGE / relative).read_bytes()
            if archive.read(member) != expected_bytes:
                errors.append(f"{wheel.name}: {member} differs from the source tree")

        dist_infos = {name.split("/", 1)[0] for name in names if ".dist-info/" in name}
        if len(dist_infos) != 1:
            errors.append(
                f"{wheel.name}: expected one .dist-info directory, got {dist_infos}"
            )
            return errors
        dist_info = dist_infos.pop()

        metadata_member = f"{dist_info}/METADATA"
        entry_points_member = f"{dist_info}/entry_points.txt"
        wheel_member = f"{dist_info}/WHEEL"
        for member in (metadata_member, entry_points_member, wheel_member):
            if member not in names:
                errors.append(f"{wheel.name}: missing {member}")

        if metadata_member in names:
            metadata = email.parser.Parser().parsestr(
                archive.read(metadata_member).decode("utf-8")
            )
            if metadata.get("Name") != metadata_project["name"]:
                errors.append(
                    f"{wheel.name}: METADATA Name {metadata.get('Name')!r} does not match"
                )
            if metadata.get("Version") != version:
                errors.append(
                    f"{wheel.name}: METADATA Version {metadata.get('Version')!r} "
                    f"does not match {version!r}"
                )
            if metadata.get("Summary") != metadata_project["description"]:
                errors.append(
                    f"{wheel.name}: METADATA Summary {metadata.get('Summary')!r} "
                    "does not match the project description"
                )
            if _specifier_set(metadata.get("Requires-Python", "")) != _specifier_set(
                metadata_project["requires-python"]
            ):
                errors.append(
                    f"{wheel.name}: METADATA Requires-Python "
                    f"{metadata.get('Requires-Python')!r} does not match "
                    f"{metadata_project['requires-python']!r}"
                )
            if metadata.get("License-Expression") != metadata_project["license"]:
                errors.append(
                    f"{wheel.name}: METADATA License-Expression "
                    f"{metadata.get('License-Expression')!r} does not match"
                )

        if entry_points_member in names:
            parser = configparser.ConfigParser(interpolation=None)
            parser.optionxform = str
            parser.read_string(archive.read(entry_points_member).decode("utf-8"))
            expected = metadata_project["entry-points"]["octoprint.plugin"]
            actual = (
                dict(parser["octoprint.plugin"])
                if parser.has_section("octoprint.plugin")
                else None
            )
            if actual != expected:
                errors.append(
                    f"{wheel.name}: octoprint.plugin entry points {actual!r} "
                    f"do not match {expected!r}"
                )

        if wheel_member in names:
            wheel_metadata = email.parser.Parser().parsestr(
                archive.read(wheel_member).decode("utf-8")
            )
            if wheel_metadata.get("Root-Is-Purelib") != "true":
                errors.append(f"{wheel.name}: wheel is not marked as pure Python")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheelhouse", type=Path)
    args = parser.parse_args()

    wheels = sorted(args.wheelhouse.glob("*.whl"))
    if len(wheels) != 1:
        print(
            f"Expected exactly one wheel in {args.wheelhouse}, found {len(wheels)}",
            file=sys.stderr,
        )
        return 1

    errors = verify_wheel(wheels[0])
    if errors:
        print("Invalid switch plugin wheel:", *errors, sep="\n- ", file=sys.stderr)
        return 1
    print(f"{wheels[0].name} is valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
