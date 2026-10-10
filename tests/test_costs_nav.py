"""The way into the calculator on its own: the header nav link, the home page's "just the costs?"
line, and the phone-width header.

A header link renders on every page, so the nav change is kept self-contained (``base.html``: one
nav ``<a>``, the header's phone CSS, and one string) and can ship separately from the calculator.
These tests are its tests; nothing else in the suite depends on them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stimmo.i18n import gettext, use_locale
from stimmo.web import app as app_module
from stimmo.web.app import app

IT_URL = "/it/costi-acquisto-casa-milano"
EN_URL = "/en/milan/home-buying-costs"
_TEMPLATES = Path(app_module.__file__).parent / "templates"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app, follow_redirects=False)


def _nav(body: str) -> str:
    return re.search(r'<nav class="topbar">.*?</nav>', body, re.S).group(0)


def _link(nav: str, href: str) -> str | None:
    m = re.search(rf'<a href="{re.escape(href)}"([^>]*)>([^<]*)</a>', nav)
    return m.group(0) if m else None


class TestHeaderLink:
    @pytest.mark.parametrize(
        ("path", "calc"),
        [("/it/", IT_URL), ("/en/", EN_URL), ("/it/about", IT_URL), ("/en/privacy", EN_URL)],
    )
    def test_every_page_links_the_calculator_in_its_own_language(self, client, path, calc):
        assert _link(_nav(client.get(path).text), calc)

    def test_the_label(self, client: TestClient):
        assert ">Buying costs</a>" in _nav(client.get("/en/").text)
        with use_locale("it_IT"):
            italian = gettext("Buying costs")
        if italian != "Buying costs":  # once translate_po.py has filled the catalog
            assert f">{italian}</a>" in _nav(client.get("/it/").text)

    @pytest.mark.parametrize("path", [IT_URL, f"{IT_URL}?price=450000", EN_URL])
    def test_it_is_active_on_the_calculator_page_only(self, client, path):
        lang = path[1:3]
        calc = IT_URL if lang == "it" else EN_URL
        nav = _nav(client.get(path).text)
        assert 'class="active"' in _link(nav, calc)
        assert nav.count('class="active"') == 1  # and not Estimate, About, ...

    @pytest.mark.parametrize("path", ["/it/", "/en/", "/it/about", "/en/bookmarklet"])
    def test_it_is_not_active_elsewhere(self, client, path):
        lang = path[1:3]
        calc = IT_URL if lang == "it" else EN_URL
        assert 'class="active"' not in _link(_nav(client.get(path).text), calc)

    def test_the_estimate_link_is_still_active_on_the_home_page(self, client: TestClient):
        nav = _nav(client.get("/en/").text)
        assert 'href="/en/" class="active"' in nav

    def test_the_nav_is_the_only_place_a_hub_page_links_the_calculator(self, client):
        for path in ("/it/zones", "/en/zones/B12"):
            body = client.get(path).text
            outside = body.replace(_nav(body), "")
            assert "costi-acquisto-casa-milano" not in outside
            assert "home-buying-costs" not in outside

    @pytest.mark.parametrize(
        "name", ["zone_detail.html", "zones_index.html", "neighborhood_detail.html"]
    )
    def test_hub_templates_are_untouched(self, name):
        source = (_TEMPLATES / name).read_text()
        assert "costs_calculator_url" not in source and "home-buying-costs" not in source


class TestHomeLink:
    @pytest.mark.parametrize(("path", "calc"), [("/it/", IT_URL), ("/en/", EN_URL)])
    def test_the_home_page_offers_just_the_costs(self, client, path, calc):
        body = client.get(path).text
        line = re.search(r'<p class="form-alt">(.*?)</p>', body, re.S).group(1)
        assert f'href="{calc}"' in line

    def test_it_sits_with_the_estimate_form(self, client: TestClient):
        body = client.get("/en/").text
        form = re.search(r'<form method="post" action="/en/estimate">.*?</form>', body, re.S)
        assert 'class="form-alt"' in form.group(0)
        assert "Just the costs?" in form.group(0)


class TestPhoneHeader:
    """375px used to scroll sideways: the nav row alone was ~557px wide. The fix is CSS only."""

    def _css(self, client: TestClient) -> str:
        return re.search(r"<style>(.*?)</style>", client.get("/en/").text, re.S).group(1)

    def test_phones_get_a_wrapping_header_without_the_tag_line(self, client):
        css = self._css(client)
        block = re.search(
            r"@media \(max-width: 620px\) \{\s*\.topbar-inner(.*?)\n    \}", css, re.S
        )
        assert block, "no phone rule for the header"
        rules = block.group(0)
        assert "flex-wrap: wrap" in rules
        assert re.search(r"\.topbar-tag \{ display: none; \}", rules)
        # The nav's children join the header's own row: switcher beside the wordmark, links
        # on the next line (the ::after is the line break), instead of one 557px-wide row.
        assert re.search(r"\.topbar-nav \{ display: contents; \}", rules)
        assert re.search(r"\.topbar-nav > \.lang-switcher \{ order: 1;", rules)
        assert re.search(r"\.topbar-inner::after \{[^}]*flex: 1 0 100%", rules)

    def test_the_fix_adds_no_script_and_no_markup_hooks(self, client):
        nav = _nav(client.get("/en/").text)
        assert "<script" not in nav and "onclick" not in nav and "data-" not in nav
