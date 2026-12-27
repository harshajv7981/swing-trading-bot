"""Download NSE's daily equity bhavcopy archive for a date range, slowly, for `nsq ingest`.

    python scripts/backfill_bhavcopy.py --accept-nse-terms --start 2014-01-01 [--end 2026-12-03]
                                        [--deliverables] [--indices] [--pause 3] [--out data/raw/nse_archive]
    python scripts/backfill_bhavcopy.py --accept-nse-terms --days 2015-02-28 2019-10-27 ...
    nsq ingest data/raw/nse_archive data/bronze

NSE's terms of use forbid systematic automated collection from its website without NSE's
written consent. Running this is the owner's decision and risk (declined on 2026-11-14, taken
up on 2026-12-04 for the nsequant rebuild), so it refuses to run without --accept-nse-terms. It is deliberately gentle: one request at a time,
`--pause` seconds apart, and it stops as soon as NSE refuses or throttles (403, 429, repeated
errors) instead of retrying harder. Rerun it to resume: files already saved are skipped, and so
are days already found to have no file (404, listed in no_file.txt; not today's, which NSE may still publish).

A date range covers weekdays only. NSE also trades on a few weekend days (Muhurat sessions on
Diwali, Budget-day Saturdays, disaster-recovery drills); fetch those by name with --days.

Files are saved as NSE names them, unchanged, in one folder:
- before 8 Jul 2024: cmDDMONYYYYbhav.csv.zip (the old layout)
- from 8 Jul 2024:   BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip (UDiFF)
- with --deliverables: the delivery-position file MTO_DDMMYYYY.DAT (archives/equities/mto, back to 2014)
- with --indices: every index's close, ind_close_all_DDMMYYYY.csv (content/indices, back to 2014), for `nsq indices`

Each saved file's SHA256, size, time and URL are appended to <out>/manifest.csv (nsequant.ingest.raw).

NSE data stays in the git-ignored data/raw/, never in the repo or GitHub Actions.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from nsequant.ingest import bhavcopy, indices, raw  # noqa: E402  (validates every file before it is kept)

BASE = "https://nsearchives.nseindia.com"
UDIFF_FROM = date(2024, 7, 8)
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
MIN_PAUSE = 2.0
MAX_ERRORS = 3


class Refused(Exception):
    """NSE said no (403/429) or kept failing: stop, don't push."""


def urls(day: date, deliverables: bool, index_closes: bool = False) -> list[tuple[str, str]]:
    """(url, file name) for one session."""
    if day >= UDIFF_FROM:
        name = f"BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
        out = [(f"{BASE}/content/cm/{name}", name)]
    else:
        mon = day.strftime("%b").upper()
        name = f"cm{day:%d}{mon}{day:%Y}bhav.csv.zip"
        out = [(f"{BASE}/content/historical/EQUITIES/{day:%Y}/{mon}/{name}", name)]
    if deliverables:
        name = f"MTO_{day:%d%m%Y}.DAT"
        out.append((f"{BASE}/archives/equities/mto/{name}", name))
    if index_closes:
        name = f"ind_close_all_{day:%d%m%Y}.csv"
        out.append((f"{BASE}/content/indices/{name}", name))
    return out


