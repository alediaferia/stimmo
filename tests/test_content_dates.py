"""Sitemap ``<lastmod>`` for the zones index follows its sources' real changes.

Regression: the zones index was edited on 2026-09-29 (the OMI explainer) while its hand-bumped
date constant stayed at 2026-09-23, so the live sitemap kept the old date. The date is now the
latest recorded change date of the template and the bundled OMI quotations
(``web/content_dates.py``), and this file is what stops a source from changing without it.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stimmo.data import omi
from stimmo.web import app as app_module
from stimmo.web import content_dates
from stimmo.web.app import _semester_start_date, _sitemap_xml, app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app, follow_redirects=False)


@pytest.fixture()
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway copy of the package's sources and ledger, so tests can edit them."""
    root = tmp_path / "stimmo"
    for rels in content_dates.PAGE_SOURCES.values():
        for rel in rels:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(content_dates._PACKAGE_ROOT / rel, root / rel)
    ledger = tmp_path / "content_dates.json"
    shutil.copy(content_dates.LEDGER_PATH, ledger)
    monkeypatch.setattr(content_dates, "_PACKAGE_ROOT", root)
    monkeypatch.setattr(content_dates, "LEDGER_PATH", ledger)
    content_dates._ledger.cache_clear()
    yield root
    content_dates._ledger.cache_clear()
    _sitemap_xml.cache_clear()


def _zones_lastmod(client: TestClient, lang: str = "it") -> str:
    body = client.get("/sitemap.xml").text
    m = re.search(rf"<loc>https://stimmo\.it/{lang}/zones</loc>\s*<lastmod>([^<]+)</lastmod>", body)
    assert m, "no <lastmod> for the zones index"
    return m.group(1)


class TestTheLedgerIsCurrent:
    def test_every_source_matches_its_recorded_hash(self):
        """Fails when a source changed without its date: run scripts/stamp_content_dates.py."""
        assert content_dates.stale_sources() == [], (
            "content changed without a new <lastmod> date; run "
            "`uv run python scripts/stamp_content_dates.py` in the same change"
        )

    def test_every_source_exists_and_has_a_valid_date(self):
        ledger = content_dates.read_ledger()
        for page, rels in content_dates.PAGE_SOURCES.items():
            for rel in rels:
                assert (content_dates._PACKAGE_ROOT / rel).is_file(), rel
                date.fromisoformat(ledger[rel]["date"])
            assert content_dates.page_lastmod(page) is not None

    def test_nothing_in_the_ledger_is_orphaned(self):
        known = {rel for rels in content_dates.PAGE_SOURCES.values() for rel in rels}
        assert set(content_dates.read_ledger()) == known

    def test_the_ledger_is_not_in_the_future(self):
        assert max(date.fromisoformat(v["date"]) for v in content_dates.read_ledger().values()) <= (
            date.today()
        )

    def test_the_stale_explainer_edit_is_covered(self):
        """The regression itself: the date can no longer predate the 2026-09-29 explainer."""
        assert content_dates.page_lastmod("zones_index") >= date(2026, 9, 29)


class TestTheSitemapFollowsThem:
    def test_both_languages_carry_the_recorded_date(self, client: TestClient):
        recorded = content_dates.page_lastmod("zones_index").isoformat()
        assert _zones_lastmod(client, "it") == recorded
        assert _zones_lastmod(client, "en") == recorded
        assert recorded != "2026-09-23"

    def test_editing_the_template_is_caught_then_stamping_moves_the_date(
        self, client: TestClient, sandbox: Path
    ):
        before = date.fromisoformat(_zones_lastmod(client))
        template = sandbox / "web/templates/zones_index.html"
        template.write_text(template.read_text() + "\n<!-- new copy -->\n", encoding="utf-8")

        assert content_dates.stale_sources() == ["web/templates/zones_index.html"]

        later = date(2099, 1, 2)
        assert content_dates.stamp(later) == ["web/templates/zones_index.html"]
        _sitemap_xml.cache_clear()
        assert content_dates.stale_sources() == []
        assert _zones_lastmod(client) == later.isoformat() != before.isoformat()

    def test_a_refresh_of_the_omi_quotations_moves_it_too(self, client: TestClient, sandbox: Path):
        csv = sandbox / "data/assets/milano_omi_valori.csv"
        csv.write_text(csv.read_text() + "\n", encoding="utf-8")
        assert content_dates.stale_sources() == ["data/assets/milano_omi_valori.csv"]

        content_dates.stamp(date(2099, 3, 4))
        _sitemap_xml.cache_clear()
        assert _zones_lastmod(client) == "2099-03-04"

    def test_stamping_only_touches_what_changed(self, sandbox: Path):
        untouched = content_dates.read_ledger()["web/templates/zones_index.html"]
        csv = sandbox / "data/assets/milano_omi_valori.csv"
        csv.write_text(csv.read_text() + "\n", encoding="utf-8")
        content_dates.stamp(date(2099, 3, 4))
        assert content_dates.read_ledger()["web/templates/zones_index.html"] == untouched

    def test_a_missing_record_falls_back_to_the_semester_start_not_a_made_up_date(
        self, client: TestClient, sandbox: Path
    ):
        content_dates.LEDGER_PATH.write_text(json.dumps({}), encoding="utf-8")
        content_dates._ledger.cache_clear()
        _sitemap_xml.cache_clear()
        assert content_dates.page_lastmod("zones_index") is None
        assert _zones_lastmod(client) == _semester_start_date(omi.semester()).isoformat()

    def test_the_date_does_not_follow_the_app_version(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ):
        before = _zones_lastmod(client)
        monkeypatch.setitem(app_module.templates.env.globals, "app_version", "v99.99.99")
        _sitemap_xml.cache_clear()
        assert _zones_lastmod(client) == before


