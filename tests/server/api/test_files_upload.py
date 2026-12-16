import errno
import gzip
import inspect
import lzma
import zipfile
from types import SimpleNamespace
from unittest import mock

import pytest
from _fakes.events import RecordingEventManager
from flask import Flask
from werkzeug.exceptions import HTTPException

import octoprint.diskspace as diskspace
import octoprint.events
import octoprint.filemanager
import octoprint.server.api.files as files
from octoprint.events import Events


@pytest.fixture
def env(tmp_path, monkeypatch):
    app = Flask("upload-test")

    file_manager = mock.MagicMock()
    file_manager.capabilities.return_value.write_file = True
    file_manager.capabilities.return_value.read_file = True
    file_manager.capabilities.return_value.metadata = False
    file_manager.capabilities.return_value.add_folder = False
    file_manager.canonicalize.side_effect = lambda target, name: ("", name)
    file_manager.sanitize_path.side_effect = lambda target, path: path
    file_manager.sanitize_name.side_effect = lambda target, name: name
    file_manager.join_path.side_effect = lambda target, path, name: f"{path}{name}"
    file_manager.path_in_storage.side_effect = lambda target, path: path
    file_manager.file_exists.return_value = False
    file_manager.folder_exists.return_value = False

    added = []

    def add_file(storage, path, wrapper, **kwargs):
        with open(wrapper.path, "rb") as f:
            content = f.read()
        added.append(
            SimpleNamespace(
                storage=storage,
                path=path,
                filename=wrapper.filename,
                content=content,
                kwargs=kwargs,
            )
        )
        progress_callback = kwargs.get("progress_callback")
        if progress_callback:
            progress_callback(done=True)
        return path

    file_manager.add_file.side_effect = add_file

    printer = mock.MagicMock()
    printer.active_job = None
    printer.current_job = None
    printer.is_printing.return_value = False
    printer.is_paused.return_value = False

    user = mock.MagicMock()
    user.get_name.return_value = "alice"

    settings = mock.MagicMock()
    settings.get.side_effect = lambda path: {
        ("server", "uploads", "nameSuffix"): "name",
        ("server", "uploads", "pathSuffix"): "path",
    }[tuple(path)]
    settings.getBoolean.return_value = True

    environment = SimpleNamespace(
        app=app,
        tmp_path=tmp_path,
        file_manager=file_manager,
        printer=printer,
        added=added,
        settings=settings,
        max_decompress=10 * 1024 * 1024,
        max_upload=10 * 1024 * 1024,
        chunked_enabled=True,
        chunked_ttl=24 * 60 * 60,
        diskspace_warning=1000,
        diskspace_critical=100,
        diskspace_hysteresis=10,
    )

    def get_int(path):
        path = tuple(path)
        if path == ("server", "uploads", "decompressMaxSize"):
            return environment.max_decompress
        if path == ("server", "uploads", "maxSize"):
            return environment.max_upload
        if path == ("server", "uploads", "chunkedUploads", "ttl"):
            return environment.chunked_ttl
        if path == ("server", "diskspace", "warning"):
            return environment.diskspace_warning
        if path == ("server", "diskspace", "critical"):
            return environment.diskspace_critical
        if path == ("server", "diskspace", "hysteresis"):
            return environment.diskspace_hysteresis
        raise AssertionError(f"unexpected settings path {path}")

    settings.getInt.side_effect = get_int
    settings.getBaseFolder.return_value = str(tmp_path)

    monkeypatch.setattr(files, "fileManager", file_manager)
    monkeypatch.setattr(files, "printer", printer)
    monkeypatch.setattr(files, "eventManager", mock.MagicMock())
    monkeypatch.setattr(files, "current_user", user)
    monkeypatch.setattr(files, "settings", lambda: settings)
    monkeypatch.setattr(octoprint.filemanager, "valid_file_type", lambda *a, **kw: True)
    monkeypatch.setattr(
        files, "url_for", lambda *args, **kwargs: "http://example.com/resource"
    )

    diskspace.reset_monitor()
    yield environment
    diskspace.reset_monitor()


def _post(env, form, target="local", api_version=None):
    headers = {}
    if api_version:
        headers["X-OctoPrint-Api-Version"] = api_version

    with env.app.test_request_context(
        f"/api/files/{target}", method="POST", data=form, headers=headers
    ):
        response = inspect.unwrap(files.uploadGcodeFile)(target)
        return response.status_code, response.get_json()


