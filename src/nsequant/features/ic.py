"""The rank-IC tables, per feature and per theme composite (blueprint section 5, P3 verification).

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
`ic_themes.csv` (per theme, single features), `ic_composites.csv` (the judged number: one signed
composite per theme) and `run_manifest.json`, and prints the composite table as JSON.

**This is a study**, pre-registered in docs/research/nsq-p3-ic-prereg.md (agreed 2026-12-14). A
theme passes gate 2 when its composite, an equal-weight mean of its features' cross-sectional ranks
each multiplied by the sign in `SIGNS`, has a mean IC above 0 with Newey–West t > 2. `SIGNS` is
part of the pre-registration: changing it after the run is a new trial.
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
T_BAR = 2.0

# The direction each feature is expected to earn in, fixed before the run (pre-registration,
# 2026-12-14). +1: higher value, higher label; -1: lower value, higher label; 0: reported in the
# single-feature table but left out of its theme's composite (no settled direction).
SIGNS: dict[str, int] = {
    # momentum: past winners keep winning; frog_in_pan is negative for smooth momentum
    "mom_63": 1, "mom_126": 1, "mom_12_1": 1, "mom_12_7": 1, "resmom_12_1": 1, "ind_mom_126": 1,
    "high_52w": 1, "frog_in_pan": -1,
    # reversal and lottery: short-term losers and lottery-like names rebound or lag
    "ret_5": -1, "ret_21": -1, "max_5_21": -1, "vwap_dist_20": -1,
    # risk: the low-risk anomaly
    "vol_20": -1, "vol_60": -1, "ivol_60": -1, "beta_252": -1, "downside_beta_252": -1, "skew_60": -1,
    # liquidity: an illiquidity premium, plus attention and delivery (informed-buying) effects
    "log_medval_60": -1, "amihud_60": 1, "ar_spread_20": 1, "vsurge_5_60": 1, "deliv_20": 1,
    "deliv_chg_5_60": 1, "trades_per_cr_20": 0, "lock_count_20": 0, "not_eq": 0,
    # events: prices drift on in the direction of the announcement return. Added 2026-12-22 for the second P4
    # attempt (not part of the P3 pre-registration); fixed in docs/research/nsq-p4-second-prereg.md
    "ear_3": 1, "results_age": 0, "sue": 1,
    # fundamentals, added with them: profitable and cheap companies earn more; growth has no settled direction
    "gross_prof": 1, "roe": 1, "earn_yield": 1, "book_price": 1, "sales_growth": 0,
}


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


def composites(raws: dict[str, pd.DataFrame], theme_of: dict[str, str], y: pd.DataFrame,
               mask: pd.DataFrame | None, dates: pd.DatetimeIndex, signs: dict[str, int] = SIGNS,
               lags: int = LAGS, t_bar: float = T_BAR) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per theme, the signed equal-weight composite of its features' ranks and its rank IC.

    Each feature is ranked across the eligible names on each date (0 to 1), centred, multiplied by
    its sign, and the theme's composite is the mean over the features present for that name.
    Returns (ic_by_date per theme, table with `passes` = mean IC > 0 and t_nw > t_bar)."""
    from .registry import rank_cs

    missing = sorted(set(raws) - set(signs))
    if missing:
        raise ValueError(f"no pre-registered sign for {missing}")
    parts: dict[str, list[pd.DataFrame]] = {}
    for name, raw in raws.items():
        if signs[name]:
            r = rank_cs(raw.reindex(dates), None if mask is None else mask.reindex(dates)) - 0.5
            parts.setdefault(theme_of[name], []).append(signs[name] * r)
    ics, rows = {}, []
    for th, frames in sorted(parts.items()):
        stack = np.stack([f.to_numpy(dtype=float) for f in frames])
        with np.errstate(invalid="ignore"):
            n = np.isfinite(stack).sum(axis=0)
            comp = np.where(n > 0, np.nansum(stack, axis=0) / np.maximum(n, 1), np.nan)
        comp = pd.DataFrame(comp, index=frames[0].index, columns=frames[0].columns)
        s = rank_ic(comp, y, mask, dates)
        ics[th] = s
        t = nw_t(s, lags)
        rows.append({"theme": th, "features": len(frames), "dates": len(s), "mean_ic": s.mean(),
                     "t_nw": t, "share_positive": (s > 0).mean(),
                     "passes": bool(s.mean() > 0 and t > t_bar)})
    return pd.DataFrame(ics).rename_axis("date").reset_index(), pd.DataFrame(rows)


