"""`nsq`: the Phase 1 data layer from the shell.

    nsq ingest RAW_FOLDER BRONZE_FOLDER
    nsq indices RAW_FOLDER [RAW_FOLDER ...] BRONZE_FOLDER
    nsq manifest RAW_FOLDER [RAW_FOLDER ...] [--verify]
    nsq ledger CA_EXPORT_FOLDER BRONZE_FOLDER LEDGER.csv [--corrections FIXES.csv]
    nsq check BRONZE_FOLDER --ledger CA.csv [--allow ALLOW.csv] [--canary SYMBOL[=YYYY-MM-DD]] ...

`check` prints the reconciliation report as JSON and exits 1 if any gate fails.
"""

from __future__ import annotations

import argparse
import json
import sys

from .ingest import bhavcopy, indices, raw
from .ingest import corp_actions as ca_export
from .store import asof, bronze, corp_actions, reconcile


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nsq", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest", help="parse NSE daily files into the Parquet bronze store")
    ing.add_argument("raw")
    ing.add_argument("bronze")
    idx = sub.add_parser("indices", help="NSE index closes and niftyindices TRI exports → <bronze>/indices.parquet")
    idx.add_argument("raw", nargs="+")
    idx.add_argument("bronze")
    man = sub.add_parser("manifest", help="record raw files missing from <folder>/manifest.csv, or check them")
    man.add_argument("raw", nargs="+")
    man.add_argument("--verify", action="store_true",
                     help="hash every file again; exit 1 if one changed, vanished or was never recorded")
    led = sub.add_parser("ledger", help="NSE corporate-action CSV exports → the ledger `check` reads")
    led.add_argument("exports")
    led.add_argument("bronze")
    led.add_argument("out", help="ledger CSV; the rows left out go to <out>.skipped.csv")
    led.add_argument("--corrections", help="hand-entered actions (see nsequant.ingest.corp_actions.corrections)")
    chk = sub.add_parser("check", help="run the reconciliation gate on the bronze store")
    chk.add_argument("bronze")
    chk.add_argument("--ledger", required=True, help="corporate-action CSV (see nsequant.store.corp_actions)")
    chk.add_argument("--allow", help="hand-reviewed exceptions (see reconcile.load_allow)")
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

    if a.cmd == "indices":
        paths = [p for r in a.raw for p in indices.files(r)]
        if not paths:
            ap.error(f"no index files in {', '.join(a.raw)}")
        df = indices.ingest(paths)
        path = bronze.write_indices(df, a.bronze)
        print(json.dumps({"files": len(paths), "rows": len(df), "indices": int(df["index"].nunique()),
                          "last": str(df["date"].max().date()), "written": str(path)}))
        return 0

    if a.cmd == "manifest":
        if a.verify:
            report = {r: raw.verify(r) for r in a.raw}
            print(json.dumps(report, indent=1))
            return 0 if not any(v["changed"] or v["missing"] or v["unrecorded"] for v in report.values()) else 1
        print(json.dumps({r: {"recorded": raw.scan(r)} for r in a.raw}))
        return 0

    if a.cmd == "ledger":
        ledger, skipped = ca_export.ledger(ca_export.read_exports(a.exports), bronze.read(a.bronze))
        if a.corrections:
            ledger = ca_export.apply(ledger, ca_export.corrections(a.corrections))
        ledger.to_csv(a.out, index=False)
        skipped.to_csv(f"{a.out}.skipped.csv", index=False)
        print(json.dumps({"actions": len(ledger), **ledger["type"].value_counts().to_dict(),
                          "skipped": len(skipped), "skipped_file": f"{a.out}.skipped.csv"}))
        return 0

    canaries = dict((c.split("=", 1) + [None])[:2] for c in a.canary)
    allow = reconcile.load_allow(a.allow) if a.allow else frozenset()
    report = reconcile.check(asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger)), canaries, allow)
    print(json.dumps(report, indent=1, default=str))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
