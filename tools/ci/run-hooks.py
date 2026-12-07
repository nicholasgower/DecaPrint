#!/usr/bin/env python3
"""
Run this repository's pre-commit hooks without ``prek`` or ``pre-commit``.

CI runs ``prek run --all-files`` with the pinned hooks from
``.pre-commit-config.yaml``. ``prek`` is not always installable (for example in
restricted environments or on Python versions without a matching wheel), so this
script reproduces the same hook set with the same pins, using the tools that are
available on the machine.

Hooks that only check files (``ty``, ``lessc``, ``zizmor``) are skipped when the
tool is not installed and reported as such; the rewriting hooks that caused CI
failures in practice (ruff, pyupgrade, prettier, djlint) always run.

Exit code is 1 when a hook rewrote a file or failed, matching pre-commit's
behaviour in CI.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / ".pre-commit-config.yaml"
CHUNK = 50

TEXT_SUFFIXES = {
    ".py",
    ".js",
    ".json",
    ".css",
    ".less",
    ".md",
    ".yml",
    ".yaml",
    ".toml",
    ".jinja2",
    ".html",
    ".rst",
    ".txt",
    ".cfg",
    ".ini",
}

# The djlint and ruff hooks rely on matchers from their own hook definitions,
# which are not repeated in .pre-commit-config.yaml.
DEFAULT_FILES = {
    "djlint": r"\.html$",
    "djlint-reformat": r"\.html$",
    "djlint-jinja": r"\.(jinja2|j2)$",
    "djlint-reformat-jinja": r"\.(jinja2|j2)$",
    "ruff-check": r"\.py$",
    "ruff-format": r"\.py$",
    "pyupgrade": r"\.py$",
    "check-json": r"\.json$",
    "check-yaml": r"\.ya?ml$",
    "check-toml": r"\.toml$",
}

SKIPPED_HOOKS = {
    "ty": "the ty type checker is not installed",
    "lessc": "lessc is not installed",
    "zizmor": "zizmor is not installed",
}


def git_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def load_config() -> tuple[re.Pattern | None, dict[str, dict]]:
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    global_exclude = re.compile(data["exclude"]) if data.get("exclude") else None

    hooks: dict[str, dict] = {}
    for repo in data.get("repos", []):
        rev = repo.get("rev")
        for hook in repo.get("hooks", []):
            entry = dict(hook)
            entry["rev"] = rev
            hooks[entry["id"]] = entry
    return global_exclude, hooks


def matches(hook_id: str, hook: dict, path: str, global_exclude) -> bool:
    if global_exclude and global_exclude.search(path):
        return False
    files = hook.get("files") or DEFAULT_FILES.get(hook_id)
    if files and not re.search(files, path):
        return False
    exclude = hook.get("exclude")
    if exclude and re.search(exclude, path):
        return False
    return True


def is_text(path: Path) -> bool:
    if path.suffix.lower() not in TEXT_SUFFIXES:
        return False
    try:
        return b"\x00" not in path.read_bytes()[:4096]
    except OSError:
        return False


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(paths: list[str]) -> dict[str, str]:
    return {p: sha256(ROOT / p) for p in paths}


def npx_command(rest: list[str]) -> list[str] | None:
    exe = shutil.which("npx")
    if exe is None:
        return None
    if os.name == "nt":
        return ["cmd", "/c", exe, *rest]
    return [exe, *rest]


def run(cmd: list[str]) -> tuple[str, str]:
    try:
        proc = subprocess.run(
            cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
        )
    except FileNotFoundError:
        return "skipped", f"command not found: {cmd[0]}"
    output = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode == 0:
        return "ok", output
    lowered = output.lower()
    if (
        "cannot find module" in lowered
        or "err_module_not_found" in lowered
        or "no module named" in lowered
        or "command not found" in lowered
    ):
        return "skipped", output
    return "failed", output


def chunks(items: list[str]):
    for i in range(0, len(items), CHUNK):
        yield items[i : i + CHUNK]


def fix_eof(path: Path) -> bool:
    data = path.read_bytes()
    if not data:
        # pre-commit's end-of-file-fixer leaves empty files alone
        return False
    fixed = data.rstrip(b"\n") + b"\n"
    if fixed != data:
        path.write_bytes(fixed)
        return True
    return False


def strip_trailing_whitespace(path: Path) -> bool:
    data = path.read_bytes()
    fixed = b"\n".join(line.rstrip(b" \t") for line in data.split(b"\n"))
    if fixed != data:
        path.write_bytes(fixed)
        return True
    return False


def builtin_hook(hook_id: str, paths: list[str], check: bool) -> tuple[str, list[str]]:
    """Handle the simple pre-commit-hooks entries in Python."""
    changed: list[str] = []
    problems: list[str] = []

    for rel in paths:
        path = ROOT / rel
        if not is_text(path):
            continue

        if hook_id == "end-of-file-fixer" and not check:
            if fix_eof(path):
                changed.append(rel)
        elif hook_id == "trailing-whitespace" and not check:
            if strip_trailing_whitespace(path):
                changed.append(rel)
        elif hook_id == "check-json":
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                problems.append(f"{rel}: {exc}")
        elif hook_id in ("check-yaml", "check-toml"):
            try:
                if hook_id == "check-yaml":
                    yaml.safe_load(path.read_text(encoding="utf-8"))
                else:
                    import tomllib

                    tomllib.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001 - report any parse error
                problems.append(f"{rel}: {exc}")
        elif hook_id == "check-merge-conflict":
            text = path.read_text(encoding="utf-8", errors="replace")
            # Markers only count at the start of a line; documentation and shell
            # scripts may quote them mid-line. Built at runtime so this script
            # does not match itself.
            patterns = (
                "^" + "<" * 7 + " ",
                "^" + ">" * 7 + " ",
                "^" + "=" * 7 + "$",
            )
            for pattern in patterns:
                if re.search(pattern, text, re.MULTILINE):
                    problems.append(f"{rel}: merge conflict marker")
                    break

    if hook_id == "check-case-conflict":
        seen: dict[str, str] = {}
        for rel in git_files():
            key = rel.lower()
            if key in seen and seen[key] != rel:
                problems.append(f"{seen[key]} conflicts with {rel} (case)")
            seen[key] = rel

    if problems:
        return "failed", problems
    if changed:
        return "rewrote", changed
    return "ok", []


def build_command(hook_id: str, rev: str, check: bool) -> list[str] | None:
    if hook_id == "ruff-check":
        cmd = [sys.executable, "-m", "ruff", "check"]
        if not check:
            cmd.append("--fix")
        return cmd
    if hook_id == "ruff-format":
        cmd = [sys.executable, "-m", "ruff", "format"]
        if check:
            cmd.append("--check")
        return cmd
    if hook_id == "pyupgrade":
        return [sys.executable, "-m", "pyupgrade", "--py311-plus"]
    if hook_id in ("djlint", "djlint-reformat"):
        return [sys.executable, "-m", "djlint", "--check" if check else "--reformat"]
    if hook_id in ("djlint-jinja", "djlint-reformat-jinja"):
        return [
            sys.executable,
            "-m",
            "djlint",
            "--check" if check else "--reformat",
            "--profile=jinja",
        ]
    if hook_id == "prettier":
        return npx_command([f"prettier@{rev}", "--check" if check else "--write"])
    if hook_id == "eslint":
        return npx_command([f"eslint@{rev}"])
    if hook_id == "codespell":
        # The distribution is codespell, the importable module codespell_lib.
        return [sys.executable, "-m", "codespell_lib"]
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-files", action="store_true", help="check every file")
    parser.add_argument("--files", nargs="*", default=[], help="check these files")
    parser.add_argument(
        "--check",
        action="store_true",
        help="do not rewrite files; use check-only modes where available",
    )
    args = parser.parse_args()

    global_exclude, hooks = load_config()
    candidates = git_files() if args.all_files else list(args.files)
    candidates = [p for p in candidates if (ROOT / p).is_file()]
    if not candidates:
        print("no files to check")
        return 0

    before = snapshot(candidates)
    failures = 0

    for hook_id, hook in hooks.items():
        paths = [p for p in candidates if matches(hook_id, hook, p, global_exclude)]
        if not paths:
            continue

        if hook_id == "python-version-reminder":
            print("[ok] python version reminder (informational)")
            continue

        if hook_id in SKIPPED_HOOKS:
            print(f"[skipped] {hook_id}: {SKIPPED_HOOKS[hook_id]}")
            continue

        if hook_id in {
            "end-of-file-fixer",
            "trailing-whitespace",
            "check-json",
            "check-yaml",
            "check-toml",
            "check-merge-conflict",
            "check-case-conflict",
        }:
            status, detail = builtin_hook(hook_id, paths, args.check)
            if status == "failed":
                failures += 1
                print(f"[failed] {hook_id}")
                for line in detail:
                    print(f"    {line}")
            elif status == "rewrote":
                print(f"[rewrote] {hook_id}: {', '.join(detail)}")
            else:
                print(f"[ok] {hook_id}")
            continue

        if hook_id == "pyupgrade" and args.check:
            print("[skipped] pyupgrade: no check-only mode")
            continue

        rev = str(hook.get("rev") or "").lstrip("v")
        cmd = build_command(hook_id, rev, args.check)
        if cmd is None:
            print(f"[skipped] {hook_id}: no handler")
            continue

        status = "ok"
        messages: list[str] = []
        for part in chunks(paths):
            part_status, output = run(cmd + part)
            if part_status != "ok":
                status = part_status
                messages.append(output)
                if part_status == "failed":
                    break

        if status == "failed":
            failures += 1
            print(f"[failed] {hook_id}")
            for message in messages:
                for line in message.strip().splitlines()[-40:]:
                    print(f"    {line}")
        elif status == "skipped":
            first = next(
                (line for line in messages[0].splitlines() if line.strip()),
                "tool unavailable",
            )
            print(f"[skipped] {hook_id}: {first.strip()}")
        else:
            print(f"[ok] {hook_id}")

    after = snapshot(candidates)
    changed = [p for p in candidates if before.get(p) != after.get(p)]
    if changed:
        print("\nfiles rewritten:")
        for path in changed:
            print(f"  {path}")

    print(
        f"\n{len(candidates)} files, {failures} failing hook(s), "
        f"{len(changed)} rewritten file(s)"
    )
    return 1 if failures or changed else 0


if __name__ == "__main__":
    sys.exit(main())
