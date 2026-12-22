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

**As built (Dec 2026): one fixed sector per security.** `build` reads NSE's index constituent lists
(Nifty 500, Smallcap 250, Microcap 250, Total Market, the CNX 500 before 2015; past copies from the
Internet Archive, `scripts/fetch_sector_lists.py`), which give each member's industry. They exist for
scattered dates only (2014, 2015, 2018–19, 2020–26, with gaps of up to three years), too few to follow
reclassifications. So each security gets the sector of the latest list that names it, for its whole
history, and a security no list names gets "Unclassified" (kept, so a delisted small company still
has a label instead of dropping out). shortcut: a sector known only from a later list is used for
earlier dates (look-ahead in the classification, not in prices); build a dated map from NSE's
reclassification circulars if a study needs it.

NSE renamed its industries over the years (the CNX 500 of 2014 used its old fine industries; the
lists of 2018–20 about 18 upper-case sectors; the lists since 2021 NSE's 2021 classification). Every
label is mapped to the 2021 sector names by `config/sector_vocab.csv` (columns `industry, sector`,
matched case-insensitively); a label missing from it stops `build`, so a new name is reviewed by hand.
Two old labels are wider than any 2021 sector: ENERGY (oil and power; mapped to Oil Gas & Consumable
Fuels) and CONSUMER GOODS (staples and durables; mapped to Fast Moving Consumer Goods). They decide the
sector only of companies in no list since 2021: 10 and 33 ISINs on the lists of Dec 2026.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

COLUMNS = ["sid", "valid_from", "sector"]
UNCLASSIFIED = "Unclassified"
SKIP = {"manifest.csv"}


def _key(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.casefold().str.replace(r"\s+", " ", regex=True)


def read_lists(folder: str | Path) -> pd.DataFrame:
    """Every constituent list in `folder` (named <YYYYMMDD…>_<list>.csv): date, isin, symbol, industry.
    Rows with no ISIN (blank lines, footers) are dropped."""
    out = []
    for p in sorted(Path(folder).glob("*.csv")):
        if p.name in SKIP:
            continue
        lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        head = next(i for i, line in enumerate(lines) if "isin" in line.casefold())   # old lists open with a title line
        df = pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig", encoding_errors="replace", skiprows=head)
        cols = {c: c.strip().casefold() for c in df.columns}
        pick = {k: next(c for c, low in cols.items() if k in low) for k in ("isin", "symbol", "industry")}
        out.append(pd.DataFrame({"date": pd.Timestamp(p.name[:8]), **{k: df[c].str.strip() for k, c in pick.items()}}))
    if not out:
        raise FileNotFoundError(f"no constituent lists in {folder}")
    return pd.concat(out, ignore_index=True).query("isin != ''")


def load_vocab(path: str | Path) -> dict[str, str]:
    v = pd.read_csv(path, dtype=str, keep_default_na=False)
    return dict(zip(_key(v["industry"]), v["sector"].str.strip()))


def build(lists: pd.DataFrame, master: pd.DataFrame, vocab: dict[str, str]) -> tuple[pd.DataFrame, dict]:
    """(sector map with one row per sid, report). See the module docstring for the rules."""
    key = _key(lists["industry"])
    if missing := sorted(set(key[~key.isin(vocab)])):
        raise ValueError(f"industries missing from the vocabulary (add them to config/sector_vocab.csv): {missing}")
    sid = lists["isin"].map(dict(zip(master["isin"], master["sid"])))
    named = lists.assign(sid=sid, sector=key.map(vocab)).dropna(subset=["sid"])
    latest = named.sort_values("date").groupby("sid")["sector"].last()
    sids = pd.Index(master["sid"].unique())
    out = pd.DataFrame({"sid": sids, "valid_from": master["valid_from"].min(),
                        "sector": latest.reindex(sids).fillna(UNCLASSIFIED).to_numpy()})
    report = {"lists": int(lists["date"].nunique()), "list_dates": [str(d.date()) for d in sorted(lists["date"].unique())],
              "securities": len(sids), "classified": int(latest.reindex(sids).notna().sum()),
              "isins_not_in_panel": int(sid.isna().sum()), "sectors": out["sector"].value_counts().to_dict()}
    return out, report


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
