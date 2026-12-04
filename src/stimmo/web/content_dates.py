"""Content dates for sitemap ``<lastmod>``: a page's date moves when its sources really change.

The pre-existing way (a hand-bumped constant per page family) went stale silently: the zones
index was edited on 2026-09-29 and its constant was never touched, so the sitemap kept saying
2026-09-23. Here each page declares the files whose bytes determine what it says
(``PAGE_SOURCES``), ``content_dates.json`` records the sha256 and the date of each, and a test
(``tests/test_content_dates.py``) fails whenever a source's current hash is not the recorded
one. ``scripts/stamp_content_dates.py`` is the one step that re-records them, so a content edit
cannot reach a release without its date moving, and the date is never build, deploy or file
mtime (the image's COPY stamps those, and git does not preserve them).

This is a file-level proxy: it sees the template and the data file, not a view-function change
that alters the rendered text. Add the module to the page's sources if one ever does.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from functools import cache
from pathlib import Path

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent  # src/stimmo
LEDGER_PATH = Path(__file__).resolve().parent / "content_dates.json"

# page key -> source paths relative to src/stimmo. Only pages whose <lastmod> is derived here.
PAGE_SOURCES: dict[str, tuple[str, ...]] = {
    # The template, plus the OMI quotations its price bands are read from: a refresh of the
    # bundled OMI data changes what the page says even when the template does not.
    "zones_index": (
        "web/templates/zones_index.html",
        "data/assets/milano_omi_valori.csv",
    ),
    # Every neighbourhood hub: the template, the module that builds its title and description
    # (the band is in the title now) and the OMI quotations the band is read from. A blurb edit
    # is dated per hub by the content file's own `updated`, not here.
    "neighborhood_detail": (
        "web/templates/neighborhood_detail.html",
        "web/hub_meta.py",
        "data/assets/milano_omi_valori.csv",
    ),
}


def source_hash(rel: str) -> str:
    return hashlib.sha256((_PACKAGE_ROOT / rel).read_bytes()).hexdigest()


def read_ledger() -> dict[str, dict[str, str]]:
    return json.loads(LEDGER_PATH.read_text(encoding="utf-8"))


@cache
def _ledger() -> dict[str, dict[str, str]]:
    return read_ledger()


def stale_sources() -> list[str]:
    """Sources whose current hash is not the recorded one (or that have no record)."""
    ledger = read_ledger()
    sources = dict.fromkeys(rel for rels in PAGE_SOURCES.values() for rel in rels)  # unique
    return [rel for rel in sources if ledger.get(rel, {}).get("sha256") != source_hash(rel)]


def page_lastmod(page: str) -> date | None:
    """Latest recorded change date over the page's sources; None if any has no record."""
    ledger = _ledger()
    try:
        return max(date.fromisoformat(ledger[rel]["date"]) for rel in PAGE_SOURCES[page])
    except (KeyError, ValueError):
        return None


def stamp(on: date, rels: list[str] | None = None) -> list[str]:
    """Record the current hash of the stale sources (or ``rels``) as changed on ``on``."""
    ledger = read_ledger()
    changed = []
    for rel in rels if rels is not None else stale_sources():
        ledger[rel] = {"sha256": source_hash(rel), "date": on.isoformat()}
        changed.append(rel)
    LEDGER_PATH.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _ledger.cache_clear()
    return changed
