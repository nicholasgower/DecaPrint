from __future__ import annotations

import pytest
import workloads

import octoprint.filemanager
from octoprint.filemanager.storage.local import LocalFileStorage

pytestmark = [pytest.mark.performance, pytest.mark.perf_smoke]


def test_list_storage_entries(benchmark, tmp_path, monkeypatch):
    monkeypatch.setattr(
        octoprint.filemanager,
        "valid_file_type",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(
        octoprint.filemanager,
        "get_file_type",
        lambda name: ["machinecode", "gcode"],
    )

    base = workloads.create_storage_tree(tmp_path / "storage")
    storage = LocalFileStorage(str(base), create=True)

    # Warm the metadata cache outside the measured section.
    storage.list_storage_entries(recursive=True, force_refresh=True)

    result = benchmark(
        storage.list_storage_entries,
        recursive=True,
        force_refresh=True,
    )
    assert len(result) == 20
