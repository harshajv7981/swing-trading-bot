"""Download NSE index constituent lists, which carry each company's industry, for `nsq sectors`.

    python scripts/fetch_sector_lists.py --accept-nse-terms [--today]
    nsq sectors data/raw/sectors data/bronze --ledger data/raw/ca_ledger.csv --out data/raw/sector_map.csv

NSE publishes today's lists only (Nifty 500, Smallcap 250, Microcap 250, Total Market; before 2015 the
CNX 500). Past copies come from the Internet Archive's snapshots of NSE's and niftyindices' URLs, found
through its CDX index; today's come from NSE's archive host. Each distinct file is saved once as
data/raw/sectors/<snapshot time>_<list>.csv and recorded in that folder's manifest.csv with its source
URL (nsequant.ingest.raw). A snapshot that is not a constituent CSV (an error page) is skipped.

Like backfill_bhavcopy.py it runs only with --accept-nse-terms (the owner's standing decision of
2026-12-03): the lists are NSE's data, wherever the copy is fetched from.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nsequant.ingest import raw

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
LISTS = ["ind_cnx500list.csv", "ind_nifty500list.csv", "ind_niftysmallcap250list.csv",
         "ind_niftymicrocap250_list.csv", "ind_niftytotalmarket_list.csv"]
HOSTS = ["www.nseindia.com/content/indices/", "archives.nseindia.com/content/indices/",
         "nsearchives.nseindia.com/content/indices/", "niftyindices.com/IndexConstituent/"]
LIVE = "https://nsearchives.nseindia.com/content/indices/"
CDX = "https://web.archive.org/cdx/search/cdx?url={}&output=json&fl=timestamp,original&filter=statuscode:200&collapse=digest"
MIN_PAUSE = 5.0


def get(url: str, tries: int = 4, wait: float = 60.0) -> bytes:
    """GET with a wait of `wait` seconds after a refusal (the Internet Archive answers 503 or drops the
    connection when it is busy or a client is too quick), up to `tries` attempts."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Referer": "https://www.nseindia.com/"})
    for k in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503, 504) or k == tries - 1:
                raise
        except urllib.error.URLError:
            if k == tries - 1:
                raise
        time.sleep(wait)
    raise AssertionError("unreachable")


def is_list(blob: bytes) -> bool:
    head = blob[:300].decode("utf-8-sig", "replace").lower()
    return "symbol" in head and "isin" in head and "industry" in head and "<html" not in head


def snapshots(pause: float) -> list[tuple[str, str]]:
    """(timestamp, original URL) of every distinct archived copy of every list on every host."""
    out = []
    for host in HOSTS:
        for name in LISTS:
            rows = json.loads(get(CDX.format(host + name)) or b"[[]]")[1:]
            out += [(ts, orig) for ts, orig in rows]
            time.sleep(pause)
    return out


def save(folder: Path, name: str, blob: bytes, url: str) -> bool:
    if (folder / name).exists() or not is_list(blob):
        return False
    (folder / name).write_bytes(blob)
    raw.record(folder, name, blob, url)
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept-nse-terms", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT / "data/raw/sectors")
    ap.add_argument("--today", action="store_true", help="only NSE's lists of today, not the Internet Archive's old copies")
    ap.add_argument("--pause", type=float, default=MIN_PAUSE, help="seconds between requests to the Internet Archive")
    a = ap.parse_args(argv)
    if not a.accept_nse_terms:
        ap.error("the lists are NSE's data; pass --accept-nse-terms to run anyway")
    if a.pause < MIN_PAUSE:
        ap.error(f"--pause must be at least {MIN_PAUSE} seconds (the Internet Archive refuses faster clients)")
    a.out.mkdir(parents=True, exist_ok=True)
    saved = skipped = 0
    try:
        for ts, orig in [] if a.today else snapshots(a.pause):
            name = f"{ts}_{orig.rsplit('/', 1)[-1]}"
            if (a.out / name).exists():
                continue
            url = f"https://web.archive.org/web/{ts}id_/{orig}"
            ok = save(a.out, name, get(url), url)
            saved, skipped = saved + ok, skipped + (not ok)
            time.sleep(a.pause)
        today = datetime.now().strftime("%Y%m%d000000")
        for name in LISTS[1:]:
            try:
                ok = save(a.out, f"{today}_{name}", get(LIVE + name), LIVE + name)
                saved, skipped = saved + ok, skipped + (not ok)
            except urllib.error.HTTPError as e:   # NSE does not host every list
                print(f"{name}: {e}", file=sys.stderr)
    except (urllib.error.URLError, ValueError) as e:
        print(f"stopped: {e!r}; {saved} saved so far. Rerun to resume.", file=sys.stderr)
        return 2
    print(f"{saved} lists saved, {skipped} skipped (not a constituent list) -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