def _post_error(env, form, target="local"):
    with pytest.raises(HTTPException) as exc:
        _post(env, form, target=target)
    return exc.value


def _upload_file(tmp_path, name, content):
    path = tmp_path / name
    path.write_bytes(content)
    return str(path)


def _decompress_temp_files(env):
    return [
        entry.name
        for entry in env.tmp_path.iterdir()
        if entry.name.startswith("octoprint-decompress-")
    ]


class TestLegacyUpload:
    def test_plain_gcode_upload_unchanged(self, env):
        path = _upload_file(env.tmp_path, "model.gcode", b"G1 X0 Y0\n")

        status, body = _post(
            env,
            {"file.name": "model.gcode", "file.path": path},
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert body["file"]["path"] == "model.gcode"
        assert body["done"] is True

        assert len(env.added) == 1
        assert env.added[0].filename == "model.gcode"
        assert env.added[0].content == b"G1 X0 Y0\n"
        # the file manager gets the untouched temporary upload file
        assert env.added[0].kwargs["user"] == "alice"

    def test_plain_upload_pre_2_0_response(self, env):
        path = _upload_file(env.tmp_path, "model.gcode", b"G1 X0 Y0\n")

        status, body = _post(env, {"file.name": "model.gcode", "file.path": path})

        assert status == 201
        assert body["files"]["local"]["name"] == "model.gcode"
        assert env.added[0].filename == "model.gcode"

    def test_plain_upload_does_not_add_source_metadata(self, env):
        env.file_manager.capabilities.return_value.metadata = True
        path = _upload_file(env.tmp_path, "model.gcode", b"G1 X0 Y0\n")

        status, _ = _post(
            env,
            {"file.name": "model.gcode", "file.path": path},
            api_version="2.0.0",
        )

        assert status == 201
        env.file_manager.set_additional_metadata.assert_not_called()


class TestCompressedUpload:
    def test_gz_upload_is_decompressed(self, env):
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n" * 100)

        status, body = _post(
            env,
            {"file.name": "model.gcode.gz", "file.path": str(source)},
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert len(env.added) == 1
        assert env.added[0].filename == "model.gcode"
        assert env.added[0].content == b"G1 X0 Y0\n" * 100

    def test_xz_upload_is_decompressed(self, env):
        source = env.tmp_path / "model.gcode.xz"
        with lzma.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n" * 100)

        status, body = _post(
            env,
            {"file.name": "model.gcode.xz", "file.path": str(source)},
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert env.added[0].filename == "model.gcode"
        assert env.added[0].content == b"G1 X0 Y0\n" * 100
        assert _decompress_temp_files(env) == []

    def test_source_name_metadata(self, env):
        env.file_manager.capabilities.return_value.metadata = True
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n" * 100)

        status, _ = _post(
            env,
            {"file.name": "model.gcode.gz", "file.path": str(source)},
            api_version="2.0.0",
        )

        assert status == 201
        env.file_manager.set_additional_metadata.assert_called_once_with(
            "local", "model.gcode", "source", {"name": "model.gcode.gz"}
        )

    def test_collision_is_checked_against_the_decompressed_name(self, env):
        env.file_manager.file_exists.side_effect = lambda target, path: (
            path == "model.gcode"
        )
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n")

        error = _post_error(
            env,
            {
                "file.name": "model.gcode.gz",
                "file.path": str(source),
                "noOverwrite": "true",
            },
        )

        assert error.code == 409
        assert env.added == []
        assert _decompress_temp_files(env) == []

    def test_invalid_archive_rejected_without_residue(self, env):
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n" * 100)
        data = source.read_bytes()
        source.write_bytes(data[: len(data) // 2])

        error = _post_error(
            env, {"file.name": "model.gcode.gz", "file.path": str(source)}
        )

        assert error.code == 400
        assert env.added == []
        assert _decompress_temp_files(env) == []

    def test_zip_upload_is_decompressed(self, env):
        source = env.tmp_path / "model.zip"
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr("model.gcode", b"G1 X0 Y0\n")

        status, body = _post(
            env,
            {"file.name": "model.zip", "file.path": str(source)},
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert env.added[0].filename == "model.gcode"
        assert env.added[0].content == b"G1 X0 Y0\n"

    def test_zip_slip_upload_rejected(self, env):
        source = env.tmp_path / "model.zip"
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr("../evil.gcode", b"G1 X0 Y0\n")

        error = _post_error(env, {"file.name": "model.zip", "file.path": str(source)})

        assert error.code == 400
        assert env.added == []

    def test_zip_with_multiple_files_rejected(self, env):
        source = env.tmp_path / "model.zip"
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr("model.gcode", b"G1 X0 Y0\n")
            zf.writestr("other.gcode", b"G1 X1 Y1\n")

        error = _post_error(env, {"file.name": "model.zip", "file.path": str(source)})

        assert error.code == 400
        assert env.added == []

    def test_compression_bomb_rejected_without_residue(self, env):
        env.max_decompress = 1024
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"0" * (1024 * 1024))

        error = _post_error(
            env, {"file.name": "model.gcode.gz", "file.path": str(source)}
        )

        assert error.code == 413
        assert env.added == []
        assert _decompress_temp_files(env) == []

    def test_compressed_upload_disabled(self, env):
        env.max_decompress = 0
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n")

        error = _post_error(
            env, {"file.name": "model.gcode.gz", "file.path": str(source)}
        )

        assert error.code == 400
        assert env.added == []


class TestChunkedUpload:
    upload_id = "0123456789abcdef"

    def _chunk_form(self, env, name, content, offset, filename="model.gcode", **extra):
        form = {
            "file.name": filename,
            "file.path": _upload_file(env.tmp_path, name, content),
            "upload_id": self.upload_id,
            "chunk_offset": str(offset),
            "chunk_size": str(len(content)),
        }
        form.update(extra)
        return form

    def _index_chunk_form(
        self, env, name, content, index, filename="model.gcode", **extra
    ):
        form = {
            "file.name": filename,
            "file.path": _upload_file(env.tmp_path, name, content),
            "upload_id": self.upload_id,
            "chunk_index": str(index),
            "chunk_size": str(len(content)),
        }
        form.update(extra)
        return form

    def test_two_chunks_then_finalize(self, env):
        first = b"G1 X0 Y0\n" * 10
        second = b"G1 X1 Y1\n" * 10

        status, body = _post(env, self._chunk_form(env, "chunk1", first, 0))
        assert status == 202
        assert body == {
            "uploadId": self.upload_id,
            "offset": len(first),
            "done": False,
        }
        assert env.added == []

        status, body = _post(env, self._chunk_form(env, "chunk2", second, len(first)))
        assert status == 202
        assert body["offset"] == len(first) + len(second)

        status, body = _post(
            env,
            self._chunk_form(
                env,
                "chunk3",
                b"",
                len(first) + len(second),
                upload_finalize="true",
                upload_size=str(len(first) + len(second)),
            ),
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert len(env.added) == 1
        assert env.added[0].content == first + second
        assert not (env.tmp_path / "chunked" / self.upload_id).exists()

    def test_duplicate_chunk_rejected(self, env):
        payload = b"G1 X0 Y0\n"
        _post(env, self._chunk_form(env, "chunk1", payload, 0))

        error = _post_error(env, self._chunk_form(env, "chunk2", payload, 0))

        assert error.code == 409
        assert "expected 9" in error.description

    def test_out_of_order_chunk_rejected(self, env):
        error = _post_error(env, self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 100))

        assert error.code == 409
        assert "expected 0" in error.description

    def test_chunk_size_mismatch_rejected(self, env):
        form = self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0)
        form["chunk_size"] = "1"

        error = _post_error(env, form)

        assert error.code == 400

    def test_declared_size_overrun_rejected(self, env):
        error = _post_error(
            env,
            self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0, upload_size="5"),
        )

        assert error.code == 413
        assert env.added == []

    def test_max_upload_size_overrun_rejected(self, env):
        env.max_upload = 5

        error = _post_error(env, self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0))

        assert error.code == 413

    def test_finalize_size_mismatch_rejected(self, env):
        _post(env, self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0))

        error = _post_error(
            env,
            self._chunk_form(
                env,
                "chunk2",
                b"",
                10,
                upload_finalize="true",
                upload_size="100",
            ),
        )

        assert error.code == 409
        assert env.added == []

    def test_unknown_upload_rejected(self, env):
        form = self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0)
        form["upload_finalize"] = "true"

        error = _post_error(env, form)

        assert error.code == 404

    def test_failed_add_discards_staged_upload(self, env):
        payload = b"G1 X0 Y0\n" * 10
        _post(env, self._chunk_form(env, "chunk1", payload, 0))
        upload_dir = env.tmp_path / "chunked" / self.upload_id
        assert upload_dir.exists()

        env.file_manager.add_file.side_effect = OSError("disk full")

        error = _post_error(
            env,
            self._chunk_form(
                env,
                "chunk2",
                b"",
                len(payload),
                upload_finalize="true",
                upload_size=str(len(payload)),
            ),
        )

        assert error.code == 500
        assert env.added == []
        assert not upload_dir.exists()

    def test_chunked_upload_disabled(self, env):
        env.settings.getBoolean.return_value = False

        error = _post_error(env, self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0))

        assert error.code == 400

    def test_chunked_gz_upload_is_decompressed_on_finalize(self, env):
        compressed = env.tmp_path / "model.gcode.gz"
        with gzip.open(compressed, "wb") as f:
            f.write(b"G1 X0 Y0\n" * 10)
        content = compressed.read_bytes()

        _post(
            env,
            self._chunk_form(env, "chunk1", content, 0, filename="model.gcode.gz"),
        )

        status, body = _post(
            env,
            self._chunk_form(
                env,
                "chunk2",
                b"",
                len(content),
                filename="model.gcode.gz",
                upload_finalize="true",
                upload_size=str(len(content)),
            ),
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert env.added[0].filename == "model.gcode"
        assert env.added[0].content == b"G1 X0 Y0\n" * 10

    def test_decompression_failure_discards_staged_upload(self, env):
        compressed = env.tmp_path / "model.gcode.gz"
        with gzip.open(compressed, "wb") as f:
            f.write(b"G1 X0 Y0\n" * 100)
        content = compressed.read_bytes()[:-8]

        _post(
            env,
            self._chunk_form(env, "chunk1", content, 0, filename="model.gcode.gz"),
        )
        upload_dir = env.tmp_path / "chunked" / self.upload_id
        assert upload_dir.exists()

        error = _post_error(
            env,
            self._chunk_form(
                env,
                "chunk2",
                b"",
                len(content),
                filename="model.gcode.gz",
                upload_finalize="true",
                upload_size=str(len(content)),
            ),
        )

        assert error.code == 400
        assert env.added == []
        assert not upload_dir.exists()
        assert _decompress_temp_files(env) == []

    def test_last_chunk_with_finalize_is_stored(self, env):
        first = b"G1 X0 Y0\n" * 3
        last = b"G1 X1 Y1\n" * 2

        assert _post(env, self._chunk_form(env, "chunk1", first, 0))[0] == 202
        assert env.added == []

        status, body = _post(
            env,
            self._chunk_form(
                env,
                "chunk2",
                last,
                len(first),
                upload_finalize="true",
                upload_size=str(len(first) + len(last)),
            ),
            api_version="2.0.0",
        )

        assert status == 201
        assert body["file"]["name"] == "model.gcode"
        assert env.added[0].content == first + last
        assert not (env.tmp_path / "chunked" / self.upload_id).exists()

    def test_index_only_chunks_are_assembled(self, env):
        payload = b"G1 X0 Y0\n" * 4
        chunks = [payload[i : i + 9] for i in range(0, len(payload), 9)]

        for index, chunk in enumerate(chunks):
            form = self._index_chunk_form(env, f"chunk{index}", chunk, index)
            if index == len(chunks) - 1:
                form["upload_finalize"] = "true"
            status, _ = _post(
                env, form, api_version="2.0.0" if form.get("upload_finalize") else None
            )
            assert status == (201 if form.get("upload_finalize") else 202)
            if index < len(chunks) - 1:
                assert env.added == []

        assert env.added[0].content == payload
        assert not (env.tmp_path / "chunked" / self.upload_id).exists()

    def test_duplicate_chunk_index_rejected(self, env):
        _post(env, self._index_chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0))

        error = _post_error(env, self._index_chunk_form(env, "chunk2", b"G1 X0 Y0\n", 0))

        assert error.code == 409
        assert "expected 1" in error.description

    def test_out_of_order_chunk_index_rejected(self, env):
        error = _post_error(env, self._index_chunk_form(env, "chunk1", b"G1 X0 Y0\n", 2))

        assert error.code == 409
        assert "expected 0" in error.description

    def test_finalize_of_unknown_upload_with_chunk_rejected(self, env):
        form = self._index_chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0)
        form["upload_finalize"] = "true"

        error = _post_error(env, form)

        assert error.code == 404
        assert env.added == []

    def test_chunked_upload_requires_upload_permission(self, env, monkeypatch):
        from flask import g

        import octoprint.server

        identity = mock.Mock()
        identity.can.return_value = False
        monkeypatch.setattr(octoprint.server, "disable_login", True)

        with env.app.test_request_context(
            "/api/files/local",
            method="POST",
            data=self._chunk_form(env, "chunk1", b"G1 X0 Y0\n", 0),
        ):
            g.identity = identity
            with pytest.raises(HTTPException) as exc:
                files.uploadGcodeFile("local")

        assert exc.value.code == 403
        assert env.added == []


