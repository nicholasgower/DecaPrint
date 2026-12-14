#!/usr/bin/env python3
"""Upload PR screenshots as GitHub user attachments.

GitHub has no documented REST endpoint for attaching images to a pull request
body, but the endpoint behind drag-and-drop in the web UI accepts raw image
bytes and returns a permanent URL. This script uploads images, prints Markdown
ready for a PR body, and with ``--pr`` inserts the images under the
"Screenshots" heading of an existing pull request and verifies the stored body.

A user token with push access is required (from ``GH_TOKEN``, ``GITHUB_TOKEN``
or ``gh auth token``); GitHub App tokens and Actions' ``GITHUB_TOKEN`` are
refused by the endpoint with 404.

Usage:
    python tools/dev/pr_attach.py shots/before.png shots/after.png
    python tools/dev/pr_attach.py --pr 123 shots/before.png shots/after.png
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

DEFAULT_REPO = "nicholasgower/DecaPrint"
API_ROOT = "https://api.github.com"
UPLOAD_URL = "https://uploads.github.com/user-attachments/assets"
UPLOAD_PATH_PREFIX = "/user-attachments/assets/"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ATTACHMENT_ID = re.compile(r"^[A-Za-z0-9-]+$")
ALT_UNSAFE = re.compile(r"[\[\]\\\r\n]+")


class AttachError(RuntimeError):
    """A user-facing failure that does not include secrets."""


def load_token() -> str:
    """Read a GitHub token from the environment or ``gh auth token``."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise AttachError(
            "no GitHub token: set GH_TOKEN or run `gh auth login`"
        ) from None
    token = result.stdout.strip()
    if result.returncode != 0 or not token:
        raise AttachError("no GitHub token: set GH_TOKEN or run `gh auth login`")
    return token


def validate_repo(repo: str) -> None:
    if not REPO_PATTERN.fullmatch(repo):
        raise AttachError(f"invalid repository {repo!r}; expected owner/name")


def validate_image(path: Path) -> tuple[Path, str]:
    """Return the resolved path and media type, or raise AttachError."""
    resolved = path.expanduser()
    if not resolved.is_file():
        raise AttachError(f"not a file: {path}")
    mime = CONTENT_TYPES.get(resolved.suffix.lower())
    if mime is None:
        raise AttachError(
            f"unsupported image type {resolved.suffix!r}: use PNG, JPEG, GIF, WebP or SVG"
        )
    size = resolved.stat().st_size
    if size == 0:
        raise AttachError(f"empty image: {path}")
    if size > MAX_IMAGE_BYTES:
        raise AttachError(f"image larger than 10 MB: {path}")
    return resolved, mime


def alt_text(path: Path) -> str:
    cleaned = ALT_UNSAFE.sub(" ", path.stem).strip()
    if cleaned:
        return cleaned
    return ALT_UNSAFE.sub(" ", path.name).strip() or "image"


def markdown_for(path: Path, url: str) -> str:
    return f"![{alt_text(path)}]({url})"


def _api_headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "DecaPrint-PR-Attach",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _open_json(
    request: urllib.request.Request,
    opener: Any = urllib.request.urlopen,
    timeout: int = 60,
) -> tuple[int, Any]:
    try:
        with opener(request, timeout=timeout) as response:
            status = getattr(response, "status", None) or response.getcode()
            body = response.read()
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = error.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        finally:
            error.close()
        suffix = f": {detail}" if detail else ""
        raise AttachError(f"GitHub returned HTTP {error.code}{suffix}") from None
    except urllib.error.URLError as error:
        raise AttachError(f"request failed: {error.reason}") from None
    if not body:
        return status, None
    try:
        return status, json.loads(body)
    except json.JSONDecodeError:
        raise AttachError("GitHub returned a non-JSON response") from None


def get_repo_id(
    repo: str,
    token: str,
    opener: Any = urllib.request.urlopen,
    api_root: str = API_ROOT,
) -> int:
    validate_repo(repo)
    request = urllib.request.Request(
        f"{api_root.rstrip('/')}/repos/{repo}",
        method="GET",
        headers=_api_headers(token),
    )
    _, data = _open_json(request, opener=opener)
    repo_id = data.get("id") if isinstance(data, dict) else None
    if not isinstance(repo_id, int):
        raise AttachError("GitHub response has no numeric repository id")
    return repo_id


def build_upload_request(
    path: Path,
    mime: str,
    token: str,
    repo_id: int,
    url: str = UPLOAD_URL,
) -> urllib.request.Request:
    query = urllib.parse.urlencode(
        {
            "name": path.name,
            "content_type": mime,
            "repository_id": str(repo_id),
        }
    )
    request = urllib.request.Request(
        f"{url}?{query}",
        data=path.read_bytes(),
        method="POST",
    )
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Accept", "application/json")
    request.add_header("Content-Type", mime)
    request.add_header("User-Agent", "DecaPrint-PR-Attach")
    return request


