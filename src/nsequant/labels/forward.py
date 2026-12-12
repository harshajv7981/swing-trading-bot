"""The Stage 1 label (blueprint section 4.3, M4, equation 3).

    r_i,t   = log(P̃_{t+21}^VWAP / P̃_{t+1}^VWAP)       20-session total return, entry and exit at the
                                                         next session's VWAP (achievable: the signal is
                                                         formed at t's close)
    e_i     = r_i − mean_{j ∈ sector(i)} r_j             sector-neutral
    y_i,t   = Φ⁻¹( rank_CS(e_i / σ̂_i,60) / (n+1) )       risk-scaled, gaussianised rank
    relevance = quantile bucket of y in 0..4             lambdarank grades

Unlike a feature, a label looks ahead by design. What must hold is that it uses nothing past its
own exit session `t1`, which the purge in P4's CPCV relies on.

Choices and their limits:
- **Sector neutrality needs a sector map**, which is not ingested (`nsequant.sectors`). Without
  one, `e` subtracts the cross-sectional mean of the universe instead (market-neutral), and the
  result says so in its `neutral` column.
- **Missing exit.** If a security has no row at t+21 (suspended, or delisted inside the window),
  the last VWAP it traded at after t+1 is used and `stale_exit` is True. Delisting losses beyond
  the last print are the simulator's job (its 0.7 haircut), not the label's.
  shortcut: a delisting inside the window is labelled at its last traded VWAP.
- **No entry, no label.** If the security has no row at t+1, the label is NaN.
- σ̂_60 is the st. dev. of daily log total returns over the 60 sessions through t (at least 40).
- The mean, the rank and the grades on date t are taken over one set: the securities inside `mask`
  (the universe eligible on t, when given) with a forward return, a σ̂ and, with a sector map, a
  sector that day.
"""

from __future__ import annotations

from statistics import NormalDist

import numpy as np
import pandas as pd

HORIZON = 20
SIGMA_WINDOW, SIGMA_MIN = 60, 40
GRADES = 5


def forward_return(vwap: pd.DataFrame, horizon: int = HORIZON) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(r, stale_exit, exit_pos): log return from VWAP at t+1 to VWAP at t+1+horizon.

    `vwap` is total-return adjusted and indexed by session. exit_pos is the integer position of the
    session at t+1+horizon (the label's end, `t1`), NaN where the label is NaN.
    """
    entry = vwap.shift(-1)
    exact = vwap.shift(-(horizon + 1))
    filled = vwap.ffill(limit=horizon).shift(-(horizon + 1))   # last print in (t+1, t+1+horizon]
    stale = exact.isna() & filled.notna() & entry.notna()
    r = np.log(filled / entry)
    n = len(vwap)
    pos = np.arange(n, dtype=float) + horizon + 1
    pos[pos >= n] = np.nan
    exit_pos = pd.DataFrame(np.repeat(pos[:, None], vwap.shape[1], axis=1), index=vwap.index, columns=vwap.columns)
    return r, stale.where(r.notna(), False), exit_pos.where(r.notna())


def sigma(logret: pd.DataFrame, window: int = SIGMA_WINDOW, min_periods: int = SIGMA_MIN) -> pd.DataFrame:
    return logret.rolling(window, min_periods=min_periods).std()


def neutralise(r: pd.DataFrame, mask: pd.DataFrame | None = None,
               sector: pd.DataFrame | None = None) -> pd.DataFrame:
    """r minus its mean over the same date and sector (or over the date, without a sector frame)."""
    x = r.where(mask.fillna(False).astype(bool)) if mask is not None else r
    if sector is None:
        return x.sub(x.mean(axis=1), axis=0)
    long = x.stack().rename("r").to_frame()
    long["sector"] = sector.reindex_like(x).stack().reindex(long.index)
    long = long.dropna(subset=["sector"])   # no sector on that date: no sector-neutral label
    long["e"] = long["r"] - long.groupby([long.index.get_level_values(0), "sector"])["r"].transform("mean")
    return long["e"].unstack().reindex_like(x)


def gauss_rank(x: pd.DataFrame, mask: pd.DataFrame | None = None) -> pd.DataFrame:
    """Φ⁻¹(rank / (n+1)) per date, over the non-missing values inside `mask`. Ties share a rank."""
    if mask is not None:
        x = x.where(mask.fillna(False).astype(bool))
    rank = x.rank(axis=1, method="average")
    n = x.notna().sum(axis=1)
    q = rank.div(n + 1, axis=0).to_numpy()
    inv = np.vectorize(NormalDist().inv_cdf, otypes=[float])
    out = np.full(q.shape, np.nan)
    ok = ~np.isnan(q)
    if ok.any():
        out[ok] = inv(q[ok])
    return pd.DataFrame(out, index=x.index, columns=x.columns)


def grades(y: pd.DataFrame, k: int = GRADES) -> pd.DataFrame:
    """Quantile bucket 0 … k−1 of y per date (k−1 = best)."""
    rank = y.rank(axis=1, method="first")
    n = y.notna().sum(axis=1)
    g = np.floor(k * (rank.sub(1)).div(n, axis=0))
    return g.clip(upper=k - 1)


def stage1(inp, mask: pd.DataFrame | None = None, *, horizon: int = HORIZON) -> pd.DataFrame:
    """Long table: date, sid, t1, r, e, sigma, y, relevance, stale_exit, neutral.

    `inp` is a `features.inputs.Inputs` whose panel runs at least `horizon + 1` sessions past the
    last date to be labelled; later dates come back without a label.
    """
    r, stale, exit_pos = forward_return(inp.vwap, horizon)
    sig = sigma(inp.logret)
    ok = r.notna() & (sig > 0)          # one set of names for the mean, the rank and the grades
    if mask is not None:
        ok &= mask.reindex_like(r).fillna(False).astype(bool)
    if inp.sector is not None:
        ok &= inp.sector.reindex_like(r).notna()
    mask = ok
    e = neutralise(r, mask, inp.sector)
    scaled = e / sig.where(sig > 0)
    y = gauss_rank(scaled, mask)
    rel = grades(y)
    dates = inp.dates
    out = pd.concat({"r": r, "e": e, "sigma": sig, "y": y, "relevance": rel, "stale_exit": stale,
                     "exit_pos": exit_pos}, axis=1).stack(level=1)
    out = out[out["y"].notna()].reset_index()
    out["t1"] = dates[out["exit_pos"].astype(int).to_numpy()]
    out["relevance"] = out["relevance"].astype(int)
    out["stale_exit"] = out["stale_exit"].astype(bool)
    out["neutral"] = "market" if inp.sector is None else "sector"
    return out[["date", "sid", "t1", "r", "e", "sigma", "y", "relevance", "stale_exit", "neutral"]]
