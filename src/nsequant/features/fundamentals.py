"""Fundamentals theme, and earnings surprise for events, from XBRL results (blueprint section 4.3, M5).

Every figure counts from the first session that closes after its XBRL file came out
(`ingest.xbrl.build`, `ingest.filings.day0`), never from the period end, and stays for `events.KEEP`
sessions unless newer results replace it. The features need `inp.fund`; without it they are skipped.
The files start in May 2018, so year-on-year figures start about May 2019.

Not built: accruals and debt to equity (the files carry too little cash flow and balance sheet).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .events import KEEP
from .registry import feature


def _latest(inp, col: str) -> pd.DataFrame:
    """The latest published value of one column of `inp.fund`; a missing one hides the value before it."""
    at = inp.sids.get_indexer(inp.fund["sid"])
    ok = at >= 0
    v = inp.fund[col].to_numpy(dtype=float)[ok]
    out = np.full(inp.close.shape, np.nan)
    out[inp.fund["pos"].to_numpy()[ok], at[ok]] = np.where(np.isnan(v), np.inf, v)
    return pd.DataFrame(out, index=inp.dates, columns=inp.sids).ffill(limit=KEEP).replace(np.inf, np.nan)


def _mcap(inp) -> pd.DataFrame:
    return (inp.raw_close * _latest(inp, "shares_then") * inp.share_mult).where(lambda m: m > 0)


@feature("gross_prof", "fundamentals", lookback=KEEP + 1, needs=("fund",))
def gross_prof(inp):
    """Gross profit of the last four quarters over book equity (total assets are not in the files before 2022)."""
    return _latest(inp, "gross_prof")


@feature("roe", "fundamentals", lookback=KEEP + 1, needs=("fund",))
def roe(inp):
    """Profit of the last four quarters over book equity."""
    return _latest(inp, "roe")


@feature("sales_growth", "fundamentals", lookback=KEEP + 1, needs=("fund",))
def sales_growth(inp):
    """The quarter's sales over the same quarter a year before, minus 1."""
    return _latest(inp, "sales_growth")


@feature("earn_yield", "fundamentals", lookback=KEEP + 1, needs=("fund",))
def earn_yield(inp):
    """Profit of the last four quarters over today's market value."""
    return _latest(inp, "profit_ttm") / _mcap(inp)


@feature("book_price", "fundamentals", lookback=KEEP + 1, needs=("fund",))
def book_price(inp):
    """Book equity over today's market value."""
    return _latest(inp, "equity") / _mcap(inp)


@feature("sue", "events", lookback=KEEP + 1, needs=("fund",))
def sue(inp):
    """Earnings surprise: the quarter's profit minus a year before, over the usual size of that change."""
    return _latest(inp, "sue")
