"""Neighbourhood hub `<title>`, meta description and social tags (web/hub_meta.py).

Expectations are derived from the catalog and the bundle, never hard-coded: the band comes from
`omi.zone_price_index()` through the same number formatter the page uses, the semester from
`fmt_semester(omi.semester())`, and the wording from the compiled catalog, so an OMI refresh or
a re-translation moves these tests with the page instead of breaking them.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stimmo.data import neighborhoods as nb
from stimmo.data import omi
from stimmo.i18n import LANG_TO_LOCALE, fmt_semester, use_locale
from stimmo.i18n import gettext as _
from stimmo.web import app as app_module
from stimmo.web import hub_meta
from stimmo.web.app import _fmt_num, _sitemap_xml, app

HUBS = nb.list_neighborhoods()
LANGS = ("it", "en")


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Every hub with both blurbs, as in production (the content itself is synthetic)."""
    monkeypatch.setenv("STIMMO_CONTENT_DIR", str(tmp_path))
    blurbs = {n.slug_en: {"blurb_it": "Testo.", "blurb_en": "Text."} for n in HUBS}
    (tmp_path / "neighborhoods.json").write_text(json.dumps(blurbs), encoding="utf-8")
    nb._neighborhoods_with_content.cache_clear()
    _sitemap_xml.cache_clear()
    yield TestClient(app, follow_redirects=False)
    nb._neighborhoods_with_content.cache_clear()
    _sitemap_xml.cache_clear()


def _url(n: nb.Neighborhood, lang: str) -> str:
    if lang == "it":
        return f"/it/milano/{n.slug_it}-prezzi-al-mq"
    return f"/en/milan/{n.slug_en}-property-prices"


def _band_strings(n: nb.Neighborhood, lang: str) -> tuple[str, str] | None:
    """lo/hi as the page formats them, derived from the bundle independently of app.py."""
    index = omi.zone_price_index()
    bands = [index[c] for c in n.zone_codes if c in index]
    if not bands:
        return None
    with use_locale(LANG_TO_LOCALE[lang]):
        return _fmt_num(min(b[0] for b in bands)), _fmt_num(max(b[1] for b in bands))


def _semester(lang: str) -> str:
    with use_locale(LANG_TO_LOCALE[lang]):
        return fmt_semester(omi.semester())


def _ladder(n: nb.Neighborhood, lang: str) -> list[str]:
    """The rungs, written out here from the catalog (rung 3 is not a catalog string)."""
    band = _band_strings(n, lang)
    sem = _semester(lang)
    with use_locale(LANG_TO_LOCALE[lang]):
        if band is None:
            p = {"name": n.name, "semester": sem}
            return [
                _("%(name)s, Milan: prices per m², no OMI band (%(semester)s)") % p,
                _("%(name)s: prices per m², no OMI band (%(semester)s)") % p,
            ]
        b = f"€{band[0]}–{band[1]}"
        p = {"name": n.name, "band": b, "semester": sem}
        return [
            _("%(name)s, Milan: prices per m² %(band)s (OMI %(semester)s)") % p,
            _("%(name)s: prices per m² %(band)s (OMI %(semester)s)") % p,
            f"{n.name}: {b}/m², OMI {sem}",
        ]


def _head(body: str) -> str:
    return re.search(r"<head>(.*?)</head>", body, re.S).group(1)


def _meta(head: str, attr: str, key: str) -> str:
    m = re.search(rf'<meta {attr}="{re.escape(key)}" content="([^"]*)"', head)
    assert m, f"no {key}"
    return html.unescape(m.group(1))


def _title(head: str) -> str:
    return html.unescape(re.search(r"<title>(.*?)</title>", head, re.S).group(1))


CASES = [(n, lang) for n in HUBS for lang in LANGS]
IDS = [f"{lang}-{n.slug_en}" for n, lang in CASES]


