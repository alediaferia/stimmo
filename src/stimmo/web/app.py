from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from importlib.metadata import version as _pkg_version
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi import Path as FPath
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from stimmo.data import (
    amenities,
    amenity_index,
    geocode,
    guides,
    history,
    neighborhoods,
    ntn,
    omi,
    zones,
)
from stimmo.data.importers import immobiliare
from stimmo.i18n import (
    LANG_TO_LOCALE,
    LOCALE_TO_LANG,
    SUPPORTED_LANGS,
    _current_locale,
    fmt_eur,
    fmt_pct,
    fmt_semester,
    negotiate_locale,
    ngettext,
)
from stimmo.i18n import (
    gettext as _,
)
from stimmo.models import (
    CONSTRUCTION_ERA_LABELS,
    EXPOSURE_LABELS,
    ORIENTATION_LABELS,
    OUTDOOR_LABELS,
    PROPERTY_TYPE_HINTS,
    AmenityScore,
    ConstructionEra,
    EnergyClass,
    Exposure,
    FineCondition,
    OmiCondition,
    OmiQuote,
    Orientation,
    Outdoor,
    Property,
    PropertyType,
    derive_omi_condition,
)
from stimmo.valuation import engine
from stimmo.valuation.verdict import HIGH_TOL
from stimmo.web import content_dates as _content_dates
from stimmo.web import costs_view as _costs_view
from stimmo.web import guide_view as _guide_view
from stimmo.web import hub_meta as _hub_meta
from stimmo.web import labels as _labels
from stimmo.web import metrics as _metrics
from stimmo.web import ogimage as _ogimage
from stimmo.web import share as _share
from stimmo.web import surface_bands as _surface_bands
from stimmo.web.share_store import SqliteShareStore

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Enable Jinja2 i18n extension with ContextVar-backed callables.
templates.env.add_extension("jinja2.ext.i18n")
templates.env.install_gettext_callables(_, ngettext, newstyle=False)

templates.env.filters["eur"] = lambda n: fmt_eur(n)
templates.env.filters["eur_cents"] = lambda n: fmt_eur(n, cents=True)
templates.env.filters["pct"] = lambda n, d=1: fmt_pct(n, digits=d)
templates.env.filters["semester"] = lambda s: fmt_semester(s)
templates.env.filters["num"] = lambda n: _fmt_num(n)
templates.env.globals["app_version"] = "v" + _pkg_version("stimmo")
templates.env.globals["render_label"] = _labels.render
templates.env.globals["render_cost_line"] = _labels.render_cost_line
templates.env.globals["render_cost_note"] = _labels.render_cost_note
templates.env.globals["cost_status_label"] = _labels.status_label
templates.env.globals["cost_stale_label"] = _labels.stale_label
templates.env.globals["cost_pct"] = _labels.pct_str
templates.env.globals["dossier_interest_price_eur"] = _costs_view.INTEREST_PRICE_EUR


@lru_cache(maxsize=256)
def _static_hash(rel_path: str) -> str:
    p = STATIC_DIR / rel_path
    if not p.is_file():
        return ""
    return hashlib.sha256(p.read_bytes()).hexdigest()[:8]


def static_url(rel_path: str) -> str:
    h = _static_hash(rel_path)
    return f"/static/{rel_path}?v={h}" if h else f"/static/{rel_path}"


templates.env.globals["static_url"] = static_url


def _cf_beacon_token() -> str | None:
    """Cloudflare Web Analytics beacon token, read lazily so tests can toggle it
    via monkeypatch without needing to reimport the app module. Unset by default
    — no beacon script is emitted until the operator configures it in compose."""
    return os.environ.get("STIMMO_CF_BEACON_TOKEN")


templates.env.globals["cf_beacon_token"] = _cf_beacon_token


def _carto_api_key() -> str:
    """Carto basemap API key, read lazily like the beacon token. Carto's tile servers
    return an "API KEY REQUIRED" watermark without it. The key ships to the browser by
    design, so restrict it by referrer in the Carto dashboard. Empty = no key param."""
    return os.environ.get("STIMMO_CARTO_API_KEY", "")


templates.env.globals["carto_api_key"] = _carto_api_key


def _fmt_num(n: float) -> str:
    from babel.numbers import format_decimal

    return format_decimal(round(n), format="#,##0", locale=_current_locale.get())


def _semester_start_date(semester: str) -> date | None:
    """First calendar day of an OMI semester string ("2025-2" -> 2025-07-01, "2025-1" ->
    2025-01-01). Shared by _semester_months_old (freshness banner) and _omi_lastmod
    (sitemap <lastmod> for the OMI-band pages) — both need the same parse, just a
    different use of the result."""
    try:
        year_str, half_str = semester.split("-")
        return date(int(year_str), 1 if half_str == "1" else 7, 1)
    except (ValueError, AttributeError):
        return None


def _semester_months_old(semester: str) -> int:
    sem_start = _semester_start_date(semester)
    if sem_start is None:
        return 0
    today = date.today()
    return max(0, (today.year - sem_start.year) * 12 + (today.month - sem_start.month))


def _set_locale(request: Request, lang: str) -> str:
    """Resolve lang slug → locale, store on request.state and ContextVar."""
    locale = LANG_TO_LOCALE[lang]
    request.state.locale = locale
    _current_locale.set(locale)
    return locale


def _seo_urls(
    request: Request,
    lang: str,
    route: str | None = None,
    params: Mapping[str, str] | None = None,
) -> dict:
    """Build canonical + per-lang hreflang alternates for the current response.

    `route`, when given, must name an entry in `_SEO_ROUTES` — the single registry
    that this function and `_sitemap_xml` both read (see the "Crawlability" section
    below). Alternates are emitted only for the languages that entry actually lists,
    using its per-language suffix (a `str.format` template, expanded with `params`
    for parameterized routes such as zone detail's `"/zones/{code}"`). This is what
    lets a route be single-language, or use a different URL slug per language,
    without ever advertising an alternate link to a language that doesn't exist.
    A registered route rendered under a `lang` it doesn't list is refused with 404
    rather than fabricating a broken canonical.

    `route=None` (the default) preserves the pre-registry behaviour: strip the
    current `/{lang}` prefix and re-prefix the *same* suffix for every supported
    language. That's only correct for lang-invariant paths, so every endpoint
    relying on it is required to be listed in `_SEO_MIRRORED_ENDPOINTS` as an
    explicit, reviewed opt-in — see `test_every_html_endpoint_has_a_seo_decision`
    in tests/test_seo.py.

    Uses the request's own scheme/host (which reflects https once uvicorn is
    told to trust the cloudflared proxy headers, see server.py) so this works
    both in production and in local/test runs without hardcoding the origin.
    """
    scheme = request.url.scheme
    host = request.url.netloc
    fmt_params = params or {}

    if route is not None:
        entry = _SEO_ROUTES[route]  # KeyError on a typo'd key is deliberate: fail loud.
        if lang not in entry.suffixes:
            raise HTTPException(status_code=404)
        suffixes = {lg: sfx.format(**fmt_params) for lg, sfx in entry.suffixes.items()}
    else:
        path = request.url.path
        prefix = f"/{lang}"
        suffix = path[len(prefix) :] if path.startswith(prefix) else path
        if not suffix.startswith("/"):
            suffix = "/" + suffix
        suffixes = {lg: suffix for lg in sorted(SUPPORTED_LANGS)}

    def _abs(other_lang: str) -> str:
        return f"{scheme}://{host}/{other_lang}{suffixes[other_lang]}"

    alternates = {lg: _abs(lg) for lg in suffixes}
    default_lang = "it" if "it" in alternates else next(iter(alternates))

    return {
        "canonical_url": _abs(lang),
        "hreflang_alternates": alternates,
        "hreflang_x_default": alternates[default_lang],
    }


def _tpl(
    request: Request,
    template: str,
    ctx: dict | None = None,
    *,
    seo_route: str | None = None,
    seo_params: Mapping[str, str] | None = None,
) -> HTMLResponse:
    """Render a template with locale + SEO context merged in.

    Pass `seo_route` (a key in `_SEO_ROUTES`) for indexable pages, plus `seo_params`
    for parameterized ones (e.g. `seo_params={"code": code}` for zone detail), so
    canonical/hreflang reflect that route's real per-language suffixes. Omit both
    only for endpoints listed in `_SEO_MIRRORED_ENDPOINTS`. See `_seo_urls`.
    """
    locale = getattr(request.state, "locale", "it_IT")
    lang = LOCALE_TO_LANG.get(locale, "it")
    base: dict = {
        "lang": lang,
        "locale": locale,
        **_seo_urls(request, lang, route=seo_route, params=seo_params),
    }
    if ctx:
        base.update(ctx)
    return templates.TemplateResponse(request, template, base)


# ---------------------------------------------------------------------------
# Share-link store
#
# Constructed once at module import time from the STIMMO_SHARE_DB env var.
# Defaults to var/share.db (repo-local, git-ignored) when the env var is unset.
# Tests inject their own SqliteShareStore (tmp_path or ":memory:") via the
# module-level _share_store reference — see tests/test_share_store.py.
# ---------------------------------------------------------------------------
_share_db_path = os.environ.get(
    "STIMMO_SHARE_DB",
    str(Path(__file__).parent.parent.parent.parent / "var" / "share.db"),
)
# Ensure the parent directory exists (for the default var/ path; STIMMO_SHARE_DB
# paths are the operator's responsibility).
Path(_share_db_path).parent.mkdir(parents=True, exist_ok=True)
_share_store: SqliteShareStore = SqliteShareStore(_share_db_path)

