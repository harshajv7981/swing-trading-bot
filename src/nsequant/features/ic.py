"""The single-feature rank-IC table (blueprint section 5, P3 verification).

For each cross-sectional feature, on each decision date (the last session of each week), the rank
IC is the Spearman correlation across the eligible universe between the feature and the Stage 1
label y (equation 3). Labels span 20 sessions, so weekly ICs overlap by about four weeks; the
t-statistic uses Newey–West standard errors with `lags` = 4.

Run on real data on the Mac only (NSE data never leaves it):

    .venv/bin/python -m nsequant.features.ic data/bronze --ledger data/raw/ca_ledger.csv \\
        --start 2015-07-01 --end 2023-12-31 --out runs/p3_ic

The panel is cut at `--end` before anything is computed, so no label reads a price after it
(labels of the last 21 sessions come back empty) and the lockbox (2024-01 on) is never read.

It writes `ic_by_date.csv` (one IC per feature and date), `ic_table.csv` (per feature),
`ic_themes.csv` (per theme) and `run_manifest.json`, and prints the per-feature table as JSON.

**This is a study.** Its pass bar and how a theme counts as passing must be written down in a
pre-registration (docs/research/nsq-p3-ic-prereg.md) and the trials ledger before it is run.
The `leak_flag` column marks any feature whose mean |IC| exceeds 0.15, the blueprint's leakage
tripwire, for a check by hand.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

LEAK_IC = 0.15
LAGS = 4


def week_ends(dates: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(dates, index=dates)
    return pd.DatetimeIndex(s.groupby(dates.to_period("W-SUN")).max().to_numpy())


def rank_ic(feature: pd.DataFrame, label: pd.DataFrame, mask: pd.DataFrame | None = None,
            dates: pd.DatetimeIndex | None = None, min_names: int = 20) -> pd.Series:
    """Spearman correlation per date across securities where both values exist (inside `mask`)."""
    f, y = feature, label.reindex_like(feature)
    if dates is not None:
        f, y = f.reindex(dates), y.reindex(dates)
    both = f.notna() & y.notna()
    if mask is not None:
        both &= mask.reindex_like(f).fillna(False).astype(bool)
    fr = f.where(both).rank(axis=1)
    yr = y.where(both).rank(axis=1)
    fr, yr = fr.sub(fr.mean(axis=1), axis=0), yr.sub(yr.mean(axis=1), axis=0)
    num = (fr * yr).sum(axis=1)
    den = np.sqrt((fr ** 2).sum(axis=1) * (yr ** 2).sum(axis=1))
    ic = num / den.where(den > 0)
    return ic.where(both.sum(axis=1) >= min_names).dropna()


def nw_t(x: pd.Series, lags: int = LAGS) -> float:
    """t-statistic of the mean of x with Newey–West (Bartlett) standard errors."""
    v = np.asarray(x.dropna(), dtype=float)
    n = len(v)
    if n < 3:
        return float("nan")
    e = v - v.mean()
    s = e @ e / n
    for k in range(1, min(lags, n - 1) + 1):
        s += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    return float(v.mean() / np.sqrt(s / n)) if s > 0 else float("nan")


def table(ics: dict[str, pd.Series], themes: dict[str, str], lags: int = LAGS) -> pd.DataFrame:
    rows = [{"feature": name, "theme": themes[name], "dates": len(s), "mean_ic": s.mean(),
             "ic_ir": s.mean() / s.std() if s.std() > 0 else np.nan, "t_nw": nw_t(s, lags),
             "share_positive": (s > 0).mean(), "leak_flag": bool(abs(s.mean()) > LEAK_IC)}
            for name, s in ics.items()]
    return pd.DataFrame(rows).sort_values(["theme", "feature"], ignore_index=True)


def themes(tab: pd.DataFrame, t_bar: float = 2.0) -> pd.DataFrame:
    """Per theme: features, how many clear |t| > t_bar, and the strongest feature.

    |t| is used because a feature's sign is not fixed in advance (low volatility and high momentum
    both earn). How a theme counts as passing the P3 gate is for the pre-registration to fix."""
    g = tab.assign(abs_t=tab["t_nw"].abs()).groupby("theme")
    out = g.agg(features=("feature", "size"), above_bar=("abs_t", lambda s: int((s > t_bar).sum())),
                max_abs_t=("abs_t", "max"))
    best = tab.loc[tab.assign(abs_t=tab["t_nw"].abs()).groupby("theme")["abs_t"].idxmax().dropna()]
    out["strongest"] = best.set_index("theme")["feature"]
    return out.reset_index()


def run(inp, mask: pd.DataFrame, *, start=None, lags: int = LAGS):
    """(ic_by_date, ic_table, ic_themes, skipped) on the week-end sessions from `start` on."""
    from ..labels import forward
    from . import registry

    lab = forward.stage1(inp, mask)
    y = lab.pivot(index="date", columns="sid", values="y").reindex(index=inp.dates, columns=inp.sids)
    dates = week_ends(inp.dates)
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]
    ics, theme_of = {}, {}
    for f, raw in registry.iter_compute(inp):
        if f.kind != "cs":
            continue
        ics[f.name] = rank_ic(raw, y, mask, dates)
        theme_of[f.name] = f.theme
    by_date = pd.DataFrame(ics).rename_axis("date").reset_index()
    tab = table(ics, theme_of, lags)
    return by_date, tab, themes(tab), registry.skipped(inp)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nsequant.features.ic", description=__doc__.split("\n\n")[0])
    ap.add_argument("bronze")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--start", default="2015-07-01", help="first decision date (dev period)")
    ap.add_argument("--end", default="2023-12-31", help="the panel is cut here (dev period end)")
    ap.add_argument("--market", default="NIFTY 500", help="index in indices.parquet used as the market")
    ap.add_argument("--min-value", type=float, default=1e8, help="universe: 60-session median value, ₹")
    ap.add_argument("--out", default="runs/p3_ic")
    a = ap.parse_args(argv)

    from .. import manifest, universe
    from ..store import asof, bronze, corp_actions
    from . import inputs as inputs_mod, registry

    led = corp_actions.load(a.ledger)
    panel = asof.Panel(bronze.read(a.bronze), led)
    market = vix = None
    idx_path = Path(a.bronze) / bronze.INDICES
    if idx_path.exists():
        idx = bronze.read_indices(a.bronze)
        market = inputs_mod.market_from_indices(idx, a.market)
        vix = inputs_mod.vix_from_indices(idx)
    inp = inputs_mod.build(panel, end=a.end, market=market, vix=vix)
    raw = panel.get(end=a.end, asof=a.end, adjust="none")
    el = universe.eligible(raw, universe.locks(raw, panel.events), min_value=a.min_value)
    mask = el.pivot(index="date", columns="sid", values="eligible").reindex(
        index=inp.dates, columns=inp.sids).fillna(False).astype(bool)

    by_date, tab, th, skipped = run(inp, mask, start=a.start)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    by_date.to_csv(out / "ic_by_date.csv", index=False)
    tab.to_csv(out / "ic_table.csv", index=False)
    th.to_csv(out / "ic_themes.csv", index=False)
    man = manifest.build(data={"bronze": a.bronze, "ledger": manifest.file_hash(a.ledger)},
                         root=Path(__file__).resolve().parents[3])
    man.update({"feature_version": registry.version(), "market": inp.market_name, "start": a.start,
                "end": a.end, "min_value": a.min_value, "skipped": skipped, "labels_neutral": "market"})
    manifest.write(man, out / "run_manifest.json")
    print(tab.to_json(orient="records", indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