class TestTheHubs:
    def test_a_title_change_in_hub_meta_moves_every_hub(self, sandbox: Path):
        module = sandbox / "web/hub_meta.py"
        module.write_text(module.read_text() + "\n# a new rung\n", encoding="utf-8")
        assert content_dates.stale_sources() == ["web/hub_meta.py"]
        content_dates.stamp(date(2099, 5, 6))
        assert content_dates.page_lastmod("neighborhood_detail") == date(2099, 5, 6)
        # The zones index does not read hub_meta.py: its date is unchanged.
        assert content_dates.page_lastmod("zones_index") != date(2099, 5, 6)

    def test_an_omi_refresh_moves_the_hubs_and_the_zones_index_together(self, sandbox: Path):
        csv = sandbox / "data/assets/milano_omi_valori.csv"
        csv.write_text(csv.read_text() + "\n", encoding="utf-8")
        assert content_dates.stale_sources() == ["data/assets/milano_omi_valori.csv"]
        content_dates.stamp(date(2099, 5, 6))
        assert content_dates.page_lastmod("neighborhood_detail") == date(2099, 5, 6)
        assert content_dates.page_lastmod("zones_index") == date(2099, 5, 6)


class TestTheSitemapWithPublishedContent:
    """The sitemap as production builds it: every hub but chiaravalle has both blurbs (with an
    older `updated`), and both guides exist. The content itself is synthetic."""

    @pytest.fixture()
    def published(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from stimmo.data import guides
        from stimmo.data import neighborhoods as nb
        from stimmo.web import costs_view

        monkeypatch.setenv("STIMMO_CONTENT_DIR", str(tmp_path))
        blurbs = {
            n.slug_en: {"blurb_it": "Testo.", "blurb_en": "Text.", "updated": "2026-09-06"}
            for n in nb.list_neighborhoods()
            if n.slug_en != "chiaravalle"
        }
        (tmp_path / "neighborhoods.json").write_text(json.dumps(blurbs), encoding="utf-8")
        (tmp_path / "guides").mkdir()
        for slug in (guides.PILLAR_SLUG, costs_view.COSTS_GUIDE_SLUG):
            (tmp_path / "guides" / f"{slug}.md").write_text(
                '---\ntitle: "Titolo"\ndescription: "'
                + "Una descrizione di prova abbastanza lunga da superare il minimo."
                + '"\nupdated: 2026-10-01\n---\nTesto.\n',
                encoding="utf-8",
            )

        def reset():
            guides.clear_cache()
            nb._neighborhoods_with_content.cache_clear()
            _sitemap_xml.cache_clear()

        reset()
        yield nb, guides, costs_view
        reset()

    def test_every_hub_carries_the_stamp_date_and_the_set_is_as_before(
        self, client: TestClient, published
    ):
        nb, guides, costs_view = published
        body = client.get("/sitemap.xml").text
        stamp = content_dates.page_lastmod("neighborhood_detail")
        assert stamp is not None
        hubs = [n for n in nb.list_neighborhoods() if n.slug_en != "chiaravalle"]
        assert len(hubs) == 26
        for n in hubs:
            for loc in (
                f"https://stimmo.it/it/milano/{n.slug_it}-prezzi-al-mq",
                f"https://stimmo.it/en/milan/{n.slug_en}-property-prices",
            ):
                m = re.search(rf"<loc>{re.escape(loc)}</loc>\s*<lastmod>([^<]+)</lastmod>", body)
                assert m, loc
                assert m.group(1) == stamp.isoformat(), loc
        assert "chiaravalle" not in body
        for slug in (guides.PILLAR_SLUG, costs_view.COSTS_GUIDE_SLUG):
            assert f"<loc>https://stimmo.it/it/guide/{slug}</loc>" in body
        assert date.fromisoformat(_zones_lastmod(client, "it")) >= date(2026, 9, 30)
