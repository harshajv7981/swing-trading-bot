"""The point-in-time universe (blueprint section 3.2, M3): who may be bought on each session.

Everything is computed from the panel through date t only, so there is no index-membership
look-ahead. Two functions:

- `locks(rows, events)`: the price band and circuit locks per (sid, date), equation (2). NSE
  does not re-base the previous close on an ex-date, so the reference price there is
  `prev_close · f − dividend`.
- `eligible(rows, locks)`: the entry filter. BE/BZ and other non-EQ series may be held but
  never entered, and exchange-traded funds (ISIN starting INF) are not stocks: never eligible.

Departures from the blueprint, both because a band inferred from moves cannot tell a calm
large cap from a 5%-band stock:
- the inferred band is the max over BAND_WINDOW sessions, not 20;
- the ASM/GSM history proxy "band ≤ 5%" is left out. shortcut: use NSE's published band
  (sec_list) as `band` when it is in the data, and the ASM/GSM lists live.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

BANDS = np.array([0.02, 0.05, 0.10, 0.20])
TOL = 0.0005
BAND_WINDOW = 250


def day_band(move: pd.Series) -> pd.Series:
    """The smallest band each day's move fits in (inf past the widest, NaN where the move is)."""
    idx = np.searchsorted(BANDS + TOL, move.abs().to_numpy())
    day = pd.Series(np.where(idx < len(BANDS), BANDS[np.minimum(idx, len(BANDS) - 1)], np.inf), index=move.index)
    return day.where(move.notna())


def locks(rows: pd.DataFrame, events: pd.DataFrame | None = None, band: pd.Series | None = None) -> pd.DataFrame:
    """(sid, date, move, band, upper_lock, lower_lock). `band`, if given, is the known band per row."""
    r = rows[["sid", "date", "high", "low", "close", "prev_close"]].copy()
    if events is not None and len(events):
        ev = events[["sid", "ex_date", "f", "div"]].rename(columns={"ex_date": "date"})
        r = r.merge(ev, on=["sid", "date"], how="left")
    else:
        r["f"], r["div"] = np.nan, np.nan
    r["move"] = r["close"] / (r["prev_close"] * r["f"].fillna(1.0) - r["div"].fillna(0.0)) - 1
    if band is None:
        day = day_band(r["move"])
        r = r.sort_values(["sid", "date"])
        band = day.loc[r.index].groupby(r["sid"]).transform(lambda x: x.rolling(BAND_WINDOW, min_periods=1).max())
    r["band"] = band
    r["upper_lock"] = (r["close"] == r["high"]) & (r["move"] >= r["band"] - TOL)
    r["lower_lock"] = (r["close"] == r["low"]) & (r["move"] <= TOL - r["band"])
    return r[["sid", "date", "move", "band", "upper_lock", "lower_lock"]].sort_values(["sid", "date"],
                                                                                      ignore_index=True)


def eligible(rows: pd.DataFrame, lk: pd.DataFrame, *, min_sessions: int = 252, min_value: float = 1e8,
             min_price: float = 30.0, max_zero_days: int = 3, max_lock_days: int = 2, max_rank: int = 600,
             series: tuple[str, ...] = ("EQ",)) -> pd.DataFrame:
    """(sid, date, median_value, eligible) on every session each security has a row.

    A session after listing with no row counts as a zero-volume day and as zero traded value.
    """
    sessions = pd.Index(sorted(rows["date"].unique()))
    wide = lambda c, df=rows: df.pivot(index="date", columns="sid", values=c).reindex(sessions)   # noqa: E731
    value, volume, close = wide("value"), wide("volume"), wide("close")
    listed = value.notna().cummax()
    value = value.where(~listed | value.notna(), 0.0).where(listed)
    zero = ((volume.fillna(0) <= 0) & listed).astype(float).where(listed)
    lock = wide("upper_lock", lk).fillna(False).astype(bool) | wide("lower_lock", lk).fillna(False).astype(bool)

    med = value.rolling(60, min_periods=60).median()
    ok = ((listed.cumsum() >= min_sessions) & (med >= min_value) & (close >= min_price)
          & (zero.rolling(60, min_periods=1).sum() <= max_zero_days)
          & (lock.astype(float).rolling(20, min_periods=1).sum() <= max_lock_days)
          & wide("series").isin(series) & ~value.columns.str.startswith("INF"))
    rank = med.where(ok).rank(axis=1, ascending=False, method="first")
    ok &= rank <= max_rank
    long = lambda w, name: w.rename_axis(index="date", columns="sid").stack().rename(name).reset_index()  # noqa: E731
    out = (rows[["sid", "date"]].merge(long(med, "median_value"), how="left")
           .merge(long(ok, "eligible"), how="left"))
    out["eligible"] = out["eligible"].fillna(False).astype(bool)
    return out.sort_values(["sid", "date"], ignore_index=True)
