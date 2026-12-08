"""Every vendored front-end library must be recorded in the manifest."""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "tools" / "security" / "vendored.json"
VENDORED_DIRECTORIES = (
    REPO_ROOT / "src" / "octoprint" / "static" / "js" / "lib",
    REPO_ROOT / "src" / "octoprint" / "static" / "vendor",
)
REQUIRED_FIELDS = ("path", "version", "upstream", "license")


def _load_manifest():
    with MANIFEST.open(encoding="utf-8") as handle:
        entries = json.load(handle)
    assert isinstance(entries, list), "vendored.json must contain a list of entries"
    return entries


def _vendored_paths():
    paths = set()
    for directory in VENDORED_DIRECTORIES:
        assert directory.is_dir(), f"missing vendored directory: {directory}"
        for child in directory.iterdir():
            paths.add(child.relative_to(REPO_ROOT).as_posix())
    return paths


def test_manifest_lists_every_vendored_entry():
    recorded = {entry["path"] for entry in _load_manifest()}
    unrecorded = _vendored_paths() - recorded
    assert not unrecorded, (
        "vendored entries missing from tools/security/vendored.json: "
        + ", ".join(sorted(unrecorded))
    )


def test_every_manifest_path_exists():
    missing = [
        entry["path"]
        for entry in _load_manifest()
        if not (REPO_ROOT / entry["path"]).exists()
    ]
    assert not missing, "manifest paths that do not exist on disk: " + ", ".join(
        sorted(missing)
    )


def test_manifest_paths_are_vendored_entries():
    stray = {entry["path"] for entry in _load_manifest()} - _vendored_paths()
    assert not stray, (
        "manifest paths that are not top-level vendored entries: "
        + ", ".join(sorted(stray))
    )


def test_manifest_entries_are_unique_and_sorted():
    paths = [entry["path"] for entry in _load_manifest()]
    assert len(paths) == len(set(paths)), "duplicate paths in vendored.json"
    assert paths == sorted(paths), "vendored.json entries must be sorted by path"


def test_manifest_entries_have_required_fields():
    for entry in _load_manifest():
        missing = [field for field in REQUIRED_FIELDS if not entry.get(field)]
        assert not missing, f"{entry.get('path', '<unknown>')}: missing {missing}"
