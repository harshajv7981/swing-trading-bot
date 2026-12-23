"""Results figures from NSE's XBRL files (machine-readable results, published from May 2018).

`listed` reads the results-filings lists of scripts/fetch_results.py, `wanted` picks the files
scripts/fetch_xbrl.py downloads, `figures` parses them and `build` turns them into one row per company
and quarter, `<bronze>/fundamentals.parquet`:

    sid, period_end, published_at, sales_growth, roe, gross_prof, sue, profit_ttm, equity, share_base

- `published_at` is when NSE put out the last file a row uses: the XBRL file's own time, up to weeks
  after the results announcement in 2018, because the figures cannot be had from this source sooner.
- Only a quarter's first filing counts; a later correction is not used.
- Consolidated figures are used where the quarters a figure needs all have them, else standalone.
  (Consolidated quarterly results became compulsory only in April 2019.) The two are never mixed inside
  one figure.
- `equity` is share capital plus reserves from the balance sheet, which companies file at the year-end
  (from September 2022 also at the half-year). It is carried for up to three quarters.
- `gross_prof` is trailing gross profit over book equity, not over total assets: total assets are in the
  files only from September 2022. It is empty for banks, which report no cost of goods.
- `share_base` is the share count taken back to before the ledger's first split or bonus, so that
  `store.corp_actions.share_mult` brings it to any later date.
- Not built for the same reason: accruals (cash flow only from September 2021) and debt to equity.
"""

from __future__ import annotations

import gzip
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pandas as pd

from ..store.corp_actions import share_mult
from . import filings

CHAIN = 5   # quarters a year-on-year figure needs: this one, the same one a year ago and those between
COLUMNS = ["sid", "period_end", "published_at", "sales_growth", "roe", "gross_prof", "sue", "profit_ttm", "equity", "share_base"]
QUARTER, YEAR_TO_DATE, BALANCE = "OneD", "FourD", "OneI"   # the files' context ids


def listed(folder: str | Path, sid_of: dict[str, str]) -> pd.DataFrame:
    """One row per company, quarter and basis with an XBRL file, its first filing: sid, period_end,
    consolidated, published_at, file, url."""
    recs = []
    for p in sorted(Path(folder).glob("Quarterly_*.json")):
        d = json.loads(p.read_text())
        recs += d["data"] if isinstance(d, dict) else d
    f = pd.DataFrame.from_records(recs, columns=["isin", "toDate", "consolidated", "broadCastDate", "exchdisstime", "xbrl"]).astype("string")
    f = f[f["xbrl"].str.lower().str.endswith(".xml", na=False)]
    out = pd.DataFrame({
        "sid": filings._sids(f["isin"].str.strip(), sid_of),
        "period_end": pd.to_datetime(f["toDate"], format="%d-%b-%Y", errors="coerce"),
        "consolidated": f["consolidated"].eq("Consolidated").astype(bool),
        "published_at": pd.concat([filings._time(f[c]) for c in ("broadCastDate", "exchdisstime")], axis=1).max(axis=1),
        "file": f["xbrl"].str.split("/").str[-1], "url": f["xbrl"]}).dropna()
    # a 2018 file is listed under its own quarter and again under the year before, whose figures it lacks
    out = out[out["period_end"] == out.groupby("file")["period_end"].transform("max")]
    out = out[out["period_end"].dt.is_quarter_end & (out["published_at"] >= out["period_end"])]
    return out.sort_values(["published_at", "file"]).drop_duplicates(["sid", "period_end", "consolidated"]).reset_index(drop=True)


def wanted(files: pd.DataFrame) -> pd.DataFrame:
    """The files `build` can use: every consolidated one, and a standalone one where the quarter has no
    consolidated results or where a year-on-year chain is complete only in standalone results."""
    q = files["period_end"].dt.to_period("Q").map(lambda x: x.ordinal)
    has = {c: set(zip(files["sid"][m], q[m])) for c in (True, False) for m in [files["consolidated"] == c]}

    def chain(c: bool, s: str, end: int) -> bool:
        return all((s, end - k) in has[c] for k in range(CHAIN))

    keep = [c or (s, i) not in has[True] or any(chain(False, s, e) and not chain(True, s, e) for e in range(i, i + CHAIN))
            for s, i, c in zip(files["sid"], q, files["consolidated"])]
    return files[keep].reset_index(drop=True)


def parse(blob: bytes) -> dict[str, float | str]:
    """The figures of one file, in rupees; a figure the file lacks is NaN."""
    text = {(e.tag.split("}")[-1], e.get("contextRef")): (e.text or "").strip() for e in ET.fromstring(blob)}

    def num(tag: str, context: str = QUARTER) -> float:
        try:
            return float(text[tag, context])
        except (KeyError, ValueError):
            return np.nan

    def first(*values: float) -> float:   # the first figure given and not 0: a line not filled in is often 0
        return next((v for v in values if v == v and v != 0), np.nan)

    bank = ("InterestEarned", QUARTER) in text and ("RevenueFromOperations", QUARTER) not in text
    sales = num("Income") if bank else num("RevenueFromOperations")
    goods = [num(t) for t in ("CostOfMaterialsConsumed", "PurchasesOfStockInTrade",
                              "ChangesInInventoriesOfFinishedGoodsWorkInProgressAndStockInTrade")]
    profit = first(num("ProfitOrLossAttributableToOwnersOfParent"), num("ProfitLossForPeriod"),
                   num("ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates"), num("ProfitLossForThePeriod"))
    capital, face = num("PaidUpValueOfEquityShareCapital"), num("FaceValueOfEquityShareCapital")
    capital = capital if capital > 0 else np.nan
    shares = capital / face if face > 0 else np.nan
    # a few companies file capital in the wrong unit: more than 10 times off what earnings per share implies
    eps = first(num("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations"),
                num("BasicEarningsPerShareAfterExtraordinaryItems"))
    off = abs(shares * eps / profit)
    if off < 0.1 or off > 10:
        capital = shares = np.nan
    # "reserves" outside the year-end file may be last year's
    year_end = text.get(("DateOfEndOfFinancialYear", QUARTER)) == text.get(("DateOfEndOfReportingPeriod", QUARTER), "")
    reserves = first(num("ReserveExcludingRevaluationReserves", YEAR_TO_DATE)) if year_end else np.nan
    return {
        "sales": sales,
        "gross": np.nan if bank or np.isnan(goods).all() else sales - np.nansum(goods),
        "profit": profit,
        "equity": first(num("EquityAttributableToOwnersOfParent", BALANCE), num("Equity", BALANCE), capital + reserves),
        "shares": shares}