_IMPORT_REGISTRY = {"immobiliare": immobiliare.parse}

# ── MCP: initialise before FastAPI app so the lifespan can wire the session manager ──
from contextlib import asynccontextmanager  # noqa: E402

from stimmo.mcp.server import build_mcp_app as _build_mcp_app  # noqa: E402
from stimmo.mcp.server import get_session_manager as _get_mcp_sm  # noqa: E402

_mcp_asgi_app = _build_mcp_app()


@asynccontextmanager
async def _lifespan(_app):
    # Force the neighborhood content file to load now rather than lazily on first
    # request. A missing file degrades silently (empty blurbs — the normal public-repo
    # state); a malformed one raises ValueError (see neighborhoods._load_blurb_content).
    # Doing this at startup means a malformed STIMMO_CONTENT_DIR/neighborhoods.json
    # aborts the deploy instead of quietly 500-ing the sitemap and every neighborhood
    # page while the process still passes its health check.
    neighborhoods.list_neighborhoods()
    # Same for the guides: a malformed file in STIMMO_CONTENT_DIR/guides raises here, at startup.
    # (scripts/check_guides.py keeps one from reaching an image in the first place.)
    guides.list_guides()
    # Bundled amenity extract: parse it now rather than on the first estimate (flag-gated).
    if amenity_index.bundled_enabled():
        amenity_index.load()
    async with _get_mcp_sm().run():
        yield


app = FastAPI(title="stimmo — Milan fair-price estimator", lifespan=_lifespan)


class _HeadableAPIRoute(APIRoute):
    """APIRoute that auto-adds HEAD wherever GET is registered.

    Starlette's plain `Route` does this itself; FastAPI's `APIRoute` does not
    (verified against fastapi 0.139 / starlette 1.3 — `_populate_api_route_state`
    just uppercases whatever `methods` it's given). Every `@app.get(...)` in this
    module was therefore GET-only, and a HEAD request would path-match but
    method-miss it (`Route.matches` -> `Match.PARTIAL`). Starlette's router keeps
    scanning on a partial match, and the catch-all `bare_path_redirect` below is
    registered for GET *and* HEAD — so it method-matches (`Match.FULL`) and wins,
    even though it's declared after every real route. For a path that already
    carries a lang prefix, `bare_path_redirect` deliberately 404s (see its
    docstring), which is exactly the bug: `HEAD /it/zones` -> 404 while
    `GET /it/zones` -> 200.

    Adding HEAD here (matching Starlette's own convention) makes the intended
    route full-match first, so `scope["endpoint"]` — and therefore the `route`
    label in web/metrics.py — is the real endpoint, not `bare_path_redirect`, for
    HEAD requests too. Set as `app.router.route_class` right below, before any
    route is registered, so every `@app.get`/`@app.api_route` call in this module
    picks it up (FastAPI reads `router.route_class` at each `add_api_route` call,
    not at router-construction time).
    """

    def __init__(self, path: str, endpoint, *, methods=None, **kwargs):
        method_set = {m.upper() for m in methods} if methods else {"GET"}
        if "GET" in method_set:
            method_set.add("HEAD")
        super().__init__(path, endpoint, methods=method_set, **kwargs)


app.router.route_class = _HeadableAPIRoute

STATIC_DIR = Path(__file__).parent / "static"


class _CachedStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: dict) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


