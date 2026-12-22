"""Momentum features (blueprint section 4.3, M5). One month is 21 sessions, one year 252.

Lagged prices come from the close carried forward over at most 20 missing sessions, so a short
suspension inside a lookback does not blank the feature; the feature itself is still NaN on any
day the security has no row.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import _roll
from .registry import feature

M, Y = 21, 252
GAP = 20


def _px(inp) -> pd.DataFrame:
    if not hasattr(inp, "_px"):
        inp._px = inp.close.ffill(limit=GAP)
    return inp._px


def _ret(inp, a: int, b: int = 0) -> pd.DataFrame:
    """Total return from the close a sessions back to the close b sessions back."""
    px = _px(inp)
    return px.shift(b) / px.shift(a) - 1


@feature("mom_63", "momentum", lookback=63 + GAP)
def mom_63(inp):
    """3-month total return."""
    return _ret(inp, 63)


@feature("mom_126", "momentum", lookback=126 + GAP)
def mom_126(inp):
    """6-month total return."""
    return _ret(inp, 126)


@feature("mom_12_1", "momentum", lookback=Y + GAP)
def mom_12_1(inp):
    """12-1 momentum: return from 12 months back to 1 month back."""
    return _ret(inp, Y, M)


@feature("mom_12_7", "momentum", lookback=Y + GAP)
def mom_12_7(inp):
    """12-7 momentum (Novy-Marx 2012): return from 12 months back to 7 months back."""
    return _ret(inp, Y, 7 * M)


@feature("resmom_12_1", "momentum", lookback=Y + 1)
def resmom_12_1(inp):
    """Residual momentum 12-1: Σε / σ(ε) over months 12…2, ε from a 252-session market regression.

    shortcut: market only. The blueprint regresses on market + sector; add the sector's
    equal-weight return as a second regressor once a sector map is in the data.
    """
    r, m = inp.ret, inp.market
    alpha, beta, _, n = _roll.beta1(r, m, Y, 200)
    nf, sy, syy, sx, sxx, sxy = (s.shift(M) for s in _roll.window_sums(r, m, Y - M))
    sum_e = sy - nf * alpha - beta * sx
    sum_e2 = (syy + nf * alpha ** 2 + beta ** 2 * sxx - 2 * alpha * sy - 2 * beta * sxy + 2 * alpha * beta * sx)
    var_e = (sum_e2 - sum_e ** 2 / nf) / (nf - 1)
    return (sum_e / np.sqrt(var_e.where(var_e > 0))).where(n.notna() & (nf >= 150))


@feature("ind_mom_126", "momentum", lookback=126 + GAP, needs=("sector",))
def ind_mom_126(inp):
    """Industry momentum: the equal-weight 6-month return of the security's sector."""
    r = _ret(inp, 126).where(inp.close.notna())
    long = pd.DataFrame({"r": r.stack(), "sector": inp.sector.reindex_like(r).stack()}).dropna()
    long["ind"] = long.groupby([long.index.get_level_values(0), "sector"])["r"].transform("mean")
    return long["ind"].unstack().reindex_like(r)


@feature("high_52w", "momentum", lookback=Y)
def high_52w(inp):
    """52-week-high proximity: close over the highest close of the last 252 sessions."""
    return inp.close / inp.close.rolling(Y, min_periods=200).max()


@feature("frog_in_pan", "momentum", lookback=Y + GAP)
def frog_in_pan(inp):
    """Information discreteness (Da, Gurun, Warachka 2014): sgn(r_252) · (%neg − %pos) days.

    Negative = momentum that built up in many small moves (the kind that persists).
    A flat day or year comes out as ±1e-16 after price adjustment, so |r| < 1e-10 counts as zero."""
    r = inp.ret.mask(inp.ret.abs() < 1e-10, 0.0)
    year = _ret(inp, Y)
    n = r.notna().astype(float).rolling(Y, min_periods=1).sum()
    neg = (r < 0).astype(float).rolling(Y, min_periods=1).sum()
    pos = (r > 0).astype(float).rolling(Y, min_periods=1).sum()
    return (np.sign(year.mask(year.abs() < 1e-10, 0.0)) * (neg - pos) / n).where(n >= 200)
