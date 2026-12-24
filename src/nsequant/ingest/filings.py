"""Results filings: when each company's results for a period became public.

Reads the monthly JSON replies saved by scripts/fetch_results.py, NSE's lists of results filings (from 2025
its integrated filings) and the announcements that carry results, and keeps one row per company and period, its first
publication:

    sid, period_end, published_at

- `published_at` (IST, naive) is the later of a notice's broadcast time and its dissemination time
  (`exchdisstime`), so nothing counts as known before anyone could read it.
- The filings list dates the structured filing, which can come weeks after the news (in 2016-2018
  most did), so the announcement is what usually counts. It names its period only in its text.
- Standalone and consolidated results, corrections and re-filings of a period repeat it; only the
  first is news. A filing for an older period than one already published is dropped too. Both rules
  look only at earlier filings, so the table as of a date is the full table cut at that date.
- NSE lists a filing under the ISIN the company had when it first filed, which a split before the
  panel's start has since replaced. An ISIN not in the panel is matched by its issuer code (the first
  7 characters) when that issuer has exactly one ordinary share in the panel; so is a bond's ISIN,
  under which a few companies file.
- The integrated filings name no ISIN: they take the one their symbol has in the other lists.
- "Outcome of Board Meeting" announcements cover much else; only those about financial results count.
- A filing with no ISIN of the panel, no period end or no time is left out and counted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

COLUMNS = ["sid", "period_end", "published_at"]
ORDINARY = r"INE.{4}01"   # an ordinary share's ISIN: issuer code, then security type 01
MARKET_CLOSE = pd.Timedelta(hours=15, minutes=30)
INTEGRATED = {"qe_Date": "toDate", "broadcast_Date": "broadCastDate", "creation_Date": "exchdisstime"}   # its names → the older list's


PERIOD = r"ended\s+(?:on\s+)?([A-Za-z]+ \d{1,2}, ?\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4})"


def _time(s: pd.Series) -> pd.Series:
    s = s.astype("string").str.strip()
    out = pd.to_datetime(s, format="%d-%b-%Y %H:%M:%S", errors="coerce")
    return out.fillna(pd.to_datetime(s, format="%d-%b-%Y %H:%M", errors="coerce"))


def records(folder: str | Path, columns: list[str]) -> pd.DataFrame:
    """`columns` (as text) of every results notice in the saved replies, an integrated filing under the names
    the older list uses, with the ISIN its symbol last had in the other lists."""
    recs = []
    for p in sorted(Path(folder).glob("*.json")):
        d = json.loads(p.read_text())
        recs += d["data"] if isinstance(d, dict) else d
    if not recs:
        raise FileNotFoundError(f"no results filings in {folder}")
    f = pd.DataFrame.from_records(recs).reindex(columns=list(dict.fromkeys([
        *columns, *INTEGRATED, *INTEGRATED.values(), "isin", "sm_isin", "symbol", "type", "desc", "attchmntText"]))).astype("string")
    f["isin"] = f["isin"].fillna(f["sm_isin"])
    new = f["qe_Date"].notna()
    named = f[f["isin"].notna() & ~new].drop_duplicates("symbol", keep="last").set_index("symbol")["isin"]
    f.loc[new, "isin"] = f.loc[new, "symbol"].map(named)
    for theirs, ours in INTEGRATED.items():
        f.loc[new, ours] = f.loc[new, theirs]
    meeting = f["desc"].eq("Outcome of Board Meeting").fillna(False) & ~f["attchmntText"].str.contains("financial result", case=False, na=False)
    governance = new & ~f["type"].str.contains("Financial", na=False)
    return f.loc[~(meeting | governance), columns].reset_index(drop=True)


def read(folder: str | Path) -> pd.DataFrame:
    """Every notice in the saved replies: isin, symbol, period_end, published_at (NaT if unreadable)."""
    f = records(folder, ["isin", "symbol", "toDate", "attchmntText", "broadCastDate", "an_dt", "exchdisstime"])
    said = f["attchmntText"].str.extract(PERIOD)[0].str.replace(", ", ",")
    period = [pd.to_datetime(s, format=fmt, errors="coerce")
              for s, fmt in ((f["toDate"], "%d-%b-%Y"), (said, "%B %d,%Y"), (said, "%d-%b-%Y"))]
    return pd.DataFrame({
        "isin": f["isin"].str.strip(), "symbol": f["symbol"].str.strip(),
        "period_end": period[0].fillna(period[1]).fillna(period[2]),
        "published_at": pd.concat([_time(f[c]) for c in ("broadCastDate", "an_dt", "exchdisstime")], axis=1).max(axis=1)})


def _sids(isin: pd.Series, sid_of: dict[str, str]) -> pd.Series:
    known = pd.Series(sid_of, dtype=object)
    known = known[known.index.str.match(ORDINARY)]
    by_issuer = known.groupby(known.index.str[:7]).agg(["nunique", "first"])
    only = by_issuer.loc[by_issuer["nunique"] == 1, "first"]
    # some companies file under a bond's ISIN: the issuer code is the same
    return isin.map(sid_of).fillna(isin.str[:7].map(only))


def build(filings: pd.DataFrame, sid_of: dict[str, str]) -> tuple[pd.DataFrame, dict]:
    """(one row per company and period, report)."""
    f = filings.assign(sid=_sids(filings["isin"], sid_of))
    ok = f.dropna(subset=["sid", "period_end", "published_at"])
    ok = ok[ok["published_at"] >= ok["period_end"]].sort_values(["sid", "published_at", "period_end"])
    newest_before = ok.groupby("sid")["period_end"].transform(lambda s: s.cummax().shift())
    out = ok[newest_before.isna() | (ok["period_end"] > newest_before)]
    out = out[COLUMNS].sort_values(["published_at", "sid"], ignore_index=True)
    return out, {"filings": len(f), "by_issuer_code": int((f["sid"].notna() & ~f["isin"].isin(list(sid_of))).sum()),
                 "no_isin_in_panel": int(f["sid"].isna().sum()),
                 "no_period_or_time": int(f[["period_end", "published_at"]].isna().any(axis=1).sum()),
                 "first_publications": len(out), "companies": int(out["sid"].nunique())}


def day0(published_at: pd.Series, sessions: pd.DatetimeIndex) -> pd.Series:
    """Position in `sessions` of the first session whose close comes after the filing (len(sessions)
    if none yet): the same day up to 15:30 IST, otherwise the next session."""
    return pd.Series((sessions + MARKET_CLOSE).searchsorted(published_at, side="left"), index=published_at.index)
