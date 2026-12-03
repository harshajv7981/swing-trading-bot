"""`nsq`: the Phase 1 data layer from the shell.

    nsq ingest RAW_FOLDER BRONZE_FOLDER
    nsq check BRONZE_FOLDER --ledger CA.csv [--canary SYMBOL[=YYYY-MM-DD]] ...

`check` prints the reconciliation report as JSON and exits 1 if any gate fails.
"""

from __future__ import annotations

import argparse
import json
import sys

from .ingest import bhavcopy
from .store import asof, bronze, corp_actions, reconcile


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nsq", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="parse NSE daily files into the Parquet bronze store")
    ing.add_argument("raw")
    ing.add_argument("bronze")
    chk = sub.add_parser("check", help="run the reconciliation gate on the bronze store")
    chk.add_argument("bronze")
    chk.add_argument("--ledger", required=True, help="corporate-action CSV (see nsequant.store.corp_actions)")
    chk.add_argument("--canary", action="append", default=[], metavar="SYMBOL[=DATE]",
                     help="a symbol that must be present, optionally to this last session")
    a = ap.parse_args(argv)

    if a.cmd == "ingest":
        paths = bhavcopy.files(a.raw)
        if not paths:
            ap.error(f"no NSE daily files in {a.raw}")
        df = bhavcopy.ingest(paths)
        written = bronze.write(df, a.bronze)
        print(json.dumps({"files": len(paths), "rows": len(df), "sessions": int(df["date"].nunique()),
                          "written": [str(p) for p in written]}))
        return 0

    canaries = dict((c.split("=", 1) + [None])[:2] for c in a.canary)
    report = reconcile.check(asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger)), canaries)
    print(json.dumps(report, indent=1, default=str))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
