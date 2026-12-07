import gzip
import lzma
import os
import zipfile

import pytest

from octoprint.server.upload import (
    UploadProcessingError,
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
