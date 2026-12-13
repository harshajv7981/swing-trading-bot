"""Rolling regressions on wide frames, with each security's own missing days left out.

Every statistic is built from rolling sums over the sessions where both the stock's return and
the regressor exist, so a stock with gaps is regressed on exactly its own days.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _bcast(x: pd.Series, like: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(np.repeat(x.reindex(like.index).to_numpy()[:, None], like.shape[1], axis=1),
                        index=like.index, columns=like.columns)


def sums(y: pd.DataFrame, xs: list[pd.Series], window: int, min_periods: int, extra: pd.DataFrame | None = None):
    """Rolling n, Σy, Σyy, Σx_k, Σx_k·x_l, Σx_k·y over common valid days (an optional `extra`
    bool frame narrows the days further). Windows with fewer than `min_periods` days are NaN."""
    X = [_bcast(x, y) for x in xs]
    valid = y.notna()
    for x in X:
        valid &= x.notna()
    if extra is not None:
        valid &= extra.fillna(False).astype(bool)
    v = valid.astype(float)
    yv = y.where(valid, 0.0)
    Xv = [x.where(valid, 0.0) for x in X]
    roll = lambda f: f.rolling(window, min_periods=1).sum()   # noqa: E731
    n = roll(v)
    out = {"n": n.where(n >= min_periods), "y": roll(yv), "yy": roll(yv * yv)}
    for k, a in enumerate(Xv):
        out[f"x{k}"] = roll(a)
        out[f"x{k}y"] = roll(a * yv)
        for l in range(k, len(Xv)):   # noqa: E741
            out[f"x{k}x{l}"] = roll(a * Xv[l])
    return out


def beta1(y: pd.DataFrame, x: pd.Series, window: int, min_periods: int, extra=None):
    """(alpha, beta, residual variance, n) of y = α + βx over each window."""
    s = sums(y, [x], window, min_periods, extra)
    n = s["n"]
    sxx = s["x0x0"] - s["x0"] ** 2 / n
    sxy = s["x0y"] - s["x0"] * s["y"] / n
    syy = s["yy"] - s["y"] ** 2 / n
    beta = sxy / sxx.where(sxx > 0)
    alpha = (s["y"] - beta * s["x0"]) / n
    resvar = (syy - beta * sxy) / (n - 2)
    return alpha, beta, resvar.clip(lower=0), n


def beta2_sum(y: pd.DataFrame, x0: pd.Series, x1: pd.Series, window: int, min_periods: int):
    """β0 + β1 of y = α + β0·x0 + β1·x1 (the Dimson beta with x1 the lagged market)."""
    s = sums(y, [x0, x1], window, min_periods)
    n = s["n"]
    c00 = s["x0x0"] - s["x0"] ** 2 / n
    c11 = s["x1x1"] - s["x1"] ** 2 / n
    c01 = s["x0x1"] - s["x0"] * s["x1"] / n
    c0y = s["x0y"] - s["x0"] * s["y"] / n
    c1y = s["x1y"] - s["x1"] * s["y"] / n
    det = c00 * c11 - c01 ** 2
    det = det.where(det.abs() > 1e-18)
    b0 = (c11 * c0y - c01 * c1y) / det
    b1 = (c00 * c1y - c01 * c0y) / det
    return b0 + b1


def window_sums(y: pd.DataFrame, x: pd.Series, window: int):
    """Rolling Σ1, Σy, Σyy, Σx, Σxx, Σxy over common valid days (no minimum)."""
    s = sums(y, [x], window, 1)
    return s["n"], s["y"], s["yy"], s["x0"], s["x0x0"], s["x0y"]
