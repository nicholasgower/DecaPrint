"""Upstream links in issues and pull requests must not create backlinks.

The guard is only useful if it recognises every form of an OctoPrint issue or
pull request reference, rewrites the content it is attached to, and never emits
the raw upstream URL or the bare ``owner/repository#number`` form in its own
comment. These tests pin that behaviour and the comment lifecycle.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ci" / "upstream_links.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("upstream_links", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeGitHub:
    def __init__(
        self,
        comments=None,
        review_comments=None,
        reviews=None,
        issues=None,
    ):
        self.comments = list(comments or [])
        self.review_comments = list(review_comments or [])
        self.reviews = list(reviews or [])
        self.issues = list(issues or [])
        self.created = []
        self.updated = []
        self.deleted = []
        self.updated_issues = []
        self.updated_review_comments = []
        self.updated_reviews = []
        self._next_id = 100

    def list_open_issues(self):
        return self.issues

    def list_issue_comments(self, number):
        return self.comments

    def list_review_comments(self, number):
        return self.review_comments

    def list_reviews(self, number):
        return self.reviews

    def update_issue(self, number, body):
        self.updated_issues.append((number, body))

    def create_comment(self, number, body):
        self.created.append((number, body))
        self.comments.append(
            {"id": self._next_id, "user": {"login": "github-actions[bot]"}, "body": body}
        )
        self._next_id += 1

    def update_comment(self, comment_id, body):
        self.updated.append((comment_id, body))

    def delete_comment(self, comment_id):
        self.deleted.append(comment_id)

    def update_review_comment(self, comment_id, body):
        self.updated_review_comments.append((comment_id, body))

    def update_review(self, number, review_id, body):
        self.updated_reviews.append((number, review_id, body))


def _issue_payload(body, comments=None):
    return {
        "issue": {"number": 42, "body": body},
        "comments": comments or [],
    }


def _pull_payload(body):
    return {
        "pull_request": {"number": 7, "body": body},
    }


def test_it_finds_issue_and_pull_links():
    tool = _load_tool()
    text = (
        "See https://github.com/OctoPrint/OctoPrint/issues/123 and "
        "https://github.com/OctoPrint/OctoPrint/pull/456."
    )
    assert tool.find_upstream_links(text) == [
        "https://github.com/OctoPrint/OctoPrint/issues/123",
        "https://github.com/OctoPrint/OctoPrint/pull/456",
    ]


def test_it_finds_links_in_other_upstream_repositories():
    tool = _load_tool()
    text = "https://github.com/OctoPrint/OctoPrint-FirmwareUpdater/issues/12"
    assert tool.find_upstream_links(text) == [text]


def test_it_finds_a_bare_cross_repository_reference():
    tool = _load_tool()
    text = "Superseded by OctoPrint/OctoPrint#3985, I think."
    assert tool.find_upstream_links(text) == ["OctoPrint/OctoPrint#3985"]


def test_it_finds_a_bare_reference_to_another_upstream_repository():
    tool = _load_tool()
    text = "See OctoPrint/OctoPrint-FirmwareUpdater#12."
    assert tool.find_upstream_links(text) == ["OctoPrint/OctoPrint-FirmwareUpdater#12"]


def test_it_does_not_find_a_reference_inside_a_url_or_path():
    tool = _load_tool()
    text = "\n".join(
        [
            "https://example.com/OctoPrint/OctoPrint#3985",
            "https://github.com/OctoPrint/OctoPrint#3985",
            "some/path/OctoPrint/OctoPrint#3985",
        ]
    )
    assert tool.find_upstream_links(text) == []


def test_it_accepts_www_and_plain_http():
    tool = _load_tool()
    assert tool.find_upstream_links(
        "http://www.github.com/OctoPrint/OctoPrint/pull/9"
    ) == ["http://www.github.com/OctoPrint/OctoPrint/pull/9"]


def test_it_ignores_links_that_already_use_the_redirect_host():
    tool = _load_tool()
    text = "https://redirect.github.com/OctoPrint/OctoPrint/issues/123"
    assert tool.find_upstream_links(text) == []


def test_it_ignores_pages_that_are_not_one_issue_or_pull_request():
    tool = _load_tool()
    text = "\n".join(
        [
            "https://github.com/OctoPrint/OctoPrint",
            "https://github.com/OctoPrint/OctoPrint/issues",
            "https://github.com/OctoPrint/OctoPrint/issues/new",
            "https://github.com/OctoPrint/OctoPrint/blob/dev/README.md",
            "https://github.com/not-OctoPrint/OctoPrint/issues/1",
            "https://github.com/OctoPrint/OctoPrint-Plugin",
        ]
    )
    assert tool.find_upstream_links(text) == []


def test_it_deduplicates_links_case_insensitively():
    tool = _load_tool()
    text = (
        "https://github.com/OctoPrint/OctoPrint/issues/1 "
        "https://GITHUB.com/octoprint/octoprint/issues/1"
    )
    assert tool.find_upstream_links(text) == [
        "https://github.com/OctoPrint/OctoPrint/issues/1"
    ]


def test_it_deduplicates_the_url_and_the_bare_reference_to_one_issue():
    tool = _load_tool()
    text = "https://github.com/OctoPrint/OctoPrint/issues/1 and OctoPrint/OctoPrint#1"
    assert tool.find_upstream_links(text) == [
        "https://github.com/OctoPrint/OctoPrint/issues/1"
    ]


def test_it_rewrites_only_the_host_and_keeps_the_rest_of_the_url():
    tool = _load_tool()
    text = (
        "[the diff](https://github.com/OctoPrint/OctoPrint/pull/42/files"
        "#diff-abc123), and http://www.github.com/OctoPrint/OctoPrint/issues/7."
    )
    rewritten, count = tool.rewrite_upstream_links(text)
    assert count == 2
    assert rewritten == (
        "[the diff](https://redirect.github.com/OctoPrint/OctoPrint/pull/42/files"
        "#diff-abc123), and "
        "https://redirect.github.com/OctoPrint/OctoPrint/issues/7."
    )


def test_it_does_not_rewrite_a_shorthand_inside_a_link_label():
    tool = _load_tool()
    text = "[OctoPrint/OctoPrint#3985](https://example.com/page)"
    assert tool.find_upstream_links(text) == []
    rewritten, count = tool.rewrite_upstream_links(text)
    assert count == 0
    assert rewritten == text


def test_it_rewrites_the_destination_but_not_the_shorthand_label():
    tool = _load_tool()
    text = (
        "[OctoPrint/OctoPrint#3985](https://github.com/OctoPrint/OctoPrint/issues/3985)"
    )
    assert tool.find_upstream_links(text) == [
        "https://github.com/OctoPrint/OctoPrint/issues/3985"
    ]
    rewritten, count = tool.rewrite_upstream_links(text)
    assert count == 1
    assert rewritten == (
        "[OctoPrint/OctoPrint#3985]"
        "(https://redirect.github.com/OctoPrint/OctoPrint/issues/3985)"
    )


def test_it_rewrites_a_bare_reference_and_keeps_its_visible_text():
    tool = _load_tool()
    rewritten, count = tool.rewrite_upstream_links(
        "See OctoPrint/OctoPrint#3985, then OctoPrint/OctoPrint-FirmwareUpdater#12."
    )
    assert count == 2
    assert rewritten == (
        "See [OctoPrint#3985]"
        "(https://redirect.github.com/OctoPrint/OctoPrint/issues/3985), then "
        "[OctoPrint-FirmwareUpdater#12]"
        "(https://redirect.github.com/OctoPrint/OctoPrint-FirmwareUpdater/issues/12)."
    )


def test_rewriting_a_generated_shorthand_link_is_a_no_op():
    tool = _load_tool()
    once, _ = tool.rewrite_upstream_links("OctoPrint/OctoPrint#3985")
    twice, count = tool.rewrite_upstream_links(once)
    assert count == 0
    assert twice == once
    assert tool.find_upstream_links(once) == []


def test_rewriting_is_idempotent():
    tool = _load_tool()
    once, _ = tool.rewrite_upstream_links(
        "https://github.com/OctoPrint/OctoPrint/issues/1"
    )
    twice, count = tool.rewrite_upstream_links(once)
    assert count == 0
    assert twice == once


def test_the_guard_comment_only_shows_the_redirect_addresses():
    tool = _load_tool()
    message = tool.guard_comment(
        [
            "https://github.com/OctoPrint/OctoPrint/issues/1",
            "OctoPrint/OctoPrint#3985",
        ],
        policy_url="https://example.invalid/CONTRIBUTING.md",
    )
    assert tool.COMMENT_MARKER in message
    assert any(
        line == "- <https://redirect.github.com/OctoPrint/OctoPrint/issues/1>"
        for line in message.splitlines()
    )
    assert any(
        line
        == "- [OctoPrint#3985](https://redirect.github.com/OctoPrint/OctoPrint/issues/3985)"
        for line in message.splitlines()
    )
    assert "https://github.com/OctoPrint" not in message
    assert "OctoPrint/OctoPrint#1" not in message
    assert "OctoPrint/OctoPrint#3985" not in message


def test_it_creates_a_comment_when_the_issue_body_has_an_upstream_link():
    tool = _load_tool()
    client = FakeGitHub()
    links = tool.guard_event(
        _issue_payload("https://github.com/OctoPrint/OctoPrint/issues/1"),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert links == ["https://github.com/OctoPrint/OctoPrint/issues/1"]
    assert client.updated_issues == [
        (42, "https://redirect.github.com/OctoPrint/OctoPrint/issues/1")
    ]
    assert client.created[0][0] == 42
    assert any(
        line == "- <https://redirect.github.com/OctoPrint/OctoPrint/issues/1>"
        for line in client.created[0][1].splitlines()
    )
    assert "https://github.com/OctoPrint" not in client.created[0][1]


def test_it_rewrites_a_bare_reference_in_the_issue_body():
    tool = _load_tool()
    client = FakeGitHub()
    links = tool.guard_event(
        _issue_payload("Superseded by OctoPrint/OctoPrint#3985."),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert links == ["OctoPrint/OctoPrint#3985"]
    assert client.updated_issues == [
        (
            42,
            "Superseded by [OctoPrint#3985]"
            "(https://redirect.github.com/OctoPrint/OctoPrint/issues/3985).",
        )
    ]
    assert "OctoPrint/OctoPrint#3985" not in client.created[0][1]
    assert (
        "https://redirect.github.com/OctoPrint/OctoPrint/issues/3985"
        in client.created[0][1]
    )


def test_it_updates_an_existing_comment_instead_of_adding_another():
    tool = _load_tool()
    old = {
        "id": 5,
        "user": {"login": "github-actions[bot]"},
        "body": tool.COMMENT_MARKER + "\nold",
    }
    client = FakeGitHub(comments=[old])
    tool.guard_event(
        _issue_payload("https://github.com/OctoPrint/OctoPrint/pull/2"),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert client.created == []
    assert client.updated[0][0] == 5
    assert "pull/2" in client.updated[0][1]
    assert client.updated_issues == [
        (42, "https://redirect.github.com/OctoPrint/OctoPrint/pull/2")
    ]


def test_it_rewrites_issue_comments():
    tool = _load_tool()
    client = FakeGitHub(
        comments=[
            {
                "id": 6,
                "user": {"login": "someone"},
                "body": "See OctoPrint/OctoPrint#3985.",
            }
        ]
    )
    tool.guard_event(
        _issue_payload("No links here."),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert client.updated_issues == []
    assert client.updated[0] == (
        6,
        "See [OctoPrint#3985]"
        "(https://redirect.github.com/OctoPrint/OctoPrint/issues/3985).",
    )


def test_it_removes_the_comment_when_the_link_is_fixed():
    tool = _load_tool()
    old = {
        "id": 5,
        "user": {"login": "github-actions[bot]"},
        "body": tool.COMMENT_MARKER + "\nold",
    }
    client = FakeGitHub(comments=[old])
    links = tool.guard_event(
        _issue_payload("No upstream links here."),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert links == []
    assert client.deleted == [5]


def test_it_does_not_scan_its_own_comment_as_a_new_link():
    tool = _load_tool()
    own = {
        "id": 5,
        "user": {"login": "github-actions[bot]"},
        "body": tool.guard_comment(["https://github.com/OctoPrint/OctoPrint/issues/1"]),
    }
    client = FakeGitHub(comments=[own])
    links = tool.guard_event(
        _issue_payload("No upstream links here."),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert links == []
    assert client.deleted == [5]


def test_it_scans_review_comments_and_review_bodies_on_a_pull_request():
    tool = _load_tool()
    client = FakeGitHub(
        review_comments=[
            {"id": 9, "body": "https://github.com/OctoPrint/OctoPrint/pull/3"}
        ],
        reviews=[{"id": 10, "body": "OctoPrint/OctoPrint#4"}],
    )
    links = tool.guard_event(
        _pull_payload("No links in the description."),
        client,
        "https://example.invalid/CONTRIBUTING.md",
    )
    assert links == [
        "https://github.com/OctoPrint/OctoPrint/pull/3",
        "OctoPrint/OctoPrint#4",
    ]
    assert client.updated_review_comments == [
        (9, "https://redirect.github.com/OctoPrint/OctoPrint/pull/3")
    ]
    assert client.updated_reviews == [
        (
            7,
            10,
            "[OctoPrint#4](https://redirect.github.com/OctoPrint/OctoPrint/issues/4)",
        )
    ]
    assert client.created


def test_migration_dry_run_counts_edits_without_writing():
    tool = _load_tool()
    client = FakeGitHub(
        issues=[
            {
                "number": 1,
                "body": "https://github.com/OctoPrint/OctoPrint/issues/1",
            }
        ],
        comments=[
            {
                "id": 2,
                "body": "https://github.com/OctoPrint/OctoPrint/pull/2",
            }
        ],
        review_comments=[
            {
                "id": 3,
                "body": "https://github.com/OctoPrint/OctoPrint/issues/3",
            }
        ],
        reviews=[
            {
                "id": 4,
                "body": "https://github.com/OctoPrint/OctoPrint/pull/4",
            }
        ],
    )
    # Mark the first issue as a pull request so the review paths run.
    client.issues[0]["pull_request"] = {"url": "https://example.invalid"}
    stats = tool.migrate_open_issues(client, apply=False)

    assert stats == {"items": 1, "comments": 1, "review comments": 1, "reviews": 1}
    assert client.updated_issues == []
    assert client.updated == []
    assert client.updated_review_comments == []
    assert client.updated_reviews == []


def test_migration_apply_rewrites_every_surface():
    tool = _load_tool()
    client = FakeGitHub(
        issues=[
            {
                "number": 1,
                "pull_request": {"url": "https://example.invalid"},
                "body": "https://github.com/OctoPrint/OctoPrint/issues/1",
            }
        ],
        comments=[
            {
                "id": 2,
                "body": "See OctoPrint/OctoPrint#2.",
            }
        ],
        review_comments=[
            {
                "id": 3,
                "body": "https://github.com/OctoPrint/OctoPrint/issues/3",
            }
        ],
        reviews=[
            {
                "id": 4,
                "body": "https://github.com/OctoPrint/OctoPrint/pull/4",
            }
        ],
    )
    stats = tool.migrate_open_issues(client, apply=True)

    assert stats == {"items": 1, "comments": 1, "review comments": 1, "reviews": 1}
    assert client.updated_issues == [
        (1, "https://redirect.github.com/OctoPrint/OctoPrint/issues/1")
    ]
    assert client.updated == [
        (
            2,
            "See [OctoPrint#2](https://redirect.github.com/OctoPrint/OctoPrint/issues/2).",
        )
    ]
    assert client.updated_review_comments == [
        (3, "https://redirect.github.com/OctoPrint/OctoPrint/issues/3")
    ]
    assert client.updated_reviews == [
        (1, 4, "https://redirect.github.com/OctoPrint/OctoPrint/pull/4")
    ]


def test_migration_leaves_clean_content_alone():
    tool = _load_tool()
    client = FakeGitHub(
        issues=[
            {
                "number": 1,
                "body": "https://redirect.github.com/OctoPrint/OctoPrint/issues/1",
            }
        ],
        comments=[{"id": 2, "body": "No links here."}],
    )
    stats = tool.migrate_open_issues(client, apply=True)

    assert stats == {"items": 0, "comments": 0, "review comments": 0, "reviews": 0}
    assert client.updated_issues == []
    assert client.updated == []
    assert client.updated_review_comments == []
    assert client.updated_reviews == []


def test_the_check_command_exits_nonzero_only_for_an_upstream_link(tmp_path):
    clean = tmp_path / "clean.md"
    clean.write_text("See https://redirect.github.com/OctoPrint/OctoPrint/issues/1")
    dirty = tmp_path / "dirty.md"
    dirty.write_text("Superseded by OctoPrint/OctoPrint#3985.")

    clean_result = subprocess.run(
        [sys.executable, str(TOOL), "check", str(clean)],
        capture_output=True,
        text=True,
        check=False,
    )
    dirty_result = subprocess.run(
        [sys.executable, str(TOOL), "check", "--json", str(dirty)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert clean_result.returncode == 0
    assert dirty_result.returncode == 1
    assert json.loads(dirty_result.stdout) == ["OctoPrint/OctoPrint#3985"]
