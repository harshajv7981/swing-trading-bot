"""How much of the capital is invested (blueprint Eq. 9): the volatility target and the bear brake.

Both use returns up to and including the close of the decision date only.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TARGET, FLOOR, HALFLIFE, WARMUP = 0.15, 0.3, 42, 42
BRAKE, TREND, VOL, WINDOW, QUANTILE = 0.5, 252, 20, 1250, 0.80


def bear(market: pd.Series) -> pd.Series:
    """True on sessions when the index is down over `TREND` sessions and its `VOL`-session volatility is
    above its own 80th percentile over the last 5 years (as many sessions as there are, from 252 on)."""
    sd = market.pct_change(fill_method=None).rolling(VOL).std()
    high = sd > sd.rolling(WINDOW, min_periods=TREND).quantile(QUANTILE)
    return (market / market.shift(TREND) - 1 < 0) & high


def exposure(returns: pd.Series, market: pd.Series, dates) -> pd.Series:
    """E on each of `dates`. `returns`: the strategy's daily returns at E = 1; `market`: index closes."""
    dates = pd.DatetimeIndex(dates)
    if missing := dates.difference(market.index).tolist():
        raise ValueError(f"no index close on {missing[0].date()}")
    vol = np.sqrt((returns ** 2).ewm(halflife=HALFLIFE, min_periods=WARMUP).mean() * 252)
    e = (TARGET / vol).clip(FLOOR, 1.0).reindex(dates).fillna(1.0)       # too little history yet: fully invested
    return e.where(~bear(market).reindex(dates), e.clip(upper=BRAKE)).rename("exposure")
