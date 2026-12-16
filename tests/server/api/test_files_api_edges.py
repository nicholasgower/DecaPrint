"""Edge cases for the files REST API beyond the main files test modules.

Covers conditional listings and file details, recursive and sub-path
listings, the ``/api/files/test`` helper, upload name and path handling,
chunked upload lifecycle with real storage, and recursive copy/move/delete
with metadata sidecars.
"""

from __future__ import annotations

import gzip
import io
import json
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote

import pytest

from octoprint.server.upload import ChunkedUploadStore

GCODE = b"G28\nM104 S200\n"
GCODE_2 = b"G28\nM104 S210\n"


def _uploads(api_client):
    return Path(api_client.application.settings.getBaseFolder("uploads"))


def _uploadtemp(api_client):
    return Path(api_client.application.settings.getBaseFolder("uploadtemp"))


def _decompress_temp_files(api_client):
    base = _uploadtemp(api_client)
    if not base.exists():
        return []
    return sorted(
        entry.name
        for entry in base.iterdir()
        if entry.name.startswith("octoprint-decompress-")
    )


def _names(api_client, path="/api/files", **kwargs):
    response = api_client.get(path, **kwargs)
    assert response.status_code == 200
    return {entry["name"] for entry in response.get_json()["files"]}


def _create_folder(api_client, name, path=None):
    data = {"foldername": name}
    if path is not None:
        data["path"] = path
    response = api_client.post("/api/files/local", data=data)
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def _command(api_client, path, **payload):
    return api_client.post_json(f"/api/files/local/{path}", payload)


def _upload_form(api_client, name, content, **extra):
    temporary = api_client.application.upload_dir / uuid.uuid4().hex
    temporary.write_bytes(content)
    data = {"file.name": name, "file.path": str(temporary)}
    data.update(extra)
    return api_client.post("/api/files/local", data=data)


def _sidecar(path):
    if not path.exists():
        return {}
    return json.loads(path.read_text())


# ~~ listing caching and recursive listings