def figures(folder: str | Path, files: pd.DataFrame) -> pd.DataFrame:
    """`files` that are on disk, with their parsed figures."""
    folder = Path(folder)
    have = files[[(folder / f"{n}.gz").exists() for n in files["file"]]]
    parsed = {n: parse(gzip.decompress((folder / f"{n}.gz").read_bytes())) for n in have["file"].unique()}
    return pd.concat([have.reset_index(drop=True), pd.DataFrame([parsed[n] for n in have["file"]])], axis=1)


def _one_basis(fig: pd.DataFrame) -> pd.DataFrame:
    """(sid, quarter) rows of one basis, each value with `<name>_at`, when its last input came out."""
    f = fig.assign(q=fig["period_end"].dt.to_period("Q"))
    quarters = pd.period_range(f["q"].min(), f["q"].max(), freq="Q")

    def wide(col: str) -> pd.DataFrame:
        return f.pivot(index="q", columns="sid", values=col).reindex(quarters)

    at = wide("published_at").apply(lambda s: s.astype("datetime64[ns]").astype("int64").where(s.notna()).astype(float))
    ttm = lambda x: x.rolling(4, min_periods=4).sum()
    sales, profit = wide("sales"), wide("profit")
    equity = wide("equity").ffill(limit=3)
    equity_ok = equity.where(equity > 0)
    change = profit - profit.shift(4)
    out = {"sales_growth": sales / sales.shift(4).where(sales.shift(4) > 0) - 1,
           "sue": change / change.rolling(8, min_periods=4).std(),
           "profit_ttm": ttm(profit), "equity": equity,
           "roe": ttm(profit) / equity_ok, "gross_prof": ttm(wide("gross")) / equity_ok, "shares": wide("shares")}
    reach = {"sales_growth": CHAIN, "sue": 12, "profit_ttm": 4, "equity": 4, "roe": 4, "gross_prof": 4, "shares": 1}
    cols = {}
    for name, v in out.items():
        v = v.where(at.notna())
        cols[name] = v.stack()
        cols[f"{name}_at"] = at.rolling(reach[name], min_periods=1).max().where(v.notna()).stack()
    return pd.DataFrame(cols)


def _share_base(t: pd.DataFrame, events: pd.DataFrame) -> list[float]:
    """Share counts before any split of the ledger, for `t` in order of publication within each sid.

    A count is the quarter-end's, or already the filing date's when a split fell in between: the one
    nearer to the count before is taken. Companies hardly ever cancel half their shares, while filings
    with a wrong unit or face value do occur, so a count that falls that far (or grows tenfold) is
    taken for an error and the one before stays, as it does when a count is missing."""
    at_end = t["shares"] / share_mult(events, t["sid"], t["period_end"].to_numpy())
    at_filing = t["shares"] / share_mult(events, t["sid"], t["published_at"].to_numpy())
    out, last, sid = [], np.nan, None
    for s, a, b in zip(t["sid"], at_end, at_filing):
        if s != sid:
            last, sid = np.nan, s
        if np.isnan(last):
            last = a if a == b else np.nan   # a first count that could be either date's: wait for the next
        elif not np.isnan(a):
            c = min(a, b, key=lambda x: abs(np.log(x / last)))
            last = c if 1 / 1.9 < c / last < 10 else last
        out.append(last)
    return out


def build(fig: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """One row per company and quarter (COLUMNS), in order of publication; `events` is the panel's."""
    con, alone = (_one_basis(fig[fig["consolidated"] == c]) if (fig["consolidated"] == c).any() else pd.DataFrame()
                  for c in (True, False))
    both = con.combine_first(alone) if len(con) else alone
    names = COLUMNS[3:-1] + ["shares"]
    both["published_at"] = pd.to_datetime(both[[f"{n}_at" for n in names]].max(axis=1))
    both.index.names = ["period_end", "sid"]
    out = both.dropna(subset=["published_at"]).reset_index()
    out["period_end"] = out["period_end"].dt.end_time.dt.normalize()
    out = out.sort_values(["sid", "published_at", "period_end"])
    newest = out.groupby("sid")["period_end"].transform(lambda s: s.cummax().shift())
    out = out[newest.isna() | (out["period_end"] > newest)]   # an old quarter that comes late is not news
    out["share_base"] = _share_base(out, events)
    return out[COLUMNS].sort_values(["published_at", "sid", "period_end"], ignore_index=True)
