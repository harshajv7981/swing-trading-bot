"""The two baselines the engine must run (blueprint P2): M6 and the null composite.

Both take wide frames (date × sid) and return targets (date, sid, weight) for `sim.simulate`.

- **M6**, unchanged from the legacy studies (`m6_and_ew` in scripts/research/momentum_gold_study.py):
  at each month-end, the stocks ranked 101–250 by 60-session median traded value (≥ ₹5 cr, ≥ 260
  sessions of history), top 20 by the return from 6 month-ends back to 1 month-end back, equal weight.
- **Null composite** (blueprint section 3.3): the mean cross-sectional z-score of residual
  momentum 12-1 and 52-week-high proximity, top `top` of the eligible universe, equal weight.
  shortcut: industry momentum 6-1 and gross profitability are left out until sector and
  fundamentals data are in the panel (P3).
"""

from __future__ import annotations

import pandas as pd


def month_ends(px: pd.DataFrame) -> pd.DatetimeIndex:
    return px.groupby(px.index.to_period("M")).tail(1).index


def _targets(picks: dict) -> pd.DataFrame:
    rows = [(d, s, 1 / len(names)) for d, names in picks.items() for s in names]
    return pd.DataFrame(rows, columns=["date", "sid", "weight"])


def m6(px: pd.DataFrame, val: pd.DataFrame, me_dates: pd.DatetimeIndex | None = None, *, ranks=(100, 250),
       top: int = 20, lookback: int = 6, min_value: float = 5e7, min_history: int = 260) -> pd.DataFrame:
    me_dates = month_ends(px) if me_dates is None else me_dates
    me_px = px.ffill(limit=5).loc[me_dates]
    hist = px.notna().cumsum().loc[me_dates]
    medval = val.rolling(60, min_periods=40).median().loc[me_dates]
    picks = {}
    for i in range(lookback, len(me_dates) - 1):     # the last month-end has no month after it to hold through
        a = me_dates[i]
        ok = (hist.loc[a] >= min_history) & (medval.loc[a] >= min_value) & me_px.loc[a].notna()
        names = medval.loc[a][ok].sort_values(ascending=False).index[ranks[0]:ranks[1]]
        score = (me_px.iloc[i - 1] / me_px.iloc[i - lookback] - 1).reindex(names).dropna()
        picks[a] = list(score.nlargest(top).index)
    return _targets(picks)


def _z(x: pd.Series) -> pd.Series:
    return (x - x.mean()) / x.std() if x.std() > 0 else x * 0.0


def null_composite(px: pd.DataFrame, eligible: pd.DataFrame, rebalance: pd.DatetimeIndex | None = None, *,
                   top: int = 20, beta_months: int = 36, min_months: int = 24) -> pd.DataFrame:
    """`px`: total-return-adjusted closes; `eligible`: a bool frame of the same shape."""
    me = month_ends(px)
    rebalance = me if rebalance is None else rebalance
    m = px.ffill(limit=5).loc[me]
    r = m.pct_change(fill_method=None)
    mkt = r.mean(axis=1)
    high = px.rolling(252, min_periods=200).max()
    picks = {}
    for a in rebalance:
        i = me.get_loc(a)
        if i < min_months:
            continue
        win = r.iloc[max(1, i - beta_months + 1): i + 1]
        mw = mkt.loc[win.index]
        n = win.notna().sum()
        mx, my = mw.mean(), win.mean()
        beta = ((win - my).mul(mw - mx, axis=0)).mean() / ((mw - mx) ** 2).mean()
        resid = win - my - (mw - mx).to_frame().values * beta.values
        form = resid.iloc[-12:-1]                   # months t−11 … t−1: skip the latest month
        resmom = (form.sum() / form.std()).where(n >= min_months)
        prox = px.loc[a] / high.loc[a]
        ok = eligible.loc[a].fillna(False).astype(bool) & resmom.notna() & prox.notna()
        score = (_z(resmom[ok]) + _z(prox[ok])) / 2
        picks[a] = list(score.nlargest(top).index)
    return _targets({d: p for d, p in picks.items() if p})
