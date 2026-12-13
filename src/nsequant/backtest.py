"""`nsq backtest m6`: M6 on the survivorship-free panel (P2's open item, docs/nsequant-phases.md).

The runner reuses the P1 and P2 parts and adds no rule of its own:

1. the panel is built from the bronze store and the corporate-action ledger (`store.asof.Panel`);
2. `baselines.m6` picks the stocks at each month-end from price-adjusted EQ-series closes and
   traded values, exactly as the legacy studies did (eod2_data held EQ rows only);
3. `sim.simulate` trades the picks at the next session's VWAP with the NSE cost model, slippage,
   circuit locks, the participation cap, ex-date share changes and dividends, and realises a stock
   that stops trading at its last close × `haircut`. Held stocks are priced in every series
   (a stock that moves to BE before delisting keeps its real prices).

Three monthly series come out, so the survivorship effect can be told apart from the execution one:

- `m6`: the realistic run above (rupees, whole shares, from `capital`).
- `m6_close`: the same picks on the same panel with the legacy fill rules (same month-end close,
  0.20% a side, fractional shares, a stock that stops trading carried at its last close). Against
  `legacy_m6` this isolates the panel: survivors-only eod2_data versus every stock that traded.
- `legacy_m6` (optional, `legacy`): the legacy study itself (`m6_and_ew` in
  scripts/research/momentum_gold_study.py) on eod2_data.

plus one column per benchmark total-return index from `<bronze>/indices.parquet` (kind "tri").
Every monthly return is dated by the month-end session it ends on, as in the legacy studies.
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import baselines, sim, universe
from .portfolio.costs import CostModel
from .store import asof

DEFAULT_BENCHMARK = "NIFTY MIDCAP150 MOMENTUM 50"
STALE_DAYS = 7          # a benchmark close older than this at a month-end counts as missing
ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class M6Params:
    """The judged run uses the defaults: the legacy rule, ₹10 lakh like the paper trial."""
    ranks: tuple[int, int] = (100, 250)
    top: int = 20
    lookback: int = 6
    min_value: float = 5e7
    min_history: int = 260
    series: tuple[str, ...] = ("EQ",)      # who may be picked; held stocks are priced in any series
    capital: float = 1e6
    participation: float = 0.10
    delist_after: int = 20
    haircut: float = 0.7
    legacy_cost: float = 0.002             # a side, for m6_close (0.40% per unit of one-way turnover)
    start: str | None = None               # first month-end that may form picks
    end: str | None = None                 # last session used; pass a complete month's last session
    benchmarks: tuple[str, ...] = field(default=(DEFAULT_BENCHMARK,))


def column(index_name: str) -> str:
    return "tri_" + "_".join(index_name.lower().split())


def signal_frames(adj: pd.DataFrame, p: M6Params) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Wide closes and traded values (session × sid) of the series that may be picked, from the
    price-adjusted panel `adj`."""
    sessions = pd.DatetimeIndex(sorted(adj["date"].unique()))
    pick = adj[adj["series"].isin(p.series)]
    wide = lambda c: pick.pivot(index="date", columns="sid", values=c).reindex(sessions)   # noqa: E731
    return wide("close"), wide("value")


def m6_targets(px: pd.DataFrame, val: pd.DataFrame, p: M6Params) -> pd.DataFrame:
    tg = baselines.m6(px, val, ranks=p.ranks, top=p.top, lookback=p.lookback, min_value=p.min_value,
                      min_history=p.min_history)
    if p.start is not None:
        tg = tg[tg["date"] >= pd.Timestamp(p.start)]
    if not len(tg):
        raise ValueError("M6 picked nothing: too little history before --start/--end, or no stock passes the filters")
    return tg.reset_index(drop=True)


