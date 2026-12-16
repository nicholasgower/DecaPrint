import errno
import gzip
import lzma
import os
import time
import zipfile

import pytest

from octoprint.server.upload import (
    ChunkedUploadStore,
    UploadProcessingError,
    compressed_upload_extensions,
    decompress_upload,
    decompressed_upload_name,
    is_compressed_upload,
)


def _gz(path, payload):
    with gzip.open(path, "wb") as f:
        f.write(payload)


def _xz(path, payload):
    with lzma.open(path, "wb") as f:
        f.write(payload)


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, payload in members:
            zf.writestr(name, payload)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _decompress_temp_files(path):
    return [
        entry.name
        for entry in path.iterdir()
        if entry.name.startswith("octoprint-decompress-")
    ]


class TestCompressedUploadExtensions:
    def test_offers_the_supported_compressed_gcode_names(self):
        extensions = compressed_upload_extensions()

        for extension in (
            ".gcode.gz",
            ".gco.gz",
            ".g.gz",
            ".gcode.xz",
            ".gco.xz",
            ".g.xz",
            ".gcode.zip",
            ".zip",
        ):
            assert extension in extensions

    def test_does_not_offer_compressed_non_gcode_names(self):
        extensions = compressed_upload_extensions()

        assert ".stl.gz" not in extensions
        assert ".stl.zip" not in extensions


class TestCompressedUploadNames:
    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            ("model.gcode.gz", "model.gcode"),
            ("model.gco.xz", "model.gco"),
            ("MODEL.GCODE.GZ", "MODEL.GCODE"),
            ("model.g.gz", "model.g"),
            ("model.zip", "model.gcode"),
            ("model.gcode.zip", "model.gcode"),
            ("model.gco.zip", "model.gco"),
            (r"C:\folder\model.gcode.gz", "model.gcode"),
            ("folder/model.gcode.gz", "model.gcode"),
            ("model.gcode", "model.gcode"),
            ("model.stl.gz", None),
            ("model.gcode.zst", "model.gcode.zst"),
            (".gz", None),
        ],
    )
    def test_decompressed_upload_name(self, filename, expected):
        assert decompressed_upload_name(filename) == expected

    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            ("model.gcode.gz", True),
            ("model.xz", True),
            ("model.zip", True),
            ("model.gcode", False),
            ("model.stl", False),
        ],
    )
    def test_is_compressed_upload(self, filename, expected):
        assert is_compressed_upload(filename) is expected


