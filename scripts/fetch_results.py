"""Download when companies published their results, from two NSE lists, for `nsq filings`.

    python scripts/fetch_results.py --accept-nse-terms [--list Quarterly] [--start 2014-01] [--end 2026-11]

- `--list Quarterly`: the "Financial Results" page (/api/corporates-financial-results). It names the
  period of every filing, but its time is that of the structured filing, up to weeks after the news.
- `--list Updates`: announcements (/api/corporate-announcements) with the subject "Financial Result
  Updates": the time the results first went out. NSE did not use this subject from August to November 2022.

One calendar month per request, `--pause` seconds apart; each reply is saved unchanged as
data/raw/results/<list>_<YYYYMM>.json and recorded in that folder's manifest.csv
(nsequant.ingest.raw). A month already saved is skipped, so a rerun resumes; only finished months are
fetched. These are lists (company, period or text, time, links), not the results themselves.

Like backfill_bhavcopy.py it runs only with --accept-nse-terms (the owner's standing decision of
2026-12-03), and the files stay in the git-ignored data/raw/.
"""

from __future__ import annotations

import argparse
import calendar
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nsequant.ingest import raw

SITE = "https://www.nseindia.in"   # nseindia.com redirects here since Dec 2026
PAGE = f"{SITE}/companies-listing/corporate-filings-financial-results"
LISTS = {"Quarterly": f"{SITE}/api/corporates-financial-results?index=equities&period=Quarterly",
         "Updates": f"{SITE}/api/corporate-announcements?index=equities&subject=Financial%20Result%20Updates"}
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
MIN_PAUSE = 2.0


def months(start: str, end: str) -> list[tuple[int, int]]:
    (y, m), last = map(int, start.split("-")), tuple(map(int, end.split("-")))
    out = []
    while (y, m) <= last:
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def url(which: str, y: int, m: int) -> str:
    last = calendar.monthrange(y, m)[1]
    return f"{LISTS[which]}&from_date=01-{m:02d}-{y}&to_date={last:02d}-{m:02d}-{y}"


def session():
    """An opener holding the site's cookies, which the endpoint asks for."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [("User-Agent", UA), ("Accept", "application/json, text/plain, */*"), ("Referer", PAGE)]
    opener.open(PAGE, timeout=30).read()
    return opener


def rows(blob: bytes) -> list[dict]:
    d = json.loads(blob)
    d = d.get("data") if isinstance(d, dict) else d
    if not isinstance(d, list):
        raise ValueError(f"not a list of filings: {blob[:120]!r}")
    return d


def main(argv: list[str] | None = None) -> int:
    this = date.today()
    prev = f"{this.year - (this.month == 1)}-{(this.month - 2) % 12 + 1:02d}"
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept-nse-terms", action="store_true")
    ap.add_argument("--start", default="2014-01", metavar="YYYY-MM")
    ap.add_argument("--end", default=prev, metavar="YYYY-MM", help="last finished month (default: last month)")
    ap.add_argument("--list", default="Quarterly", choices=list(LISTS))
    ap.add_argument("--pause", type=float, default=3.0)
    ap.add_argument("--out", type=Path, default=ROOT / "data/raw/results")
    a = ap.parse_args(argv)
    if not a.accept_nse_terms:
        ap.error("the filings are NSE's data; pass --accept-nse-terms to run anyway")
    if a.pause < MIN_PAUSE:
        ap.error(f"--pause must be at least {MIN_PAUSE} seconds")
    if a.end > prev:
        ap.error(f"--end {a.end} is not finished yet; the last finished month is {prev}")
    a.out.mkdir(parents=True, exist_ok=True)
    todo = [(y, m) for y, m in months(a.start, a.end) if not (a.out / f"{a.list}_{y}{m:02d}.json").exists()]
    opener, fails = None, 0
    for y, m in todo:
        name, u = f"{a.list}_{y}{m:02d}.json", url(a.list, y, m)
        for attempt in range(3):   # the cookies expire: a refusal gets a fresh session after a wait
            try:
                opener = opener or session()
                blob = opener.open(u, timeout=90).read()
                n = len(rows(blob))
                break
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                print(f"{y}-{m:02d}: {e!r}", file=sys.stderr, flush=True)
                opener = None
                time.sleep(20)
        else:
            fails += 1
            print("three refusals in a row: stopping. Rerun later to resume.", file=sys.stderr)
            break
        (a.out / name).write_bytes(blob)
        raw.record(a.out, name, blob, u)
        print(f"{y}-{m:02d}: {n} filings", flush=True)
        time.sleep(a.pause)
    return 2 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
