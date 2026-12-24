"""Download NSE's corporate-actions list (splits, bonuses, dividends, rights) for `nsq ledger`.

    python scripts/fetch_corp_actions.py --accept-nse-terms

The same CSV as the "Download (.csv)" button on NSE's Corporate Actions page, for main-board and SME
shares, one file per month of ex-dates: data/raw/corp_actions/CF-CA-<equities|sme>-<YYYYMM>.csv,
recorded in that folder's manifest.csv (nsequant.ingest.raw). It starts the day after the last export
made by hand (FIRST) and stops at today: a later ex-date can still be moved.

NSE edits its list, so a month's file is fetched again, and replaced, until SETTLED days after the month
ends. One file per month, not one per night: the ledger would count an action twice if two files gave it
in different words. After nights the Mac was off, the months missed are caught up. A reply that is not
the list, holds other dates, or has lost most of its rows is refused, and the saved file stays.

Like backfill_bhavcopy.py it runs only with --accept-nse-terms (the owner's standing decision of
2026-12-03), and the files stay in the git-ignored data/raw/.
"""

from __future__ import annotations

import argparse
import calendar
import csv
import io
import sys
import time
import urllib.error
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from fetch_results import MIN_PAUSE, SITE, months, session

from nsequant.ingest import raw

URL = f"{SITE}/api/corporates-corporateActions?index={{}}&from_date={{:%d-%m-%Y}}&to_date={{:%d-%m-%Y}}&csv=true"
FIRST = date(2026, 12, 23)
SETTLED = timedelta(days=30)
FEWEST = 10    # main-board actions in a whole month; the fewest since 2014 is 13 (April 2020)


def wanted(folder: Path, today: date) -> list[tuple[str, str, date, date]]:
    """(file, list, first and last ex-date) of every month not yet fetched after it settled."""
    out = []
    for y, m in months(f"{FIRST:%Y-%m}", f"{today:%Y-%m}"):
        end = date(y, m, calendar.monthrange(y, m)[1])
        for which in ("equities", "sme"):
            p = folder / f"CF-CA-{which}-{y}{m:02d}.csv"
            if not p.exists() or date.fromtimestamp(p.stat().st_mtime) < end + SETTLED:
                out.append((p.name, which, max(FIRST, date(y, m, 1)), min(end, today)))
    return out


def ex_dates(blob: bytes) -> list[date]:
    """The ex-date of every row; ValueError if this is not NSE's corporate-actions CSV."""
    rows = csv.DictReader(io.StringIO(blob.decode("utf-8-sig")))
    if not {"SYMBOL", "PURPOSE", "FACE VALUE", "EX-DATE"} <= {(c or "").strip() for c in rows.fieldnames or []}:
        raise ValueError(f"not a corporate-actions list: {blob[:120]!r}")
    rows.fieldnames = [c.strip() for c in rows.fieldnames]
    return [datetime.strptime(r["EX-DATE"].strip(), "%d-%b-%Y").date() for r in rows]


def doubt(got: list[date], had: int, which: str, a: date, b: date) -> str | None:
    """Why this reply should not replace the saved file (`had` rows), or None."""
    if any(not a <= d <= b for d in got):
        return "it holds ex-dates outside the month asked for"
    if len(got) < had / 2:
        return f"only {len(got)} actions, and the saved file has {had}"
    whole = a.day == 1 and b.day == calendar.monthrange(b.year, b.month)[1]
    if which == "equities" and whole and len(got) < FEWEST:
        return f"only {len(got)} actions in a whole month: has NSE moved the list?"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept-nse-terms", action="store_true")
    ap.add_argument("--pause", type=float, default=3.0)
    ap.add_argument("--out", type=Path, default=ROOT / "data/raw/corp_actions")
    a = ap.parse_args(argv)
    if not a.accept_nse_terms:
        ap.error("the list is NSE's data; pass --accept-nse-terms to run anyway")
    if a.pause < MIN_PAUSE:
        ap.error(f"--pause must be at least {MIN_PAUSE} seconds")
    a.out.mkdir(parents=True, exist_ok=True)
    opener, refused = None, 0
    for name, which, start, end in wanted(a.out, date.today()):
        u, p = URL.format(which, start, end), a.out / name
        for _ in range(3):   # the cookies expire: a refusal gets a fresh session after a wait
            try:
                opener = opener or session()
                blob = opener.open(u, timeout=90).read()
                got = ex_dates(blob)
                break
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                print(f"{name}: {e!r}", file=sys.stderr, flush=True)
                opener = None
                time.sleep(20)
        else:
            print("three refusals in a row: stopping. Rerun later to resume.", file=sys.stderr)
            return 2
        old = p.read_bytes() if p.exists() else None
        if why := doubt(got, len(ex_dates(old)) if old else 0, which, start, end):
            print(f"{name}: not saved: {why}", file=sys.stderr)
            refused += 1
        else:
            tmp = p.with_name(name + ".tmp")
            tmp.write_bytes(blob)
            tmp.replace(p)     # also when unchanged: its time says when the month was last looked at
            if blob != old:
                raw.record(a.out, name, blob, u)
            print(f"{name}: {len(got)} actions", flush=True)
        time.sleep(a.pause)
    return 3 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