class TestUploadLowDiskSpace:
    def _set_free(self, env, monkeypatch, free):
        diskspace.reset_monitor()
        monkeypatch.setattr(
            diskspace.shutil,
            "disk_usage",
            lambda path: SimpleNamespace(total=10000, used=10000 - free, free=free),
        )

    def _set_critical(self, env, free=1):
        env.diskspace_warning = free + 1
        env.diskspace_critical = free
        env.diskspace_hysteresis = 0

    def test_upload_refused_when_disk_is_critically_low(self, env, monkeypatch):
        manager = RecordingEventManager()
        monkeypatch.setattr(octoprint.events, "_instance", manager)
        self._set_critical(env)
        self._set_free(env, monkeypatch, 1)
        path = _upload_file(env.tmp_path, "model.gcode", b"G1 X0 Y0\n")

        error = _post_error(env, {"file.name": "model.gcode", "file.path": path})

        assert error.code == 507
        assert "Not enough free disk space to upload files" in error.description
        assert "Free up disk space and try again" in error.description
        assert str(env.tmp_path) not in error.description
        env.file_manager.add_file.assert_not_called()
        payloads = manager.payloads(Events.DISK_SPACE_LOW)
        assert len(payloads) == 1
        assert payloads[0]["level"] == "critical"
        assert payloads[0]["areas"] == ["configuration", "uploads"]

    def test_upload_add_file_no_space_error_returns_507(self, env, monkeypatch):
        self._set_free(env, monkeypatch, 5000)
        env.file_manager.add_file.side_effect = OSError(
            errno.ENOSPC, "No space left on device"
        )
        path = _upload_file(env.tmp_path, "model.gcode", b"G1 X0 Y0\n")

        error = _post_error(env, {"file.name": "model.gcode", "file.path": path})

        assert error.code == 507
        assert "Not enough free disk space to upload files" in error.description
        assert "Free up disk space" in error.description
        assert env.added == []

    def test_chunk_add_no_space_error_returns_507(self, env, monkeypatch):
        self._set_free(env, monkeypatch, 5000)

        def fail(self, *args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(files.ChunkedUploadStore, "add_chunk", fail)
        path = _upload_file(env.tmp_path, "chunk1", b"G1 X0 Y0\n")
        form = {
            "file.name": "model.gcode",
            "file.path": path,
            "upload_id": "0123456789abcdef",
            "chunk_offset": "0",
            "chunk_size": "9",
        }

        error = _post_error(env, form)

        assert error.code == 507
        assert "Not enough free disk space to upload files" in error.description

    def test_folder_creation_no_space_error_returns_507(self, env, monkeypatch):
        self._set_free(env, monkeypatch, 5000)
        env.file_manager.registered_storages = ["local"]
        env.file_manager.capabilities.return_value.add_folder = True
        env.file_manager.sanitize_path.side_effect = lambda target, path: path or "folder"
        env.file_manager.add_folder.side_effect = OSError(
            errno.ENOSPC, "No space left on device"
        )
        monkeypatch.setattr(
            octoprint.filemanager, "valid_file_type", lambda *a, **kw: False
        )

        error = _post_error(env, {"foldername": "folder"})

        assert error.code == 507
        assert "Not enough free disk space to upload files" in error.description
        env.file_manager.add_folder.assert_called_once()

    def test_decompression_no_space_error_returns_507(self, env, monkeypatch):
        self._set_free(env, monkeypatch, 5000)
        source = env.tmp_path / "model.gcode.gz"
        with gzip.open(source, "wb") as f:
            f.write(b"G1 X0 Y0\n")

        def fail(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr("octoprint.server.upload._copy_capped", fail)

        error = _post_error(
            env, {"file.name": "model.gcode.gz", "file.path": str(source)}
        )

        assert error.code == 507
        assert "Not enough free disk space to upload files" in error.description
        assert "Free up disk space" in error.description
        assert env.added == []
