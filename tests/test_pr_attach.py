"""Tests for the PR screenshot attachment helper.

The helper uploads local images to GitHub's user-attachments endpoint and edits
a pull request body through the GitHub API. These tests inject a fake opener so
the suite never touches the network or needs a token.
"""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "dev" / "pr_attach.py"
ATTACHMENT = (
    "https://github.com/user-attachments/assets/12345678-aaaa-bbbb-cccc-1234567890ab"
)


def _load_tool():
    spec = importlib.util.spec_from_file_location("pr_attach", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8") if payload is not None else b""

    def read(self):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_validate_image_accepts_supported_images(tmp_path):
    tool = _load_tool()
    image = tmp_path / "before.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    resolved, mime = tool.validate_image(image)
    assert resolved == image.resolve()
    assert mime == "image/png"


def test_validate_image_rejects_unsupported_empty_and_oversized(tmp_path):
    tool = _load_tool()
    text = tmp_path / "notes.txt"
    text.write_text("not an image", encoding="utf-8")
    with pytest.raises(tool.AttachError, match="unsupported image type"):
        tool.validate_image(text)

    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    with pytest.raises(tool.AttachError, match="empty image"):
        tool.validate_image(empty)

    large = tmp_path / "large.png"
    with large.open("wb") as handle:
        handle.truncate(tool.MAX_IMAGE_BYTES + 1)
    with pytest.raises(tool.AttachError, match="larger than 10 MB"):
        tool.validate_image(large)

    with pytest.raises(tool.AttachError, match="not a file"):
        tool.validate_image(tmp_path / "missing.png")


def test_validate_repo_rejects_path_injection():
    tool = _load_tool()
    with pytest.raises(tool.AttachError, match="invalid repository"):
        tool.validate_repo("../evil/repo")


def test_alt_text_cannot_break_markdown():
    tool = _load_tool()
    assert tool.alt_text(Path("before]shot.png")) == "before shot"
    assert tool.alt_text(Path("a\nb.png")) == "a b"
    assert tool.markdown_for(Path("before.png"), ATTACHMENT) == (
        f"![before]({ATTACHMENT})"
    )


def test_build_upload_request_encodes_query_and_sets_content_type(tmp_path):
    tool = _load_tool()
    image = tmp_path / "shot 1.png"
    image.write_bytes(b"png")
    request = tool.build_upload_request(image, "image/png", "secret-token", 4242)
    assert "content_type=image%2Fpng" in request.full_url
    assert "repository_id=4242" in request.full_url
    assert "name=shot+1.png" in request.full_url
    assert "secret-token" not in request.full_url
    headers = dict(request.header_items())
    assert headers["Authorization"] == "Bearer secret-token"
    assert headers["Content-type"] == "image/png"
    assert request.method == "POST"


def test_get_repo_id_returns_numeric_id():
    tool = _load_tool()
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["method"] = request.method
        seen["headers"] = dict(request.header_items())
        return FakeResponse(200, {"id": 98765})

    assert tool.get_repo_id("nicholasgower/DecaPrint", "tok", opener=opener) == 98765
    assert seen["url"].endswith("/repos/nicholasgower/DecaPrint")
    assert seen["method"] == "GET"
    assert seen["headers"]["Authorization"] == "Bearer tok"


def test_get_repo_id_rejects_missing_id():
    tool = _load_tool()

    def opener(request, timeout=None):
        return FakeResponse(200, {"name": "DecaPrint"})

    with pytest.raises(tool.AttachError, match="no numeric repository id"):
        tool.get_repo_id("nicholasgower/DecaPrint", "tok", opener=opener)


def test_upload_image_returns_the_attachment_url(tmp_path):
    tool = _load_tool()
    image = tmp_path / "after.png"
    image.write_bytes(b"png")
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["headers"] = dict(request.header_items())
        return FakeResponse(201, {"url": ATTACHMENT})

    assert tool.upload_image(image, "image/png", "tok", 1, opener=opener) == ATTACHMENT
    assert seen["url"].startswith(tool.UPLOAD_URL + "?")
    assert seen["headers"]["Content-type"] == "image/png"


def test_upload_image_rejects_an_unexpected_attachment_url(tmp_path):
    tool = _load_tool()
    image = tmp_path / "after.png"
    image.write_bytes(b"png")

    def opener(request, timeout=None):
        return FakeResponse(
            201, {"url": "https://evil.example/user-attachments/assets/1"}
        )

    with pytest.raises(tool.AttachError, match="unexpected attachment URL"):
        tool.upload_image(image, "image/png", "tok", 1, opener=opener)


def test_validate_attachment_url_rejects_other_forms():
    tool = _load_tool()
    for url in (
        "http://github.com/user-attachments/assets/abc",
        "https://github.com/user-attachments/assets/",
        "https://github.com/user-attachments/assets/../../x",
        "https://github.com/user-attachments/assets/abc?x=1",
        "https://github.com/user-attachments/assets/abc#x",
        None,
    ):
        with pytest.raises(tool.AttachError):
            tool.validate_attachment_url(url)


def test_upload_image_maps_404_and_422(tmp_path):
    tool = _load_tool()
    image = tmp_path / "after.png"
    image.write_bytes(b"png")

    def http_error(code):
        def opener(request, timeout=None):
            raise urllib.error.HTTPError(
                request.full_url, code, "error", {}, io.BytesIO(b"denied")
            )

        return opener

    with pytest.raises(tool.AttachError, match="token lacks push access"):
        tool.upload_image(image, "image/png", "tok", 1, opener=http_error(404))
    with pytest.raises(tool.AttachError, match="not accepted"):
        tool.upload_image(image, "image/png", "tok", 1, opener=http_error(422))
    with pytest.raises(tool.AttachError, match="HTTP 500"):
        tool.upload_image(image, "image/png", "tok", 1, opener=http_error(500))


def test_network_and_json_errors_are_wrapped():
    tool = _load_tool()

    def url_error(request, timeout=None):
        raise urllib.error.URLError("offline")

    request = tool.urllib.request.Request("https://example.invalid")
    with pytest.raises(tool.AttachError, match="request failed: offline"):
        tool._open_json(request, opener=url_error)

    def bad_json(request, timeout=None):
        response = FakeResponse(200, None)
        response._body = b"not json"
        return response

    with pytest.raises(tool.AttachError, match="non-JSON"):
        tool._open_json(request, opener=bad_json)


def test_load_token_prefers_environment(monkeypatch):
    tool = _load_tool()
    monkeypatch.setenv("GH_TOKEN", "  gh-token  ")
    monkeypatch.setenv("GITHUB_TOKEN", "other")
    assert tool.load_token() == "gh-token"


def test_load_token_falls_back_to_gh(monkeypatch):
    tool = _load_tool()
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    class Result:
        returncode = 0
        stdout = "gh-token\n"

    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return Result()

    monkeypatch.setattr(tool.subprocess, "run", run)
    assert tool.load_token() == "gh-token"
    assert calls[0][0] == ["gh", "auth", "token"]
    assert calls[0][1]["timeout"] == 15


def test_load_token_reports_missing_gh(monkeypatch):
    tool = _load_tool()
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def run(command, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(tool.subprocess, "run", run)
    with pytest.raises(tool.AttachError, match="no GitHub token"):
        tool.load_token()


def test_load_token_reports_failed_gh(monkeypatch):
    tool = _load_tool()
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        tool.subprocess,
        "run",
        lambda *args, **kwargs: type("R", (), {"returncode": 1, "stdout": ""})(),
    )
    with pytest.raises(tool.AttachError, match="no GitHub token"):
        tool.load_token()


def test_get_pull_and_update_pull_body():
    tool = _load_tool()
    seen = []

    def opener(request, timeout=None):
        seen.append(request)
        if request.method == "GET":
            return FakeResponse(
                200,
                {"body": "body", "html_url": "https://github.com/o/r/pull/5"},
            )
        payload = json.loads(request.data.decode("utf-8"))
        return FakeResponse(200, {"body": payload["body"]})

    body, html_url = tool.get_pull("o/r", 5, "tok", opener=opener)
    assert body == "body"
    assert html_url == "https://github.com/o/r/pull/5"
    assert seen[0].method == "GET"

    update = tool.update_pull_body("o/r", 5, "tok", "new body", opener=opener)
    assert update["body"] == "new body"
    assert seen[1].method == "PATCH"
    headers = dict(seen[1].header_items())
    assert headers["Content-type"] == "application/json"
    assert headers["Authorization"] == "Bearer tok"


def test_insert_into_section_places_images_after_screenshots_heading():
    tool = _load_tool()
    body = (
        "#### What does this PR do?\n\nStuff.\n\n"
        "#### Screenshots (if appropriate)\n\n"
        "#### Further notes\n\nNothing.\n"
    )
    updated = tool.insert_into_section(body, "![before](url1)\n![after](url2)")
    assert (
        "#### Screenshots (if appropriate)\n\n![before](url1)\n![after](url2)\n\n"
        "#### Further notes"
    ) in updated


def test_insert_into_section_appends_heading_when_missing_and_handles_empty_body():
    tool = _load_tool()
    updated = tool.insert_into_section("Only body", "![a](url)")
    assert updated.endswith("#### Screenshots\n\n![a](url)\n")
    empty = tool.insert_into_section("", "![a](url)")
    assert empty == "#### Screenshots\n\n![a](url)\n"
    custom = tool.insert_into_section("## Media\n\nx", "![a](url)", heading="Media")
    assert "## Media\n\n![a](url)\n\nx" in custom


def test_main_prints_markdown_without_pr(tmp_path, monkeypatch, capsys):
    tool = _load_tool()
    image = tmp_path / "before.png"
    image.write_bytes(b"png")
    monkeypatch.setattr(tool, "load_token", lambda: "tok")
    monkeypatch.setattr(tool, "get_repo_id", lambda repo, token: 1)
    monkeypatch.setattr(
        tool, "upload_image", lambda path, mime, token, repo_id: ATTACHMENT
    )
    assert tool.main([str(image)]) == 0
    assert capsys.readouterr().out.strip() == f"![before]({ATTACHMENT})"


def test_main_inserts_into_pr_and_verifies_body(tmp_path, monkeypatch, capsys):
    tool = _load_tool()
    image = tmp_path / "after.png"
    image.write_bytes(b"png")
    stored = {}

    monkeypatch.setattr(tool, "load_token", lambda: "tok")
    monkeypatch.setattr(tool, "get_repo_id", lambda repo, token: 1)
    monkeypatch.setattr(
        tool, "upload_image", lambda path, mime, token, repo_id: ATTACHMENT
    )
    monkeypatch.setattr(
        tool,
        "get_pull",
        lambda repo, number, token: (
            "#### Screenshots (if appropriate)\n\n#### Further notes\n",
            "https://github.com/nicholasgower/DecaPrint/pull/12",
        ),
    )

    def update(repo, number, token, body):
        stored["body"] = body
        return {"body": body}

    monkeypatch.setattr(tool, "update_pull_body", update)
    assert tool.main(["--pr", "12", str(image)]) == 0
    assert ATTACHMENT in stored["body"]
    assert "nicholasgower/DecaPrint/pull/12" in capsys.readouterr().out


def test_main_errors_when_updated_body_misses_url(tmp_path, monkeypatch, capsys):
    tool = _load_tool()
    image = tmp_path / "after.png"
    image.write_bytes(b"png")
    monkeypatch.setattr(tool, "load_token", lambda: "tok")
    monkeypatch.setattr(tool, "get_repo_id", lambda repo, token: 1)
    monkeypatch.setattr(
        tool, "upload_image", lambda path, mime, token, repo_id: ATTACHMENT
    )
    monkeypatch.setattr(
        tool, "get_pull", lambda repo, number, token: ("body", "https://x/pull/1")
    )
    monkeypatch.setattr(
        tool, "update_pull_body", lambda repo, number, token, body: {"body": "lost"}
    )
    assert tool.main(["--pr", "1", str(image)]) == 1
    assert "did not contain every attachment URL" in capsys.readouterr().err


def test_main_reports_errors(tmp_path, monkeypatch, capsys):
    tool = _load_tool()
    image = tmp_path / "after.png"
    image.write_bytes(b"png")
    monkeypatch.setattr(tool, "load_token", lambda: "tok")
    monkeypatch.setattr(tool, "get_repo_id", lambda repo, token: 1)
    monkeypatch.setattr(
        tool,
        "upload_image",
        lambda *args: (_ for _ in ()).throw(tool.AttachError("boom")),
    )
    assert tool.main([str(image)]) == 1
    assert "error: boom" in capsys.readouterr().err
