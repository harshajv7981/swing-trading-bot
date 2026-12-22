"""The wide inputs every feature and label reads: one date × sid frame per field, as of one date.

`build(panel, start, end, asof)` reads `panel.get(start, end, asof, adjust="total")`, so it holds
only rows dated on or before `asof`, adjusted only for corporate actions with an ex-date on or
before `asof`. Every feature is a function of an `Inputs` and nothing else; that is what makes the
as-of invariance test (tests/nsequant/test_nsq_features.py) meaningful.

Fields:
- `close, open, high, low, vwap, prev_close`: total-return adjusted (dividends reinvested), so
  ratios of two prices are total returns. On an ex-date `close / prev_close − 1` is the true move
  (the panel scales prev_close by that day's own factor).
- `value`: traded value in ₹, as published (no adjustment needed).
- `volume, deliv`: share counts, divided by the price factor.
- `trades`: number of trades, where the data has it (the synthetic panel does not).
- `series`: EQ, BE, BZ, …
- `market`: the market's daily simple return. On the Mac, pass the Nifty 500 from
  `indices.parquet` (`market_from_indices`). Without one, the equal-weight mean of every
  security's daily return that session is used (a proxy, marked in `market_name`).
- `vix`: India VIX closes, if given.
- `results`: results filings with their day 0 (`nsequant.ingest.filings`), if given.
- `fund`: figures from results (`nsequant.ingest.xbrl`) with their day 0, if given. With them come
  `raw_close`, the close as published, and `share_mult`, the running product of splits and bonuses,
  because a market value needs a price level and a share count of the same day.
- `sector`: the sector in force on each date (`nsequant.sectors`), if a map is given.

Only the scale-free use of adjusted prices is safe: a later split rescales every earlier price by
the same factor, so ratios inside a window do not move, but a price *level* would. Features use
ratios, returns and ₹ values only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .. import sectors as sectors_mod
from ..ingest import filings as filings_mod

PRICE_FIELDS = ["close", "open", "high", "low", "vwap", "prev_close"]


@dataclass
class Inputs:
    close: pd.DataFrame
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    vwap: pd.DataFrame
    prev_close: pd.DataFrame
    value: pd.DataFrame
    volume: pd.DataFrame
    deliv: pd.DataFrame
    series: pd.DataFrame
    market: pd.Series
    market_name: str
    trades: pd.DataFrame | None = None
    vix: pd.Series | None = None
    sector: pd.DataFrame | None = None
    results: pd.DataFrame | None = None   # results filings: sid, pos (the row of day 0 in `dates`)
    fund: pd.DataFrame | None = None      # results figures: sid, pos, the table's columns, shares_then
    raw_close: pd.DataFrame | None = None
    share_mult: pd.DataFrame | None = None
    rows: pd.DataFrame = field(default=None, repr=False)   # the long adjusted rows, for universe.locks

    @property
    def dates(self) -> pd.DatetimeIndex:
        return self.close.index

    @property
    def sids(self) -> pd.Index:
        return self.close.columns

    @property
    def ret(self) -> pd.DataFrame:
        """Daily simple total return; NaN unless the security traded on both sessions."""
        if not hasattr(self, "_ret"):
            self._ret = self.close / self.close.shift(1) - 1
        return self._ret

    @property
    def logret(self) -> pd.DataFrame:
        if not hasattr(self, "_logret"):
            self._logret = np.log(self.close / self.close.shift(1))
        return self._logret

    def has(self, need: str) -> bool:
        return getattr(self, need, None) is not None


def market_from_indices(indices: pd.DataFrame, name: str = "NIFTY 500", kind: str = "price") -> pd.Series:
    """Daily simple returns of one index from `indices.parquet` (nsequant.ingest.indices)."""
    s = indices[(indices["index"] == name) & (indices["kind"] == kind)].set_index("date")["close"].sort_index()
    if s.empty:
        raise ValueError(f"no {kind} closes for {name!r} in the index table")
    return s.pct_change(fill_method=None).rename(name)


def vix_from_indices(indices: pd.DataFrame, name: str = "INDIA VIX") -> pd.Series | None:
    s = indices[(indices["index"] == name) & (indices["kind"] == "price")].set_index("date")["close"].sort_index()
    return s.rename(name) if len(s) else None


def _since_first_close(table: pd.DataFrame, dates: pd.DatetimeIndex) -> pd.DataFrame:
    """`table` with `pos`, the row of its day 0, without what is not out yet by the last session."""
    pos = filings_mod.day0(table["published_at"], dates)
    # position 0 also takes everything from before the first session: its day 0 is unknown
    keep = (pos > 0) & (pos < len(dates))
    return table[keep].assign(pos=pos[keep]).reset_index(drop=True)


def _share_mult(events: pd.DataFrame, sids, when) -> np.ndarray:
    """Shares held today per share held before the ledger began, for each (sid, date): splits,
    consolidations and bonuses with an ex-date up to that date."""
    # shortcut: new shares of a rights issue count from the next results on, not from the ex-date
    ev = events[[set(t.split("+")) <= {"split", "consolidation", "bonus", "dividend"} for t in events["types"]]]
    ev = ev[ev["f"] != 1].sort_values(["sid", "ex_date"])
    out = np.ones(len(when))
    where = pd.Series(np.arange(len(when))).groupby(np.asarray(sids)).indices
    for sid, e in ev.groupby("sid"):
        if sid in where:
            i = where[sid]
            total = np.concatenate([[1.0], (1 / e["f"].to_numpy()).cumprod()])
            out[i] = total[e["ex_date"].searchsorted(when[i], side="right")]
    return out


def build(panel, start=None, end=None, asof=None, *, market: pd.Series | None = None,
          vix: pd.Series | None = None, sector_map: pd.DataFrame | None = None,
          filings: pd.DataFrame | None = None, fundamentals: pd.DataFrame | None = None) -> Inputs:
    """Wide inputs from an `asof.Panel`. `asof` defaults to `end` (and both to the panel's last day).
    `filings`: results publications (`ingest.filings`); those after the as-of day's close are not read.
    `fundamentals`: figures from results (`ingest.xbrl`), read the same way."""
    asof = asof if asof is not None else end
    rows = panel.get(start=start, end=end, asof=asof, adjust="total")
    dates = pd.DatetimeIndex(sorted(rows["date"].unique()), name="date")
    sids = pd.Index(sorted(rows["sid"].unique()), name="sid")

    results = None
    if filings is not None:
        results = _since_first_close(filings, dates)[["sid", "pos"]]

    def wide(col: str) -> pd.DataFrame:
        return rows.pivot(index="date", columns="sid", values=col).reindex(index=dates, columns=sids)

    num = {c: wide(c).astype(float) for c in PRICE_FIELDS + ["value", "volume", "deliv_qty"]}
    fund = raw_close = mult = None
    if fundamentals is not None:
        fund = _since_first_close(fundamentals, dates)
        fund["shares_then"] = fund["shares"] / _share_mult(panel.events, fund["sid"], fund["period_end"].to_numpy())
        raw = panel.get(start=start, end=end, asof=asof, adjust="none")
        raw_close = raw.pivot(index="date", columns="sid", values="close").reindex(index=dates, columns=sids).astype(float)
        mult = pd.DataFrame(_share_mult(panel.events, np.tile(sids, len(dates)), np.repeat(dates.to_numpy(), len(sids)))
                            .reshape(len(dates), len(sids)), index=dates, columns=sids)

    trades = wide("trades").astype(float) if "trades" in rows.columns and rows["trades"].notna().any() else None
    if market is None:
        ret = num["close"] / num["close"].shift(1) - 1
        market, name = ret.mean(axis=1), "equal-weight proxy"
    else:
        market, name = market.reindex(dates), str(market.name or "market")
    return Inputs(close=num["close"], open=num["open"], high=num["high"], low=num["low"], vwap=num["vwap"],
                  prev_close=num["prev_close"], value=num["value"], volume=num["volume"], deliv=num["deliv_qty"],
                  series=wide("series"), market=market, market_name=name, trades=trades,
                  vix=vix.reindex(dates) if vix is not None else None,
                  sector=sectors_mod.asof_wide(sector_map, dates, sids), results=results,
                  fund=fund, raw_close=raw_close, share_mult=mult, rows=rows)
