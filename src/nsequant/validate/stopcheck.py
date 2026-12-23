"""P5's stop check (run A of docs/research/nsq-p5-portfolio-prereg.md).

The best case for the Stage 1 scores: each week the top 20 at equal weight, with the volatility target
and the bear brake, and no costs, spread, impact or tax. Unless its Sharpe over the risk-free rate is
above the Momentum 50 TRI's on at least 7 of 9 paths, P5 fails and the full portfolio is not built.

Run on real data on the Mac only (NSE data never leaves it). The scores are P4's, read from its output
folder; nothing is refitted. Outputs in `--out`: paths.csv, returns.csv, gate.json, run_manifest.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from .. import sim
from ..portfolio import exposure as exposure_mod
from .stats import sharpe
from .study import DEV_END, targets

BENCHMARK, MARKET = "NIFTY MIDCAP150 MOMENTUM 50", "NIFTY 500"
TOP, PATHS_NEEDED = 20, 7


def risk_free(factors: pd.DataFrame, sessions) -> pd.Series:
    """IIMA's monthly risk-free rate (percent, columns Date and RF), spread evenly over a month's sessions."""
    sessions = pd.DatetimeIndex(sessions)
    month = sessions.to_period("M")
    rf = pd.Series(factors["RF"].to_numpy(float) / 100, index=pd.PeriodIndex(factors["Date"], freq="M"))
    in_month = pd.Series(1, index=month).groupby(level=0).transform("sum")
    out = pd.Series(rf.reindex(month).to_numpy() / in_month.to_numpy(), index=sessions, name="rf")
    if out.isna().any():
        raise ValueError(f"no risk-free rate for {out.index[out.isna()][0]:%Y-%m}")
    return out


def carry(close: pd.Series, sessions) -> pd.Series:
    """Index closes on every session, a missing one (NSE has no index file for 11 sessions of 2014–2016)
    filled with the last close before it, at most 5 sessions old."""
    return close.reindex(pd.DatetimeIndex(sessions)).ffill(limit=5)


def summary(r: pd.Series, rf: pd.Series) -> dict:
    nav = (1 + r).cumprod()
    return {"sharpe": sharpe(r - rf.reindex(r.index), 252), "cagr": float(nav.iloc[-1] ** (252 / len(r)) - 1),
            "vol": float(r.std() * 252 ** 0.5), "max_drawdown": float((nav / nav.cummax().clip(lower=1.0) - 1).min())}


def run(scores: pd.DataFrame, rows: pd.DataFrame, bench: pd.Series, market: pd.Series, rf: pd.Series, *,
        events=None, capital: float = 1e7, top: int = TOP) -> dict:
    """`scores`: date, sid and one column s0, s1, … per path; `rows`: simulator input; `bench`, `market`:
    index closes; `rf`: the daily risk-free rate."""
    meta = scores[["date", "sid"]].assign(sigma=float("nan"))
    rows = rows[(rows["date"] >= scores["date"].min()) & rows["sid"].isin(scores["sid"].unique())].drop(columns=["half_spread", "sigma", "adv"], errors="ignore")
    paths = [c for c in scores if c[0] == "s" and c[1:].isdigit()]
    recs, returns = [], {}

    def simulate(tg):
        nav = sim.simulate(rows, tg, events=events, capital=capital, cash_rate=rf).nav
        return nav.pct_change().dropna()

    for c in paths:
        tg = targets(meta, scores[c], top=top)
        e = exposure_mod.exposure(simulate(tg), market, sorted(tg["date"].unique()))
        r = simulate(tg.assign(weight=tg["weight"] * tg["date"].map(e)))
        returns[c] = r
        recs.append({"path": int(c[1:]), **summary(r, rf), "mean_exposure": float(e.mean())})
    out = pd.DataFrame(returns)
    b = bench.pct_change(fill_method=None).reindex(out.index)
    if b.isna().any():
        raise ValueError(f"no benchmark return on {b.index[b.isna()][0].date()}")
    ref = summary(b, rf)
    table = pd.DataFrame(recs)
    table["above_benchmark"] = table["sharpe"] > ref["sharpe"]
    n = int(table["above_benchmark"].sum())
    gate = {"benchmark": ref, "median_path_sharpe": float(table["sharpe"].median()),
            "paths_above": n, "of": len(table), "needed": PATHS_NEEDED, "passes": n >= PATHS_NEEDED}
    return {"paths": table, "returns": out.assign(benchmark=b), "gate": gate}


def trial(scores_run: str) -> dict:
    """The registry's config of this trial."""
    return {"stage": "p5_stop_check", "scores": scores_run, "top": TOP, "weights": "equal", "costs": "none", "tax": "none",
            "exposure": {k: getattr(exposure_mod, k) for k in ("TARGET", "FLOOR", "HALFLIFE", "WARMUP", "BRAKE",
                                                               "TREND", "VOL", "WINDOW", "QUANTILE")}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nsequant.validate.stopcheck", description=__doc__.split("\n\n")[0])
    ap.add_argument("bronze")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--scores", required=True, help="the P4 run's output folder (scores.csv.gz, run_manifest.json)")
    ap.add_argument("--factors", required=True, help="IIMA's monthly factor file, for the risk-free rate")
    ap.add_argument("--capital", type=float, default=1e7)
    ap.add_argument("--registry", default=None, help="append the trial to this registry CSV (runs/registry.csv)")
    ap.add_argument("--out", default="runs/p5_stop")
    a = ap.parse_args(argv)

    from .. import manifest
    from ..store import bronze
    from .registry import Registry

    folder = Path(a.scores)
    scores = pd.read_csv(folder / "scores.csv.gz", parse_dates=["date"])
    scores_run = json.loads((folder / "run_manifest.json").read_text())["run_id"]
    rows, events = load_rows(a.bronze, a.ledger)
    idx = bronze.read_indices(a.bronze)
    close = {k: idx[(idx["index"] == n) & (idx["kind"] == kind)].set_index("date")["close"].sort_index().loc[:DEV_END]
             for k, n, kind in (("bench", BENCHMARK, "tri"), ("market", MARKET, "price"))}
    sessions = sorted(rows["date"].unique())
    rf = risk_free(pd.read_csv(a.factors, na_values="NA"), sessions)
    close["market"] = carry(close["market"], sessions)

    result = run(scores, rows, close["bench"], close["market"], rf, events=events, capital=a.capital)
    cfg = trial(scores_run)
    man = manifest.build(params={**cfg, "capital": a.capital, "end": DEV_END}, root=Path(__file__).resolve().parents[3],
                         data={"bronze": a.bronze, "ledger": manifest.file_hash(a.ledger), "factors": manifest.file_hash(a.factors),
                               "scores": manifest.file_hash(folder / "scores.csv.gz")})
    if a.registry:
        reg = Registry(a.registry)
        med = result["gate"]["median_path_sharpe"]
        man["trials"] = [reg.record("p5_stop_check", cfg, {"gate": result["gate"], "paths": result["paths"].to_dict("list")},
                                    phase="P5", sharpe=med / 252 ** 0.5, periods=len(result["returns"]),
                                    code=(man.get("git") or {}).get("commit", ""), data=man["run_id"])]
        man["registry_n"] = reg.n_trials()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    result["paths"].to_csv(out / "paths.csv", index=False, float_format="%.10g", lineterminator="\n")
    result["returns"].to_csv(out / "returns.csv", float_format="%.10g", lineterminator="\n")
    (out / "gate.json").write_text(json.dumps(result["gate"], indent=1) + "\n")
    manifest.write(man, out / "run_manifest.json")
    print(json.dumps(result["gate"], indent=1))
    return 0


def load_rows(bronze_dir: str, ledger: str) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """Unadjusted prices with circuit locks up to the end of the dev period, and the ledger's events."""
    from .. import universe
    from ..store import asof, bronze, corp_actions
    panel = asof.Panel(bronze.read(bronze_dir), corp_actions.load(ledger))
    raw = panel.get(end=DEV_END, asof=DEV_END, adjust="none")
    lk = universe.locks(raw, panel.events)
    rows = raw.merge(lk[["sid", "date", "upper_lock", "lower_lock"]], on=["sid", "date"], how="left")
    return rows, panel.events if len(panel.events) else None


if __name__ == "__main__":
    sys.exit(main())
