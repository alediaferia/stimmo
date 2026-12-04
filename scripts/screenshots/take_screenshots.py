"""Take browser screenshots of a running stimmo instance, for Dependabot PR checks.

Visits a fixed set of pages with headless Chromium (1280x900 viewport, 2x scale), saves one
viewport screenshot per page into ``--out`` and writes ``report.json`` with each page's HTTP
status plus every page error and app-side 4xx/5xx response collected along the way. The exit
status is 1 when any page did not return 200 or any error was collected, after all screenshots
are taken.

Run with Playwright supplied ad hoc, it is not a project dependency::

    uv run --with playwright==1.65.3 python scripts/screenshots/take_screenshots.py \\
        --base http://127.0.0.1:8000 --out /tmp/shots
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

COST_QUERY = "price=350000&surface=70&mortgage=250000&rate=3.2&years=25"

# (file name stem, path); the estimate result (2) is handled separately.
PAGES: list[tuple[str, str]] = [
    ("1-home", "/it/"),
    ("3-zone-c12", "/it/zones/C12"),
    ("4-neighbourhood-isola", "/it/milano/isola-prezzi-al-mq"),
    ("5-cost-calculator", f"/it/costi-acquisto-casa-milano?{COST_QUERY}"),
    ("6-guide-render-check", "/it/guide/verifica-rendering"),
    ("7-cost-calculator-en", f"/en/milan/home-buying-costs?{COST_QUERY}"),
]

IGNORED_URL_PARTS = ("/api/geocode", "/favicon")


def _settle(page: Page, timeout_ms: int = 30_000) -> None:
    with contextlib.suppress(PlaywrightTimeout):
        page.wait_for_load_state("networkidle", timeout=timeout_ms)


def _estimate(page: Page, base: str, out: Path) -> int | None:
    """Submit the valuation form with fixed coordinates (no geocoding) and screenshot it."""
    page.goto(f"{base}/it/")
    _settle(page)
    page.fill("#address", "Via Pietro Borsieri 10")
    page.fill("#surface_m2", "70")
    page.fill("#asking_price_eur", "420000")
    for selector, value in (("#floor", "3"), ("#total_floors", "6")):
        if page.locator(selector).count():
            page.fill(selector, value)
    page.evaluate(
        """() => {
            document.querySelector('#geo_lat').value = '45.4893';
            document.querySelector('#geo_lon').value = '9.1893';
        }"""
    )
    status: int | None = None
    try:
        with page.expect_navigation(timeout=60_000) as nav:
            page.click(
                'form[action$="/estimate"] button[type="submit"], '
                'form[action$="/estimate"] input[type="submit"]'
            )
        response = nav.value
        status = response.status if response else None
    except PlaywrightTimeout:
        pass
    _settle(page, 60_000)
    page.screenshot(path=str(out / "2-estimate-result.png"))
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="base URL, e.g. http://127.0.0.1:8000")
    parser.add_argument("--out", required=True, type=Path, help="output directory")
    parser.add_argument("--chromium", default=None, help="Chromium executable (default: bundled)")
    args = parser.parse_args()

    base = args.base.rstrip("/")
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    statuses: dict[str, int | None] = {}
    errors: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        context = browser.new_context(
            viewport={"width": 1280, "height": 900}, device_scale_factor=2
        )
        page = context.new_page()
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))

        def on_response(response) -> None:
            url = response.url
            if (
                url.startswith(base)
                and response.status >= 400
                and not any(part in url for part in IGNORED_URL_PARTS)
            ):
                errors.append(f"HTTP {response.status}: {url}")

        page.on("response", on_response)

        for stem, path in PAGES[:1]:
            response = page.goto(f"{base}{path}")
            statuses[stem] = response.status if response else None
            _settle(page)
            page.screenshot(path=str(out / f"{stem}.png"))

        statuses["2-estimate-result"] = _estimate(page, base, out)

        for stem, path in PAGES[1:]:
            response = page.goto(f"{base}{path}")
            statuses[stem] = response.status if response else None
            _settle(page)
            page.screenshot(path=str(out / f"{stem}.png"))

        browser.close()

    report = {"statuses": statuses, "errors": errors}
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    failed = any(s != 200 for s in statuses.values()) or bool(errors)
    print(json.dumps(report, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
