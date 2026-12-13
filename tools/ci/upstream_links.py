#!/usr/bin/env python3
"""Keep links to OctoPrint issues and pull requests from creating backlinks.

DecaPrint is a fork of OctoPrint. A link from a DecaPrint issue, pull request or
comment to an OctoPrint issue or pull request makes GitHub add a backlink to the
upstream tracker. ``redirect.github.com`` redirects to the same page without
creating that backlink, so upstream links use it (DecaPrint issue #89).

The ``guard`` command is what ``.github/workflows/upstream-link-guard.yml`` runs:
it gathers the text of the issue or pull request and its comments, then keeps a
single bot comment that names the corrected ``redirect.github.com`` addresses.
It updates that comment in place and removes it once the links are fixed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

API_ROOT = "https://api.github.com"
COMMENT_MARKER = "<!-- upstream-link-guard -->"
BOT_LOGIN = "github-actions[bot]"
MAX_PAGES = 20

_UPSTREAM_LINK = re.compile(
    r"https?://(?:www\.)?github\.com/"
    r"(?P<owner>OctoPrint)/"
    r"(?P<repo>[A-Za-z0-9_.-]+)/"
    r"(?P<kind>issues|pull)/"
    r"(?P<number>[0-9]+)",
    re.IGNORECASE,
)

# GitHub also cross-links the bare ``owner/repository#number`` shorthand. It
# cannot carry the redirect host, so it becomes a Markdown link whose visible
# text stays the same and whose target is the redirect host.
_UPSTREAM_REFERENCE = re.compile(
    r"(?<![\w./-])(?P<owner>OctoPrint)/"
    r"(?P<repo>[A-Za-z0-9_.-]+)#"
    r"(?P<number>[0-9]+)(?![\w-])",
    re.IGNORECASE,
)


def _redirect(match: re.Match[str]) -> str:
    return (
        "https://redirect.github.com/"
        f"{match.group('owner')}/{match.group('repo')}/"
        f"{match.group('kind').lower()}/{match.group('number')}"
    )


def _redirect_reference(match: re.Match[str]) -> str:
    owner = match.group("owner")
    repo = match.group("repo")
    number = match.group("number")
    return (
        f"[{repo}#{number}](https://redirect.github.com/{owner}/{repo}/issues/{number})"
    )


def _canonical(link: str) -> str:
    """Identify the same issue or pull request across the two link forms."""
    match = _UPSTREAM_LINK.fullmatch(link) or _UPSTREAM_REFERENCE.fullmatch(link)
    if match is None:
        return link.casefold()
    return (
        f"{match.group('owner')}/{match.group('repo')}#{match.group('number')}"
    ).casefold()


def _link_label_ranges(text: str) -> list[tuple[int, int]]:
    """Return the half-open ranges of inline Markdown link labels in ``text``.

    A shorthand reference inside ``[label](destination)`` is visible text, not
    the link target. Rewriting it would nest one link inside another, so those
    matches are left alone; a full upstream URL in the destination is still
    rewritten.
    """
    ranges: list[tuple[int, int]] = []
    start = 0
    while True:
        opening = text.find("[", start)
        if opening == -1:
            return ranges
        depth = 0
        closing = opening
        while closing < len(text):
            char = text[closing]
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    break
            closing += 1
        if closing >= len(text):
            return ranges
        if closing + 1 < len(text) and text[closing + 1] in "([":
            ranges.append((opening + 1, closing))
        start = closing + 1


def _inside(ranges: list[tuple[int, int]], position: int) -> bool:
    return any(start <= position < end for start, end in ranges)


def find_upstream_links(*texts: str | None) -> list[str]:
    """Return the distinct OctoPrint issue and pull request links in ``texts``.

    Both a full URL and the bare ``owner/repository#number`` cross-reference are
    returned. The order is the order of first appearance, so a generated comment
    reads the same way as the text it responds to. Links to a repository, a file
    or the issue list are not references to one issue and are ignored, as are
    links that already use ``redirect.github.com`` and shorthand references
    inside a Markdown link label.
    """
    links: list[str] = []
    seen: set[str] = set()
    for text in texts:
        if not text:
            continue
        matches = [
            (match.start(), match.group(0)) for match in _UPSTREAM_LINK.finditer(text)
        ]
        labels = _link_label_ranges(text)
        matches.extend(
            (match.start(), match.group(0))
            for match in _UPSTREAM_REFERENCE.finditer(text)
            if not _inside(labels, match.start())
        )
        for _, link in sorted(matches):
            canonical = _canonical(link)
            if canonical not in seen:
                seen.add(canonical)
                links.append(link)
    return links


def rewrite_upstream_links(text: str) -> tuple[str, int]:
    """Return ``text`` with upstream links pointed at ``redirect.github.com``."""
    text, links = _UPSTREAM_LINK.subn(_redirect, text)
    labels = _link_label_ranges(text)
    pieces: list[str] = []
    last = 0
    references = 0
    for match in _UPSTREAM_REFERENCE.finditer(text):
        if _inside(labels, match.start()):
            continue
        pieces.append(text[last : match.start()])
        pieces.append(_redirect_reference(match))
        last = match.end()
        references += 1
    pieces.append(text[last:])
    return "".join(pieces), links + references


def guard_comment(links: Iterable[str], policy_url: str | None = None) -> str:
    """Build the bot comment that lists the corrected addresses for ``links``.

    The comment contains only the ``redirect.github.com`` form. Writing the raw
    ``github.com/OctoPrint/...`` URL or the bare ``owner/repository#number``
    reference here would create the backlink the guard is meant to prevent.
    """
    addresses = []
    for link in links:
        reference = _UPSTREAM_REFERENCE.fullmatch(link)
        if reference is not None:
            addresses.append(f"- {_redirect_reference(reference)}")
            continue
        rewritten, replacements = rewrite_upstream_links(link)
        if replacements:
            addresses.append(f"- <{rewritten}>")
    lines = [
        COMMENT_MARKER,
        "The links below were rewritten to use the redirect host. They open the "
        "same pages without creating a backlink in OctoPrint's tracker:",
        "",
        *addresses,
        "",
    ]
    if policy_url:
        lines.append(f"See [CONTRIBUTING.md]({policy_url}) for the rule.")
    lines.append("")
    lines.append("No action is needed.")
    return "\n".join(lines)


def is_guard_comment(comment: dict[str, Any]) -> bool:
    """Whether ``comment`` is the bot comment this tool owns."""
    user = comment.get("user") or {}
    body = comment.get("body") or ""
    return user.get("login") == BOT_LOGIN and COMMENT_MARKER in body


def target_from_event(payload: dict[str, Any]) -> tuple[int, str | None, bool]:
    """Return ``(number, body, is_pull_request)`` for a GitHub Actions event."""
    pull_request = payload.get("pull_request")
    if pull_request:
        return pull_request["number"], pull_request.get("body"), True

    issue = payload.get("issue")
    if not issue:
        raise ValueError("event payload contains neither an issue nor a pull request")
    return issue["number"], issue.get("body"), "pull_request" in issue


def policy_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "nicholasgower/DecaPrint")
    return (
        f"{server}/{repo}/blob/HEAD/CONTRIBUTING.md"
        "#linking-to-octoprint-issues-and-pull-requests"
    )


class GitHub:
    """The small part of the GitHub REST API this tool needs."""

    def __init__(self, token: str, repository: str, api_root: str = API_ROOT) -> None:
        self._token = token
        self._repository = repository
        self._api_root = api_root.rstrip("/")

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"{self._api_root}{path}", data=data, method=method
        )
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("Authorization", f"Bearer {self._token}")
        request.add_header("User-Agent", "DecaPrint-Upstream-Link-Guard")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"{method} {path} failed: {error.code}") from None
        return json.loads(body) if body else None

    def _paged(self, path: str) -> Iterator[dict[str, Any]]:
        separator = "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            batch = self._request("GET", f"{path}{separator}per_page=100&page={page}")
            if not batch:
                return
            yield from batch
            if len(batch) < 100:
                return

    def list_issue_comments(self, number: int) -> list[dict[str, Any]]:
        return list(self._paged(f"/repos/{self._repository}/issues/{number}/comments"))

    def list_open_issues(self) -> list[dict[str, Any]]:
        return list(self._paged(f"/repos/{self._repository}/issues?state=open"))

    def list_review_comments(self, number: int) -> list[dict[str, Any]]:
        return list(self._paged(f"/repos/{self._repository}/pulls/{number}/comments"))

    def list_reviews(self, number: int) -> list[dict[str, Any]]:
        return list(self._paged(f"/repos/{self._repository}/pulls/{number}/reviews"))

    def update_issue(self, number: int, body: str) -> None:
        self._request(
            "PATCH", f"/repos/{self._repository}/issues/{number}", {"body": body}
        )

    def create_comment(self, number: int, body: str) -> None:
        self._request(
            "POST",
            f"/repos/{self._repository}/issues/{number}/comments",
            {"body": body},
        )

    def update_comment(self, comment_id: int, body: str) -> None:
        self._request(
            "PATCH",
            f"/repos/{self._repository}/issues/comments/{comment_id}",
            {"body": body},
        )

    def delete_comment(self, comment_id: int) -> None:
        self._request("DELETE", f"/repos/{self._repository}/issues/comments/{comment_id}")

    def update_review_comment(self, comment_id: int, body: str) -> None:
        self._request(
            "PATCH",
            f"/repos/{self._repository}/pulls/comments/{comment_id}",
            {"body": body},
        )

    def update_review(self, number: int, review_id: int, body: str) -> None:
        self._request(
            "PUT",
            f"/repos/{self._repository}/pulls/{number}/reviews/{review_id}",
            {"body": body},
        )


def guard_event(payload: dict[str, Any], client: GitHub, policy: str) -> list[str]:
    """Rewrite upstream links in one item and keep its guard comment in sync."""
    number, body, is_pull_request = target_from_event(payload)
    comments = client.list_issue_comments(number)
    review_comments = client.list_review_comments(number) if is_pull_request else []
    reviews = client.list_reviews(number) if is_pull_request else []
    existing = next((comment for comment in comments if is_guard_comment(comment)), None)

    texts = [body]
    texts.extend(
        comment.get("body") for comment in comments if not is_guard_comment(comment)
    )
    texts.extend(comment.get("body") for comment in review_comments)
    texts.extend(review.get("body") for review in reviews)
    links = find_upstream_links(*texts)

    if links:
        rewritten, count = rewrite_upstream_links(body or "")
        if count:
            client.update_issue(number, rewritten)
        for comment in comments:
            if is_guard_comment(comment):
                continue
            rewritten, count = rewrite_upstream_links(comment.get("body") or "")
            if count:
                client.update_comment(comment["id"], rewritten)
        for comment in review_comments:
            rewritten, count = rewrite_upstream_links(comment.get("body") or "")
            if count:
                client.update_review_comment(comment["id"], rewritten)
        for review in reviews:
            rewritten, count = rewrite_upstream_links(review.get("body") or "")
            if count:
                client.update_review(number, review["id"], rewritten)

        notice = guard_comment(links, policy)
        if existing is None:
            client.create_comment(number, notice)
        elif existing.get("body") != notice:
            client.update_comment(existing["id"], notice)
    elif existing is not None:
        client.delete_comment(existing["id"])
    return links


def migrate_open_issues(client: GitHub, apply: bool) -> dict[str, int]:
    """Rewrite links in every open issue, pull request and their comments.

    ``apply`` is false for a dry run. The return value counts the edits (or the
    edits a dry run would make) for each surface.
    """
    stats = {"items": 0, "comments": 0, "review comments": 0, "reviews": 0}
    for issue in client.list_open_issues():
        number = issue["number"]
        is_pull_request = "pull_request" in issue
        rewritten, count = rewrite_upstream_links(issue.get("body") or "")
        if count:
            stats["items"] += 1
            if apply:
                client.update_issue(number, rewritten)

        for comment in client.list_issue_comments(number):
            rewritten, count = rewrite_upstream_links(comment.get("body") or "")
            if count:
                stats["comments"] += 1
                if apply:
                    client.update_comment(comment["id"], rewritten)

        if not is_pull_request:
            continue
        for comment in client.list_review_comments(number):
            rewritten, count = rewrite_upstream_links(comment.get("body") or "")
            if count:
                stats["review comments"] += 1
                if apply:
                    client.update_review_comment(comment["id"], rewritten)
        for review in client.list_reviews(number):
            rewritten, count = rewrite_upstream_links(review.get("body") or "")
            if count:
                stats["reviews"] += 1
                if apply:
                    client.update_review(number, review["id"], rewritten)
    return stats


def _texts(paths: list[str]) -> Iterator[str]:
    if not paths:
        yield sys.stdin.read()
        return
    for path in paths:
        yield Path(path).read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    check = subparsers.add_parser(
        "check", help="print upstream links and exit 1 when any are found"
    )
    check.add_argument("--json", action="store_true", help="print a JSON array")
    check.add_argument("files", nargs="*", help="files to read, or stdin when empty")

    subparsers.add_parser(
        "guard",
        help="comment on the issue or pull request in GITHUB_EVENT_PATH",
    )

    migrate = subparsers.add_parser(
        "migrate",
        help="rewrite upstream links in every open issue and pull request",
    )
    migrate.add_argument(
        "--apply",
        action="store_true",
        help="write the changes (the default is a dry run)",
    )

    args = parser.parse_args(argv)

    if args.command == "check":
        links = find_upstream_links(*_texts(args.files))
        if args.json:
            print(json.dumps(links))
        else:
            print("\n".join(links))
        return 1 if links else 0

    token = os.environ.get("GITHUB_TOKEN")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repository:
        parser.error(f"{args.command} needs GITHUB_TOKEN and GITHUB_REPOSITORY")
    client = GitHub(token, repository)

    if args.command == "migrate":
        stats = migrate_open_issues(client, args.apply)
        print(" ".join(f"{key}: {value}" for key, value in stats.items()))
        return 0

    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        parser.error("guard needs GITHUB_EVENT_PATH")
    payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
    links = guard_event(payload, client, policy_url())
    print(f"upstream links found: {len(links)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
