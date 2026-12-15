"""The regime-decay monitor (blueprint section 4.4, "Regime decay").

A rolling 52-week out-of-sample rank IC of Stage 1. If IC_52w < 0 **and** its t < −1, Stage 1's
weight moves to the null composite, and moves back once IC_26w > 0.

A weekly IC is known only once its labels have ended: the IC of decision date d is used from the
first decision date on or after its `t1` (the latest label end that date). So on date d the
monitor reads only ICs whose labels ended by d's close, and a live run can compute it the same way.
The t-statistic is the plain one over the window (mean / (sd / √n)); overlap makes it generous,
which errs toward keeping the model.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LONG, SHORT = 52, 26
T_SWITCH = -1.0


def known(ic: pd.Series, t1: pd.Series) -> pd.DataFrame:
    """date, ic, known_from: when each weekly IC becomes usable (its labels' last session)."""
    df = pd.DataFrame({"ic": ic})
    df["known_from"] = pd.DatetimeIndex(t1.reindex(ic.index))
    return df


def states(ic: pd.Series, t1: pd.Series, *, long: int = LONG, short: int = SHORT,
           t_switch: float = T_SWITCH, min_weeks: int | None = None) -> pd.DataFrame:
    """Per decision date: ic_long, t_long, ic_short (over the ICs known by then) and `use_model`.

    `ic` is indexed by decision date; `t1` by the same dates (the last label end of each date)."""
    min_weeks = long if min_weeks is None else min_weeks
    k = known(ic, t1)
    rows, model = [], True
    for d in ic.index:
        past = k.loc[k["known_from"] <= d, "ic"]
        lw, sw = past.iloc[-long:], past.iloc[-short:]
        mean_l = lw.mean() if len(lw) else np.nan
        sd = lw.std()
        t_l = mean_l / (sd / np.sqrt(len(lw))) if len(lw) > 1 and sd > 0 else np.nan
        mean_s = sw.mean() if len(sw) else np.nan
        if len(lw) >= min_weeks:
            if model and mean_l < 0 and t_l < t_switch:
                model = False
            elif not model and mean_s > 0:
                model = True
        rows.append({"date": d, "weeks_known": len(past), "ic_long": mean_l, "t_long": t_l, "ic_short": mean_s,
                     "use_model": model})
    return pd.DataFrame(rows).set_index("date")


def blend(dates, s, null, use_model: pd.Series) -> np.ndarray:
    """The Stage 1 score where the monitor trusts the model, the null composite where it does not."""
    from .ranker import date_rank
    w = pd.Series(pd.DatetimeIndex(dates)).map(use_model).fillna(True).astype(bool).to_numpy()
    return date_rank(dates, np.where(w, np.asarray(s, float), np.asarray(null, float)))