app.mount("/static", _CachedStaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Locale-neutral API endpoints
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _zones_geojson_payload() -> str:
    asset = Path(__file__).parent.parent / "data" / "assets" / "milano_omi_zones.geojson"
    with asset.open() as fh:
        gj = json.load(fh)
    prices = omi.zone_price_index()
    for feat in gj.get("features", []):
        props = feat.setdefault("properties", {})
        code = str(props.get("CODZONA", ""))
        band = prices.get(code)
        if band is not None:
            props["eur_m2_min"], props["eur_m2_max"] = band
            props["eur_m2_mid"] = (band[0] + band[1]) / 2
        else:
            props["eur_m2_min"] = props["eur_m2_max"] = props["eur_m2_mid"] = None
    return json.dumps(gj)


@app.get("/api/geocode")
def api_geocode(q: str) -> Response:
    q = q.strip()
    if len(q) < 3:
        return Response(
            content=json.dumps({"error": "query too short"}),
            media_type="application/json",
            status_code=400,
        )
    try:
        lat, lon = geocode.geocode(q)
    except LookupError:
        return Response(
            content=json.dumps({"found": False}),
            media_type="application/json",
            status_code=404,
        )
    except Exception as e:
        return Response(
            content=json.dumps({"error": str(e)}),
            media_type="application/json",
            status_code=502,
        )
    z = zones.zone_for_point(lat, lon)
    return Response(
        content=json.dumps(
            {
                "found": True,
                "lat": lat,
                "lon": lon,
                "zone_code": z[0] if z else None,
                "zone_descr": z[1] if z else None,
            }
        ),
        media_type="application/json",
    )


@app.get("/api/zones.geojson")
def zones_geojson() -> Response:
    return Response(
        content=_zones_geojson_payload(),
        media_type="application/geo+json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ---------------------------------------------------------------------------
# Crawlability: robots.txt + sitemap.xml
#
# Locale-neutral, no-lang-prefix routes. Must be registered before
# bare_path_redirect (the /{path:path} catch-all further down) — FastAPI/
# Starlette route matching is order-sensitive.
# ---------------------------------------------------------------------------

SITE_ORIGIN = "https://stimmo.it"

# Being readable by AI crawlers is a deliberate distribution channel for this
# product (see docs/distribution-plan.md) — allow everything, search and AI.
_ROBOTS_TXT = """User-agent: *
Allow: /

User-agent: GPTBot
Allow: /

User-agent: ClaudeBot
Allow: /

User-agent: CCBot
Allow: /

User-agent: Google-Extended
Allow: /

User-agent: meta-externalagent
Allow: /

Sitemap: https://stimmo.it/sitemap.xml
"""


@app.api_route("/robots.txt", methods=["GET", "HEAD"])
def robots_txt() -> Response:
    return Response(content=_ROBOTS_TXT, media_type="text/plain")


# ---------------------------------------------------------------------------
# SEO route registry — the single source of truth for both per-page
# canonical/hreflang tags (_seo_urls, used by _tpl) and sitemap.xml (_sitemap_xml).
#
# Each entry maps lang -> path suffix (the part of the URL after "/{lang}") for
# only the languages that route actually exists in. A route that's missing a
# language here will never advertise an alternate link to it, and can't be
# rendered under it either (_seo_urls 404s rather than fabricate one).
#
# Suffixes may be str.format templates ("/zones/{code}") for parameterized
# routes; the handler must then pass the same param(s) via `_tpl(..., seo_params=...)`
# so every language's suffix can be expanded consistently. `expand()` supplies
# those params for the sitemap — one dict per instance of the route (e.g. one per
# OMI zone code); static routes leave it at the default (a single empty dict).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SeoRoute:
    key: str
    endpoint: str  # FastAPI handler function name — see _SEO_MIRRORED_ENDPOINTS below
    suffixes: Mapping[str, str]
    expand: Callable[[], Iterable[Mapping[str, str]]] = lambda: ({},)
    # Derives <lastmod> from whatever actually determines this URL's content — never
    # from build/deploy time, which would bump every URL together on every release
    # regardless of what changed (see the three concrete suppliers below). Returns
    # None to omit <lastmod> for that URL entirely: a missing date is a smaller lie
    # to a crawler than a wrong-but-stable one, so "we don't know" must stay a real,
    # distinguishable outcome rather than falling back to some other guess.
    lastmod: Callable[[Mapping[str, str]], date | None] | None = None


_SEO_ROUTES: dict[str, SeoRoute] = {}


def _register_seo_route(
    key: str,
    endpoint: str,
    suffixes: Mapping[str, str],
    *,
    expand: Callable[[], Iterable[Mapping[str, str]]] | None = None,
    lastmod: Callable[[Mapping[str, str]], date | None] | None = None,
) -> SeoRoute:
    route = SeoRoute(
        key=key,
        endpoint=endpoint,
        suffixes=dict(suffixes),
        expand=expand or (lambda: ({},)),
        lastmod=lastmod,
    )
    _SEO_ROUTES[key] = route
    # The registry is only ever mutated by module-level calls to this function, all
    # of which run at import time, before any request and before _sitemap_xml is
    # ever called — so caching it is safe. This clear is a belt-and-braces guarantee
    # of that, not a workaround: it means a *future* runtime registration can never
    # silently serve a stale sitemap, without anyone having to remember why.
    _sitemap_xml.cache_clear()
    return route


# ---------------------------------------------------------------------------
# <lastmod> suppliers — one per "what determines this URL's content" story.
# Each is real, versioned, already-bundled data; none is build/deploy time or a
# file mtime (git doesn't preserve those, and the Dockerfile's COPY stamps build
# time onto them regardless — both would produce a stable-looking but false date).
# ---------------------------------------------------------------------------


# Explicit, deliberately-set content dates — NOT build/release/deploy time, which
# bumps every URL together on every deploy regardless of what actually changed
# (the bug this replaces: v0.21.1, a dependency-only release, moved all 8 static
# pages' <lastmod> to its release date). Each constant below is the date of the
# most recent commit that changed what that page family actually *renders* —
# copy, title, or shared structured data — found by inspecting git history, and
# it only moves when someone deliberately bumps it in the same commit as a real
# content edit. See the 2026-09-23 SEO review, R4.
#
# form/about/bookmarklet/privacy all share one date: 188d581 ("feat(web): add
# JSON-LD structured data for brand SERP disambiguation", 2026-08-25) added the
# Organization JSON-LD node unconditionally in base.html — outside the
# overridable json_ld block — so it renders on every page including these four,
# and it postdates every other content change to any of them individually
# (form/about's own JSON-LD in 9580a92 on 2026-07-06; bookmarklet and privacy
# have had no copy changes since original ship). It is therefore the true most-
# recent "content changed" event shared by this whole family.
_STATIC_PAGE_COPY_DATE = date(2026, 8, 25)

# about and privacy had real copy changes after the shared date above (a costs section on
# about, a sentence on anonymous click counting on privacy, both 2026-10-07), while form and
# bookmarklet did not — so those two pages carry their own, later date. Bump this one only
# with a deliberate copy edit to about.html or privacy.html.
_ABOUT_PRIVACY_COPY_DATE = date(2026, 10, 7)

# zones_index and the neighbourhood hubs are not dated by a hand-bumped constant: each declares
# the files whose bytes determine what it says, and web/content_dates.py records the date each
# last changed (scripts/stamp_content_dates.py; tests/test_content_dates.py fails until a changed
# source is stamped). The constant this replaced went stale silently.


def _static_lastmod(_params: Mapping[str, str]) -> date | None:
    """SeoRoute.lastmod for hand-written template pages with no finer-grained
    per-page timestamp of their own (form, about, bookmarklet, privacy). Returns
    the explicit constant above rather than anything build/deploy-derived —
    see the comment on _STATIC_PAGE_COPY_DATE for why form and bookmarklet share one date
    (about and privacy have their own, see _about_privacy_lastmod).
    """
    return _STATIC_PAGE_COPY_DATE


def _about_privacy_lastmod(_params: Mapping[str, str]) -> date | None:
    """SeoRoute.lastmod for about and privacy: their own explicit copy date, not build time."""
    return _ABOUT_PRIVACY_COPY_DATE


def _omi_lastmod(_params: Mapping[str, str]) -> date | None:
    """Start-of-semester date for the OMI vintage currently bundled
    (data.omi.semester(), e.g. "2025-2" -> 2025-07-01). Used for zone_detail:
    its entire content is exactly this semester's €/m² band for that one zone, so
    refreshing OMI (scripts/refresh_omi.py) is the one real event that changes
    what the page says. zones_index uses _zones_index_lastmod instead, since its
    title/copy has its own, separate last-changed date — see that function.
    """
    return _semester_start_date(omi.semester())


def _zones_index_lastmod(_params: Mapping[str, str]) -> date | None:
    """SeoRoute.lastmod for zones_index: the latest recorded change of its sources (its
    template and the bundled OMI quotations it renders; see web/content_dates.py). Falls back
    to the bundled semester's start date if the ledger has no record, never to a made-up date.
    """
    return _content_dates.page_lastmod("zones_index") or _semester_start_date(omi.semester())


def _costs_lastmod(_params: Mapping[str, str]) -> date | None:
    """SeoRoute.lastmod for the purchase-cost calculator: the date its rates and benchmarks
    were last reviewed (costs/rates.py RATES_AS_OF) — the one thing that changes what the
    page says, exactly as the OMI semester does for zone_detail.
    """
    return _costs_view.RATES_AS_OF


def _neighborhood_lastmod(params: Mapping[str, str]) -> date | None:
    """The later of two dates: the neighborhood's own `updated` from the external content
    file (see data/neighborhoods.py's Neighborhood.updated; its blurb), and the latest recorded
    change of what every hub renders (template, title/description module, OMI quotations; see
    web/content_dates.py). Omits <lastmod> (returns None) only when both are unknown, the
    "don't know, don't guess" case SeoRoute.lastmod exists to allow.
    """
    known = [d for d in (_content_dates.page_lastmod("neighborhood_detail"),) if d is not None]
    n = neighborhoods.neighborhood_for_slug(params["slug_en"], "en")
    if n is not None and n.updated:
        try:
            known.append(date.fromisoformat(n.updated))
        except ValueError:
            # An unparseable `updated` is unknown, not an error: the hub date alone decides.
            return max(known) if known else None
    return max(known) if known else None


def _guide_lastmod(params: Mapping[str, str]) -> date | None:
    """The guide's own `updated` front-matter date (data/guides.py): the one thing an editor
    sets when the text changes, never the release or deploy date."""
    guide = guides.guide_for_slug(params["slug"])
    return guide.updated if guide else None


def _sitemap_url_block(route: SeoRoute, params: Mapping[str, str]) -> str:
    langs = sorted(route.suffixes)
    locs = {lg: f"{SITE_ORIGIN}/{lg}{route.suffixes[lg].format(**params)}" for lg in langs}
    default_lang = "it" if "it" in locs else langs[0]
    lastmod = route.lastmod(params) if route.lastmod else None
    lastmod_tag = f"\n    <lastmod>{lastmod.isoformat()}</lastmod>" if lastmod else ""
    blocks = []
    for lg in langs:
        alt_links = "\n".join(
            f'    <xhtml:link rel="alternate" hreflang="{alt_lang}" href="{alt_loc}"/>'
            for alt_lang, alt_loc in locs.items()
        )
        alt_links += (
            f'\n    <xhtml:link rel="alternate" hreflang="x-default" href="{locs[default_lang]}"/>'
        )
        blocks.append(f"  <url>\n    <loc>{locs[lg]}</loc>{lastmod_tag}\n{alt_links}\n  </url>")
    return "\n".join(blocks)


def sitemap_paths(exclude: Collection[str] = ()) -> frozenset[str]:
    """Every URL path the sitemap lists (`/{lang}{suffix}`), expanded from the registry, minus
    the routes named in `exclude`. Unlike `_sitemap_xml` it is not cached, so
    scripts/check_guides.py can read it after pointing STIMMO_CONTENT_DIR somewhere else."""
    return frozenset(
        f"/{lang}{suffix.format(**params)}"
        for key, route in _SEO_ROUTES.items()
        if key not in exclude
        for params in route.expand()
        for lang, suffix in route.suffixes.items()
    )


@lru_cache(maxsize=1)
def _sitemap_xml() -> str:
    entries: list[str] = [
        _sitemap_url_block(route, params)
        for route in _SEO_ROUTES.values()
        for params in route.expand()
    ]
    body = "\n".join(entries)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
        f"{body}\n"
        "</urlset>\n"
    )


# Concrete registrations. Order here is the order URLs appear in the sitemap.
# _register_seo_route calls _sitemap_xml.cache_clear(), so this must come after
# _sitemap_xml's def above (a plain top-level name lookup, resolved at call time —
# see the comment inside _register_seo_route).
_register_seo_route("form", "form", {"it": "/", "en": "/"}, lastmod=_static_lastmod)
_register_seo_route(
    "about", "about", {"it": "/about", "en": "/about"}, lastmod=_about_privacy_lastmod
)
_register_seo_route(
    "bookmarklet",
    "bookmarklet_page",
    {"it": "/bookmarklet", "en": "/bookmarklet"},
    lastmod=_static_lastmod,
)
_register_seo_route(
    "privacy", "privacy", {"it": "/privacy", "en": "/privacy"}, lastmod=_about_privacy_lastmod
)
_register_seo_route(
    "purchase_costs",
    "purchase_costs",
    {"it": "/costi-acquisto-casa-milano", "en": "/milan/home-buying-costs"},
    lastmod=_costs_lastmod,
)
_register_seo_route(
    "zones_index", "zones_index", {"it": "/zones", "en": "/zones"}, lastmod=_zones_index_lastmod
)
_register_seo_route(
    "zone_detail",
    "zone_detail",
    {"it": "/zones/{code}", "en": "/zones/{code}"},
    expand=lambda: ({"code": code} for code, _descr in zones.list_zones()),
    lastmod=_omi_lastmod,
)
_register_seo_route(
    "neighborhood_detail",
    "neighborhood_detail",
    {
        "it": "/milano/{slug_it}-prezzi-al-mq",
        "en": "/milan/{slug_en}-property-prices",
    },
    # Staggered launch (see Neighborhood.blurb_it/blurb_en in data/neighborhoods.py):
    # a neighborhood only enters the sitemap once BOTH language blurbs are filled in,
    # so we never ask Google to index a page that's thin/near-duplicate in either
    # language. The route resolves and renders regardless — see neighborhood_detail
    # further down — so it stays reachable via the zone pages/zones index links, and
    # a gated slug (this same both-blurbs condition, checked again at render time)
    # is served with `<meta name="robots" content="noindex, follow">` so it can be
    # crawled and its links followed without being indexed as a thin/near-duplicate
    # page — reconciling the sitemap gate with the index gate (2026-09-23 SEO
    # review, R3; chiaravalle is the one slug this affects today, since zone R2
    # has no OMI quotations and its price band is empty).
    lastmod=_neighborhood_lastmod,
    expand=lambda: (
        {"slug_it": n.slug_it, "slug_en": n.slug_en}
        for n in neighborhoods.list_neighborhoods()
        if n.blurb_it and n.blurb_en
    ),
)


def neighborhood_url(n: neighborhoods.Neighborhood, lang: str) -> str:
    """Canonical per-language URL for a neighborhood page.

    Built from the same suffix templates registered above (rather than duplicating
    "/milano/...-prezzi-al-mq" / "/milan/...-property-prices" literals in every
    template that links to a neighborhood), so link targets can never drift from
    the actual route / sitemap definitions.
    """
    suffix = _SEO_ROUTES["neighborhood_detail"].suffixes[lang]
    return f"/{lang}{suffix.format(slug_it=n.slug_it, slug_en=n.slug_en)}"


templates.env.globals["neighborhood_url"] = neighborhood_url

# Editorial guides: Italian only, so no "en" key. _seo_urls then emits hreflang="it" and
# x-default and nothing else, and the sitemap carries the IT <loc> alone: an IT-only page must
# not advertise an alternate that 404s. Membership is the file's existence (data/guides.py): a
# guide file is published content by definition, so there is no blurb-style gate.
_register_seo_route(
    "guide_detail",
    "guide_detail",
    {"it": "/guide/{slug}"},
    expand=lambda: ({"slug": g.slug} for g in guides.list_guides()),
    lastmod=_guide_lastmod,
)


def _guide_path(slug: str) -> str:
    """Canonical path of a guide, from the registered suffix (like neighborhood_url) so a link
    can never drift from the route. Guides are Italian only, hence no `lang` argument."""
    return f"/it{_SEO_ROUTES['guide_detail'].suffixes['it'].format(slug=slug)}"


def guide_url(slug: str) -> str | None:
    """Canonical path of a published guide, or None while its file does not exist, so a
    template links to a guide only once it is really there."""
    return _guide_path(slug) if guides.guide_for_slug(slug) is not None else None


def costs_guide_link(lang: str) -> dict[str, str] | None:
    """The costs guide as `{"url", "h1"}` for the calculator and the result page, or None: in
    English (no EN guide exists), and while the guide file does not exist. The anchor text is
    the guide's own h1, which is content, so it needs no UI string."""
    if lang != "it":
        return None
    guide = guides.guide_for_slug(_costs_view.COSTS_GUIDE_SLUG)
    return {"url": _guide_path(guide.slug), "h1": guide.h1} if guide else None


templates.env.globals["guide_url"] = guide_url
templates.env.globals["costs_guide_link"] = costs_guide_link


def _fmt_share_pct(pct: float) -> str:
    """Locale-formatted percentage with one decimal, no sign prefix. Unlike
    `fmt_pct` (adjustment deltas, always signed), a share of a whole is never
    negative and a "+64.1%" reading would be wrong."""
    from babel.numbers import format_decimal

    return format_decimal(pct, format="0.0", locale=_current_locale.get()) + "%"


templates.env.filters["share_pct"] = _fmt_share_pct

# HTML-rendering endpoints that deliberately opt into _seo_urls's pre-registry
# fallback (same suffix mirrored across every supported language) instead of a
# registry entry — because they're not indexable content pages (import wizard,
# estimate results, share links). Every endpoint with response_class=HTMLResponse
# must appear either here or as a registered SeoRoute.endpoint above; see
# test_every_html_endpoint_has_a_seo_decision in tests/test_seo.py.
_SEO_MIRRORED_ENDPOINTS: frozenset[str] = frozenset(
    {"import_get", "import_post", "estimate", "share_view", "share_view_short"}
)


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"])
def sitemap_xml() -> Response:
    return Response(content=_sitemap_xml(), media_type="application/xml")


# ---------------------------------------------------------------------------
# Locale negotiation for entry-point redirects
# ---------------------------------------------------------------------------


@app.api_route("/", methods=["GET", "HEAD"])
def root_redirect(request: Request) -> RedirectResponse:
    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG[locale]
    return RedirectResponse(f"/{lang}/", status_code=301)


@app.get("/import")
def import_redirect_get(request: Request) -> RedirectResponse:
    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG[locale]
    qs = request.url.query
    target = f"/{lang}/import"
    if qs:
        target += f"?{qs}"
    return RedirectResponse(target, status_code=302)


@app.post("/import")
async def import_redirect_post(request: Request) -> RedirectResponse:
    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG[locale]
    qs = request.url.query
    target = f"/{lang}/import"
    if qs:
        target += f"?{qs}"
    # 308 preserves the POST body through the redirect
    return RedirectResponse(target, status_code=308)


@app.api_route("/about", methods=["GET", "HEAD"])
def about_redirect(request: Request) -> RedirectResponse:
    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG[locale]
    return RedirectResponse(f"/{lang}/about", status_code=301)


@app.api_route("/bookmarklet", methods=["GET", "HEAD"])
def bookmarklet_redirect(request: Request) -> RedirectResponse:
    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG[locale]
    return RedirectResponse(f"/{lang}/bookmarklet", status_code=301)


@app.post("/set-lang")
def set_lang(
    request: Request,
    lang: str = Form(...),
    next: str = Form("/"),
) -> RedirectResponse:
    if lang not in SUPPORTED_LANGS:
        lang = "it"

    # Reject off-origin next paths.
    parsed = urlparse(next)
    if parsed.netloc or parsed.scheme or not next.startswith("/"):
        next = f"/{lang}/"

    response = RedirectResponse(next, status_code=302)
    response.set_cookie(
        "stimmo_lang",
        lang,
        max_age=31536000,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return response


# ---------------------------------------------------------------------------
# Localized page routes  /{lang}/...
# ---------------------------------------------------------------------------

_LANG_RE = f"^({'|'.join(SUPPORTED_LANGS)})$"


def _replay_fields(**fields: object) -> list[tuple[str, str]]:
    """Serialize estimate-endpoint params as (name, value) pairs for hidden inputs."""
    out: list[tuple[str, str]] = []
    for name, val in fields.items():
        if val is None or val == "":
            continue
        out.append((name, str(val)))
    return out


def _form_context(
    request: Request,
    defaults_override: dict | None = None,
    import_source: str | None = None,
) -> dict:
    defaults = {
        "property_type": PropertyType.CIVILI.value,
        "fine_condition": FineCondition.ABITABILE.value,
        "outdoor": Outdoor.NONE.value,
        "construction_era": ConstructionEra.POSTWAR_BOOM.value,
        "orientation": Orientation.MIXED.value,
        "floor": 2,
        "total_floors": 5,
        "has_lift": True,
        "has_box": False,
        "has_second_bathroom": False,
        "surface_m2": "",
        "asking_price_eur": "",
        "address": "",
        "energy_class": "",
        "exposure": Exposure.STREET.value,
        "room_count": "",
    }
    if defaults_override:
        defaults.update({k: v for k, v in defaults_override.items() if v is not None})

    return {
        "property_types": [
            {"value": e.value, "hint": PROPERTY_TYPE_HINTS[e]} for e in PropertyType
        ],
        "fine_conditions": [e.value for e in FineCondition],
        "energy_classes": ["", *[e.value for e in EnergyClass]],
        "outdoors": [{"value": e.value, "label": OUTDOOR_LABELS[e]} for e in Outdoor],
        "construction_eras": [
            {"value": e.value, "label": CONSTRUCTION_ERA_LABELS[e]} for e in ConstructionEra
        ],
        "orientations": [{"value": e.value, "label": ORIENTATION_LABELS[e]} for e in Orientation],
        "exposures": [{"value": e.value, "label": EXPOSURE_LABELS[e]} for e in Exposure],
        "defaults": defaults,
        "import_source": import_source,
        "omi_semester": omi.semester(),
        "zone_count": len(omi.available_zones()),
    }


@app.get("/{lang}/about", response_class=HTMLResponse)
def about(request: Request, lang: str = FPath(pattern=_LANG_RE)) -> HTMLResponse:
    _set_locale(request, lang)
    return _tpl(
        request,
        "about.html",
        {
            "semester": omi.semester(),
            "zone_count": len(omi.available_zones()),
        },
        seo_route="about",
    )


@app.get("/{lang}/privacy", response_class=HTMLResponse)
def privacy(request: Request, lang: str = FPath(pattern=_LANG_RE)) -> HTMLResponse:
    _set_locale(request, lang)
    return _tpl(request, "privacy.html", seo_route="privacy")


# ---------------------------------------------------------------------------
# Purchase-cost calculator (stimmo.costs): what buying a Milan home costs on top of the price.
#
# Display only — all rates live in costs/rates.py and the arithmetic in costs/calculator.py;
# this layer parses the query string and renders. The per-language paths differ
# ("/it/costi-acquisto-casa-milano" vs "/en/milan/home-buying-costs"), so, like
# neighborhood_detail, one view is registered under two literal templates and one
# _SEO_ROUTES entry. A GET form works without JavaScript: the scenario lives in the URL.
# ---------------------------------------------------------------------------


def _today() -> date:
    """The date the cost calculator is read at: decides which benchmark ranges are past their
    review date. The one clock the calculator's web surface uses, so tests can freeze it."""
    return date.today()


def _costs_calculator_url(lang: str) -> str:
    """Canonical per-language path of the calculator, from the SEO registry so link targets
    can never drift from the route / sitemap definitions (same idea as neighborhood_url)."""
    return f"/{lang}{_SEO_ROUTES['purchase_costs'].suffixes[lang]}"


templates.env.globals["costs_calculator_url"] = _costs_calculator_url


@app.get("/it/costi-acquisto-casa-milano", response_class=HTMLResponse)
@app.get("/en/milan/home-buying-costs", response_class=HTMLResponse)
def purchase_costs(request: Request) -> HTMLResponse:
    lang = "it" if request.url.path.startswith("/it/") else "en"
    _set_locale(request, lang)
    # `price` present = the form was submitted. Bare URL = the worked example, so the
    # indexable page always carries real numbers; a submitted scenario is a per-visitor
    # variant of it and is kept out of the index (canonical stays the bare URL either way).
    submitted = "price" in request.query_params
    parsed = _costs_view.parse(
        request.query_params if submitted else _costs_view.EXAMPLE_VALUES, _today()
    )
    costs = _costs_view.build_context(parsed, _today())
    costs.update(_costs_view.methodology(), calculator_url=_costs_calculator_url(lang))
    return _tpl(
        request,
        "costs.html",
        {"costs": costs, "is_example": not submitted, "noindex": submitted},
        seo_route="purchase_costs",
    )


# ---------------------------------------------------------------------------
# WP-7: programmatic OMI zone pages (docs/distribution-plan.md, Phase C).
#
# Display-only pages sourced entirely from bundled data (zones.list_zones(),
# omi.zone_quotes/zone_price_index, history.series). No pricing/adjustment
# logic here — that stays in valuation/adjustments.py, per the tuning-surface
# invariant.
# ---------------------------------------------------------------------------

_ZONE_CODE_RE = r"^[A-Za-z0-9]{1,10}$"


@app.get("/{lang}/zones", response_class=HTMLResponse)
def zones_index(request: Request, lang: str = FPath(pattern=_LANG_RE)) -> HTMLResponse:
    _set_locale(request, lang)
    price_index = omi.zone_price_index()
    fascia_index = omi.zone_fascia_index()

    groups: dict[str, list[dict]] = {}
    for code, descr in zones.list_zones():
        fascia = fascia_index.get(code, code[0])
        band = price_index.get(code)
        groups.setdefault(fascia, []).append(
            {
                "code": code,
                "descr": descr,
                "eur_m2_min": band[0] if band else None,
                "eur_m2_max": band[1] if band else None,
                "neighborhoods": neighborhoods.neighborhoods_for_zone(code),
            }
        )
    for group in groups.values():
        group.sort(key=lambda z: z["code"])

    return _tpl(
        request,
        "zones_index.html",
        {
            "fascia_groups": sorted(groups.items()),
            "zone_count": sum(len(g) for g in groups.values()),
            # R6 (2026-09-23 SEO review): how many of those zones actually carry a
            # bundled Compr_min/max quotation this semester (today 42 of 43 — R2
            # has a polygon but no compravendita rows). Computed, never hard-coded,
            # so it follows every OMI refresh with no template/code change.
            "quoted_zone_count": sum(1 for g in groups.values() for z in g if z["eur_m2_min"]),
            "semester": omi.semester(),
        },
        seo_route="zones_index",
    )


@app.get("/{lang}/zones/{code}", response_class=HTMLResponse)
def zone_detail(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    code: str = FPath(pattern=_ZONE_CODE_RE),
) -> HTMLResponse:
    _set_locale(request, lang)
    zone_names = dict(zones.list_zones())
    if code not in zone_names:
        raise HTTPException(status_code=404, detail="Unknown OMI zone")

    fascia = omi.zone_fascia_index().get(code, code[0])
    return _tpl(
        request,
        "zone_detail.html",
        {
            "zone_code": code,
            "zone_name": zone_names[code],
            "fascia": fascia,
            "quotes": omi.zone_quotes(code),
            "history_series": history.series(code, PropertyType.CIVILI, OmiCondition.NORMALE),
            "semester": omi.semester(),
            "parent_neighborhoods": neighborhoods.neighborhoods_for_zone(code),
        },
        seo_route="zone_detail",
        seo_params={"code": code},
    )


# ---------------------------------------------------------------------------
# WP-8: neighborhood price pages — colloquial-name landing pages layered on top
# of the OMI zone pages above via data/neighborhoods.py.
#
# Per-language slugs mean the it/en URLs don't share a path shape ("/milano/
# {slug}-prezzi-al-mq" vs "/milan/{slug}-property-prices"), so this needs two
# literal FastAPI route templates — registered on the SAME view function via two
# stacked decorators below, so there's exactly one physical endpoint name and
# exactly one _SEO_ROUTES entry (see test_every_html_endpoint_has_a_seo_decision
# in tests/test_seo.py). `lang` is recovered from the matched literal prefix,
# not a path parameter — no {lang} placeholder exists in either template.
#
# No pricing logic here: _neighborhood_price_band/_neighborhood_midpoint only
# read data/omi.py's already-computed OMI bands and take min/max/mean across a
# neighborhood's zone(s) for display — the tuning surface stays entirely in
# valuation/adjustments.py.
# ---------------------------------------------------------------------------

_NEIGHBORHOOD_SLUG_RE = r"^[a-z0-9]+(-[a-z0-9]+)*$"


def _neighborhood_price_band(n: neighborhoods.Neighborhood) -> tuple[float, float] | None:
    """Min-of-mins / max-of-maxes €/m² (Abitazioni civili, condition NORMALE) across
    a neighborhood's OMI zone(s). None if none of its zones have a bundled quote."""
    price_index = omi.zone_price_index()
    bands = [price_index[code] for code in n.zone_codes if code in price_index]
    if not bands:
        return None
    return min(b[0] for b in bands), max(b[1] for b in bands)


def _neighborhood_midpoint(n: neighborhoods.Neighborhood) -> float | None:
    band = _neighborhood_price_band(n)
    return (band[0] + band[1]) / 2 if band else None


def _surface_band_rows(band: tuple[float, float]) -> list[dict]:
    """One row per room-count term for the hub
    type-section, pairing `surface_bands.ROOM_COUNT_SURFACE_BANDS` with the
    price range it implies against this neighborhood's OMI band. Pure display
    glue — no valuation logic, no `adjustments.py` involved."""
    return [
        {
            "term": row.term,
            "surface_min": row.surface_min,
            "surface_max": row.surface_max,
            "optional": row.optional,
            "price_range": _surface_bands.price_range_for_row(row, band),
        }
        for row in _surface_bands.ROOM_COUNT_SURFACE_BANDS
    ]


def _nearby_neighborhoods(n: neighborhoods.Neighborhood, count: int = 3) -> list[dict]:
    """The `count` other curated neighborhoods whose €/m² midpoint sits closest to
    `n`'s.

    Picked by price proximity rather than zone-polygon adjacency: stimmo has no
    neighborhood-to-neighborhood adjacency graph (only zone polygons), and "closest
    by price" is exactly the comparison a buyer weighing this neighborhood wants —
    "where else, at a similar level, should I also look?"
    """
    target = _neighborhood_midpoint(n)
    if target is None:
        return []
    scored: list[tuple[float, neighborhoods.Neighborhood, float]] = []
    for other in neighborhoods.list_neighborhoods():
        if other is n:
            continue
        mid = _neighborhood_midpoint(other)
        if mid is not None:
            scored.append((abs(mid - target), other, mid))
    scored.sort(key=lambda s: s[0])
    return [{"neighborhood": other, "eur_m2_mid": mid} for _dist, other, mid in scored[:count]]


# The guides a hub links to, in this order: the pillar, then the costs guide.
_HUB_GUIDE_SLUGS: tuple[str, ...] = (guides.PILLAR_SLUG, _costs_view.COSTS_GUIDE_SLUG)


def _hub_guide_links(lang: str) -> list[dict[str, str]]:
    """`{"url", "h1"}` for each hub guide whose file exists, in `_HUB_GUIDE_SLUGS` order. Empty
    in English (the guides are Italian only, as for costs_guide_link) and with no guide file.
    The anchor text is the guide's own h1, which is content, not a UI string."""
    if lang != "it":
        return []
    return [
        {"url": _guide_path(g.slug), "h1": g.h1}
        for g in (guides.guide_for_slug(slug) for slug in _HUB_GUIDE_SLUGS)
        if g is not None
    ]


def _render_neighborhood_detail(request: Request, lang: str, slug: str) -> HTMLResponse:
    _set_locale(request, lang)
    n = neighborhoods.neighborhood_for_slug(slug, lang)
    if n is None:
        raise HTTPException(status_code=404, detail="Unknown neighborhood")

    zone_names = dict(zones.list_zones())
    band = _neighborhood_price_band(n)
    ntn_quarter, ntn_distribution = ntn.latest_bucket_distribution()
    # <title> and meta description (web/hub_meta.py): the band through the same number
    # formatter the page body uses, the semester through fmt_semester, both in this locale.
    band_label = _hub_meta.format_band(_fmt_num(band[0]), _fmt_num(band[1])) if band else None
    semester_label = fmt_semester(omi.semester())
    return _tpl(
        request,
        "neighborhood_detail.html",
        {
            "n": n,
            "band": band,
            "spans_multiple_zones": len(n.zone_codes) > 1,
            "city_avg_eur_m2": omi.citywide_average(),
            "nearby": _nearby_neighborhoods(n),
            "shared_zones": neighborhoods.shared_zones(n),
            "zone_names": zone_names,
            "blurb": n.blurb_it if lang == "it" else n.blurb_en,
            "semester": omi.semester(),
            # Room-count section: "quanto costa un bilocale /
            # trilocale / quadrilocale" section. Absent entirely (None, not an
            # empty list) when this neighborhood has no bundled OMI band — the
            # section renders only where there is a real band.
            "surface_band_rows": _surface_band_rows(band) if band else None,
            "ntn_size_distribution": ntn_distribution if band else None,
            "ntn_latest_quarter": ntn_quarter,
            # Same both-blurbs condition the sitemap gate uses (see the
            # neighborhood_detail registration above) — a slug failing it is
            # served noindex,follow by base.html so it stays crawlable and
            # linked without being indexed as a thin/near-duplicate page.
            # 2026-09-23 SEO review, R3.
            "noindex": not (n.blurb_it and n.blurb_en),
            "hub_title": _hub_meta.hub_title(n.name, band_label, semester_label, lang),
            "hub_description": _hub_meta.hub_description(n.name, band_label, semester_label, lang),
            "guide_links": _hub_guide_links(lang),
        },
        seo_route="neighborhood_detail",
        seo_params={"slug_it": n.slug_it, "slug_en": n.slug_en},
    )


@app.get("/it/milano/{slug}-prezzi-al-mq", response_class=HTMLResponse)
@app.get("/en/milan/{slug}-property-prices", response_class=HTMLResponse)
def neighborhood_detail(
    request: Request, slug: str = FPath(pattern=_NEIGHBORHOOD_SLUG_RE)
) -> HTMLResponse:
    lang = "it" if request.url.path.startswith("/it/") else "en"
    return _render_neighborhood_detail(request, lang, slug)


# ---------------------------------------------------------------------------
# Editorial guides (data/guides.py): Markdown from the content directory, Italian only.
#
# One literal route, no {lang} placeholder, because there is no English guide: /en/guide/{slug},
# /it/guide and /it/guide/ fall through to bare_path_redirect, which 404s a lang-prefixed path
# no route claims. A slug with no file is a plain 404 too: never an empty page and never a
# noindex placeholder (a crawlable thin page gets indexed anyway). The slug is only ever looked
# up among the loaded guides, never turned into a path.
# ---------------------------------------------------------------------------


def _absolute_url(request: Request, path: str) -> str:
    """`path` on the request's own scheme and host, as _seo_urls builds its canonicals."""
    return f"{request.url.scheme}://{request.url.netloc}{path}"


@app.get("/it/guide/{slug}", response_class=HTMLResponse)
def guide_detail(request: Request, slug: str) -> HTMLResponse:
    guide = guides.guide_for_slug(slug)
    if guide is None:
        raise HTTPException(status_code=404, detail="Unknown guide")
    _set_locale(request, "it")

    canonical = _absolute_url(request, _guide_path(slug))
    trail = [("stimmo", _absolute_url(request, "/it/"))]
    # The pillar joins the trail only while its file exists, so it never points at a 404.
    pillar = guides.guide_for_slug(guides.PILLAR_SLUG)
    if pillar is not None and pillar.slug != guide.slug:
        trail.append((pillar.h1, _absolute_url(request, _guide_path(pillar.slug))))
    trail.append((guide.h1, canonical))

    return _tpl(
        request,
        "guide.html",
        {
            "guide": guide,
            "body_html": _guide_view.render_body(guide),
            "updated_display": _labels.date_str(guide.updated),
            "article_ld": _guide_view.article_json_ld(
                guide, canonical, str(request.base_url) + "#organization"
            ),
            "breadcrumb_ld": _guide_view.breadcrumb_json_ld(trail),
            # The calculator page carries the same note and the same issue form.
            "report_issue_url": (
                f"{_costs_view.REPORT_ISSUE_URL}&title={quote('[Correzione] ' + slug, safe='[]')}"
            ),
        },
        seo_route="guide_detail",
        seo_params={"slug": slug},
    )


@app.get("/{lang}/", response_class=HTMLResponse)
def form(request: Request, lang: str = FPath(pattern=_LANG_RE)) -> HTMLResponse:
    _set_locale(request, lang)
    ctx = _form_context(request)
    return _tpl(request, "form.html", ctx, seo_route="form")


def _find_listing(node: dict | list | None, depth: int = 0) -> dict | None:
    if depth > 14 or not node:
        return None
    if isinstance(node, dict) and "price" in node and "location" in node and "typology" in node:
        return node
    if isinstance(node, list):
        for x in node:
            hit = _find_listing(x, depth + 1)
            if hit:
                return hit
    elif isinstance(node, dict):
        for v in node.values():
            hit = _find_listing(v, depth + 1)
            if hit:
                return hit
    return None


@app.get("/{lang}/import", response_class=HTMLResponse)
def import_get(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    src: str = "",
    v: str = "1",
    p: str = "",
) -> HTMLResponse:
    _set_locale(request, lang)
    if src not in _IMPORT_REGISTRY or not p:
        return _error(request, [_("Invalid import request")])

    try:
        padded = p + "=" * (-len(p) % 4)
        raw = base64.urlsafe_b64decode(padded)
        if len(raw) > 32_768:
            return _error(request, [_("Payload too large")])
        payload = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return _error(request, [_("Malformed import payload")])

    prefill = _IMPORT_REGISTRY[src](payload)
    ctx = _form_context(request, prefill, import_source=src)
    return _tpl(request, "form.html", ctx)


@app.post("/{lang}/import", response_class=HTMLResponse)
def import_post(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    src: str = Form("immobiliare"),
    html: str = Form(""),
) -> HTMLResponse:
    _set_locale(request, lang)
    if src not in _IMPORT_REGISTRY or not html:
        return _error(request, [_("Missing source or HTML content")])

    if len(html) > 256_000:
        return _error(request, [_("Pasted HTML too large")])

    m = re.search(
        r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if not m:
        return _error(request, [_("Could not find listing data in pasted HTML")])

    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return _error(request, [_("Could not parse listing data")])

    listing = _find_listing(data)
    if not listing:
        return _error(request, [_("Could not locate listing fields in pasted data")])

    prefill = _IMPORT_REGISTRY[src](listing)
    ctx = _form_context(request, prefill, import_source=src)
    return _tpl(request, "form.html", ctx)


@app.get("/{lang}/bookmarklet", response_class=HTMLResponse)
def bookmarklet_page(request: Request, lang: str = FPath(pattern=_LANG_RE)) -> HTMLResponse:
    _set_locale(request, lang)
    js_path = STATIC_DIR / "bookmarklet.js"
    if not js_path.exists():
        return _error(request, [_("Bookmarklet not available")])

    js_src = js_path.read_text()
    stimmo_base = str(request.base_url).rstrip("/")
    alert_str = _("stimmo: could not find listing data on this page")
    js_src = js_src.replace("'https://stimmo.it'", f"'{stimmo_base}'")
    js_src = js_src.replace("'__STIMMO_LANG__'", f"'{lang}'")
    js_src = js_src.replace("'__STIMMO_ALERT__'", json.dumps(alert_str))

    bookmarklet_href = "javascript:" + re.sub(r"\s+", " ", js_src).strip()
    return _tpl(
        request, "bookmarklet.html", {"bookmarklet_href": bookmarklet_href}, seo_route="bookmarklet"
    )


# Hard wall-clock budget for the amenity lookup inside POST /{lang}/estimate.  Past it the
# page renders without amenities (status "deferred") and finishes client-side.
AMENITY_BUDGET_S = 5.0


def _client_coords(lat: str, lon: str) -> tuple[float, float] | None:
    """Coordinates the browser already holds from the address autocomplete, or None.

    Accepted only when both parse as finite floats AND fall inside the Milano comune
    (zone point-in-polygon); anything else makes the handler geocode as before.
    """
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(la) and math.isfinite(lo)):
        return None
    return (la, lo) if zones.zone_for_point(la, lo) is not None else None


def _build_result_context(
    request: Request,
    lang: str,
    prop: Property,
    lat: float,
    lon: float,
    amen: AmenityScore,
    quote: OmiQuote,
    zone_code: str,
    amenity_status: str = "ok",
    amenity_error: str | None = None,
) -> dict:
    """Build the full template context for result.html from resolved inputs.

    Shared by the live estimate POST path and the share-token GET path so the
    engine, history, NTN, gauge, and share-URL logic stay in one place.  Callers
    own the zone lookup and OMI quote fetch (their error handling differs) and
    pass the resolved ``quote``/``zone_code`` in.
    """
    est = engine.estimate(prop, quote, amen)
    series = history.series(zone_code, prop.property_type, prop.omi_condition)
    ntn_total = ntn.total_quarters(last_n=8)
    bucket_label, ntn_bucket = ntn.by_bucket_quarters(prop.surface_m2, last_n=8)
    bucket_by_q = {p_.quarter: p_.ntn for p_ in ntn_bucket}

    asking = prop.asking_price_eur
    verdict_high = est.ask_range_high_eur * HIGH_TOL
    g_lo = min(est.ask_range_low_eur, est.range_low_eur) * 0.92
    g_hi = max(verdict_high, asking, est.range_high_eur) * 1.06

    def _x(v: float) -> float:
        return (v - g_lo) / (g_hi - g_lo) * 100

    gauge = {
        "omi_band": {
            "left": _x(est.range_low_eur),
            "width": _x(est.range_high_eur) - _x(est.range_low_eur),
        },
        "ask_band": {
            "left": _x(est.ask_range_low_eur),
            "width": _x(verdict_high) - _x(est.ask_range_low_eur),
        },
        "ticks": [
            {"label": _("OMI low"), "value": est.range_low_eur, "x": _x(est.range_low_eur)},
            {"label": _("Ask low"), "value": est.ask_range_low_eur, "x": _x(est.ask_range_low_eur)},
            {"label": _("Ask mid"), "value": est.ask_range_mid_eur, "x": _x(est.ask_range_mid_eur)},
            {"label": _("OMI high"), "value": est.range_high_eur, "x": _x(est.range_high_eur)},
            {"label": _("Ask high"), "value": verdict_high, "x": _x(verdict_high)},
        ],
        "asking_x": _x(asking),
    }

    # Build absolute share URL (works behind Cloudflare: use request.base_url for scheme+host).
    # New path: store the blob and emit a short /s/<id> link (no /{lang}/ prefix, D4).
    # The legacy long-token encode() is retained for the fallback decode path (D5).
    # A "deferred" page shows an estimate that excludes the amenity adjustment and is about
    # to be replaced by the full one, so it gets no share link: a link must reflect the
    # verdict the visitor finally sees, and the replacement page mints it.
    share_url = og_image_url = token = None
    if amenity_status != "deferred":
        blob = _share.encode_blob(prop, lat, lon, amen)
        share_id = _share_store.put(blob)
        base = str(request.base_url).rstrip("/")
        share_url = f"{base}/s/{share_id}"
        og_image_url = f"{base}/og/{share_id}.png"
        # Legacy token kept for the retained /{lang}/s/{token} route (D5).
        token = _share.encode(prop, lat, lon, amen)

    return {
        "p": prop,
        "est": est,
        "lat": lat,
        "lon": lon,
        "history_series": series,
        "ntn_total": ntn_total,
        "bucket_label": bucket_label,
        "bucket_by_q": bucket_by_q,
        "amenity_status": amenity_status,
        "amenity_error": amenity_error,
        "semester_months_old": _semester_months_old(est.omi_quote.semester),
        "gauge": gauge,
        "share_url": share_url,
        "og_image_url": og_image_url,
        "token": token,
        "costs": _costs_view.result_page_context(prop, _costs_calculator_url(lang), _today()),
    }


@app.post("/{lang}/estimate", response_class=HTMLResponse)
def estimate(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    address: str = Form(...),
    surface_m2: float = Form(...),
    property_type: str = Form(...),
    fine_condition: str = Form(...),
    floor: int = Form(...),
    total_floors: int = Form(...),
    has_lift: str = Form("off"),
    energy_class: str = Form(""),
    outdoor: str = Form(Outdoor.NONE.value),
    has_box: str = Form("off"),
    construction_era: str = Form(ConstructionEra.POSTWAR_BOOM.value),
    orientation: str = Form(Orientation.MIXED.value),
    exposure: str = Form(Exposure.STREET.value),
    has_second_bathroom: str = Form("off"),
    room_count: int | None = Form(None),
    asking_price_eur: float = Form(...),
    omi_condition_override: str = Form(""),
    lat: str = Form(""),
    lon: str = Form(""),
) -> HTMLResponse:
    _set_locale(request, lang)

    try:
        fine = FineCondition(fine_condition)
        if omi_condition_override:
            omi_cond = OmiCondition(omi_condition_override)
        else:
            omi_cond = derive_omi_condition(fine)
        prop = Property(
            address=address.strip(),
            surface_m2=surface_m2,
            property_type=PropertyType(property_type),
            omi_condition=omi_cond,
            fine_condition=fine,
            floor=floor,
            total_floors=total_floors,
            has_lift=has_lift == "on",
            energy_class=EnergyClass(energy_class) if energy_class else None,
            outdoor=Outdoor(outdoor),
            has_box=has_box == "on",
            construction_era=ConstructionEra(construction_era),
            orientation=Orientation(orientation),
            exposure=Exposure(exposure),
            has_second_bathroom=has_second_bathroom == "on",
            room_count=room_count if room_count and room_count > 0 else None,
            asking_price_eur=asking_price_eur,
        )
    except (ValidationError, ValueError) as e:
        return _error(request, [str(e)])

    client = _client_coords(lat, lon)
    if client is not None:
        lat_f, lon_f = client
    else:
        try:
            lat_f, lon_f = geocode.geocode(prop.address)
        except LookupError as e:
            return _error(request, [_("Geocoding failed: %(e)s") % {"e": e}])
    lat_s, lon_s = f"{lat_f:.6f}", f"{lon_f:.6f}"  # for the replay forms

    z = zones.zone_for_point(lat_f, lon_f)
    if z is None:
        return _error(request, [_("Address is outside the Milano comune — no OMI zone.")])
    zone_code, zone_name = z

    if not omi_condition_override:
        available = omi.available_conditions(zone_code, prop.property_type)
        if available and prop.omi_condition not in available:
            return _tpl(
                request,
                "omi_alternatives.html",
                {
                    "requested_condition": prop.omi_condition.value,
                    "fine_condition": prop.fine_condition.value,
                    "zone_code": zone_code,
                    "zone_name": zone_name,
                    "available_conditions": [c.value for c in available],
                    "form_fields": _replay_fields(
                        address=prop.address,
                        surface_m2=surface_m2,
                        property_type=property_type,
                        fine_condition=fine_condition,
                        floor=floor,
                        total_floors=total_floors,
                        has_lift=has_lift,
                        energy_class=energy_class,
                        outdoor=outdoor,
                        has_box=has_box,
                        construction_era=construction_era,
                        orientation=orientation,
                        exposure=exposure,
                        has_second_bathroom=has_second_bathroom,
                        room_count=room_count,
                        asking_price_eur=asking_price_eur,
                        lat=lat_s,
                        lon=lon_s,
                    ),
                },
            )

    try:
        quote = omi.lookup(zone_code, prop.property_type, prop.omi_condition)
    except LookupError as e:
        return _error(request, [_("OMI lookup failed: %(e)s") % {"e": e}])
    quote.zone_descr = zone_name

    # Bounded wait: if Overpass is slow the page renders now, without the amenity
    # adjustment, and the browser finishes it (see result.html / api_amenities_status).
    res_status, res_score, amenity_error = amenities.resolve(lat_f, lon_f, AMENITY_BUDGET_S)
    _metrics.ESTIMATE_AMENITY.labels(status=res_status).inc()
    amenity_status = "ok" if res_status in ("ok", "cached") else res_status
    amen = res_score if res_score is not None else AmenityScore()

    ctx = _build_result_context(
        request,
        lang,
        prop,
        lat_f,
        lon_f,
        amen,
        quote,
        zone_code,
        amenity_status=amenity_status,
        amenity_error=amenity_error,
    )
    if _costs_view.interest_enabled():
        ctx["dossier_interest"] = True
        _metrics.DOSSIER_INTEREST.labels(event="view", lang=lang).inc()
    return _tpl(request, "result.html", ctx)


@app.get("/{lang}/s/{token}", response_class=HTMLResponse)
def share_view(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    token: str = FPath(min_length=1),
) -> HTMLResponse:
    """Decode a share token and render result.html without hitting live services.

    Legacy route retained indefinitely (D5).  New short links use share_view_short.
    """
    _set_locale(request, lang)
    try:
        prop, lat, lon, amen = _share.decode(token)
    except _share.ShareTokenError:
        _metrics.SHARE_EVENTS.labels(event="open", outcome="invalid").inc()
        return _error(request, [_("Invalid or expired share link.")])

    z = zones.zone_for_point(lat, lon)
    if z is None:
        _metrics.SHARE_EVENTS.labels(event="open", outcome="error").inc()
        return _error(request, [_("Address is outside the Milano comune — no OMI zone.")])
    zone_code, zone_name = z

    try:
        quote = omi.lookup(zone_code, prop.property_type, prop.omi_condition)
    except LookupError as e:
        _metrics.SHARE_EVENTS.labels(event="open", outcome="error").inc()
        return _error(request, [_("OMI lookup failed: %(e)s") % {"e": e}])
    quote.zone_descr = zone_name

    ctx = _build_result_context(request, lang, prop, lat, lon, amen, quote, zone_code)
    ctx["is_shared_view"] = True
    _metrics.SHARE_EVENTS.labels(event="open", outcome="ok").inc()
    return _tpl(request, "result.html", ctx)


@app.get("/s/{id}", response_class=HTMLResponse)
def share_view_short(
    request: Request,
    id: str = FPath(min_length=1),
) -> HTMLResponse:
    """Lang-free short share route (D4).  Negotiate locale: cookie → Accept-Language → it_IT."""
    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG.get(locale, "it")
    _set_locale(request, lang)

    try:
        prop, lat, lon, amen = _share.resolve(id, _share_store)
        # Determine which path resolve() took without a second store read:
        # short+alnum ids that exist in the store go through the store path;
        # everything else is the legacy decode path.
        _is_short_alnum = len(id) <= 10 and id.isalnum()
        _resolve_path = "store" if _is_short_alnum else "legacy"
    except _share.ShareTokenError:
        _metrics.SHARE_EVENTS.labels(event="open", outcome="invalid").inc()
        _metrics.SHARE_RESOLVE.labels(path="miss").inc()
        return _error(request, [_("Invalid or expired share link.")])

    _metrics.SHARE_RESOLVE.labels(path=_resolve_path).inc()

    z = zones.zone_for_point(lat, lon)
    if z is None:
        _metrics.SHARE_EVENTS.labels(event="open", outcome="error").inc()
        return _error(request, [_("Address is outside the Milano comune — no OMI zone.")])
    zone_code, zone_name = z

    try:
        quote = omi.lookup(zone_code, prop.property_type, prop.omi_condition)
    except LookupError as e:
        _metrics.SHARE_EVENTS.labels(event="open", outcome="error").inc()
        return _error(request, [_("OMI lookup failed: %(e)s") % {"e": e}])
    quote.zone_descr = zone_name

    ctx = _build_result_context(request, lang, prop, lat, lon, amen, quote, zone_code)
    ctx["is_shared_view"] = True
    _metrics.SHARE_EVENTS.labels(event="open", outcome="ok").inc()
    return _tpl(request, "result.html", ctx)


@app.get("/og/{token}.png")
def og_image(token: str) -> Response:
    """Render a 1200×630 branded OG image.

    Accepts both short store ids and legacy long tokens (dual-path via resolve, D5).
    """
    try:
        prop, _lat, _lon, amen = _share.resolve(token, _share_store)
        _is_short_alnum = len(token) <= 10 and token.isalnum()
        _resolve_path = "store" if _is_short_alnum else "legacy"
    except _share.ShareTokenError as exc:
        _metrics.SHARE_EVENTS.labels(event="og_render", outcome="invalid").inc()
        _metrics.SHARE_RESOLVE.labels(path="miss").inc()
        raise HTTPException(status_code=404, detail="Invalid share token") from exc

    _metrics.SHARE_RESOLVE.labels(path=_resolve_path).inc()

    # Recompute estimate for the image (zone + OMI lookup — cheap, bundled data)
    z = zones.zone_for_point(_lat, _lon)
    if z is None:
        _metrics.SHARE_EVENTS.labels(event="og_render", outcome="error").inc()
        raise HTTPException(status_code=404, detail="Address outside Milano comune")
    zone_code, zone_name = z

    try:
        quote = omi.lookup(zone_code, prop.property_type, prop.omi_condition)
    except LookupError as exc:
        _metrics.SHARE_EVENTS.labels(event="og_render", outcome="error").inc()
        raise HTTPException(status_code=404, detail="OMI lookup failed") from exc
    quote.zone_descr = zone_name

    est = engine.estimate(prop, quote, amen)

    png_bytes = _ogimage.render(est, prop)
    _metrics.SHARE_EVENTS.labels(event="og_render", outcome="ok").inc()
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400, immutable"},
    )


@app.post("/{lang}/dossier-interest", status_code=204)
def dossier_interest(request: Request, lang: str = FPath(pattern=_LANG_RE)) -> Response:
    """Anonymous interest counter for a feature that is not available yet.

    Counts one click and returns 204 — no body in, no body out, no cookie, no identifier
    read or stored. Inert unless STIMMO_DOSSIER_INTEREST is set (404 otherwise, so a stray
    POST cannot move the counter). Same-origin only: a browser that marks the request
    cross-site is refused.
    """
    if not _costs_view.interest_enabled():
        raise HTTPException(status_code=404)
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(status_code=403)
    _metrics.DOSSIER_INTEREST.labels(event="click", lang=lang).inc()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@app.get("/{lang}/api/amenities/status")
def api_amenities_status(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    lat: float = 0.0,
    lon: float = 0.0,
) -> Response:
    """Non-blocking poll for a "deferred" result page: ``pending`` | ``ok`` | ``failed``.

    JSON only, no pricing: once it says ``ok`` (or ``failed``) the page re-POSTs its own
    form to ``/{lang}/estimate``, which now hits the warm cache and runs the engine.
    Not HTML, so it needs no SEO decision; the metrics route label is this function's name.
    """
    _set_locale(request, lang)
    if not (math.isfinite(lat) and math.isfinite(lon)) or zones.zone_for_point(lat, lon) is None:
        raise HTTPException(status_code=400)
    status, _score, error = amenities.peek(lat, lon)
    body: dict = {"status": status}
    if error:
        body["error"] = error
    return Response(
        content=json.dumps(body),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/{lang}/api/amenities")
def api_amenities(
    request: Request,
    lang: str = FPath(pattern=_LANG_RE),
    lat: float = 0.0,
    lon: float = 0.0,
) -> Response:
    _set_locale(request, lang)
    try:
        score = amenities.fetch_amenities(lat, lon)
    except amenities.AmenityFetchError as e:
        return Response(
            content=json.dumps({"status": "failed", "error": str(e), "attempts": e.attempts}),
            media_type="application/json",
        )
    except Exception as e:
        return Response(
            content=json.dumps({"status": "failed", "error": str(e), "attempts": 1}),
            media_type="application/json",
        )
    html = templates.env.get_template("_amenity_card.html").render(score=score)
    return Response(
        content=json.dumps({"status": "ok", "score": score.model_dump(), "html": html}),
        media_type="application/json",
    )


@app.api_route("/{path:path}", methods=["GET", "HEAD"])
def bare_path_redirect(request: Request, path: str) -> RedirectResponse:
    # Redirect bare paths (e.g. /about) to the negotiated locale prefix.
    # Paths already carrying a lang prefix that didn't match a real route
    # must 404 here — otherwise we'd loop /it/foo → /it/it/foo → ...
    first = path.split("/", 1)[0]
    if first in SUPPORTED_LANGS:
        raise HTTPException(status_code=404)

    cookie = request.cookies.get("stimmo_lang")
    accept_lang = request.headers.get("Accept-Language")
    locale = negotiate_locale(cookie, accept_lang)
    lang = LOCALE_TO_LANG[locale]
    qs = request.url.query
    target = f"/{lang}/{path}"
    if qs:
        target += f"?{qs}"
    return RedirectResponse(target, status_code=301)


# ---------------------------------------------------------------------------
# Top-level ASGI dispatcher: exact-match /mcp → MCP, everything else → FastAPI.
#
# MCP Streamable HTTP is a single endpoint (GET for SSE, POST for JSON-RPC) —
# the spec defines no sub-paths under it, so exact-match is sufficient and
# forward-stable. We avoid app.mount("/mcp", ...) because Starlette's Mount
# strips the prefix and 307-redirects bare /mcp to /mcp/, which some MCP
# clients don't follow on POST. Forwarding the scope verbatim sidesteps both.
# ---------------------------------------------------------------------------


async def _dispatch(scope, receive, send):
    if scope.get("type") in ("http", "websocket") and scope.get("path") == "/mcp":
        # Hard-code endpoint name so the metrics middleware labels this branch "mcp".
        scope["endpoint"] = type("_mcp_endpoint", (), {"__name__": "mcp"})()
        await _mcp_asgi_app(scope, receive, send)
        return
    await app(scope, receive, send)


# ---------------------------------------------------------------------------
# Baseline security headers, applied at the same ASGI layer as the metrics
# middleware so every response — including the /mcp branch above — carries
# them, not just FastAPI-routed ones.
#
# The CSP is scoped to what this app actually loads, verified by grepping
# web/templates/ and web/static/ rather than guessed:
#   - script-src/style-src need 'unsafe-inline': form.html, result.html,
#     zone_detail.html and bookmarklet.html all carry real inline <script>
#     logic (not just the application/ld+json blocks, which CSP never
#     restricts), and base.html's @font-face/theme rules are an inline
#     <style> block. There's no nonce plumbing through Jinja today, so
#     'unsafe-inline' is the honest policy rather than one that breaks pages.
#   - img-src needs 'data:': vendor/leaflet/leaflet.js embeds a 1x1
#     data:image/gif fallback used by its drag handling.
#   - img-src needs https://*.basemaps.cartocdn.com: the Leaflet tile layers
#     in form.html, result.html and zone_detail.html point at Carto's
#     {s}.basemaps.cartocdn.com subdomains.
#   - script-src/connect-src include Cloudflare's beacon
#     (static.cloudflareinsights.com / cloudflareinsights.com) because
#     base.html emits it when STIMMO_CF_BEACON_TOKEN is set; harmless to list
#     even when the token is unset and the tag never renders.
#   - No Google Fonts origin: fonts are self-hosted under /static/fonts
#     (see the @font-face rules in base.html) — grepped for and absent.
#   - connect-src beyond 'self' is not needed for the app's own fetches
#     (/api/geocode, /api/zones.geojson, /api/amenities, costs form submit)
#     since those are same-origin; Nominatim/Overpass calls happen
#     server-side (data/geocode.py, data/amenities.py), never from the
#     browser.
#   - frame-ancestors 'none' and object-src 'none': no legitimate framing or
#     plugin content anywhere in the templates.
# ---------------------------------------------------------------------------

_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://static.cloudflareinsights.com; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https://*.basemaps.cartocdn.com; "
    "font-src 'self'; "
    "connect-src 'self' https://cloudflareinsights.com; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "object-src 'none'"
)

_SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"strict-transport-security", b"max-age=31536000; includeSubDomains"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"content-security-policy", _CSP.encode()),
]


def _with_security_headers(app_callable: Callable) -> Callable:
    """Wrap an ASGI callable so every HTTP response carries the headers above.

    Same shape as metrics.instrument: only acts on scope["type"] == "http" and
    intercepts "http.response.start" to append headers, leaving status code and
    body untouched.
    """

    async def _wrapped(scope, receive, send):
        if scope.get("type") != "http":
            await app_callable(scope, receive, send)
            return

        async def _send(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).extend(_SECURITY_HEADERS)
            await send(message)

        await app_callable(scope, receive, _send)

    return _wrapped


application = _metrics.instrument(_with_security_headers(_dispatch))


def _error(request: Request, errors: list[str]) -> HTMLResponse:
    # Not routed through _tpl(): callers (import/share/estimate handlers, all in
    # _SEO_MIRRORED_ENDPOINTS) render this for a 400 on their own path, so the
    # route=None fallback in _seo_urls — mirror the current path across languages —
    # is exactly the right, consistent behaviour here too.
    locale = getattr(request.state, "locale", "it_IT")
    lang = LOCALE_TO_LANG.get(locale, "it")
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "lang": lang,
            "locale": locale,
            "errors": errors,
            **_seo_urls(request, lang),
        },
        status_code=400,
    )
