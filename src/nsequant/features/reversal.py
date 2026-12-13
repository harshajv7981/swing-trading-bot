"""Short-term reversal and lottery features (blueprint section 4.3, M5)."""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from .momentum import GAP, _ret
from .registry import feature


@feature("ret_5", "reversal", lookback=5 + GAP)
def ret_5(inp):
    """1-week total return."""
    return _ret(inp, 5)


@feature("ret_21", "reversal", lookback=21 + GAP)
def ret_21(inp):
    """1-month total return."""
    return _ret(inp, 21)


@feature("max_5_21", "reversal", lookback=21)
def max_5_21(inp):
    """MAX (Bali, Cakici, Whitelaw 2011): mean of the 5 largest daily returns over 21 sessions."""
    r = inp.ret.to_numpy()
    out = np.full(r.shape, np.nan)
    w, top, need = 21, 5, 15
    if r.shape[0] >= w:
        for j0 in range(0, r.shape[1], 256):          # column blocks keep the window view small
            block = r[:, j0:j0 + 256]
            view = sliding_window_view(block, w, axis=0)                 # (n−w+1, cols, w)
            valid = (~np.isnan(view)).sum(axis=2)
            filled = np.where(np.isnan(view), -np.inf, view)
            best = -np.partition(-filled, top - 1, axis=2)[:, :, :top]
            mean = best.mean(axis=2)
            out[w - 1:, j0:j0 + 256] = np.where(valid >= need, mean, np.nan)
    return pd.DataFrame(out, index=inp.dates, columns=inp.sids)


@feature("vwap_dist_20", "reversal", lookback=20)
def vwap_dist_20(inp):
    """Distance of the close from the 20-session volume-weighted average price."""
    pv = (inp.vwap * inp.volume).rolling(20, min_periods=10).sum()
    v = inp.volume.where(inp.vwap.notna()).rolling(20, min_periods=10).sum()
    return inp.close / (pv / v.where(v > 0)) - 1
