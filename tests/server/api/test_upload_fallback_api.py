"""Upload permission checks over real multipart requests.

The in-process client delivers uploads the way ``UploadStorageFallbackHandler``
does: the bytes are stored first and the view reads ``file.name`` and
``file.path`` from the form. A request that is not allowed to upload must be
refused before anything is written into the uploads folder.
"""

from __future__ import annotations

from pathlib import Path

GCODE = b"G28\nM104 S200\n"


def _uploads(api_client):
    return Path(api_client.application.settings.getBaseFolder("uploads"))


def test_upload_requires_the_upload_permission(api_client):
    response = api_client.upload("cube.gcode", GCODE, user="limited")

    assert response.status_code == 403
    assert set(response.get_json()) == {"error"}
    assert not (_uploads(api_client) / "cube.gcode").exists()


def test_upload_requires_authentication(api_client):
    response = api_client.upload("cube.gcode", GCODE, user=None)

    assert response.status_code == 403
    assert set(response.get_json()) == {"error"}
    assert not (_uploads(api_client) / "cube.gcode").exists()


def test_upload_requires_the_upload_permission_for_folders(api_client):
    response = api_client.post(
        "/api/files/local", data={"foldername": "prints"}, user="limited"
    )

    assert response.status_code == 403
    assert not (_uploads(api_client) / "prints").exists()
