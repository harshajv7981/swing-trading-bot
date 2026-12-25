"""P5's full portfolio (run B of docs/research/nsq-p5-portfolio-prereg.md): the Stage 1 scores through the
weekly optimiser, with costs and tax, against the Momentum 50 TRI and the price-only null.

Run once, on real data, on the Mac only (NSE data never leaves it). The paths' scores are P4's, read from its
output folder; only the walk-forward run fits models, on past data. Eight marks decide (`gate`), all needed.

Outputs in `--out`: paths.csv, returns.csv, weekly.csv, fills.csv.gz (the median path's), report.json, gate.json,
walk_forward_scores.csv.gz and run_manifest.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import pandas as pd

from .. import sim
from ..models import ensemble
from ..portfolio import exposure, optimise, risk, tax, weekly
from ..portfolio.costs import CostModel
from . import cpcv, leakage
from .stats import dsr, nw_ols, spa
from .stopcheck import BENCHMARK, MARKET, carry, risk_free, summary
from .study import DEV_END, DEV_START, Config, prepare, stage1_factory

CAPITAL, LARGE = 1e7, 5e7
FUND_FEE = 0.004
MARKS = {"sharpe": 0.9, "paths_above": 7, "dsr": 0.95, "spa_p": 0.10, "alpha_t": 3.0, "paths_above_null": 7}
ROWS = ["date", "sid", "close", "vwap", "value", "upper_lock", "lower_lock", "half_spread", "sigma", "adv"]


# ---------------------------------------------------------------- one portfolio

def play(world: dict, scores: pd.DataFrame, *, capital: float = CAPITAL, times: float = 1.0) -> dict:
    """One set of scores (date, sid, s) from its first date to the end. `times` multiplies every cost."""
    first = scores["date"].min()
    rows, charge = world["rows"], sim.nse(world["costs"])
    book = tax.Ledger()
    policy = weekly.Weekly(world["data"], scores, world["costs"], book, times)
    rows = rows[rows["date"] >= first]
    res = sim.simulate(rows.assign(half_spread=rows["half_spread"] * times), decide=policy, book=book,
                       events=world["events"], cost=lambda side, v, day: times * charge(side, v, day),
                       capital=capital, eta=times * sim.ETA, cash_rate=world["rf"])
    r = res.nav.pct_change().dropna()
    log, f = pd.DataFrame(policy.log), res.fills
    years, sold = len(r) / 252, f.loc[f["side"] == "sell", "value"].sum()
    held = (log["invested"] * res.nav.reindex(log["date"]).to_numpy()).mean()
    info = {**summary(r, world["rf"]), "turnover": sold / years / res.nav.mean(), "holding_months": 12 * held * years / sold,
            "charges": f["cost"].sum(), "tax": book.paid, "final_nav": res.nav.iloc[-1],
            "mean_exposure": log["exposure"].mean(), "mean_invested": log["invested"].mean(), "mean_names": log["names"].mean()}
    return {"returns": r, "info": {k: float(v) for k, v in info.items()}, "log": log, "fills": f}


_SHARED: list = []          # what every job of a pool reads, sent to each process once


def _start(shared) -> None:
    _SHARED[:] = [shared]


def _call(job):
    fn, args = job
    return fn(_SHARED[0], *args)


def spread(fn, shared, args: list[tuple], workers: int = 1) -> list:
    """[fn(shared, *a) for a in args], over `workers` processes."""
    if workers < 2:
        return [fn(shared, *a) for a in args]
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn"), initializer=_start, initargs=(shared,)) as ex:
        return list(ex.map(_call, [(fn, a) for a in args]))


def _play(world: dict, scores: pd.DataFrame, kw: dict) -> dict:
    return play(world, scores, **kw)


def play_all(world: dict, jobs: dict, workers: int = 1) -> dict:
    """{name: play(...)} for jobs {name: (scores, keywords)}."""
    return dict(zip(jobs, spread(_play, world, list(jobs.values()), workers)))


def _refit(shared, split: cpcv.Split) -> pd.DataFrame:
    ds, cfg = shared
    s = leakage.fit_predict(ds, stage1_factory(cfg))(split.train, split.test)
    return ds.meta.loc[split.test, ["date", "sid"]].assign(s=s)


def walk_forward(ds, cfg: Config | None = None, workers: int = 1) -> pd.DataFrame:
    """Scores (date, sid, s) from models retrained each month on labels that had already ended."""
    splits = cpcv.walk_forward(ds.meta["date"], ds.meta["t1"], ds.sessions)
    return pd.concat(spread(_refit, (ds, cfg or Config()), [(s,) for s in splits], workers), ignore_index=True)


# ---------------------------------------------------------------- the marks

def four_factor(r: pd.Series, factors: pd.DataFrame) -> dict:
    """Yearly alpha and its Newey–West t (6 lags) of daily returns on IIMA's monthly factors."""
    f = factors.set_index(pd.PeriodIndex(factors["Date"], freq="M"))[["MF", "SMB", "HML", "WML", "RF"]] / 100
    m = (1 + r).groupby(r.index.to_period("M")).prod() - 1
    f = f.reindex(m.index)
    if f.isna().any(axis=None):
        raise ValueError(f"no factors for {f.index[f.isna().any(axis=1)][0]}")
    coef, t = nw_ols((m - f["RF"]).to_numpy(), f[["MF", "SMB", "HML", "WML"]].to_numpy(), lags=6)
    return {"alpha": float(12 * coef[0]), "t": float(t[0]), "months": len(m)}


