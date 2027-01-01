# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).


First public release. Milan-only OMI fair-price estimator with FastAPI + Jinja
front end, OSM amenity counting via Overpass, and Nominatim geocoding.

## v0.25.8 (2027-01-01)

### Fix

- **costs**: apply the 2027 budget law to the bonus and Consap date (#174)

## v0.25.7 (2026-12-28)

## v0.25.6 (2026-12-28)

## v0.25.5 (2026-12-27)

## v0.25.4 (2026-12-26)

## v0.25.3 (2026-12-26)

## v0.25.2 (2026-12-18)

## v0.25.1 (2026-12-18)

## v0.25.0 (2026-12-08)

### Feat

- **web**: hub titles/descriptions from the OMI band, hub → guide links, header calculator link (#126)

### Fix

- **security**: patch the production image and alert on a red post-release scan (#127)

## v0.24.4 (2026-12-05)

### Fix

- **ci**: make the release loop independent of cron, Cloudflare and workflow_run gaps (#121)

## v0.24.3 (2026-12-04)

## v0.24.2 (2026-11-15)

## v0.24.1 (2026-11-15)

## v0.24.0 (2026-11-14)

### Feat

- **data**: update bundled OMI quotations to 2026-1
- **data**: add OMI history backfill and semester override

## v0.23.6 (2026-11-09)

### Perf

- **estimate**: cap amenity lookup at 5 s and add opt-in bundled OSM amenities (#87)

## v0.23.5 (2026-11-02)

## v0.23.4 (2026-10-31)

## v0.23.3 (2026-10-24)

## v0.23.2 (2026-10-22)

## v0.23.1 (2026-10-15)

## v0.23.0 (2026-10-13)

### Feat

- **web**: disclose AI assistance on guides
- **web**: link IT calculator to its guide
- **web**: serve guides at /it/guide/{slug}
- **data**: parse guides from the content dir
- **costs**: disclose partial renovation VAT
- **web**: add env-gated interest button
- **web**: add purchase-cost calculator pages
- **mcp**: add estimate_purchase_costs tool
- **costs**: add purchase-cost calculator core

### Fix

- **costs**: cite primary law for the bonus
- **ci**: set up uv before the overlay is applied

## v0.22.2 (2026-10-11)

### Fix

- **web**: use key param for Carto tile URLs

## v0.22.1 (2026-10-11)

### Fix

- **web**: pass Carto API key to basemap tiles

## v0.22.0 (2026-09-30)

### Feat

- **web**: add OMI explainer to zones index

### Fix

- **web**: derive sitemap lastmod from content dates
- **web**: noindex gated neighbourhood pages

## v0.21.1 (2026-09-22)

### Fix

- **data**: retry geocoding without Privata/Privato qualifier

## v0.21.0 (2026-09-08)

### Feat

- **web**: add room count price section

### Fix

- **scripts**: guard refresh_omi against semester downgrade

### Refactor

- **web**: give the room-count section its own share filter

## v0.20.0 (2026-09-06)

## v0.19.1 (2026-09-01)

### Fix

- **docker**: ship CHANGELOG.md in the runtime image

## v0.19.0 (2026-09-01)

### Feat

- **web**: add <lastmod> to sitemap URLs
- **web**: retarget /it/zones for OMI Milano query

### Fix

- **web**: add HEAD method support to FastAPI routes

## v0.18.0 (2026-08-26)

### Feat

- **web**: add JSON-LD structured data for brand SERP disambiguation
- **data**: externalize neighborhood blurbs from repository
- **web**: add neighborhood price pages (WP-8)
- **data**: add colloquial neighborhood alias layer

### Fix

- **web**: validate neighborhood content at startup
- **web**: render neighborhood blurbs as multiple paragraphs
- **data**: swap Isola zone C15 for C14

### Refactor

- **web**: derive SEO URLs from route registry

## v0.17.0 (2026-07-07)

### Feat

- add MCP registry server.json descriptor
- **web**: add zone index and detail pages (WP-7)
- **data**: add zone display aggregations for zone pages

### Fix

- **i18n**: fix fuzzy flag handling in translation pipeline
- **ci**: fail deploy job on GHCR auth/pull errors

## v0.16.0 (2026-07-06)

### Feat

- **web**: add privacy page explaining visitor data practices
- **web**: add crawlability, SEO, and privacy infrastructure

### Fix

- **i18n**: correct Italian translations for privacy page strings
- **web**: trust X-Forwarded-Proto header from cloudflared proxy

## v0.15.2 (2026-07-05)

## v0.15.1 (2026-06-24)

## v0.15.0 (2026-06-22)

### Feat

- **data**: add TTL+LRU cache for fetch_amenities
- **web**: async amenity name enrichment on shared short-link views
- **web**: wire share-link store into app (short URLs, dual-path resolve)
- **web**: add SQLite share-link blob store

### Fix

- **ci**: compile translations before running tests

### Refactor

- **share**: extract payload/blob compression primitives

## v0.14.1 (2026-06-20)

## v0.14.0 (2026-06-20)

### Feat

- **web**: add stimmo_share_events_total metric for observability
- **web**: add share + OG image routes and shared result-context
- **web**: render Open Graph card for shared estimates
- **web**: add share-token encode/decode for estimate links

## v0.13.1 (2026-06-19)

### Fix

- **importer**: harden immobiliare address and box parsing

## v0.13.0 (2026-06-11)

### Feat

- **web**: per-route Prometheus metrics middleware

### Fix

- **mcp**: ask user for commonly-available listing fields

## v0.12.0 (2026-06-02)

### Feat

- **web**: per-route Prometheus metrics middleware

## v0.11.2 (2026-05-27)

### Fix

- **seo**: improve form page title with keyword-rich, buyer-focused messaging

## v0.11.1 (2026-05-26)

### Fix

- **mcp**: configure allowed hosts for production

## v0.11.0 (2026-05-26)

### Feat

- add MCP server for Milan valuation pipeline

## v0.9.0 (2026-05-23)

### Feat

- derive OMI condition from fine condition with alternatives fallback

## v0.8.1 (2026-05-16)

### Fix

- **data**: pick closest OMI condition when exact match unavailable

## v0.8.0 (2026-05-14)

### Feat

- **web**: improve amenity fetch failure UX with inline retry and warnings
- **web**: add /api/amenities endpoint with structured error responses
- **amenities**: add Overpass retry with exponential backoff

## v0.7.2 (2026-05-12)

### Fix

- **docker**: compile Babel catalogs in builder stage to ship translations

## v0.7.1 (2026-05-12)

### Fix

- **web**: fix segmented control overflow by rebalancing form columns

## v0.7.0 (2026-05-12)

### Feat

- **web**: render lift breakdown and update coefficient enumeration
- **valuation**: recalibrate coefficients with research citations

## v0.6.0 (2026-05-10)

### Feat

- **web**: favicon fallbacks, OG metadata, and theme color
- **web**: vendor Leaflet 1.9.4 from unpkg
- **web**: self-host fonts (Latin + Latin-Ext subset, woff2)
- **web**: content-hashed URLs and immutable cache for /static assets

### Fix

- **web**: tighten template quoting and trim dead code in app bootstrap

## v0.5.0 (2026-05-09)

### Feat

- make bookmarklet demo click-driven with live cursor calibration

## v0.4.2 (2026-05-08)

### Fix

- prevent redirect loop on lang-prefixed unknown paths
- redirect bare paths to localized routes

## v0.4.0 (2026-05-07)

### Feat

- add exposure and room-density adjustments to property valuation

### Fix

- **ci**: simplify translations job by treating .mo as build artifacts
- **ci**: scope translation staleness check to .pot/.po, exclude .mo binaries

## v0.2.2 (2026-05-06)

## v0.2.1 (2026-05-06)

### Fix

- resolve ruff linting violations and pybabel format flag issues

## v0.2.0 (2026-05-05)

### Feat

- add i18n support with Italian and English translations

## v0.1.1 (2026-05-04)

### Fix

- derive app_version from package metadata in templates
