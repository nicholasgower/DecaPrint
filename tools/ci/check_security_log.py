#!/usr/bin/env python3
"""Validate the audit log in ``docs/security.md`` section 6.

The weekly upstream sync appends a row to the security log from an automated
agent, so the table has to stay machine-readable: eight columns, a unique
``V<n>`` id, an ISO date, and one of the documented kinds. A malformed row
would make the audit look recorded when it is not.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

DEFAULT = Path("docs/security.md")
KINDS = {"Found, fixed", "Hardened", "No findings", "Found, open"}
ROW = re.compile(r"^\|\s*(V\d+)\s*\|")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COLUMNS = 8


def split_cells(line: str) -> list[str]:
    """Split a Markdown table row, keeping an escaped pipe inside its cell."""
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for char in line.strip().strip("|"):
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            current.append(char)
            escaped = True
        elif char == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    cells.append("".join(current).strip())
    return cells


def validate(text: str) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        match = ROW.match(line)
        if not match:
            continue

        identifier = match.group(1)
        cells = split_cells(line)
        if len(cells) != COLUMNS:
            errors.append(
                f"line {number}: {identifier} has {len(cells)} cells, expected {COLUMNS}"
            )
            continue
        if identifier in seen:
            errors.append(f"line {number}: duplicate audit id {identifier}")
        seen.add(identifier)
        if not DATE.match(cells[1]):
            errors.append(
                f"line {number}: {identifier} date {cells[1]!r} is not YYYY-MM-DD"
            )
        if cells[2] not in KINDS:
            errors.append(
                f"line {number}: {identifier} kind {cells[2]!r} is not one of "
                + ", ".join(sorted(KINDS))
            )
        if not cells[3] or not cells[4]:
            errors.append(f"line {number}: {identifier} needs an area and a finding")

    if not seen:
        errors.append("no audit rows found")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?", default=DEFAULT)
    args = parser.parse_args()

    errors = validate(args.path.read_text(encoding="utf-8"))
    if errors:
        print("Invalid security log:", *errors, sep="\n- ")
        return 1
    print(f"{args.path} has a valid audit log.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
