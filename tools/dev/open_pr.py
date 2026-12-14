#!/usr/bin/env python3
"""Open a pull request in the DecaPrint fork, never in upstream OctoPrint.

``gh pr create`` infers the target repository from the configured remotes and
picks ``upstream`` when both ``upstream`` and ``origin`` are present. This
wrapper always passes ``--repo nicholasgower/DecaPrint``, rejects a body that
contains an OctoPrint issue or pull request link without ``redirect.github.com``,
and verifies the URL ``gh`` prints before reporting success.

Usage:
    python tools/dev/open_pr.py --title "fix: ..." --body-file pr-body.md
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

FORK = "nicholasgower/DecaPrint"
DEFAULT_BASE = "dev"
LINKS_TOOL = Path(__file__).resolve().parents[1] / "ci" / "upstream_links.py"
PR_URL = re.compile(r"https://github\.com/([^/\s]+/[^/\s]+)/pull/([0-9]+)")


def _find_upstream_links(text: str) -> list[str]:
    spec = importlib.util.spec_from_file_location("upstream_links", LINKS_TOOL)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {LINKS_TOOL}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.find_upstream_links(text)


def build_command(
    title: str,
    body_file: Path,
    base: str = DEFAULT_BASE,
    draft: bool = False,
    head: str | None = None,
) -> list[str]:
    """Return the ``gh pr create`` command with the fork named explicitly."""
    command = [
        "gh",
        "pr",
        "create",
        "--repo",
        FORK,
        "--base",
        base,
        "--title",
        title,
        "--body-file",
        str(body_file),
    ]
    if draft:
        command.append("--draft")
    if head:
        command.extend(["--head", head])
    return command


def parse_pr_url(output: str) -> str:
    """Return the created PR URL, refusing one outside the DecaPrint fork."""
    matches = list(PR_URL.finditer(output))
    if not matches:
        raise ValueError("gh pr create did not print a pull request URL")
    match = matches[-1]
    repository = match.group(1)
    if repository.casefold() != FORK.casefold():
        raise ValueError(
            f"gh opened {match.group(0)} instead of {FORK}; "
            "close it immediately and reopen it in the fork"
        )
    return f"https://github.com/{FORK}/pull/{match.group(2)}"


def open_pr(
    title: str,
    body_file: Path,
    base: str = DEFAULT_BASE,
    draft: bool = False,
    head: str | None = None,
    runner: Any = subprocess.run,
) -> str:
    """Check the body for upstream links, run ``gh pr create`` and verify the URL."""
    body = body_file.read_text(encoding="utf-8")
    links = _find_upstream_links(body)
    if links:
        raise ValueError(
            "PR body contains upstream links; use redirect.github.com:\n"
            + "\n".join(links)
        )

    command = build_command(title, body_file, base=base, draft=draft, head=head)
    result = runner(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"gh pr create failed ({result.returncode}): {detail}")
    return parse_pr_url(result.stdout or "")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", required=True)
    parser.add_argument("--body-file", required=True, type=Path)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--head", help="head branch (defaults to the current branch)")
    parser.add_argument("--draft", action="store_true")
    args = parser.parse_args(argv)

    if not args.body_file.is_file():
        print(f"error: body file not found: {args.body_file}", file=sys.stderr)
        return 2
    try:
        url = open_pr(
            args.title,
            args.body_file,
            base=args.base,
            draft=args.draft,
            head=args.head,
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
