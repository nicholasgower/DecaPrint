"""Tests for ``/api/languages``.

Language packs are plain folders under the ``translations`` base folder, so the
tests create and inspect them on disk instead of downloading anything.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest


def _zips(api_client, name, content, *, filename=None):
    """POST a language pack upload with the Tornado upload form fields."""
    temporary = api_client.application.upload_dir / f"{name}.zip"
    temporary.write_bytes(content)

    data = {
        "file.name": filename or name,
        "file.path": str(temporary),
        "file": (io.BytesIO(content), name),
    }
    return api_client.post("/api/languages", data=data)


def _zip_bytes(*names):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "data")
    return buffer.getvalue()


def _languages(api_client):
    response = api_client.get("/api/languages")
    assert response.status_code == 200
    return response.get_json()["language_packs"]


def test_list_language_packs(api_client):
    packs = _languages(api_client)

    assert packs["_core"]["identifier"] == "_core"
    assert packs["_core"]["languages"] == []


def test_upload_requires_a_file(api_client):
    response = api_client.post("/api/languages", data={})

    assert response.status_code == 400
    assert response.get_json()["error"] == "No file included"


def test_upload_rejects_wrong_extension(api_client):
    response = _zips(api_client, "pack.txt", b"not a zip")

    assert response.status_code == 400
    assert "valid extension" in response.get_json()["error"]


def test_upload_rejects_non_zip(api_client):
    response = _zips(api_client, "pack.zip", b"definitely not a zip")

    assert response.status_code == 400
    assert response.get_json()["error"] == "No zip file included"


def test_upload_rejects_zip_without_translations(api_client):
    response = _zips(api_client, "pack.zip", _zip_bytes("readme.txt"))

    assert response.status_code == 400
    assert response.get_json()["error"] == "Invalid language pack archive"


def test_upload_rejects_path_traversal_in_zip(api_client):
    response = _zips(api_client, "pack.zip", _zip_bytes("../../evil.txt"))

    assert response.status_code == 400
    assert response.get_json()["error"] == "Invalid language pack archive"


def test_delete_invalid_locale(api_client):
    response = api_client.delete("/api/languages/not-a-locale/_core")

    assert response.status_code == 400
    assert response.get_json()["error"] == "Invalid locale"


def test_delete_missing_pack(api_client):
    response = api_client.delete("/api/languages/de/_core")

    assert response.status_code == 200
    assert response.get_json()["language_packs"]["_core"]["languages"] == []


def test_installed_pack_is_listed_and_deleted(api_client):
    translations = Path(api_client.application.settings.getBaseFolder("translations"))
    pack = translations / "de"
    (pack / "LC_MESSAGES").mkdir(parents=True)
    (pack / "meta.yaml").write_text("name: Deutsch\n", encoding="utf-8")
    (pack / "LC_MESSAGES" / "messages.mo").write_bytes(b"")

    try:
        languages = _languages(api_client)["_core"]["languages"]
        assert [entry["locale"] for entry in languages] == ["de"]
        assert languages[0]["locale_english"] == "German"

        response = api_client.delete("/api/languages/de/_core")
        assert response.status_code == 200
        assert not pack.exists()
    finally:
        if pack.exists():
            import shutil

            shutil.rmtree(pack)


@pytest.mark.parametrize("method", ["get", "post"])
def test_languages_require_settings_permission(api_client, method):
    response = api_client.request(
        "GET" if method == "get" else "POST", "/api/languages", user="limited"
    )

    assert response.status_code == 403