def get(url: str) -> bytes | None:
    """The file's bytes, None for a 404 (a holiday, or NSE no longer has it)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*",
                                               "Referer": "https://www.nseindia.com/"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code in (401, 403, 429):
            raise Refused(f"NSE answered {e.code} for {url}: stopping. Wait a day, or ask NSE for consent.")
        raise


def check(name: str, blob: bytes) -> None:
    """Refuse anything that is not a parseable NSE file (an error page saved as a zip, say)."""
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            text = z.read(z.namelist()[0]).decode("utf-8", "replace")
    else:
        text = blob.decode("utf-8", "replace")
    df = indices.parse(text, indices.day_of(name)) if name.startswith("ind_close_all") else bhavcopy.parse(text)[1]
    if not len(df):
        raise ValueError(f"{name} parsed to no rows")


def run(start: date, end: date, out: Path, pause: float, deliverables: bool, days: list[date] | None = None,
        index_closes: bool = False) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    skip_file = out / "no_file.txt"
    skip = set(skip_file.read_text().split()) if skip_file.exists() else set()
    stats = {"saved": 0, "had": 0, "no_file": 0}
    todo = days or [d for n in range((end - start).days + 1) if (d := start + timedelta(n)).weekday() < 5]
    errors = 0
    for day in todo:
        for url, name in urls(day, deliverables, index_closes):
            path = out / name
            if path.exists() or name in skip:
                stats["had"] += 1
                continue
            try:
                blob = get(url)
                if blob is None:
                    if day < date.today():   # today's may only be late
                        skip.add(name)
                        with skip_file.open("a") as f:
                            f.write(name + "\n")
                    stats["no_file"] += 1
                else:
                    check(name, blob)
                    tmp = path.with_name(name + ".tmp")
                    tmp.write_bytes(blob)
                    os.replace(tmp, path)
                    raw.record(out, name, blob, url)
                    stats["saved"] += 1
                errors = 0
            except Refused:
                raise
            except Exception as e:   # timeouts, resets, bad files: a few in a row means stop
                errors += 1
                print(f"{day} {name}: {e}", file=sys.stderr)
                if errors >= MAX_ERRORS:
                    raise Refused(f"{MAX_ERRORS} failures in a row: stopping. Rerun later to resume.")
            time.sleep(pause)
        if day.day == 1 or day == todo[-1]:
            print(f"{day}  saved {stats['saved']}  already had {stats['had']}  no file {stats['no_file']}",
                  flush=True)
    return stats


def newest(out: Path) -> date | None:
    """The latest session with a bhavcopy in `out`, from the file names."""
    got = [datetime.strptime(m[1], "%Y%m%d").date() for p in out.glob("BhavCopy_NSE_CM_*")
           if (m := re.search(r"_(\d{8})_F_", p.name))]
    got += [datetime.strptime(m[1], "%d%b%Y").date() for p in out.glob("cm*bhav.csv*")
            if (m := re.match(r"cm(\d{2}[A-Z]{3}\d{4})bhav", p.name))]
    return max(got, default=None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--accept-nse-terms", action="store_true",
                    help="you have read NSE's terms of use and accept the risk of running this")
    ap.add_argument("--start", type=date.fromisoformat, default=date(2014, 1, 1))
    ap.add_argument("--end", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    ap.add_argument("--out", type=Path, default=ROOT / "data/raw/nse_archive")
    ap.add_argument("--pause", type=float, default=3.0, help=f"seconds between requests (at least {MIN_PAUSE})")
    ap.add_argument("--deliverables", action="store_true", help="also fetch the delivery-position (MTO) file")
    ap.add_argument("--indices", action="store_true", help="also fetch the day's index closes (ind_close_all)")
    ap.add_argument("--days", type=date.fromisoformat, nargs="+", help="fetch just these dates, weekends included")
    ap.add_argument("--resume", action="store_true",
                    help="from the newest bhavcopy in --out (for its delivery file, if late) to --end, weekends included")
    a = ap.parse_args(argv)
    if not a.accept_nse_terms:
        ap.error("NSE's terms of use forbid automated collection; pass --accept-nse-terms to run anyway")
    if a.pause < MIN_PAUSE:
        ap.error(f"--pause must be at least {MIN_PAUSE} seconds")
    if a.resume:
        if (last := newest(a.out)) is None:
            ap.error(f"--resume needs a bhavcopy in {a.out}; run a dated backfill first")
        a.days = [last + timedelta(n) for n in range(max((a.end - last).days + 1, 1))]   # files on disk are skipped
    try:
        stats = run(a.start, a.end, a.out, a.pause, a.deliverables, days=a.days, index_closes=a.indices)
    except Refused as e:
        print(e, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("stopped; rerun the same command to resume", file=sys.stderr)
        return 130
    print(f"done: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