def median_path(table: pd.DataFrame) -> str:
    return table["sharpe"].sort_values().index[len(table) // 2]


def gate(table: pd.DataFrame, returns: pd.DataFrame, bench: pd.Series, null: dict, doubled: dict, rf: pd.Series,
         factors: pd.DataFrame, n_trials: int, var_sr: float) -> dict:
    """The eight marks. `table`: one row per path (`summary`), `null` and `doubled`: `summary` of those runs."""
    mid, ref, m = median_path(table), summary(bench, rf), MARKS
    r = returns[mid]
    d = dsr(r - rf.reindex(r.index), n_trials, var_sr)
    p, a = spa(r - bench, block=20)["p_value"], four_factor(r, factors)
    above, above_null = int((table["sharpe"] > ref["sharpe"]).sum()), int((table["sharpe"] > null["sharpe"]).sum())
    row = table.loc[mid]
    marks = {
        "1_sharpe": (row["sharpe"], m["sharpe"], row["sharpe"] >= m["sharpe"]),
        "2_paths_above_benchmark": (above, m["paths_above"], above >= m["paths_above"]),
        "3_worst_fall": (row["max_drawdown"], ref["max_drawdown"], row["max_drawdown"] >= ref["max_drawdown"]),
        "4_dsr": (d, m["dsr"], d >= m["dsr"]),
        "5_spa_p": (p, m["spa_p"], p <= m["spa_p"]),
        "6_alpha_t": (a["t"], m["alpha_t"], a["t"] >= m["alpha_t"]),
        "7_sharpe_costs_doubled": (doubled["sharpe"], ref["sharpe"], doubled["sharpe"] > ref["sharpe"]),
        "8_paths_above_null": (above_null, m["paths_above_null"], above_null >= m["paths_above_null"])}
    return {"marks": {k: {"value": float(v), "needed": float(n), "passes": bool(ok)} for k, (v, n, ok) in marks.items()},
            "passes": bool(all(ok for *_, ok in marks.values())), "median_path": mid, "of": len(table), "benchmark": ref,
            "null": null, "alpha": a, "n_trials": n_trials, "var_sr": var_sr}


def fund_after_tax(bench: pd.Series, rf: pd.Series, capital: float = CAPITAL) -> dict:
    """The index fund: the TRI less a yearly fee, sold on the last day at the long-term rate."""
    nav = capital * (1 + bench - FUND_FEE / 252).cumprod()
    nav.iloc[-1] -= tax.LONG * max(nav.iloc[-1] - capital - tax.EXEMPT, 0.0)
    r = nav.pct_change()
    r.iloc[0] = nav.iloc[0] / capital - 1
    return summary(r, rf)


def periods(returns: pd.DataFrame, rf: pd.Series) -> dict:
    """Return and Sharpe of every column by year and for the two halves."""
    y = returns.index.year
    cuts = {str(k): y == k for k in sorted(set(y))} | {"2015-2018": y <= 2018, "2019-2023": y >= 2019}
    return {k: {c: {f: summary(returns.loc[i, c].dropna(), rf)[f] for f in ("cagr", "sharpe")}
                for c in returns if returns.loc[i, c].notna().sum() > 20} for k, i in cuts.items()}


# ---------------------------------------------------------------- the run

def run(world: dict, paths: pd.DataFrame, null: pd.DataFrame, walk: pd.DataFrame, workers: int = 1) -> dict:
    """`paths`: date, sid, s0, s1, …; `null`, `walk`: date, sid, s. Everything but the marks."""
    cols = [c for c in paths if c[0] == "s" and c[1:].isdigit()]
    one = {c: paths[["date", "sid"]].assign(s=paths[c]) for c in cols}
    done = play_all(world, {**{c: (s, {}) for c, s in one.items()}, "null": (null, {}), "walk_forward": (walk, {})}, workers)
    table = pd.DataFrame({c: done[c]["info"] for c in cols}).T
    mid = median_path(table)
    done |= play_all(world, {"costs_doubled": (one[mid], {"times": 2.0}), "five_crore": (one[mid], {"capital": LARGE})}, workers)
    returns = pd.DataFrame({k: v["returns"] for k, v in done.items()})
    return {"table": table, "returns": returns, "runs": done, "median": mid}


def settings() -> dict:
    """The rules, for the registry's trial ids."""
    return {"kappa": weekly.KAPPA, "stock": weekly.STOCK, "day_value": weekly.DAY_VALUE, "sector": optimise.SECTOR,
            "vol": optimise.VOL, "smallest": optimise.SMALLEST, "eta": sim.ETA, "capital": CAPITAL,
            "risk": [risk.SESSIONS, risk.FACTORS, risk.HALFLIFE],
            "tax": [tax.SHORT, tax.LONG, tax.DIVIDEND, tax.EXEMPT, tax.CARRY_YEARS],
            "exposure": {k: getattr(exposure, k) for k in ("TARGET", "FLOOR", "HALFLIFE", "WARMUP", "BRAKE",
                                                           "TREND", "VOL", "WINDOW", "QUANTILE")}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nsequant.validate.portfolio_study", description=__doc__.split("\n\n")[0])
    ap.add_argument("bronze")
    for name in ("ledger", "sectors", "filings", "fundamentals"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--scores", required=True, help="the P4 run's output folder (scores.csv.gz, run_manifest.json)")
    ap.add_argument("--factors", required=True, help="IIMA's monthly factor file")
    ap.add_argument("--costs", default="config/nse_costs.toml")
    ap.add_argument("--registry", required=True, help="append the three trials to this registry CSV (runs/registry.csv)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="runs/p5_run_b")
    a = ap.parse_args(argv)

    from .. import manifest
    from ..store import bronze
    from .registry import Registry

    folder, out = Path(a.scores), Path(a.out)
    scores = pd.read_csv(folder / "scores.csv.gz", parse_dates=["date"])
    scores_run = json.loads((folder / "run_manifest.json").read_text())["run_id"]
    inputs = {k: manifest.file_hash(getattr(a, k)) for k in ("ledger", "sectors", "filings", "fundamentals", "factors")}
    ds, rows, events, adjusted, _ = prepare(a.bronze, a.ledger, {"start": DEV_START, "end": DEV_END, "min_value": 1e8},
                                            sectors=a.sectors, filings=a.filings, fundamentals=a.fundamentals)
    if not (len(ds) == len(scores) and all((ds.meta[c].to_numpy() == scores[c].to_numpy()).all() for c in ("date", "sid"))
            and np.allclose(ds.meta["y"], scores["y"], atol=1e-4)):
        raise ValueError("today's data does not give the rows and labels of the P4 run")
    null = ds.meta[["date", "sid"]].assign(s=ensemble.null_score(ds, ensemble.PRICE_NULL))
    out.mkdir(parents=True, exist_ok=True)
    walk = walk_forward(ds, workers=max(1, a.workers // 2))       # LightGBM uses 4 threads itself
    walk.to_csv(out / "walk_forward_scores.csv.gz", index=False, float_format="%.6g")

    idx = bronze.read_indices(a.bronze)
    close = {k: idx[(idx["index"] == n) & (idx["kind"] == kind)].set_index("date")["close"].sort_index().loc[:DEV_END]
             for k, n, kind in (("bench", BENCHMARK, "tri"), ("nifty_500", MARKET, "tri"), ("market", MARKET, "price"))}
    sessions, factors = sorted(rows["date"].unique()), pd.read_csv(a.factors, na_values="NA")
    smap = pd.read_csv(a.sectors).sort_values("valid_from").drop_duplicates("sid", keep="last").set_index("sid")["sector"]
    sids = scores["sid"].unique()
    rows, adjusted = rows[rows["sid"].isin(sids)], adjusted.loc[adjusted["sid"].isin(sids), ["sid", "date", "close"]]
    world = {"rows": rows.loc[rows["date"] >= scores["date"].min(), ROWS], "events": events, "costs": CostModel.load(a.costs),
             "rf": risk_free(factors, sessions),
             "data": weekly.Data.build(rows, adjusted, carry(close["market"], sessions), smap)}
    result = run(world, scores, null, walk, a.workers)

    returns, table, rf = result["returns"], result["table"], world["rf"]
    index = {k: close[k].pct_change(fill_method=None).reindex(returns.index) for k in ("bench", "nifty_500")}
    if index["bench"].isna().any():
        raise ValueError(f"no benchmark return on {index['bench'].index[index['bench'].isna()][0].date()}")
    info = {k: v["info"] for k, v in result["runs"].items()}
    cfg = {"stage": "p5_run_b", "rules": settings()}
    man = manifest.build(configs=[a.costs], params={**cfg, "scores": scores_run, "end": DEV_END}, root=Path(__file__).resolve().parents[3],
                         data={"bronze": a.bronze, **inputs, "scores": manifest.file_hash(folder / "scores.csv.gz")})
    reg = Registry(a.registry)
    man["trials"] = [reg.record(f"p5_run_b_{name}", {**cfg, "scores": src}, info[key], phase="P5", sharpe=info[key]["sharpe"] / 252 ** 0.5,
                                periods=int(returns[key].notna().sum()), code=(man.get("git") or {}).get("commit", ""), data=man["run_id"])
                     for name, src, key in (("model", scores_run, result["median"]), ("null", "price_null", "null"),
                                            ("walk_forward", "walk_forward", "walk_forward"))]
    man["registry_n"] = reg.n_trials()
    verdict = gate(table, returns, index["bench"], info["null"], info["costs_doubled"], rf, factors, reg.n_trials(), reg.sr_variance())
    wf = returns["walk_forward"].dropna().index
    every = returns.assign(benchmark=index["bench"], nifty_500=index["nifty_500"])
    report = {"runs": info, "nifty_500": summary(index["nifty_500"].dropna(), rf), "index_fund_after_fee_and_tax": fund_after_tax(index["bench"], rf),
              "walk_forward": {"from": str(wf[0].date()), "benchmark": summary(index["bench"].loc[wf], rf),
                               "median_path": summary(returns.loc[wf, result["median"]], rf), "null": summary(returns.loc[wf, "null"], rf)},
              "by_period": periods(every, rf),
              "every_path": {c: {"dsr": dsr(returns[c] - rf.reindex(returns.index), reg.n_trials(), reg.sr_variance()),
                                 "spa_p": spa(returns[c] - index["bench"], block=20)["p_value"],
                                 **four_factor(returns[c], factors)} for c in table.index}}
    table.rename_axis("path").to_csv(out / "paths.csv", float_format="%.10g", lineterminator="\n")
    every.to_csv(out / "returns.csv", float_format="%.10g", lineterminator="\n")
    mid = result["runs"][result["median"]]
    mid["log"].to_csv(out / "weekly.csv", index=False, float_format="%.6g", lineterminator="\n")
    mid["fills"].to_csv(out / "fills.csv.gz", index=False, float_format="%.10g")
    for name, obj in (("gate.json", verdict), ("report.json", report)):
        (out / name).write_text(json.dumps(obj, indent=1) + "\n")
    manifest.write(man, out / "run_manifest.json")
    print(json.dumps(verdict, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
