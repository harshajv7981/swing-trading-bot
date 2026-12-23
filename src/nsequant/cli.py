"""`nsq`: the Phase 1 data layer from the shell.

    nsq ingest RAW_FOLDER BRONZE_FOLDER
    nsq indices RAW_FOLDER [RAW_FOLDER ...] BRONZE_FOLDER
    nsq manifest RAW_FOLDER [RAW_FOLDER ...] [--verify]
    nsq ledger CA_EXPORT_FOLDER BRONZE_FOLDER LEDGER.csv [--corrections FIXES.csv]
    nsq sectors LISTS_FOLDER BRONZE_FOLDER --ledger CA.csv --out SECTOR_MAP.csv [--vocab config/sector_vocab.csv]
    nsq filings RESULTS_FOLDER BRONZE_FOLDER --ledger CA.csv
    nsq fundamentals RESULTS_FOLDER XBRL_FOLDER BRONZE_FOLDER --ledger CA.csv
    nsq check BRONZE_FOLDER --ledger CA.csv [--allow ALLOW.csv] [--canary SYMBOL[=YYYY-MM-DD]] ...
    nsq backtest m6 BRONZE_FOLDER --ledger CA.csv [--out runs/m6] [--end YYYY-MM-DD] [--legacy-eod2 FOLDER] ...

`check` prints the reconciliation report as JSON and exits 1 if any gate fails.
`backtest m6` writes monthly.csv, fills.csv, targets.csv, summary.json and run_manifest.json
(see nsequant.backtest) and prints the headline figures as JSON.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import backtest, manifest, sectors
from .backtest import DEFAULT_BENCHMARK
from .ingest import bhavcopy, filings, indices, raw, xbrl
from .ingest import corp_actions as ca_export
from .portfolio.costs import CostModel
from .store import asof, bronze, corp_actions, reconcile
from .store.master import sid_of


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
    sec = sub.add_parser("sectors", help="NSE constituent lists → a sector map (one sector per security; see nsequant.sectors)")
    sec.add_argument("lists")
    sec.add_argument("bronze")
    sec.add_argument("--ledger", required=True, help="corporate-action CSV (the panel's security ids depend on it)")
    sec.add_argument("--out", required=True, help="sector map CSV: sid, valid_from, sector")
    sec.add_argument("--vocab", default="config/sector_vocab.csv", help="industry label → sector name")
    fil = sub.add_parser("filings", help="NSE results-filing lists → <bronze>/filings.parquet (see nsequant.ingest.filings)")
    fil.add_argument("results")
    fil.add_argument("bronze")
    fil.add_argument("--ledger", required=True, help="corporate-action CSV (the panel's security ids depend on it)")
    fun = sub.add_parser("fundamentals", help="XBRL results files → <bronze>/fundamentals.parquet (see nsequant.ingest.xbrl)")
    fun.add_argument("results")
    fun.add_argument("xbrl")
    fun.add_argument("bronze")
    fun.add_argument("--ledger", required=True, help="corporate-action CSV (the panel's security ids depend on it)")
    chk = sub.add_parser("check", help="run the reconciliation gate on the bronze store")
    chk.add_argument("bronze")
    chk.add_argument("--ledger", required=True, help="corporate-action CSV (see nsequant.store.corp_actions)")
    chk.add_argument("--allow", help="hand-reviewed exceptions (see reconcile.load_allow)")
    chk.add_argument("--canary", action="append", default=[], metavar="SYMBOL[=DATE]",
                     help="a symbol that must be present, optionally to this last session")
    bt = sub.add_parser("backtest", help="run a baseline strategy through the simulator")
    bts = bt.add_subparsers(dest="strategy", required=True)
    m6 = bts.add_parser("m6", help="M6 on the survivorship-free panel, against legacy M6 and benchmark TRIs")
    m6.add_argument("bronze")
    m6.add_argument("--ledger", required=True, help="corporate-action CSV (see nsequant.store.corp_actions)")
    m6.add_argument("--out", default="runs/m6", help="folder for the outputs (default runs/m6)")
    m6.add_argument("--costs", default="config/nse_costs.toml", help="NSE cost schedule")
    m6.add_argument("--start", help="first month-end that may form picks (default: as soon as M6 can)")
    m6.add_argument("--end", help="last session used; give a complete month's last session")
    m6.add_argument("--capital", type=float, default=1e6, help="starting rupees (default 10 lakh, as the paper trial)")
    m6.add_argument("--benchmark", action="append", metavar="INDEX",
                    help=f"a total-return index in <bronze>/indices.parquet; repeatable (default {DEFAULT_BENCHMARK!r})")
    m6.add_argument("--no-benchmark", action="store_true", help="compare with no index")
    m6.add_argument("--legacy-eod2", metavar="FOLDER", help="also run the legacy M6 on this eod2_data/daily folder")
    tune = m6.add_argument_group("rule settings (the judged run keeps the defaults; tests shrink them)")
    tune.add_argument("--ranks", nargs=2, type=int, default=[100, 250], metavar=("FROM", "TO"))
    tune.add_argument("--top", type=int, default=20)
    tune.add_argument("--lookback", type=int, default=6)
    tune.add_argument("--min-value", type=float, default=5e7)
    tune.add_argument("--min-history", type=int, default=260)
    a = ap.parse_args(argv)

    if a.cmd == "backtest":
        return _backtest_m6(a, ap)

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

    if a.cmd == "sectors":
        panel = asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger))
        smap, report = sectors.build(sectors.read_lists(a.lists), panel.master, sectors.load_vocab(a.vocab))
        smap.to_csv(a.out, index=False)
        print(json.dumps({**report, "written": a.out}, indent=1, default=str))
        return 0

    if a.cmd == "filings":
        panel = asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger))
        table, report = filings.build(filings.read(a.results), sid_of(panel.master))
        path = Path(a.bronze) / "filings.parquet"
        table.to_parquet(path, index=False)
        print(json.dumps({**report, "written": str(path)}, indent=1))
        return 0

    if a.cmd == "fundamentals":
        panel = asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger))
        files = xbrl.figures(a.xbrl, xbrl.listed(a.results, sid_of(panel.master)))
        table = xbrl.build(files, panel.events)
        path = Path(a.bronze) / "fundamentals.parquet"
        table.to_parquet(path, index=False)
        print(json.dumps({"files": len(files), "rows": len(table), "companies": int(table["sid"].nunique()),
                          "share_filled": table.iloc[:, 3:].notna().mean().round(3).to_dict(), "written": str(path)}, indent=1))
        return 0

    canaries = dict((c.split("=", 1) + [None])[:2] for c in a.canary)
    allow = reconcile.load_allow(a.allow) if a.allow else frozenset()
    report = reconcile.check(asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger)), canaries, allow)
    print(json.dumps(report, indent=1, default=str))
    return 0 if report["passed"] else 1


def _backtest_m6(a, ap) -> int:
    names = () if a.no_benchmark else tuple(a.benchmark or [DEFAULT_BENCHMARK])
    p = backtest.M6Params(ranks=tuple(a.ranks), top=a.top, lookback=a.lookback, min_value=a.min_value,
                          min_history=a.min_history, capital=a.capital, start=a.start, end=a.end, benchmarks=names)
    root = Path(a.bronze)
    files = sorted(root.glob("bronze_*.parquet"))
    if not files:
        ap.error(f"no bronze files in {a.bronze}")
    data = {f"bronze/{f.name}": manifest.file_hash(f) for f in files}
    data["ledger"] = manifest.file_hash(a.ledger)
    idx = None
    if names:
        if not (root / bronze.INDICES).exists():
            ap.error(f"no {bronze.INDICES} in {a.bronze} for the benchmark (or pass --no-benchmark)")
        idx = bronze.read_indices(root)
        have = set(idx.loc[idx["kind"] == "tri", "index"])
        if missing := [n for n in names if n not in have]:   # checked before the long run, not after
            ap.error(f"no total-return index {', '.join(map(repr, missing))} in {bronze.INDICES} "
                     "(scripts/fetch_tri.py, then nsq indices)")
        data["indices"] = manifest.file_hash(root / bronze.INDICES)
    legacy = None
    if a.legacy_eod2:
        legacy = backtest.legacy_m6(a.legacy_eod2, a.end)
        data["eod2_data"] = backtest.folder_hash(list(Path(a.legacy_eod2).glob("*.csv")))
    result = backtest.run_m6(asof.Panel(bronze.read(root), corp_actions.load(a.ledger)), CostModel.load(a.costs),
                             p, indices=idx, legacy=legacy)
    man = manifest.build(configs=[a.costs], data=data, params=result["summary"]["params"])
    backtest.write(result, a.out, man)
    s = result["summary"]
    print(json.dumps({"run_id": man["run_id"], "out": a.out, "first_picks": s["first_picks"],
                      "full": s["full"], "common_window": s["common_window"], "delisted": len(s["delisted"])},
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
