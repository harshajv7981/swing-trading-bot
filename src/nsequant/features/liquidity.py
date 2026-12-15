"""Liquidity and microstructure features (blueprint section 4.3, M5). V is traded value in ₹.

Left out until the data exists: turnover (needs shares outstanding, which is not ingested).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .. import universe
from .registry import feature


@feature("log_medval_60", "liquidity", lookback=60)
def log_medval_60(inp):
    """Log of the median traded value over 60 sessions (size and liquidity in one)."""
    return np.log(inp.value.rolling(60, min_periods=40).median())


@feature("amihud_60", "liquidity", lookback=61)
def amihud_60(inp):
    """Amihud illiquidity: mean |daily return| per ₹ crore traded, over 60 sessions."""
    return (inp.ret.abs() / (inp.value / 1e7)).rolling(60, min_periods=40).mean()


@feature("vsurge_5_60", "liquidity", lookback=60)
def vsurge_5_60(inp):
    """Volume surge: mean traded value over 5 sessions over the mean over 60."""
    return inp.value.rolling(5, min_periods=3).mean() / inp.value.rolling(60, min_periods=40).mean()


def _deliv_pct(inp, n: int, min_periods: int) -> pd.DataFrame:
    d = inp.deliv.where(inp.volume.notna())
    v = inp.volume.where(d.notna())
    return d.rolling(n, min_periods=min_periods).sum() / v.rolling(n, min_periods=min_periods).sum()


@feature("deliv_20", "liquidity", lookback=20)
def deliv_20(inp):
    """Delivery share: deliverable quantity over traded quantity, summed over 20 sessions."""
    return _deliv_pct(inp, 20, 10)


@feature("deliv_chg_5_60", "liquidity", lookback=60)
def deliv_chg_5_60(inp):
    """Change in delivery share: the 5-session share minus the 60-session share."""
    return _deliv_pct(inp, 5, 3) - _deliv_pct(inp, 60, 40)


@feature("trades_per_cr_20", "liquidity", lookback=20, needs=("trades",))
def trades_per_cr_20(inp):
    """Trades per ₹ crore traded over 20 sessions (high = small, retail-sized orders)."""
    return inp.trades.rolling(20, min_periods=10).sum() / (inp.value.rolling(20, min_periods=10).sum() / 1e7)


@feature("ar_spread_20", "liquidity", lookback=21)
def ar_spread_20(inp):
    """Abdi–Ranaldo (2017) spread from close, high and low over the last 20 sessions.

    Each estimate needs two adjacent sessions (s−1, s) and is dated s, so nothing after t is read.
    Negative estimates are averaged in and the mean is floored at zero (as in `sim.frictions`)."""
    c = np.log(inp.close)
    eta = (np.log(inp.high) + np.log(inp.low)) / 2
    s2 = 4 * (c.shift(1) - eta.shift(1)) * (c.shift(1) - eta)
    return np.sqrt(s2.rolling(20, min_periods=10).mean().clip(lower=0))


@feature("lock_count_20", "liquidity", lookback=universe.BAND_WINDOW + 20)
def lock_count_20(inp):
    """Circuit-locked sessions (upper or lower) in the last 20, with the band inferred as in
    `universe.locks` from the last 250 sessions. On the total-adjusted panel close / prev_close − 1
    is the true move, ex-dates included, so no corporate-action events are needed here.

    The band is the max over BAND_WINDOW sessions, not rows: a stock that skips days would
    otherwise reach back past the declared lookback (the as-of check catches it)."""
    r = inp.rows
    day = universe.day_band(r["close"] / r["prev_close"] - 1)
    wide_day = pd.DataFrame({"date": r["date"], "sid": r["sid"], "b": day}).pivot(index="date", columns="sid", values="b")
    band = wide_day.reindex(index=inp.dates).rolling(universe.BAND_WINDOW, min_periods=1).max()
    band = band.rename_axis(index="date", columns="sid").stack().rename("band").reset_index()
    band = r[["sid", "date"]].merge(band, on=["sid", "date"], how="left")["band"].set_axis(r.index)
    lk = universe.locks(r, band=band)
    any_lock = (lk["upper_lock"] | lk["lower_lock"]).astype(float)
    wide = lk.assign(lock=any_lock).pivot(index="date", columns="sid", values="lock")
    wide = wide.reindex(index=inp.dates, columns=inp.sids)
    return wide.fillna(0.0).rolling(20, min_periods=1).sum()


@feature("not_eq", "liquidity", lookback=0)
def not_eq(inp):
    """1 if the security trades outside the EQ series today (BE, BZ: trade-for-trade), else 0."""
    return (inp.series != "EQ").astype(float).where(inp.series.notna())