class TestTitle:
    @pytest.mark.parametrize(("n", "lang"), CASES, ids=IDS)
    def test_the_title_is_the_first_rung_that_fits(self, client, n, lang):
        r = client.get(_url(n, lang))
        assert r.status_code == 200
        title = _title(_head(r.text))
        rungs = _ladder(n, lang)
        fitting = [x for x in rungs if len(x) <= 60]
        assert title == (fitting[0] if fitting else rungs[-1])
        assert title == hub_meta.hub_title(n.name, hub_band_for(n, lang), _semester(lang), lang)
        assert len(title) <= 62  # only the longest rung-3 title may pass 60

    @pytest.mark.parametrize(("n", "lang"), CASES, ids=IDS)
    def test_what_the_title_must_and_must_not_contain(self, client, n, lang):
        title = _title(_head(client.get(_url(n, lang)).text))
        sem = _semester(lang)
        assert sem in title
        assert omi.semester() not in title  # never the raw "2025-2"
        # No year but the semester's own (formatted numbers carry separators, so 4 bare digits
        # are a year).
        assert re.findall(r"(?<![\d.,])\d{4}(?![\d.,])", title) == [sem.split()[-1]]
        assert "— stimmo" not in title and "stimmo" not in title.lower()
        assert n.name in title
        band = _band_strings(n, lang)
        if band:
            assert f"€{band[0]}–{band[1]}" in title  # en dash, no spaces
        else:
            assert "€" not in title

    def test_the_only_title_over_sixty_is_one_rung_three(self, client):
        long = [
            (n, lang)
            for n, lang in CASES
            if len(_title(_head(client.get(_url(n, lang)).text))) > 60
        ]
        for n, lang in long:
            assert all(len(r) > 60 for r in _ladder(n, lang)[:-1])

    def test_the_ladder_prefers_the_earlier_rung_and_falls_back_to_the_last(self):
        short = hub_meta.hub_title("Isola", "€1–2", "H2 2025", "en")
        assert short.startswith("Isola, Milan:")
        long_name = "N" * 40
        assert hub_meta.hub_title(long_name, "€1–2", "H2 2025", "en") == (
            f"{long_name}: €1–2/m², OMI H2 2025"
        )
        assert hub_meta.hub_title(long_name * 2, None, "H2 2025", "en").startswith(
            f"{long_name * 2}: prices per m²"
        )

    def test_a_new_semester_moves_every_title_by_itself(self, client, monkeypatch):
        n = HUBS[0]
        bundled = {lang: _semester(lang) for lang in LANGS}
        monkeypatch.setattr(omi, "semester", lambda: "2031-2")
        it_head = _head(client.get(_url(n, "it")).text)
        en_head = _head(client.get(_url(n, "en")).text)
        assert "2° sem. 2031" in _title(it_head) and bundled["it"] not in _title(it_head)
        assert "2° sem. 2031" in _meta(it_head, "name", "description")
        assert "H2 2031" in _title(en_head) and bundled["en"] not in _title(en_head)
        assert "H2 2031" in _meta(en_head, "name", "description")


def hub_band_for(n: nb.Neighborhood, lang: str) -> str | None:
    band = _band_strings(n, lang)
    return f"€{band[0]}–{band[1]}" if band else None


class TestDescriptionAndSocialTags:
    @pytest.mark.parametrize(("n", "lang"), CASES, ids=IDS)
    def test_description(self, client, n, lang):
        head = _head(client.get(_url(n, lang)).text)
        desc = _meta(head, "name", "description")
        sem = _semester(lang)
        assert len(desc) <= 155
        assert sem in desc and n.name in desc
        assert desc == hub_meta.hub_description(n.name, hub_band_for(n, lang), sem, lang)
        band = hub_band_for(n, lang)
        assert (f"{band}/m²" in desc) is (band is not None)
        assert omi.semester() not in head  # no raw "2025-2" anywhere in <head>

    @pytest.mark.parametrize(("n", "lang"), CASES, ids=IDS)
    def test_social_tags_repeat_the_title_and_description(self, client, n, lang):
        head = _head(client.get(_url(n, lang)).text)
        title, desc = _title(head), _meta(head, "name", "description")
        assert _meta(head, "property", "og:title") == title
        assert _meta(head, "name", "twitter:title") == title
        assert _meta(head, "property", "og:description") == desc
        assert _meta(head, "name", "twitter:description") == desc

    def test_the_other_social_tags_are_unchanged(self, client):
        head = _head(client.get(_url(HUBS[0], "it")).text)
        assert _meta(head, "property", "og:locale") == "it_IT"
        assert _meta(head, "name", "twitter:card") == "summary_large_image"
        assert _meta(head, "property", "og:url").endswith(f"{HUBS[0].slug_it}-prezzi-al-mq")
        assert _meta(head, "property", "og:image").split("?")[0].endswith("og-image.png")


class TestItalianWordingMeetsTheBrief:
    """The acceptance properties for whatever translate_po.py produced (brief 1.5 and 2)."""

    def _it(self, msgid: str) -> str:
        with use_locale("it_IT"):
            return _(msgid)

    def test_titles(self):
        rung1 = self._it("%(name)s, Milan: prices per m² %(band)s (OMI %(semester)s)")
        rung2 = self._it("%(name)s: prices per m² %(band)s (OMI %(semester)s)")
        for msg in (rung1, rung2):
            assert {"%(name)s", "%(band)s", "%(semester)s"} <= set(re.findall(r"%\(\w+\)s", msg))
            assert "prezzi" in msg and "m²" in msg
        assert rung1.startswith("%(name)s, Milano:")
        assert rung2.startswith("%(name)s:")
        for msgid in (
            "%(name)s, Milan: prices per m², no OMI band (%(semester)s)",
            "%(name)s: prices per m², no OMI band (%(semester)s)",
        ):
            msg = self._it(msgid)
            assert msg != msgid and "prezzi" in msg and "m²" in msg
            assert "%(name)s" in msg and "%(semester)s" in msg

    def test_descriptions(self):
        for msgid, needs in (
            (
                "Home prices in the %(name)s area, Milan: %(band)s/m², the official OMI band "
                "from Agenzia delle Entrate (%(semester)s).",
                ("%(band)s", "%(semester)s"),
            ),
            (
                "Home prices in the %(name)s area, Milan: there is no OMI sale quotation "
                "for this zone (%(semester)s).",
                ("%(semester)s",),
            ),
        ):
            msg = self._it(msgid)
            assert msg.startswith("Prezzi delle case")
            assert "zona %(name)s" in msg
            assert all(p in msg for p in needs)

    def test_the_retired_strings_are_gone_from_the_templates(self):
        template = Path(app_module.__file__).parent / "templates/neighborhood_detail.html"
        source = template.read_text(encoding="utf-8")
        assert "price guide" not in source and "stimmo — {{" not in source