def test_root_listing_etag_revalidates_and_changes_after_upload(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    first = api_client.get("/api/files")
    assert first.status_code == 200
    etag = first.headers["ETag"]

    cached = api_client.get("/api/files", headers={"If-None-Match": etag})
    assert cached.status_code == 304
    assert cached.get_data() == b""
    assert cached.headers["ETag"] == etag

    assert api_client.upload("other.gcode", GCODE_2).status_code == 201
    second = api_client.get("/api/files")
    assert second.status_code == 200
    assert second.headers["ETag"] != etag
    assert _names(api_client) == {"cube.gcode", "other.gcode"}


@pytest.mark.parametrize("bypass", ["force=true", "_refresh=true"])
def test_listing_revalidation_can_be_bypassed(api_client, bypass):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    etag = api_client.get("/api/files").headers["ETag"]

    cached = api_client.get("/api/files", headers={"If-None-Match": etag})
    assert cached.status_code == 304

    fresh = api_client.get(f"/api/files?{bypass}", headers={"If-None-Match": etag})

    assert fresh.status_code == 200
    assert {entry["name"] for entry in fresh.get_json()["files"]} == {"cube.gcode"}


def test_listing_etag_is_scoped_by_recursive_and_filter(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    plain = api_client.get("/api/files/local")
    recursive = api_client.get("/api/files/local?recursive=true")
    filtered = api_client.get("/api/files/local?filter=gcode")

    etags = {
        plain.headers["ETag"],
        recursive.headers["ETag"],
        filtered.headers["ETag"],
    }
    assert len(etags) == 3

    for url, response in (
        ("/api/files/local", plain),
        ("/api/files/local?recursive=true", recursive),
        ("/api/files/local?filter=gcode", filtered),
    ):
        again = api_client.get(url, headers={"If-None-Match": response.headers["ETag"]})
        assert again.status_code == 304


def test_recursive_listing_builds_deep_children_and_shallow_does_not(api_client):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "nested", path="prints")
    assert api_client.upload("top.gcode", GCODE).status_code == 201
    assert api_client.upload("cube.gcode", GCODE, path="prints/nested").status_code == 201

    shallow = api_client.get("/api/files").get_json()["files"]
    prints_shallow = next(e for e in shallow if e["name"] == "prints")
    assert prints_shallow["children"] == []

    recursive = api_client.get("/api/files?recursive=true").get_json()["files"]
    prints = next(e for e in recursive if e["name"] == "prints")
    nested = next(e for e in prints["children"] if e["name"] == "nested")
    assert [child["name"] for child in nested["children"]] == ["cube.gcode"]

    scoped = api_client.get("/api/files/local?path=prints/nested")
    assert scoped.status_code == 200
    assert {e["name"] for e in scoped.get_json()["files"]} == {"cube.gcode"}


def test_pagination_parameters_are_ignored_for_storage_and_subpath(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201
    assert api_client.upload("top.gcode", GCODE).status_code == 201

    scoped = api_client.get(
        "/api/files/local?path=prints&limit=1&offset=1&page=2"
    ).get_json()["files"]
    assert [entry["name"] for entry in scoped] == ["cube.gcode"]

    whole = api_client.get(
        "/api/files/local?recursive=true&limit=1&offset=1&page=2"
    ).get_json()["files"]
    assert {entry["name"] for entry in whole} == {"prints", "top.gcode"}


@pytest.mark.parametrize("path", ["missing", "../../outside"])
def test_subpath_listing_of_missing_or_traversing_path_is_empty(api_client, path):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = api_client.get("/api/files/local", query_string={"path": path})

    assert response.status_code == 200
    assert response.get_json()["files"] == []


def test_file_metadata_etag_revalidates_and_changes_after_overwrite(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    first = api_client.get("/api/files/local/cube.gcode")
    assert first.status_code == 200
    etag = first.headers["ETag"]

    cached = api_client.get(
        "/api/files/local/cube.gcode", headers={"If-None-Match": etag}
    )
    assert cached.status_code == 304
    assert cached.get_data() == b""

    forced = api_client.get(
        "/api/files/local/cube.gcode?force=true",
        headers={"If-None-Match": etag},
    )
    assert forced.status_code == 200
    assert forced.get_json()["name"] == "cube.gcode"

    assert api_client.upload("cube.gcode", GCODE_2).status_code == 201
    overwritten = api_client.get("/api/files/local/cube.gcode")
    assert overwritten.status_code == 200
    assert overwritten.headers["ETag"] != etag
    assert overwritten.get_json()["size"] == len(GCODE_2)


def test_folder_metadata_recursive_query_includes_nested_children(api_client):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "nested", path="prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints/nested").status_code == 201

    shallow = api_client.get("/api/files/local/prints")
    assert shallow.status_code == 200
    shallow_payload = shallow.get_json()
    assert [child["name"] for child in shallow_payload["children"]] == ["nested"]
    assert shallow_payload["children"][0]["children"] == []

    deep = api_client.get("/api/files/local/prints?recursive=true")
    assert deep.status_code == 200
    nested = deep.get_json()["children"][0]
    assert [child["name"] for child in nested["children"]] == ["cube.gcode"]

    cached = api_client.get(
        "/api/files/local/prints?recursive=true",
        headers={"If-None-Match": deep.headers["ETag"]},
    )
    assert cached.status_code == 304


# ~~ /api/files/test


def test_files_test_exists_reports_missing_and_existing_with_suggestion(api_client):
    missing = api_client.post_json(
        "/api/files/test",
        {
            "command": "exists",
            "storage": "local",
            "path": "",
            "filename": "missing.gcode",
        },
    )
    assert missing.status_code == 200
    payload = missing.get_json()
    assert payload["exists"] is False
    assert payload["sanitized"] == "missing.gcode"
    assert payload["sanitized_name"] == "missing.gcode"
    assert Path(payload["sanitized_path"]) == _uploads(api_client)

    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    existing = api_client.post_json(
        "/api/files/test",
        {
            "command": "exists",
            "storage": "local",
            "path": "",
            "filename": "cube.gcode",
        },
    )
    assert existing.status_code == 200
    payload = existing.get_json()
    assert payload["exists"] is True
    assert payload["size"] == len(GCODE)
    assert isinstance(payload["date"], int)
    assert payload["suggestion"] == "cube_1.gcode"


def test_files_test_exists_sanitizes_before_checking(api_client):
    assert api_client.upload("myfile.gcode", GCODE).status_code == 201

    response = api_client.post_json(
        "/api/files/test",
        {
            "command": "exists",
            "storage": "local",
            "path": "",
            "filename": "my:file?.gcode",
        },
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["exists"] is True
    assert payload["sanitized_name"] == "myfile.gcode"
    assert payload["suggestion"] == "myfile_1.gcode"


@pytest.mark.parametrize("command", ["sanitize", "exists"])
def test_files_test_rejects_traversal_path(api_client, command):
    response = api_client.post_json(
        "/api/files/test",
        {
            "command": command,
            "storage": "local",
            "path": "../../outside",
            "filename": "cube.gcode",
        },
    )

    assert response.status_code == 400


@pytest.mark.parametrize("command", ["sanitize", "exists"])
def test_files_test_rejects_unknown_storage(api_client, command):
    response = api_client.post_json(
        "/api/files/test",
        {
            "command": command,
            "storage": "ghost",
            "path": "",
            "filename": "cube.gcode",
        },
    )

    assert response.status_code == 400


def test_files_test_rejects_unknown_command_and_missing_fields(api_client):
    unknown = api_client.post_json(
        "/api/files/test",
        {
            "command": "bogus",
            "storage": "local",
            "path": "",
            "filename": "cube.gcode",
        },
    )
    assert unknown.status_code == 400

    missing = api_client.post_json(
        "/api/files/test",
        {
            "command": "sanitize",
            "storage": "local",
            "filename": "cube.gcode",
        },
    )
    assert missing.status_code == 400


# ~~ upload names, paths and failure cleanup


def test_upload_with_provided_path_and_filename_fields(api_client):
    response = _upload_form(
        api_client,
        "ignored.gcode",
        GCODE,
        path="custom/sub",
        filename="nice name.gcode",
    )

    assert response.status_code == 201
    payload = response.get_json()
    entry = payload["files"]["local"]
    assert entry["name"] == "nice name.gcode"
    assert entry["path"] == "custom/sub/nice name.gcode"
    assert (
        _uploads(api_client) / "custom" / "sub" / "nice name.gcode"
    ).read_bytes() == GCODE


def test_upload_rejects_provided_filename_with_separator(api_client):
    response = _upload_form(api_client, "cube.gcode", GCODE, filename="../evil.gcode")

    assert response.status_code == 400
    assert "invalid provided file name" in response.get_json()["error"]
    assert not (_uploads(api_client).parent / "evil.gcode").exists()


def test_upload_rejects_provided_path_with_backslash(api_client):
    response = api_client.upload("cube.gcode", GCODE, path="..\\outside")

    assert response.status_code == 400
    assert "invalid provided path" in response.get_json()["error"]
    assert not (_uploads(api_client).parent / "outside").exists()


def test_upload_provided_path_traversal_is_rejected(api_client):
    response = _upload_form(api_client, "cube.gcode", GCODE, path="../../outside")

    assert response.status_code == 400
    assert "invalid provided path" in response.get_json()["error"]
    assert not (api_client.application.basedir.parent / "outside" / "cube.gcode").exists()
    assert not (_uploads(api_client) / "outside" / "cube.gcode").exists()


@pytest.mark.parametrize(
    "provided_path",
    [
        "../outside",
        "custom/../../outside",
        "/absolute/path",
        "C:/absolute",
        "custom\\sub",
        "custom//sub",
        ".",
        "custom/./sub",
        "custom\x00sub",
    ],
)
def test_upload_rejects_traversing_or_absolute_provided_paths(api_client, provided_path):
    response = _upload_form(api_client, "cube.gcode", GCODE, path=provided_path)

    assert response.status_code == 400
    assert "invalid provided path" in response.get_json()["error"]
    assert not (_uploads(api_client) / "cube.gcode").exists()


def test_upload_provided_path_trailing_slash_is_normalized(api_client):
    _create_folder(api_client, "prints")

    response = _upload_form(api_client, "cube.gcode", GCODE, path="prints/")

    assert response.status_code == 201
    assert response.get_json()["files"]["local"]["path"] == "prints/cube.gcode"
    assert (_uploads(api_client) / "prints" / "cube.gcode").read_bytes() == GCODE


@pytest.mark.parametrize(
    "foldername",
    ["..", ".", "../evil", "sub/evil", "evil\\sub", "evil\x00name"],
)
def test_create_folder_rejects_invalid_or_traversing_names(api_client, foldername):
    response = api_client.post("/api/files/local", data={"foldername": foldername})

    assert response.status_code == 400
    assert "invalid folder name" in response.get_json()["error"]


@pytest.mark.parametrize(
    "parent_path", ["../outside", "custom/../../outside", "/absolute", "a\\b"]
)
def test_create_folder_rejects_invalid_parent_paths(api_client, parent_path):
    response = api_client.post(
        "/api/files/local",
        data={"foldername": "prints", "path": parent_path},
    )

    assert response.status_code == 400
    assert "invalid provided path" in response.get_json()["error"]
    assert not (api_client.application.basedir.parent / "outside" / "prints").exists()
    assert not (_uploads(api_client) / "prints").exists()


def test_upload_no_overwrite_keeps_existing_content(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = api_client.upload("cube.gcode", GCODE_2, noOverwrite="true")

    assert response.status_code == 409
    assert (_uploads(api_client) / "cube.gcode").read_bytes() == GCODE


def test_upload_backslash_traversal_name_rejected(api_client):
    response = api_client.upload("..\\..\\evil.gcode", GCODE)

    assert response.status_code == 400
    assert "invalid file name" in response.get_json()["error"]
    assert not (_uploads(api_client).parent / "evil.gcode").exists()


def test_upload_unknown_storage_is_404(api_client):
    response = api_client.upload("cube.gcode", GCODE, target="ghost")

    assert response.status_code == 404
    assert not (_uploads(api_client) / "cube.gcode").exists()


def test_upload_long_name_within_filesystem_limit_roundtrips(api_client):
    name = "a" * 150 + ".gcode"

    response = api_client.upload(name, GCODE)

    assert response.status_code == 201
    entry = response.get_json()["files"]["local"]
    assert entry["name"] == name
    assert entry["path"] == name
    assert (_uploads(api_client) / name).read_bytes() == GCODE


def test_upload_overlong_name_truncates_but_preserves_extension(api_client):
    name = "a" * 300 + ".gcode"

    response = api_client.upload(name, GCODE)

    assert response.status_code == 201
    entry = response.get_json()["files"]["local"]
    assert entry["name"].endswith(".gcode")
    assert len(entry["name"].encode()) <= 255
    assert entry["path"] == entry["name"]
    assert (_uploads(api_client) / entry["name"]).read_bytes() == GCODE


def test_upload_overlong_unsafe_name_is_rejected(api_client):
    response = _upload_form(
        api_client,
        "ignored.gcode",
        GCODE,
        filename="a" * 300 + "\\evil.gcode",
    )

    assert response.status_code == 400
    assert "invalid provided file name" in response.get_json()["error"]
    assert not (_uploads(api_client).parent / "evil.gcode").exists()


def test_upload_unicode_folder_and_file_roundtrip(api_client):
    response = api_client.upload("café.gcode", GCODE, path="ünïcödé")

    assert response.status_code == 201
    entry = response.get_json()["files"]["local"]
    assert entry["path"] == "ünïcödé/café.gcode"
    assert (_uploads(api_client) / "ünïcödé" / "café.gcode").read_bytes() == GCODE

    listed = api_client.get("/api/files/local", query_string={"path": "ünïcödé"})
    assert listed.status_code == 200
    assert [item["name"] for item in listed.get_json()["files"]] == ["café.gcode"]

    metadata = api_client.get(f"/api/files/local/{quote('ünïcödé/café.gcode')}")
    assert metadata.status_code == 200
    assert metadata.get_json()["name"] == "café.gcode"


def test_upload_compressed_add_file_failure_cleans_decompress_temp(
    api_client, monkeypatch
):
    manager = api_client.application.file_manager

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(manager, "add_file", fail)

    response = api_client.upload("model.gcode.gz", gzip.compress(GCODE * 10))

    assert response.status_code == 500
    assert _decompress_temp_files(api_client) == []
    assert not (_uploads(api_client) / "model.gcode").exists()


def test_upload_zip_symlink_rejected_without_residue(api_client):
    buffer = io.BytesIO()
    info = zipfile.ZipInfo("model.gcode")
    info.external_attr = (0o120777 << 16) | 0o777
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(info, GCODE)

    response = api_client.upload("model.zip", buffer.getvalue())

    assert response.status_code == 400
    assert "symbolic link" in response.get_json()["error"]
    assert _decompress_temp_files(api_client) == []
    assert not (_uploads(api_client) / "model.gcode").exists()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("chunk_offset", "abc", "chunk_offset must be an integer"),
        ("chunk_offset", "-1", "chunk_offset must not be negative"),
        ("chunk_index", "nope", "chunk_index must be an integer"),
        ("chunk_index", "-2", "chunk_index must not be negative"),
        ("chunk_size", "1.5", "chunk_size must be an integer"),
        ("upload_size", "-5", "upload_size must not be negative"),
    ],
)
def test_upload_chunked_invalid_integer_fields(api_client, field, value, message):
    response = api_client.upload(
        "model.gcode",
        GCODE,
        upload_id="edge-invalid-int1",
        **{field: value},
    )

    assert response.status_code == 400
    assert message in response.get_json()["error"]


@pytest.mark.parametrize(
    "upload_id",
    ["short", "../evil-upload", "x" * 65],
)
def test_upload_chunked_invalid_upload_id_rejected(api_client, upload_id):
    response = api_client.upload(
        "model.gcode",
        GCODE,
        upload_id=upload_id,
        chunk_offset="0",
        chunk_size=str(len(GCODE)),
    )

    assert response.status_code == 400
    assert "upload_id" in response.get_json()["error"]
    assert not (_uploadtemp(api_client) / "evil-upload").exists()


def test_upload_chunked_reassembles_with_real_storage(api_client):
    upload_id = "edge-chunk-real-01"
    store = ChunkedUploadStore(str(_uploadtemp(api_client)))
    first, second = GCODE[:6], GCODE[6:]
    try:
        response = api_client.upload(
            "model.gcode",
            first,
            upload_id=upload_id,
            chunk_offset="0",
            chunk_size=str(len(first)),
        )
        assert response.status_code == 202
        assert response.get_json() == {
            "uploadId": upload_id,
            "offset": len(first),
            "done": False,
        }

        response = api_client.upload(
            "model.gcode",
            second,
            upload_id=upload_id,
            chunk_offset=str(len(first)),
            chunk_size=str(len(second)),
            upload_finalize="true",
            upload_size=str(len(GCODE)),
        )

        assert response.status_code == 201
        assert response.get_json()["files"]["local"]["name"] == "model.gcode"
        assert (_uploads(api_client) / "model.gcode").read_bytes() == GCODE
        assert not (_uploadtemp(api_client) / "chunked" / upload_id).exists()
    finally:
        store.discard(upload_id)


def test_upload_chunked_failed_finalize_can_resume(api_client):
    upload_id = "edge-chunk-resume1"
    store = ChunkedUploadStore(str(_uploadtemp(api_client)))
    first, rest = GCODE[:4], GCODE[4:]
    try:
        response = api_client.upload(
            "model.gcode",
            first,
            upload_id=upload_id,
            chunk_offset="0",
            chunk_size=str(len(first)),
            upload_size=str(len(GCODE)),
        )
        assert response.status_code == 202

        too_early = api_client.upload(
            "model.gcode",
            b"",
            upload_id=upload_id,
            upload_finalize="true",
            upload_size=str(len(GCODE)),
        )
        assert too_early.status_code == 409
        staged = _uploadtemp(api_client) / "chunked" / upload_id
        assert staged.exists()
        assert not (_uploads(api_client) / "model.gcode").exists()

        response = api_client.upload(
            "model.gcode",
            rest,
            upload_id=upload_id,
            chunk_offset=str(len(first)),
            chunk_size=str(len(rest)),
            upload_finalize="true",
            upload_size=str(len(GCODE)),
        )

        assert response.status_code == 201
        assert (_uploads(api_client) / "model.gcode").read_bytes() == GCODE
        assert not staged.exists()
    finally:
        store.discard(upload_id)


# ~~ copy, move and delete with metadata sidecars


def test_copy_file_into_existing_folder_keeps_metadata_sidecar(api_client):
    assert (
        api_client.upload(
            "cube.gcode", GCODE, userdata=json.dumps({"note": "copied"})
        ).status_code
        == 201
    )
    _create_folder(api_client, "archive")

    response = _command(api_client, "cube.gcode", command="copy", destination="archive")

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["path"] == "archive/cube.gcode"
    assert payload["name"] == "cube.gcode"
    assert (_uploads(api_client) / "archive" / "cube.gcode").read_bytes() == GCODE

    metadata = api_client.get("/api/files/local/archive/cube.gcode")
    assert metadata.status_code == 200
    assert metadata.get_json()["userdata"] == {"note": "copied"}
    sidecar = _sidecar(_uploads(api_client) / "archive" / ".metadata.json")
    assert sidecar["cube.gcode"]["userdata"] == {"note": "copied"}


def test_copy_file_allow_overwrite_replaces_the_existing_file(api_client):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201
    assert api_client.upload("other.gcode", GCODE_2).status_code == 201

    response = _command(
        api_client,
        "cube.gcode",
        command="copy",
        destination="other.gcode",
        allow_overwrite=True,
    )

    assert response.status_code == 201
    assert (_uploads(api_client) / "other.gcode").read_bytes() == GCODE


@pytest.mark.parametrize("command", ["copy", "move"])
def test_copy_or_move_to_missing_parent_is_refused(api_client, command):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(
        api_client, "cube.gcode", command=command, destination="ghost/copy.gcode"
    )

    assert response.status_code == 400
    assert "Destination is invalid" in response.get_json()["error"]
    assert _names(api_client) == {"cube.gcode"}
    assert (_uploads(api_client) / "cube.gcode").read_bytes() == GCODE


@pytest.mark.parametrize("command", ["copy", "move"])
def test_copy_or_move_to_backslash_destination_is_rejected(api_client, command):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(
        api_client,
        "cube.gcode",
        command=command,
        destination="sub\\copy.gcode",
    )

    assert response.status_code == 400
    assert "invalid destination" in response.get_json()["error"].lower()
    assert _names(api_client) == {"cube.gcode"}


@pytest.mark.parametrize("command", ["copy", "move"])
def test_copy_or_move_to_unknown_extension_is_rejected(api_client, command):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(api_client, "cube.gcode", command=command, destination="copy.txt")

    assert response.status_code == 415
    assert "invalid type" in response.get_json()["error"]
    assert _names(api_client) == {"cube.gcode"}


@pytest.mark.parametrize("command", ["copy", "move"])
def test_copy_or_move_onto_itself_is_rejected(api_client, command):
    assert api_client.upload("cube.gcode", GCODE).status_code == 201

    response = _command(
        api_client, "cube.gcode", command=command, destination="cube.gcode"
    )

    assert response.status_code == 400
    assert "same folder" in response.get_json()["error"]
    assert _names(api_client) == {"cube.gcode"}


def test_copy_folder_conflict_with_existing_folder_is_409(api_client):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "backup")
    _create_folder(api_client, "prints", path="backup")

    response = _command(api_client, "prints", command="copy", destination="backup")

    assert response.status_code == 409
    assert "already exist" in response.get_json()["error"]
    assert (_uploads(api_client) / "backup" / "prints").is_dir()


def test_copy_folder_allow_overwrite_replaces_existing_folder(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201
    _create_folder(api_client, "backup")
    _create_folder(api_client, "prints", path="backup")
    stale = _uploads(api_client) / "backup" / "prints" / "stale.gcode"
    stale.write_bytes(GCODE_2)
    # prime listings and metadata caches for the folder that will be replaced
    assert api_client.get("/api/files/local/backup/prints").status_code == 200

    response = _command(
        api_client,
        "prints",
        command="copy",
        destination="backup",
        allow_overwrite=True,
    )

    assert response.status_code == 201
    assert response.get_json()["path"] == "backup/prints"
    assert (_uploads(api_client) / "backup" / "prints" / "cube.gcode").read_bytes() == (
        GCODE
    )
    assert not stale.exists()
    assert (_uploads(api_client) / "prints" / "cube.gcode").read_bytes() == GCODE

    listed = api_client.get("/api/files/local/backup/prints")
    assert listed.status_code == 200
    assert [child["name"] for child in listed.get_json()["children"]] == ["cube.gcode"]


def test_move_folder_onto_existing_file_is_409(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("target.gcode", GCODE).status_code == 201

    response = _command(api_client, "prints", command="move", destination="target.gcode")

    assert response.status_code == 409
    assert "already exist" in response.get_json()["error"]
    assert (_uploads(api_client) / "prints").is_dir()
    assert not (_uploads(api_client) / "target.gcode").is_dir()


def test_move_file_into_existing_folder_moves_metadata_sidecar(api_client):
    assert (
        api_client.upload(
            "cube.gcode", GCODE, userdata=json.dumps({"note": "moved"})
        ).status_code
        == 201
    )
    _create_folder(api_client, "archive")

    response = _command(api_client, "cube.gcode", command="move", destination="archive")

    assert response.status_code == 201
    assert response.get_json()["path"] == "archive/cube.gcode"
    assert (_uploads(api_client) / "archive" / "cube.gcode").read_bytes() == GCODE
    assert not (_uploads(api_client) / "cube.gcode").exists()

    metadata = api_client.get("/api/files/local/archive/cube.gcode")
    assert metadata.status_code == 200
    assert metadata.get_json()["userdata"] == {"note": "moved"}
    root_sidecar = _sidecar(_uploads(api_client) / ".metadata.json")
    assert "cube.gcode" not in root_sidecar
    archive_sidecar = _sidecar(_uploads(api_client) / "archive" / ".metadata.json")
    assert archive_sidecar["cube.gcode"]["userdata"] == {"note": "moved"}


def test_recursive_folder_copy_preserves_nested_metadata_sidecars(api_client):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "nested", path="prints")
    assert (
        api_client.upload(
            "deep.gcode",
            GCODE,
            path="prints/nested",
            userdata=json.dumps({"note": "deep"}),
        ).status_code
        == 201
    )
    _create_folder(api_client, "backup")

    response = _command(api_client, "prints", command="copy", destination="backup/prints")

    assert response.status_code == 201
    assert response.get_json()["path"] == "backup/prints"
    copied = _uploads(api_client) / "backup" / "prints" / "nested" / "deep.gcode"
    assert copied.read_bytes() == GCODE
    assert (_uploads(api_client) / "prints" / "nested" / "deep.gcode").exists()

    deep_sidecar = _sidecar(
        _uploads(api_client) / "backup" / "prints" / "nested" / ".metadata.json"
    )
    assert deep_sidecar["deep.gcode"]["userdata"] == {"note": "deep"}
    metadata = api_client.get("/api/files/local/backup/prints/nested/deep.gcode")
    assert metadata.status_code == 200
    assert metadata.get_json()["userdata"] == {"note": "deep"}


def test_recursive_folder_move_moves_nested_sidecars_and_clears_source(api_client):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "nested", path="prints")
    assert (
        api_client.upload(
            "deep.gcode",
            GCODE,
            path="prints/nested",
            userdata=json.dumps({"note": "moved-deep"}),
        ).status_code
        == 201
    )
    _create_folder(api_client, "archive")

    response = _command(
        api_client, "prints", command="move", destination="archive/prints"
    )

    assert response.status_code == 201
    assert response.get_json()["path"] == "archive/prints"
    moved = _uploads(api_client) / "archive" / "prints" / "nested" / "deep.gcode"
    assert moved.read_bytes() == GCODE
    assert not (_uploads(api_client) / "prints").exists()

    metadata = api_client.get("/api/files/local/archive/prints/nested/deep.gcode")
    assert metadata.status_code == 200
    assert metadata.get_json()["userdata"] == {"note": "moved-deep"}
    root_sidecar = _sidecar(_uploads(api_client) / ".metadata.json")
    assert "prints" not in root_sidecar
    deep_sidecar = _sidecar(
        _uploads(api_client) / "archive" / "prints" / "nested" / ".metadata.json"
    )
    assert deep_sidecar["deep.gcode"]["userdata"] == {"note": "moved-deep"}


def test_recursive_folder_delete_removes_nested_metadata_and_deselects(
    api_client, connected
):
    _create_folder(api_client, "prints")
    _create_folder(api_client, "nested", path="prints")
    assert (
        api_client.upload(
            "deep.gcode",
            GCODE,
            path="prints/nested",
            userdata=json.dumps({"note": "delete-me"}),
        ).status_code
        == 201
    )
    selected = _command(api_client, "prints/nested/deep.gcode", command="select")
    assert selected.status_code == 204

    response = api_client.delete("/api/files/local/prints")

    assert response.status_code == 204
    assert not (_uploads(api_client) / "prints").exists()
    assert api_client.get("/api/files/local/prints").status_code == 404
    assert api_client.get("/api/files/local/prints/nested/deep.gcode").status_code == 404
    assert api_client.application.printer.get_current_job()["file"]["path"] is None
    root_sidecar = _sidecar(_uploads(api_client) / ".metadata.json")
    assert "prints" not in root_sidecar


def test_delete_file_removes_metadata_entry(api_client):
    assert (
        api_client.upload(
            "cube.gcode", GCODE, userdata=json.dumps({"note": "delete-me"})
        ).status_code
        == 201
    )
    assert "cube.gcode" in _sidecar(_uploads(api_client) / ".metadata.json")

    response = api_client.delete("/api/files/local/cube.gcode")

    assert response.status_code == 204
    assert api_client.get("/api/files/local/cube.gcode").status_code == 404
    assert "cube.gcode" not in _sidecar(_uploads(api_client) / ".metadata.json")


def test_create_existing_folder_is_idempotent_and_keeps_children(api_client):
    _create_folder(api_client, "prints")
    assert api_client.upload("cube.gcode", GCODE, path="prints").status_code == 201

    response = api_client.post("/api/files/local", data={"foldername": "prints"})

    assert response.status_code == 201
    assert response.get_json()["folder"]["path"] == "prints"
    assert (_uploads(api_client) / "prints" / "cube.gcode").read_bytes() == GCODE
