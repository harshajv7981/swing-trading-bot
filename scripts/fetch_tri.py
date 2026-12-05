"""Download a Nifty total-return index (TRI) history from niftyindices.com, for `nsq indices`.

    python scripts/fetch_tri.py --accept-nse-terms --index "NIFTY 500" [--start 2014-01-01] [--end 2026-12-04]
    nsq indices data/raw/nse_archive data/raw/indices data/bronze

Writes data/raw/indices/<name>_tri.csv (e.g. nifty500_tri.csv) as `IndexName,Date,Total Returns Index`,
the layout of the site's own CSV export, so `nsq indices` reads it like momentum50_tri.csv.

It asks the site's historical-data endpoint (/BackPage/getTotalReturnIndexString, the one its
"Historical Data" page calls; the site allows at most a year per request) for one calendar year at a time, `--pause` seconds apart, and stops at the first refusal. niftyindices.com
belongs to NSE Indices Ltd; like backfill_bhavcopy.py it runs only with --accept-nse-terms (the
owner's standing decision of 2026-12-03). The file stays in the git-ignored data/raw/, and its
SHA256, size, time and request go in that folder's manifest.csv (nsequant.ingest.raw).
"""

from __future__ import annotations

import argparse
import csv
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nsequant.ingest import raw

SITE = "https://www.niftyindices.com"
API = f"{SITE}/BackPage/getTotalReturnIndexString"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
MIN_PAUSE = 2.0


def body(index: str, start: date, end: date) -> bytes:
    cinfo = {"name": index, "startDate": f"{start:%d-%b-%Y}", "endDate": f"{end:%d-%b-%Y}", "indexName": index}
    return json.dumps({"cinfo": json.dumps(cinfo).replace('"', "'")}).encode()


def rows(reply: bytes) -> list[tuple[date, float]]:
    """(date, TRI) pairs from the endpoint's reply: a JSON list of records (Dec 2026), or the older {"d": "<that list>"}."""
    records = json.loads(reply)
    if isinstance(records, dict):
        records = json.loads(records["d"]) if isinstance(records["d"], str) else records["d"]
    out = []
    for r in records:
        k = {key.lower().replace(" ", ""): v for key, v in r.items()}
        day = next(v for key, v in k.items() if "date" in key)
        tri = next(v for key, v in k.items() if "totalreturn" in key)
        out.append((datetime.strptime(day.strip(), "%d %b %Y").date(), float(str(tri).replace(",", ""))))
    return out


def years(start: date, end: date) -> list[tuple[date, date]]:
    out, a = [], start
    while a <= end:
        b = min(date(a.year, 12, 31), end)
        out.append((a, b))
        a = b + timedelta(1)
    return out


def fetch(index: str, start: date, end: date, pause: float) -> list[tuple[date, float]]:
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    head = {"User-Agent": UA, "Referer": f"{SITE}/reports/historical-data"}
    opener.open(urllib.request.Request(SITE, headers=head), timeout=60).read()   # the site's session cookie
    got = []
    for a, b in years(start, end):
        req = urllib.request.Request(API, data=body(index, a, b), headers={
            **head, "Content-Type": "application/json; charset=UTF-8", "Accept": "application/json, text/javascript, */*",
            "X-Requested-With": "XMLHttpRequest", "Origin": SITE})
        with opener.open(req, timeout=60) as r:
            part = rows(r.read())
        print(f"{a.year}: {len(part)} days", flush=True)
        got += part
        time.sleep(pause)
    return sorted(set(got))


def write(index: str, data: list[tuple[date, float]], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["IndexName", "Date", "Total Returns Index"])
        w.writerows((index.upper(), f"{d:%d %b %Y}", v) for d, v in data)
    tmp.replace(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept-nse-terms", action="store_true")
    ap.add_argument("--index", default="NIFTY 500", help='the name niftyindices uses, e.g. "NIFTY 500"')
    ap.add_argument("--start", type=date.fromisoformat, default=date(2014, 1, 1))
    ap.add_argument("--end", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    ap.add_argument("--pause", type=float, default=3.0)
    ap.add_argument("--out", type=Path, help="default: data/raw/indices/<name>_tri.csv")
    a = ap.parse_args(argv)
    if not a.accept_nse_terms:
        ap.error("niftyindices.com is NSE Indices' site; pass --accept-nse-terms to run anyway")
    if a.pause < MIN_PAUSE:
        ap.error(f"--pause must be at least {MIN_PAUSE} seconds")
    out = a.out or ROOT / "data/raw/indices" / f"{a.index.lower().replace(' ', '')}_tri.csv"
    try:
        data = fetch(a.index, a.start, a.end, a.pause)
    except (urllib.error.URLError, KeyError, ValueError, StopIteration) as e:
        print(f"stopped: {e!r}. Nothing written.", file=sys.stderr)
        return 2
    if not data:
        print("the site returned no rows: check the index name", file=sys.stderr)
        return 1
    write(a.index, data, out)
    raw.record(out.parent, out.name, out.read_bytes(), f"POST {API} {a.index} {a.start}..{a.end}")
    print(f"{len(data)} days, {data[0][0]} to {data[-1][0]} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
