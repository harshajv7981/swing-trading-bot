"""Events theme: results announcements, dated by NSE's publication time (blueprint section 4.3, M5).

Day 0 is the first session whose close comes after the filing (`ingest.filings.day0`). The features
need `inp.results` (one row per results filing: sid, and `pos`, the row of its day 0), cut at the as-of
time; without it they are skipped.

The theme's third feature, `sue`, needs the results' figures: see `fundamentals`. Not built: net bulk and block buying, promoter holding and pledge.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .registry import feature

KEEP = 126   # sessions a result stays current: two reporting seasons; older than that, no value


def _at_events(inp, values: pd.DataFrame, delay: int) -> pd.DataFrame:
    """`values` on day 0 + `delay` of each result, carried until the next result or for KEEP sessions."""
    col = inp.sids.get_indexer(inp.results["sid"])
    row = inp.results["pos"].to_numpy() + delay
    ok = (col >= 0) & (row < len(inp.dates))
    v = values.to_numpy(dtype=float)[row[ok], col[ok]]
    out = np.full(inp.close.shape, np.nan)
    out[row[ok], col[ok]] = np.where(np.isnan(v), np.inf, v)   # inf: a result with no value hides the one before
    return pd.DataFrame(out, index=inp.dates, columns=inp.sids).ffill(limit=KEEP).replace(np.inf, np.nan)


@feature("ear_3", "events", lookback=KEEP + 4, needs=("results",))
def ear_3(inp):
    """Earnings-announcement return: return over the market in sessions −1, 0 and +1 of the last results."""
    excess = inp.ret.sub(inp.market, axis=0)
    return _at_events(inp, excess.rolling(3).sum(), delay=1)


@feature("results_age", "events", lookback=KEEP + 1, needs=("results",))
def results_age(inp):
    """Sessions since the last results (0 on day 0)."""
    n = pd.DataFrame(np.repeat(np.arange(len(inp.dates), dtype=float)[:, None], len(inp.sids), axis=1),
                     index=inp.dates, columns=inp.sids)
    return n - _at_events(inp, n, delay=0)
