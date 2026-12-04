"""`<title>` and meta description of the neighbourhood hub pages.

Pure functions of already-formatted values, so the page, the tests and `content_dates` all see
one definition. The title is the first rung of a ladder whose rendered length is at most
`TITLE_LIMIT`; the last rung is used when none fits. There is no " — stimmo" suffix on a hub:
no rung fits the limit with it. Rungs 1 and 2 (and the no-band F1/F2) are UI strings, so the
Italian comes from `scripts/translate_po.py`; rung 3 holds no words and is built directly.

`band` is the formatted `€lo–hi` string (None when the hub has no OMI quotation) and `semester`
is `fmt_semester(omi.semester())` in the page's language: both come from the caller, so a
semester refresh or a band change moves every title by itself.
"""

from __future__ import annotations

from stimmo.i18n import LANG_TO_LOCALE, use_locale
from stimmo.i18n import gettext as _

TITLE_LIMIT = 60


def format_band(lo: str, hi: str) -> str:
    """`€9.500–12.000`: the euro sign, an en dash (U+2013) and no spaces. `lo`/`hi` are already
    locale-formatted numbers."""
    return f"€{lo}–{hi}"


def hub_title(name: str, band: str | None, semester: str, lang: str) -> str:
    params = {"name": name, "band": band, "semester": semester}
    with use_locale(LANG_TO_LOCALE[lang]):
        if band is None:
            rungs = [
                _("%(name)s, Milan: prices per m², no OMI band (%(semester)s)") % params,
                _("%(name)s: prices per m², no OMI band (%(semester)s)") % params,
            ]
        else:
            rungs = [
                _("%(name)s, Milan: prices per m² %(band)s (OMI %(semester)s)") % params,
                _("%(name)s: prices per m² %(band)s (OMI %(semester)s)") % params,
                f"{name}: {band}/m², OMI {semester}",
            ]
    return next((r for r in rungs if len(r) <= TITLE_LIMIT), rungs[-1])


def hub_description(name: str, band: str | None, semester: str, lang: str) -> str:
    params = {"name": name, "band": band, "semester": semester}
    with use_locale(LANG_TO_LOCALE[lang]):
        if band is None:
            return (
                _(
                    "Home prices in the %(name)s area, Milan: there is no OMI sale quotation "
                    "for this zone (%(semester)s)."
                )
                % params
            )
        return (
            _(
                "Home prices in the %(name)s area, Milan: %(band)s/m², the official OMI band "
                "from Agenzia delle Entrate (%(semester)s)."
            )
            % params
        )
