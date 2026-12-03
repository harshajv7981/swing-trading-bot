"""The security master: which ISINs are one company, and its symbol over time.

NSE gives a stock a new ISIN when its face value changes (a split or a consolidation), and a
company can change its symbol without changing its ISIN. A security id (`sid`, the company's
first ISIN) ties the pieces together:

- an ISIN that a split or consolidation in the ledger names as `new_isin` continues the old one;
- failing that, an ISIN whose first session immediately follows the last session of another ISIN
  under the same symbol continues it. These are reported as `handoffs` with `explained = False`,
  so a missing ledger row is seen rather than silently guessed.

A demerged company is a new security even though the ledger names its ISIN.
"""

from __future__ import annotations

import pandas as pd

ISIN_CHANGING = ("split", "consolidation")


def build(bronze: pd.DataFrame, ledger: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(master, handoffs).

    master: one row per (sid, isin, symbol) run with `valid_from` and `valid_to` session dates.
    handoffs: one row per ISIN that continued another (`old_isin`, `isin`, `date`, `explained`).
    """
    rows = bronze[["date", "isin", "symbol"]].drop_duplicates().sort_values(["date", "isin"])
    sessions = pd.Index(sorted(rows["date"].unique()))
    pos = pd.Series(range(len(sessions)), index=sessions)
    span = rows.groupby("isin").agg(first=("date", "min"), last=("date", "max"),
                                    first_sym=("symbol", "first"), last_sym=("symbol", "last"))
    by_ledger = {}
    if ledger is not None and len(ledger):
        moved = ledger[ledger["type"].isin(ISIN_CHANGING) & ledger["new_isin"].notna()]
        by_ledger = dict(zip(moved["new_isin"], moved["isin"]))
    ends = span.assign(end_pos=pos.loc[span["last"]].to_numpy()).reset_index()
    ends = ends.groupby(["end_pos", "last_sym"])["isin"].apply(list).to_dict()

    sid, hand = {}, []
    for isin, s in span.sort_values(["first", "first_sym"]).iterrows():
        old = by_ledger.get(isin)
        explained = old is not None and old in sid
        if not explained:
            cands = [c for c in ends.get((pos[s["first"]] - 1, s["first_sym"]), []) if c in sid]
            old = cands[0] if len(cands) == 1 else None
        sid[isin] = sid[old] if old else isin
        if old:
            hand.append({"old_isin": old, "isin": isin, "date": s["first"], "explained": explained})

    runs = rows.assign(sid=rows["isin"].map(sid))
    runs["run"] = (runs.groupby("isin")["symbol"].transform(lambda x: (x != x.shift()).cumsum()))
    master = (runs.groupby(["sid", "isin", "run", "symbol"], as_index=False)
              .agg(valid_from=("date", "min"), valid_to=("date", "max"))
              .drop(columns="run").sort_values(["sid", "valid_from"], ignore_index=True))
    handoffs = pd.DataFrame(hand, columns=["old_isin", "isin", "date", "explained"])
    return master, handoffs


def sid_of(master: pd.DataFrame) -> dict[str, str]:
    return dict(zip(master["isin"], master["sid"]))
