#!/usr/bin/env python3
"""Record the content date of every sitemap-dated source that changed since it was last stamped.

    uv run python scripts/stamp_content_dates.py              # stamp changed sources as today
    uv run python scripts/stamp_content_dates.py --date 2026-09-30
    uv run python scripts/stamp_content_dates.py --check      # exit 1 if anything is unstamped

Run it in the same change as the content edit (or an OMI refresh); tests/test_content_dates.py
fails until you do. See src/stimmo/web/content_dates.py.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date

from stimmo.web import content_dates


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", type=date.fromisoformat, default=None, help="default: today")
    parser.add_argument("--check", action="store_true", help="report only; exit 1 if stale")
    args = parser.parse_args()

    stale = content_dates.stale_sources()
    if args.check:
        for rel in stale:
            print(f"unstamped: {rel}")
        return 1 if stale else 0
    for rel in content_dates.stamp(args.date or date.today()):
        print(f"stamped: {rel}")
    if not stale:
        print("nothing to stamp")
    return 0


if __name__ == "__main__":
    sys.exit(main())