def validate_attachment_url(url: Any) -> str:
    if not isinstance(url, str):
        raise AttachError("GitHub response has no attachment URL")
    parsed = urllib.parse.urlparse(url)
    identifier = parsed.path.removeprefix(UPLOAD_PATH_PREFIX)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or not parsed.path.startswith(UPLOAD_PATH_PREFIX)
        or not ATTACHMENT_ID.fullmatch(identifier)
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise AttachError("GitHub returned an unexpected attachment URL")
    return url


def upload_image(
    path: Path,
    mime: str,
    token: str,
    repo_id: int,
    opener: Any = urllib.request.urlopen,
    upload_url: str = UPLOAD_URL,
) -> str:
    request = build_upload_request(path, mime, token, repo_id, url=upload_url)
    try:
        _, data = _open_json(request, opener=opener)
    except AttachError as error:
        message = str(error)
        if message.startswith("GitHub returned HTTP 404"):
            raise AttachError(
                "HTTP 404: the token lacks push access, the repository id is "
                "wrong, or it is not a user token"
            ) from None
        if message.startswith("GitHub returned HTTP 422"):
            raise AttachError(
                "HTTP 422: the image type or size was not accepted"
            ) from None
        raise
    url = validate_attachment_url(data.get("url") if isinstance(data, dict) else None)
    return url


def get_pull(
    repo: str,
    number: int,
    token: str,
    opener: Any = urllib.request.urlopen,
    api_root: str = API_ROOT,
) -> tuple[str, str]:
    validate_repo(repo)
    request = urllib.request.Request(
        f"{api_root.rstrip('/')}/repos/{repo}/pulls/{number}",
        method="GET",
        headers=_api_headers(token),
    )
    _, data = _open_json(request, opener=opener)
    if not isinstance(data, dict):
        raise AttachError("GitHub returned an unexpected pull request payload")
    body = data.get("body")
    html_url = data.get("html_url")
    if not isinstance(body, str):
        body = ""
    if not isinstance(html_url, str):
        html_url = f"https://github.com/{repo}/pull/{number}"
    return body, html_url


def update_pull_body(
    repo: str,
    number: int,
    token: str,
    body: str,
    opener: Any = urllib.request.urlopen,
    api_root: str = API_ROOT,
) -> dict[str, Any]:
    validate_repo(repo)
    headers = _api_headers(token)
    headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"{api_root.rstrip('/')}/repos/{repo}/pulls/{number}",
        data=json.dumps({"body": body}).encode("utf-8"),
        method="PATCH",
        headers=headers,
    )
    _, data = _open_json(request, opener=opener)
    if not isinstance(data, dict):
        raise AttachError("GitHub returned an unexpected pull request payload")
    return data


def insert_into_section(body: str, markdown: str, heading: str = "Screenshots") -> str:
    """Insert markdown under an existing heading, or add the heading at the end."""
    block = markdown.strip()
    lines = body.splitlines()
    heading_pattern = re.compile(
        rf"^#{{1,6}}\s+{re.escape(heading)}(?:\s|\(|$)", re.IGNORECASE
    )
    for index, line in enumerate(lines):
        if not heading_pattern.match(line.strip()):
            continue
        after = lines[index + 1 :]
        while after and not after[0].strip():
            after.pop(0)
        new_lines = lines[: index + 1] + ["", *block.splitlines(), ""] + after
        return "\n".join(new_lines).rstrip() + "\n"
    suffix = f"#### {heading}\n\n{block}\n"
    if not body.strip():
        return suffix
    return body.rstrip() + "\n\n" + suffix


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="+", type=Path)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument(
        "--pr", type=int, help="insert the images into this pull request body"
    )
    parser.add_argument(
        "--section",
        default="Screenshots",
        help="heading to insert under when --pr is used (default: Screenshots)",
    )
    args = parser.parse_args(argv)
    if args.pr is not None and args.pr < 1:
        parser.error("--pr must be a positive pull request number")

    try:
        validate_repo(args.repo)
        validated = [validate_image(path) for path in args.images]
        token = load_token()
        repo_id = get_repo_id(args.repo, token)
        lines: list[str] = []
        urls: list[str] = []
        for path, mime in validated:
            url = upload_image(path, mime, token, repo_id)
            urls.append(url)
            lines.append(markdown_for(path, url))
        markdown = "\n".join(lines)
        if args.pr is None:
            print(markdown)
            return 0
        body, html_url = get_pull(args.repo, args.pr, token)
        updated = insert_into_section(body, markdown, args.section)
        data = update_pull_body(args.repo, args.pr, token, updated)
        stored = data.get("body")
        if not isinstance(stored, str) or any(url not in stored for url in urls):
            raise AttachError(
                "the updated pull request body did not contain every attachment URL"
            )
        print(html_url)
    except (OSError, AttachError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
