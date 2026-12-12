"""Sector (industry) classification as of each date: the plug for sector-neutral labels and
industry momentum (blueprint section 4.3, M4 and M5).

**Not ingested yet.** NSE's industry classification as it stood on each past date is not in the
data. Until it is, `asof_wide` gets no map and the callers fall back (labels: market-neutral
instead of sector-neutral; features: industry momentum is skipped).

A sector map is a table with one row per security and classification change:

    sid, valid_from, sector

`sid` is the panel's security id (its first ISIN, `store.master`). `valid_from` must be the date
the classification became **public** (a circular's or a file's publication date), not the date it
says it applies from: a reclassification announced in March and back-dated to January was not
knowable in February. A security has no sector before its first `valid_from`.
"""

from __future__ import annotations

import pandas as pd

COLUMNS = ["sid", "valid_from", "sector"]


def check(sector_map: pd.DataFrame) -> pd.DataFrame:
    if missing := [c for c in COLUMNS if c not in sector_map.columns]:
        raise ValueError(f"sector map lacks {', '.join(missing)}")
    m = sector_map[COLUMNS].assign(valid_from=pd.to_datetime(sector_map["valid_from"]))
    if m[["sid", "valid_from"]].duplicated().any():
        raise ValueError("sector map has two rows for one (sid, valid_from)")
    return m.sort_values(["sid", "valid_from"], ignore_index=True)


def asof_wide(sector_map: pd.DataFrame | None, dates: pd.Index, sids: pd.Index) -> pd.DataFrame | None:
    """A date × sid frame of the sector in force on each date, or None without a map."""
    if sector_map is None:
        return None
    m = check(sector_map)
    wide = m.pivot(index="valid_from", columns="sid", values="sector")
    full = wide.reindex(wide.index.union(dates)).ffill()
    return full.reindex(index=dates, columns=sids)