def run(inp, mask: pd.DataFrame, *, start=None, lags: int = LAGS):
    """(ic_by_date, ic_table, ic_themes, ic_composites, skipped) on the week-end sessions from `start` on."""
    from ..labels import forward
    from . import registry

    lab = forward.stage1(inp, mask)
    y = lab.pivot(index="date", columns="sid", values="y").reindex(index=inp.dates, columns=inp.sids)
    dates = week_ends(inp.dates)
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]
    ics, theme_of, raws = {}, {}, {}
    for f, raw in registry.iter_compute(inp):
        if f.kind != "cs":
            continue
        ics[f.name] = rank_ic(raw, y, mask, dates)
        theme_of[f.name] = f.theme
        raws[f.name] = raw.reindex(dates)
    by_date = pd.DataFrame(ics).rename_axis("date").reset_index()
    tab = table(ics, theme_of, lags)
    _, comp = composites(raws, theme_of, y, mask, dates, lags=lags)
    return by_date, tab, themes(tab), comp, registry.skipped(inp)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nsequant.features.ic", description=__doc__.split("\n\n")[0])
    ap.add_argument("bronze")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--start", default="2015-07-01", help="first decision date (dev period)")
    ap.add_argument("--end", default="2023-12-31", help="the panel is cut here (dev period end)")
    ap.add_argument("--market", default="NIFTY 500", help="index in indices.parquet used as the market")
    ap.add_argument("--min-value", type=float, default=1e8, help="universe: 60-session median value, ₹")
    ap.add_argument("--sectors", help="sector map CSV from `nsq sectors` (sid, valid_from, sector); without it labels are market-neutral")
    ap.add_argument("--filings", help="results publications from `nsq filings` (parquet); without it the events features are skipped")
    ap.add_argument("--fundamentals", help="results figures from `nsq fundamentals` (parquet); without it those features are skipped")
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
    smap = pd.read_csv(a.sectors) if a.sectors else None
    filed = pd.read_parquet(a.filings) if a.filings else None
    fund = pd.read_parquet(a.fundamentals) if a.fundamentals else None
    inp = inputs_mod.build(panel, end=a.end, market=market, vix=vix, sector_map=smap, filings=filed, fundamentals=fund)
    raw = panel.get(end=a.end, asof=a.end, adjust="none")
    el = universe.eligible(raw, universe.locks(raw, panel.events), min_value=a.min_value)
    mask = el.pivot(index="date", columns="sid", values="eligible").reindex(
        index=inp.dates, columns=inp.sids).fillna(False).astype(bool)

    by_date, tab, th, comp, skipped = run(inp, mask, start=a.start)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    by_date.to_csv(out / "ic_by_date.csv", index=False)
    tab.to_csv(out / "ic_table.csv", index=False)
    th.to_csv(out / "ic_themes.csv", index=False)
    comp.to_csv(out / "ic_composites.csv", index=False)
    data = {"bronze": a.bronze, "ledger": manifest.file_hash(a.ledger)}
    if a.sectors:
        data["sectors"] = manifest.file_hash(a.sectors)
    if a.filings:
        data["filings"] = manifest.file_hash(a.filings)
    if a.fundamentals:
        data["fundamentals"] = manifest.file_hash(a.fundamentals)
    man = manifest.build(data=data,
                         root=Path(__file__).resolve().parents[3])
    man.update({"feature_version": registry.version(), "market": inp.market_name, "start": a.start,
                "end": a.end, "min_value": a.min_value, "skipped": skipped, "labels_neutral": "sector" if a.sectors else "market",
                "signs": SIGNS, "t_bar": T_BAR, "themes_passing": int(comp["passes"].sum()),
                "leak_flags": tab.loc[tab["leak_flag"], "feature"].tolist()})
    manifest.write(man, out / "run_manifest.json")
    print(comp.to_json(orient="records", indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