def benchmark(indices: pd.DataFrame, name: str, me: pd.DatetimeIndex) -> pd.Series:
    """Monthly returns of a total-return index between month-end sessions."""
    s = indices[(indices["index"] == name) & (indices["kind"] == "tri")]
    if not len(s):
        raise ValueError(f"no total-return index {name!r} in indices.parquet (run scripts/fetch_tri.py and nsq indices)")
    s = s.set_index(pd.to_datetime(s["date"]))["close"].sort_index()
    at = pd.Series([s.asof(d) for d in me], index=me, dtype=float)
    seen = pd.Series([s.index.asof(d) for d in me], index=me)
    at[(me - pd.DatetimeIndex(seen)).days > STALE_DAYS] = np.nan    # NaT (before the series) is NaN too
    return at.pct_change(fill_method=None)


def legacy_m6(eod2: str | Path, end: str | None) -> pd.Series:
    """The legacy M6 monthly series on survivors-only eod2_data, from the legacy code itself.

    Imports the frozen legacy package (as the golden test does); it goes when legacy/ goes in P6.
    """
    research = ROOT / "scripts/research"
    if not (research / "momentum_gold_study.py").exists():
        raise FileNotFoundError(f"legacy study not found in {research}: run nsq from a checkout of the repo")
    sys.path.insert(0, str(research))
    from momentum_gold_study import m6_and_ew       # legacy, loaded only when asked for
    from swingbot.momentum import load
    px, val = load(Path(eod2))
    if end is not None:
        px, val = px.loc[:end], val.loc[:end]
    if not len(px.columns):
        raise ValueError(f"no stock files in {eod2}")
    out, _ = m6_and_ew(px, val, baselines.month_ends(px))
    return out


def perf(r: pd.Series) -> dict:
    r = r.dropna()
    if not len(r):
        return {"months": 0}
    eq = (1 + r).cumprod()
    return {"months": len(r), "first": str(r.index[0].date()), "last": str(r.index[-1].date()),
            "mean_monthly": float(r.mean()), "cagr": float(eq.iloc[-1] ** (12 / len(r)) - 1),
            "vol": float(r.std() * np.sqrt(12)) if len(r) > 1 else None,
            "max_drawdown": float((eq / eq.cummax() - 1).min())}


def versus(a: pd.Series, b: pd.Series) -> dict:
    d = (a - b).dropna()
    n = len(d)
    t = float(d.mean() / (d.std() / np.sqrt(n))) if n > 1 and d.std() > 0 else None
    return {"months": n, "mean_monthly_diff": float(d.mean()) if n else None, "t": t,
            "months_ahead": int((d > 0).sum())}


