"""Context features: one value per date, the same for every security (blueprint section 4.3, M5).

They let the models learn how other features work in different markets. They are left out of
the cross-sectional rank (a constant has no rank) and out of the rank-IC table.

Left out until the data exists: FII net cash flow 5/20 (NSE's FII/DII file is not ingested).
"""

from __future__ import annotations

import numpy as np

from .momentum import _ret
from .registry import feature


def _mkt_ret(inp, n: int):
    return np.expm1(np.log1p(inp.market).rolling(n, min_periods=n - 2).sum())


@feature("mkt_ret_21", "context", lookback=22, kind="context")
def mkt_ret_21(inp):
    """Market return over 21 sessions."""
    return _mkt_ret(inp, 21)


@feature("mkt_ret_126", "context", lookback=127, kind="context")
def mkt_ret_126(inp):
    """Market return over 126 sessions."""
    return _mkt_ret(inp, 126)


@feature("mkt_vol_20", "context", lookback=21, kind="context")
def mkt_vol_20(inp):
    """St. dev. of the market's daily returns over 20 sessions."""
    return inp.market.rolling(20, min_periods=15).std()


@feature("breadth_200", "context", lookback=200, kind="context")
def breadth_200(inp):
    """Share of securities (with 200 sessions of closes) trading above their 200-session average.

    A flat stock's close equals its average up to ±1e-16, so "above" needs a 1e-10 relative margin."""
    ma = inp.close.rolling(200, min_periods=200).mean()
    above = (inp.close > ma * (1 + 1e-10)).where(ma.notna() & inp.close.notna())
    return above.mean(axis=1)


@feature("disp_21", "context", lookback=41, kind="context")
def disp_21(inp):
    """Cross-sectional dispersion: st. dev. across securities of the 21-session return."""
    return _ret(inp, 21).where(inp.close.notna()).std(axis=1)


@feature("vix", "context", lookback=0, needs=("vix",), kind="context")
def vix(inp):
    """India VIX close."""
    return inp.vix


@feature("vix_chg_20", "context", lookback=20, needs=("vix",), kind="context")
def vix_chg_20(inp):
    """Change in India VIX over 20 sessions (points)."""
    return inp.vix - inp.vix.shift(20)
