"""The Stage 2 label: triple barrier from entry at the next session's VWAP (blueprint section 4.3,
M4; López de Prado, *Advances in Financial Machine Learning*, ch. 3).

From entry at VWAP_{t+1}, with σ̂ the st. dev. of daily log total returns over the 20 sessions
through t:

    upper    = +2.0 · σ̂ · √20       checked against each close t+1 … t+20
    lower    = −1.5 · σ̂ · √20
    vertical = 20 sessions: exit at VWAP_{t+21}, the Stage 1 label's exit
    z = 1 if the upper barrier is hit first, or the vertical is reached with an excess return over
          the universe's equal-weight mean greater than the round-trip cost; else 0

A barrier touched on the close of t+k resolves the label on t+k (`t1`). A day with no row (a
suspension) cannot touch a barrier. Both barriers cannot be hit on one close.

`cost` is the round-trip cost as a log return: one number, or a date × sid frame (for example the
statutory round trip plus twice the Abdi–Ranaldo half-spread from `sim.frictions`). The default is
the blueprint's statutory round trip (0.222%), with no spread or impact: P4 should pass a per-name
frame.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .forward import HORIZON, forward_return

UP, DOWN = 2.0, 1.5
VOL_WINDOW, VOL_MIN = 20, 15
ROUND_TRIP = 0.00222


def label(inp, mask: pd.DataFrame | None = None, *, horizon: int = HORIZON, up: float = UP, down: float = DOWN,
          cost: float | pd.DataFrame = ROUND_TRIP) -> pd.DataFrame:
    """Long table: date, sid, t1, hit (upper/lower/vertical), ret, excess, z.

    Labels every (t, sid) inside `mask` (or every one with an entry, without a mask) whose window
    ends inside the panel.
    """
    close, vwap = inp.close, inp.vwap
    dates = inp.dates
    n, m = close.shape
    sig = inp.logret.rolling(VOL_WINDOW, min_periods=VOL_MIN).std().to_numpy()
    width = np.sqrt(horizon) * sig
    entry = vwap.shift(-1).to_numpy()
    c = close.to_numpy()

    r_vert, _, exit_pos = forward_return(vwap, horizon)
    use = ~np.isnan(r_vert.to_numpy()) & ~np.isnan(width) & (width > 0)
    if mask is not None:
        use &= mask.reindex_like(close).fillna(False).astype(bool).to_numpy()

    state = np.zeros((n, m), dtype=np.int8)        # 0 open, 1 upper, −1 lower
    t_hit = np.full((n, m), np.nan)
    ret_hit = np.full((n, m), np.nan)
    rows = np.arange(n)[:, None]
    for k in range(1, horizon + 1):                # close of t+k
        path = np.full((n, m), np.nan)
        if k < n:
            path[: n - k] = c[k:]
        with np.errstate(invalid="ignore", divide="ignore"):
            x = np.log(path / entry)
        open_ = (state == 0) & use
        hit_up = open_ & (x >= up * width)
        hit_dn = open_ & (x <= -down * width)
        for hit, s in ((hit_up, 1), (hit_dn, -1)):
            state[hit] = s
            t_hit[hit] = np.broadcast_to(rows + k, (n, m))[hit]
            ret_hit[hit] = x[hit]

    rv = r_vert.to_numpy()
    universe = np.where(use, rv, np.nan)
    cnt = (~np.isnan(universe)).sum(axis=1, keepdims=True)
    ew = np.where(cnt > 0, np.nansum(universe, axis=1, keepdims=True) / np.maximum(cnt, 1), np.nan)
    excess = rv - ew
    cst = cost.reindex_like(close).to_numpy() if isinstance(cost, pd.DataFrame) else np.full((n, m), cost)

    vertical = use & (state == 0)
    z = np.where(state == 1, 1.0, np.where(state == -1, 0.0, np.where(excess > cst, 1.0, 0.0)))
    t1 = np.where(vertical, exit_pos.to_numpy(), t_hit)
    ret = np.where(vertical, rv, ret_hit)
    hit = np.where(state == 1, "upper", np.where(state == -1, "lower", "vertical"))

    i, j = np.nonzero(use)
    return pd.DataFrame({
        "date": dates[i], "sid": close.columns[j], "t1": dates[t1[i, j].astype(int)], "hit": hit[i, j],
        "ret": ret[i, j], "excess": np.where(hit[i, j] == "vertical", excess[i, j], np.nan),
        "z": z[i, j].astype(int),
    }).sort_values(["date", "sid"], ignore_index=True)
