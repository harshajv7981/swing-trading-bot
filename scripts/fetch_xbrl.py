"""Download NSE's XBRL results files for `nsq fundamentals`.

    python scripts/fetch_xbrl.py --accept-nse-terms [--start 2026-09-01] [--end 2023-12-31] [--limit N]

The files come from the lists scripts/fetch_results.py saved, for securities that were ever in the
eligible universe up to --end (nsequant.ingest.xbrl picks which). Each is saved gzipped, otherwise
unchanged, as data/raw/xbrl/<file>.gz and recorded in that folder's manifest.csv; one NSE no longer has
goes to no_file.txt. A file already there is skipped, so a rerun resumes. The order is random but fixed,
so a part of the download is already a fair sample.

One request at a time, `--pause` seconds apart (about 16,000 files: ten hours). Like the other NSE
downloads it runs only with --accept-nse-terms, and the files stay in the git-ignored data/raw/.
"""

from __future__ import annotations

import argparse
import errno
import gzip
import hashlib
import http.client
import socket
import sys
import time
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from fetch_results import MIN_PAUSE, session

from nsequant import universe
from nsequant.ingest import raw, xbrl
from nsequant.store import asof, bronze, corp_actions
from nsequant.store.master import sid_of


def offline(e: Exception) -> bool:
    """This computer has no network, as opposed to NSE refusing."""
    why = getattr(e, "reason", e)
    return isinstance(why, socket.gaierror) or getattr(why, "errno", None) in (errno.ENETUNREACH, errno.ENETDOWN, errno.EHOSTUNREACH)


def fetch(opener, url: str, waits: int = 720):
    """(opener, the file's bytes). Without a network it tries again every minute, for up to 12 hours."""
    for k in range(waits + 1):
        try:
            opener = opener or session()
            return opener, opener.open(url, timeout=60).read()
        except OSError as e:
            if not offline(e) or k == waits:
                raise
            if k == 0:
                print("no network: waiting", file=sys.stderr, flush=True)
            opener = None
            time.sleep(60)


def ever_eligible(bronze_dir: Path, ledger: Path, end: str, min_value: float) -> tuple[set[str], dict[str, str]]:
    panel = asof.Panel(bronze.read(bronze_dir), corp_actions.load(ledger))
    rows = panel.get(end=end, asof=end, adjust="none")
    el = universe.eligible(rows, universe.locks(rows, panel.events), min_value=min_value)
    return set(el.loc[el["eligible"], "sid"]), sid_of(panel.master)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept-nse-terms", action="store_true")
    ap.add_argument("--start", default="2014-01-01", help="files published from here on")
    ap.add_argument("--end", default="2023-12-31", help="files published up to here (default: dev period end)")
    ap.add_argument("--min-value", type=float, default=1e8, help="universe: 60-session median value, ₹")
    ap.add_argument("--limit", type=int, help="stop after this many files")
    ap.add_argument("--pause", type=float, default=2.0)
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    a = ap.parse_args(argv)
    if not a.accept_nse_terms:
        ap.error("the filings are NSE's data; pass --accept-nse-terms to run anyway")
    if a.pause < MIN_PAUSE:
        ap.error(f"--pause must be at least {MIN_PAUSE} seconds")
    out = a.data / "raw/xbrl"
    out.mkdir(parents=True, exist_ok=True)
    gone = out / "no_file.txt"
    sids, ids = ever_eligible(a.data / "bronze", a.data / "raw/ca_ledger.csv", a.end, a.min_value)
    files = xbrl.listed(a.data / "raw/results", ids)
    files = xbrl.wanted(files[files["sid"].isin(sids) & (files["published_at"] <= a.end)]).drop_duplicates("file")
    files = files[files["published_at"] >= a.start]
    skip = {p.name[:-3] for p in out.glob("*.gz")} | (set(gone.read_text().split()) if gone.exists() else set())
    todo = files[~files["file"].isin(skip)]
    todo = todo.iloc[todo["file"].map(lambda f: hashlib.sha256(f.encode()).hexdigest()).argsort()][:a.limit]
    print(f"{len(files)} files wanted, {len(todo)} to fetch now", flush=True)
    opener, refused = None, 0
    for k, (name, url) in enumerate(zip(todo["file"], todo["url"]), 1):
        try:
            opener, blob = fetch(opener, url)
            if b"xbrl" not in blob[:2000].lower():
                raise ValueError(f"not XBRL: {blob[:80]!r}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                with gone.open("a") as f:
                    f.write(name + "\n")
                time.sleep(a.pause)
                continue
            refused, opener = refused + 1, None
            print(f"{name}: {e!r}", file=sys.stderr, flush=True)
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:   # also a reply cut short
            refused, opener = refused + 1, None
            print(f"{name}: {e!r}", file=sys.stderr, flush=True)
        else:
            refused = 0
            packed = gzip.compress(blob, mtime=0)
            tmp = out / f"{name}.gz.tmp"
            tmp.write_bytes(packed)
            tmp.rename(out / f"{name}.gz")
            raw.record(out, f"{name}.gz", packed, url)
            if k % 100 == 0:
                print(f"{k} of {len(todo)}", flush=True)
            time.sleep(a.pause)
            continue
        if refused == 3:
            print("three refusals in a row: stopping. Rerun later to resume.", file=sys.stderr)
            return 2
        time.sleep(30)
    return 0


if __name__ == "__main__":
    sys.exit(main())