def run_m6(panel: asof.Panel, cost_model: CostModel, p: M6Params | None = None, *,
           indices: pd.DataFrame | None = None, legacy: pd.Series | None = None) -> dict:
    """Run M6 both ways on `panel`; returns monthly, fills, targets and summary."""
    p = p or M6Params()
    adj = panel.get(end=p.end, asof=p.end, adjust="price")
    px, val = signal_frames(adj, p)
    tg = m6_targets(px, val, p)
    me = baselines.month_ends(px)
    first = tg["date"].min()

    # m6: next-session VWAP, NSE costs and every friction the simulator models
    raw = panel.get(end=p.end, asof=p.end, adjust="none")
    lk = universe.locks(raw, panel.events)
    rows = (raw.merge(lk[["sid", "date", "upper_lock", "lower_lock"]], on=["sid", "date"], how="left")
            .merge(sim.frictions(adj), on=["sid", "date"], how="left"))
    rows = rows[rows["date"] >= first]
    events = panel.events[panel.events["ex_date"] > first] if len(panel.events) else None
    res = sim.simulate(rows, tg, events=events, cost=sim.nse(cost_model), capital=p.capital,
                       participation=p.participation, delist_after=p.delist_after, haircut=p.haircut)

    # m6_close: the legacy fill rules on the same panel (the golden test's recipe)
    me_px = px.ffill(limit=5).loc[me]
    close_rows = me_px.rename_axis(index="date", columns="sid").stack().rename("close").reset_index()
    close_rows = close_rows[close_rows["date"] >= first]
    res_close = sim.simulate(close_rows, tg, fill="close", cost=sim.flat(p.legacy_cost), whole_shares=False,
                             delist_after=None, capital=1.0)

    held = me[me >= first]
    nav = res.nav.reindex(held)
    monthly = pd.DataFrame({"nav": nav, "m6": nav.pct_change(),
                            "m6_close": res_close.nav.reindex(held).pct_change()}, index=held)
    f = res.fills
    month_of = held[np.searchsorted(held.values, f["date"].values, side="left").clip(max=len(held) - 1)]
    fm = f.assign(me=month_of)
    by = fm.groupby("me")
    monthly["traded"] = by["value"].sum().reindex(held).fillna(0.0)
    monthly["costs"] = by["cost"].sum().reindex(held).fillna(0.0)
    monthly["turnover"] = monthly["traded"] / 2 / monthly["nav"].shift()   # one-way, of the month's opening NAV
    monthly["delisted"] = fm[fm["why"] == "delisted"].groupby("me").size().reindex(held).fillna(0).astype(int)
    series = ["m6", "m6_close"]
    if legacy is not None:
        lg = legacy.copy()
        lg.index = pd.DatetimeIndex(lg.index).to_period("M")
        monthly["legacy_m6"] = lg.reindex(held.to_period("M")).to_numpy()
        series.append("legacy_m6")
    for name in p.benchmarks:
        monthly[column(name)] = benchmark(indices, name, me).reindex(held)
        series.append(column(name))
    monthly = monthly.iloc[1:]           # the first month-end only forms the picks
    monthly.insert(0, "month", monthly.index.to_period("M").astype(str))
    monthly.index.name = "date"

    common = monthly[series].dropna()
    by_year = (1 + monthly[series]).groupby(monthly.index.year).prod(min_count=1) - 1
    delisted = f[f["why"] == "delisted"]
    summary = {
        "params": asdict(p),
        "first_picks": str(first.date()),
        "full": {s: perf(monthly[s]) for s in series},
        "common_window": {"months": len(common),
                          **{s: perf(common[s]) for s in series},
                          "m6_vs": {s: versus(common["m6"], common[s]) for s in series if s != "m6"},
                          "m6_close_vs_legacy_m6": versus(common["m6_close"], common["legacy_m6"])
                          if "legacy_m6" in series else None},
        "by_year": {str(y): {s: (None if pd.isna(v) else float(v)) for s, v in row.items()}
                    for y, row in by_year.iterrows()},
        "costs_total": float(f["cost"].sum()), "fills": len(f),
        "delisted": [{"date": str(d.date()), "sid": s, "value": float(v)}
                     for d, s, v in zip(delisted["date"], delisted["sid"], delisted["value"])],
        "final_nav": float(res.nav.iloc[-1]),
    }
    return {"monthly": monthly, "fills": f, "targets": tg, "summary": summary}


def folder_hash(paths: list[Path]) -> str:
    """One hash for many files: of each file's name and content hash, in name order."""
    h = hashlib.sha256()
    for path in sorted(paths):
        h.update(f"{path.name}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def write(result: dict, out: str | Path, manifest: dict) -> list[Path]:
    from . import manifest as manifest_mod
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / "monthly.csv", out / "fills.csv", out / "targets.csv", out / "summary.json"]
    result["monthly"].to_csv(paths[0], float_format="%.10g", lineterminator="\n")
    result["fills"].to_csv(paths[1], index=False, float_format="%.10g", lineterminator="\n")
    result["targets"].to_csv(paths[2], index=False, float_format="%.10g", lineterminator="\n")
    summary = {"run_id": manifest["run_id"], **result["summary"]}
    paths[3].write_text(json.dumps(summary, indent=1, default=str) + "\n")
    paths.append(manifest_mod.write(manifest, out / "run_manifest.json"))
    return paths
