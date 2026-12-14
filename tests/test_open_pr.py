"""``tools/dev/open_pr.py`` must only open pull requests in the fork.

The wrapper always names the repository explicitly, rejects upstream issue and
pull request links in the body before ``gh`` runs, and refuses to report a URL
that does not belong to DecaPrint.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "dev" / "open_pr.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("open_pr", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_command_always_names_the_fork():
    tool = _load_tool()
    command = tool.build_command("feat: thing", Path("body.md"))
    assert command[:4] == ["gh", "pr", "create", "--repo"]
    assert command[4] == "nicholasgower/DecaPrint"
    assert command[command.index("--base") + 1] == "dev"
    assert "--draft" not in command


def test_build_command_forwards_draft_and_head():
    tool = _load_tool()
    command = tool.build_command(
        "feat: thing", Path("body.md"), base="release", draft=True, head="feat/x"
    )
    assert command[command.index("--base") + 1] == "release"
    assert "--draft" in command
    assert command[command.index("--head") + 1] == "feat/x"


def test_parse_pr_url_accepts_the_fork():
    tool = _load_tool()
    assert (
        tool.parse_pr_url(
            "Creating pull request\nhttps://github.com/nicholasgower/DecaPrint/pull/99\n"
        )
        == "https://github.com/nicholasgower/DecaPrint/pull/99"
    )


def test_parse_pr_url_refuses_a_pull_request_outside_the_fork():
    tool = _load_tool()
    with pytest.raises(ValueError, match="close it immediately"):
        tool.parse_pr_url("https://github.com/OctoPrint/OctoPrint/pull/42")


def test_parse_pr_url_requires_a_url():
    tool = _load_tool()
    with pytest.raises(ValueError, match="did not print"):
        tool.parse_pr_url("")


def test_open_pr_rejects_upstream_links_before_calling_gh(tmp_path):
    tool = _load_tool()
    body = tmp_path / "body.md"
    body.write_text("Fixes OctoPrint/OctoPrint#1234\n", encoding="utf-8")

    def runner(*args, **kwargs):
        raise AssertionError("gh must not run when the body has upstream links")

    with pytest.raises(ValueError, match="redirect.github.com"):
        tool.open_pr("fix: thing", body, runner=runner)


def test_open_pr_returns_the_created_fork_url(tmp_path):
    tool = _load_tool()
    body = tmp_path / "body.md"
    body.write_text("Fixes https://redirect.github.com/OctoPrint/OctoPrint/issues/1\n")
    calls = []

    def runner(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout="https://github.com/nicholasgower/DecaPrint/pull/7\n",
            stderr="",
        )

    url = tool.open_pr("fix: thing", body, draft=True, runner=runner)
    assert url == "https://github.com/nicholasgower/DecaPrint/pull/7"
    command, kwargs = calls[0]
    assert "--repo" in command
    assert command[command.index("--repo") + 1] == "nicholasgower/DecaPrint"
    assert kwargs["check"] is False


def test_open_pr_reports_gh_failure(tmp_path):
    tool = _load_tool()
    body = tmp_path / "body.md"
    body.write_text("body\n", encoding="utf-8")

    def runner(command, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="not logged in")

    with pytest.raises(RuntimeError, match="not logged in"):
        tool.open_pr("fix: thing", body, runner=runner)


def test_main_reports_a_missing_body_file(tmp_path, capsys):
    tool = _load_tool()
    assert tool.main(["--title", "x", "--body-file", str(tmp_path / "missing.md")]) == 2
    assert "body file not found" in capsys.readouterr().err


def test_main_prints_the_created_url(tmp_path, monkeypatch, capsys):
    tool = _load_tool()
    body = tmp_path / "body.md"
    body.write_text("body\n", encoding="utf-8")
    monkeypatch.setattr(
        tool,
        "open_pr",
        lambda *args, **kwargs: "https://github.com/nicholasgower/DecaPrint/pull/8",
    )
    assert tool.main(["--title", "x", "--body-file", str(body)]) == 0
    assert "nicholasgower/DecaPrint/pull/8" in capsys.readouterr().out


def test_default_runner_is_subprocess_run():
    tool = _load_tool()
    assert tool.open_pr.__defaults__[-1] is subprocess.run