class TestDecompression:
    def test_decompress_gz(self, tmp_path):
        source = tmp_path / "model.gcode.gz"
        payload = b"G1 X0 Y0\n" * 1024
        _gz(source, payload)

        prepared = decompress_upload(
            str(source), "model.gcode.gz", str(tmp_path), 1024 * 1024
        )
        try:
            assert prepared.name == "model.gcode"
            assert _read(prepared.path) == payload
        finally:
            prepared.cleanup()

        assert not os.path.exists(prepared.path)

    def test_decompress_xz(self, tmp_path):
        source = tmp_path / "model.gcode.xz"
        payload = b"G1 X0 Y0\n" * 1024
        _xz(source, payload)

        prepared = decompress_upload(
            str(source), "model.gcode.xz", str(tmp_path), 1024 * 1024
        )
        try:
            assert prepared.name == "model.gcode"
            assert _read(prepared.path) == payload
        finally:
            prepared.cleanup()

    def test_decompress_zip_single_gcode(self, tmp_path):
        source = tmp_path / "model.zip"
        payload = b"G1 X0 Y0\n" * 10
        _zip(source, [("nested/model.gcode", payload)])

        prepared = decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        try:
            assert prepared.name == "model.gcode"
            assert _read(prepared.path) == payload
        finally:
            prepared.cleanup()

    def test_decompress_zip_ignores_directory_entries(self, tmp_path):
        source = tmp_path / "model.zip"
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr("nested/", b"")
            zf.writestr("nested/model.gcode", b"G1 X0 Y0\n")

        prepared = decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        prepared.cleanup()

    def test_decompress_zip_multiple_entries_rejected(self, tmp_path):
        source = tmp_path / "model.zip"
        _zip(
            source,
            [
                ("model.gcode", b"G1 X0 Y0\n"),
                ("other.gcode", b"G1 X1 Y1\n"),
            ],
        )

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400

    def test_decompress_zip_without_gcode_rejected(self, tmp_path):
        source = tmp_path / "model.zip"
        _zip(source, [("readme.txt", b"nothing to see here")])

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400

    @pytest.mark.parametrize(
        "member",
        [
            "../evil.gcode",
            "nested/../../evil.gcode",
            "/etc/evil.gcode",
            "C:/temp/evil.gcode",
            "..\\evil.gcode",
        ],
    )
    def test_decompress_zip_slip_rejected(self, tmp_path, member):
        source = tmp_path / "model.zip"
        _zip(source, [(member, b"G1 X0 Y0\n")])

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400

    def test_decompress_zip_symlink_rejected(self, tmp_path):
        source = tmp_path / "model.zip"
        info = zipfile.ZipInfo("model.gcode")
        info.external_attr = (0o120777 << 16) | 0o777
        with zipfile.ZipFile(source, "w") as zf:
            zf.writestr(info, b"G1 X0 Y0\n")

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400

    def test_decompress_gz_size_cap(self, tmp_path):
        source = tmp_path / "model.gcode.gz"
        _gz(source, b"0" * (1024 * 1024))

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.gcode.gz", str(tmp_path), 1024)
        assert exc.value.status_code == 413

    def test_decompress_zip_size_cap(self, tmp_path):
        source = tmp_path / "model.zip"
        _zip(source, [("model.gcode", b"0" * (1024 * 1024))])

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.zip", str(tmp_path), 1024)
        assert exc.value.status_code == 413

    def test_decompress_disabled(self, tmp_path):
        source = tmp_path / "model.gcode.gz"
        _gz(source, b"G1 X0 Y0\n")

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.gcode.gz", str(tmp_path), 0)
        assert exc.value.status_code == 400

    def test_decompress_corrupt_gz_rejected(self, tmp_path):
        source = tmp_path / "model.gcode.gz"
        source.write_bytes(b"this is not gzip data")

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.gcode.gz", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400

    def test_decompress_invalid_name_rejected(self, tmp_path):
        source = tmp_path / "model.stl.gz"
        _gz(source, b"solid model\n")

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.stl.gz", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400

    @pytest.mark.parametrize("kind", ["gz", "xz"])
    def test_decompress_truncated_archive_rejected(self, tmp_path, kind):
        source = tmp_path / f"model.gcode.{kind}"
        payload = b"G1 X0 Y0\n" * 1024
        if kind == "gz":
            _gz(source, payload)
        else:
            _xz(source, payload)

        data = source.read_bytes()
        source.write_bytes(data[: len(data) // 2])

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(
                str(source), f"model.gcode.{kind}", str(tmp_path), 1024 * 1024
            )
        assert exc.value.status_code == 400
        assert _decompress_temp_files(tmp_path) == []

    def test_decompress_wrong_magic_xz_rejected(self, tmp_path):
        source = tmp_path / "model.gcode.xz"
        source.write_bytes(b"this is not xz data")

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.gcode.xz", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400
        assert _decompress_temp_files(tmp_path) == []

    def test_decompress_truncated_zip_rejected(self, tmp_path):
        source = tmp_path / "model.zip"
        _zip(source, [("model.gcode", b"G1 X0 Y0\n" * 1024)])
        data = source.read_bytes()
        source.write_bytes(data[: len(data) // 2])

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.zip", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 400
        assert _decompress_temp_files(tmp_path) == []

    def test_decompress_bomb_leaves_no_partial(self, tmp_path):
        source = tmp_path / "model.gcode.gz"
        _gz(source, b"0" * (1024 * 1024))

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.gcode.gz", str(tmp_path), 1024)
        assert exc.value.status_code == 413
        assert _decompress_temp_files(tmp_path) == []

    def test_decompress_no_space_reports_507(self, tmp_path, monkeypatch):
        source = tmp_path / "model.gcode.gz"
        _gz(source, b"G1 X0 Y0\n")

        def fail(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr("octoprint.server.upload._copy_capped", fail)

        with pytest.raises(UploadProcessingError) as exc:
            decompress_upload(str(source), "model.gcode.gz", str(tmp_path), 1024 * 1024)
        assert exc.value.status_code == 507
        assert "Not enough free disk space to upload files" in str(exc.value)
        assert "Free up disk space" in str(exc.value)
        assert _decompress_temp_files(tmp_path) == []


class TestChunkedUploadStore:
    upload_id = "upload-01234567"

    def _store(self, tmp_path, **kwargs):
        return ChunkedUploadStore(str(tmp_path), **kwargs)

    def _chunk(self, tmp_path, name, payload):
        path = tmp_path / name
        path.write_bytes(payload)
        return str(path)

    def test_assembly_and_finalize(self, tmp_path):
        store = self._store(tmp_path)
        first = b"G1 X0 Y0\n" * 10
        second = b"G1 X1 Y1\n" * 10

        state = store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", first),
            user="alice",
            target="local",
            filename="model.gcode",
        )
        assert state.offset == len(first)
        assert state.upload_size is None

        state = store.add_chunk(
            self.upload_id,
            len(first),
            self._chunk(tmp_path, "chunk2", second),
            user="alice",
            target="local",
            filename="model.gcode",
            upload_size=len(first) + len(second),
        )
        assert state.offset == len(first) + len(second)
        assert state.upload_size == len(first) + len(second)

        result = store.finalize(
            self.upload_id,
            user="alice",
            expected_size=len(first) + len(second),
        )
        assert result.size == len(first) + len(second)
        assert result.filename == "model.gcode"
        assert _read(result.path) == first + second

        store.discard(self.upload_id)
        assert not (tmp_path / "chunked" / self.upload_id).exists()

    def test_duplicate_chunk_rejected(self, tmp_path):
        store = self._store(tmp_path)
        payload = b"G1 X0 Y0\n"
        store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", payload),
            user="alice",
            filename="model.gcode",
        )

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                0,
                self._chunk(tmp_path, "chunk2", payload),
                user="alice",
                filename="model.gcode",
            )
        assert exc.value.status_code == 409
        assert "expected 9" in str(exc.value)

    def test_out_of_order_chunk_rejected(self, tmp_path):
        store = self._store(tmp_path)

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                100,
                self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
                user="alice",
                filename="model.gcode",
            )
        assert exc.value.status_code == 409

    def test_chunk_size_mismatch_rejected(self, tmp_path):
        store = self._store(tmp_path)

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                0,
                self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
                user="alice",
                filename="model.gcode",
                chunk_size=1,
            )
        assert exc.value.status_code == 400

    def test_declared_size_overrun_rejected(self, tmp_path):
        store = self._store(tmp_path)

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                0,
                self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
                user="alice",
                filename="model.gcode",
                upload_size=5,
            )
        assert exc.value.status_code == 413

    def test_max_size_overrun_rejected(self, tmp_path):
        store = self._store(tmp_path, max_size=5)

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                0,
                self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
                user="alice",
                filename="model.gcode",
            )
        assert exc.value.status_code == 413

    def test_finalize_size_mismatch_rejected(self, tmp_path):
        store = self._store(tmp_path)
        store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
            user="alice",
            filename="model.gcode",
            upload_size=100,
        )

        with pytest.raises(UploadProcessingError) as exc:
            store.finalize(self.upload_id, user="alice")
        assert exc.value.status_code == 409

        with pytest.raises(UploadProcessingError) as exc:
            store.finalize(self.upload_id, user="alice", expected_size=100)
        assert exc.value.status_code == 409

    def test_user_mismatch_rejected(self, tmp_path):
        store = self._store(tmp_path)
        store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
            user="alice",
            filename="model.gcode",
        )

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                10,
                self._chunk(tmp_path, "chunk2", b"G1 X0 Y0\n"),
                user="bob",
                filename="model.gcode",
            )
        assert exc.value.status_code == 403

    def test_metadata_mismatch_rejected(self, tmp_path):
        store = self._store(tmp_path)
        store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
            user="alice",
            target="local",
            filename="model.gcode",
        )

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                10,
                self._chunk(tmp_path, "chunk2", b"G1 X0 Y0\n"),
                user="alice",
                target="printer",
                filename="model.gcode",
            )
        assert exc.value.status_code == 409

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                10,
                self._chunk(tmp_path, "chunk3", b"G1 X0 Y0\n"),
                user="alice",
                target="local",
                filename="other.gcode",
            )
        assert exc.value.status_code == 409

    def test_unknown_upload_rejected(self, tmp_path):
        store = self._store(tmp_path)

        with pytest.raises(UploadProcessingError) as exc:
            store.finalize(self.upload_id, user="alice")
        assert exc.value.status_code == 404

    @pytest.mark.parametrize("upload_id", ["short", "../evil-upload", "x" * 65, ""])
    def test_invalid_upload_id_rejected(self, tmp_path, upload_id):
        store = self._store(tmp_path)

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                upload_id,
                0,
                self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
                user="alice",
                filename="model.gcode",
            )
        assert exc.value.status_code == 400

    def test_cleanup_removes_expired_uploads(self, tmp_path):
        store = self._store(tmp_path, ttl=60)
        store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
            user="alice",
            filename="model.gcode",
        )

        store.cleanup()
        assert (tmp_path / "chunked" / self.upload_id).exists()

        store.cleanup(now=time.time() + 120)
        assert not (tmp_path / "chunked" / self.upload_id).exists()

    def test_corrupt_metadata_rejected(self, tmp_path):
        store = self._store(tmp_path)
        upload_dir = tmp_path / "chunked" / self.upload_id
        upload_dir.mkdir(parents=True)
        (upload_dir / "meta.json").write_text("not json")

        with pytest.raises(UploadProcessingError) as exc:
            store.add_chunk(
                self.upload_id,
                0,
                self._chunk(tmp_path, "chunk1", b"G1 X0 Y0\n"),
                user="alice",
                filename="model.gcode",
            )
        assert exc.value.status_code == 409

    def test_streams_large_chunks(self, tmp_path):
        store = self._store(tmp_path)
        payload = b"0" * (1024 * 1024)

        store.add_chunk(
            self.upload_id,
            0,
            self._chunk(tmp_path, "chunk1", payload),
            user="alice",
            filename="model.gcode",
        )
        result = store.finalize(self.upload_id, user="alice")

        assert os.path.getsize(result.path) == len(payload)
