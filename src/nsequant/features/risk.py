"""Risk features (blueprint section 4.3, M5). Daily log or simple total returns; the market is
`inp.market` (the Nifty 500 on the Mac, an equal-weight proxy otherwise)."""

from __future__ import annotations

import numpy as np

from . import _roll
from .registry import feature

Y = 252


@feature("vol_20", "risk", lookback=21)
def vol_20(inp):
    """St. dev. of daily log returns over 20 sessions."""
    return inp.logret.rolling(20, min_periods=15).std()


@feature("vol_60", "risk", lookback=61)
def vol_60(inp):
    """St. dev. of daily log returns over 60 sessions."""
    return inp.logret.rolling(60, min_periods=40).std()


@feature("ivol_60", "risk", lookback=61)
def ivol_60(inp):
    """Idiosyncratic volatility: residual st. dev. of a 60-session market regression."""
    _, _, resvar, _ = _roll.beta1(inp.ret, inp.market, 60, 40)
    return np.sqrt(resvar)


@feature("beta_252", "risk", lookback=Y + 2)
def beta_252(inp):
    """Dimson beta, one lag: β0 + β1 of r_t on the market at t and t−1, over 252 sessions."""
    return _roll.beta2_sum(inp.ret, inp.market, inp.market.shift(1), Y, 200)


@feature("downside_beta_252", "risk", lookback=Y + 1)
def downside_beta_252(inp):
    """Beta over the sessions of the last 252 when the market fell (Ang, Chen, Xing 2006)."""
    down = inp.ret.notna() & (inp.market < 0).to_numpy()[:, None]
    _, beta, _, _ = _roll.beta1(inp.ret, inp.market, Y, 60, extra=down)
    return beta


@feature("skew_60", "risk", lookback=61)
def skew_60(inp):
    """Skewness of daily log returns over 60 sessions."""
    return inp.logret.rolling(60, min_periods=40).skew()
