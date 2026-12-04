"""Vendored static assets must match the upstream release they claim to be.

The manifest (tests/data/vendor_checksums.json) pins the SHA-256 of every file under
static/vendor/, per library. A modified, swapped or added vendored file fails here, so a
tampered or half-upgraded library cannot ship unnoticed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

VENDOR_DIR = Path(__file__).resolve().parents[1] / "src" / "stimmo" / "web" / "static" / "vendor"
MANIFEST = json.loads((Path(__file__).parent / "data" / "vendor_checksums.json").read_text())
LIBRARIES = {name: spec for name, spec in MANIFEST.items() if not name.startswith("_")}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("library", "relpath", "expected"),
    [
        (lib, rel, digest)
        for lib, spec in LIBRARIES.items()
        for rel, digest in spec["files"].items()
    ],
)
def test_vendored_file_matches_pinned_checksum(library: str, relpath: str, expected: str) -> None:
    path = VENDOR_DIR / library / relpath
    assert path.is_file(), f"{library}/{relpath} is pinned but missing"
    version = LIBRARIES[library]["version"]
    assert _sha256(path) == expected, f"{library}/{relpath} differs from {library} {version}"


def test_every_vendored_file_is_pinned() -> None:
    on_disk = {
        f"{p.relative_to(VENDOR_DIR).parts[0]}/{Path(*p.relative_to(VENDOR_DIR).parts[1:])}"
        for p in VENDOR_DIR.rglob("*")
        if p.is_file()
    }
    pinned = {f"{lib}/{rel}" for lib, spec in LIBRARIES.items() for rel in spec["files"]}
    unpinned, missing = sorted(on_disk - pinned), sorted(pinned - on_disk)
    assert on_disk == pinned, f"unpinned: {unpinned}; missing: {missing}"
