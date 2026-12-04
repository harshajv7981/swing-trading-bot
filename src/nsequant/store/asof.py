"""The as-of panel: one row per security and session, adjusted on read (blueprint section 4.3, M2).

`Panel.get(start, end, asof, adjust)` returns only rows dated on or before `asof`, adjusted
only for corporate actions with an ex-date on or before `asof`. A question asked as of a past
date therefore sees exactly what was knowable then: no later rows, no later splits.

adjust = "none" (as published), "price" (splits, bonuses, rights, demergers) or "total"
(also dividends reinvested). Prices are multiplied by the factor; share counts (volume,
deliverables) are divided by the price factor; traded value is left alone.
"""

from __future__ import annotations

import pandas as pd

from . import corp_actions, master as master_mod

EQUITY_SERIES = ("EQ", "BE", "BZ", "SM", "ST")   # shares; bonds, gold bonds, ETFs' own series are left out
RIGHTS_ENTITLEMENT = r"-RE\d*$"
PRICES = ["open", "high", "low", "close", "prev_close", "vwap"]
SHARES = ["volume", "deliv_qty"]


class Panel:
    def __init__(self, bronze: pd.DataFrame, ledger: pd.DataFrame | None = None):
        ledger = ledger if ledger is not None else pd.DataFrame(columns=corp_actions.LEDGER)
        # rights entitlements (symbol …-RE, -RE1) trade in BE for a few days: an option on shares, not shares
        eq = bronze[bronze["series"].isin(EQUITY_SERIES) & ~bronze["symbol"].str.contains(RIGHTS_ENTITLEMENT)].copy()
        eq["date"] = eq["date"].astype("datetime64[ns]")
        eq[SHARES] = eq[SHARES].apply(pd.to_numeric)   # deliv_qty is all None (object) without the full bhavdata
        ledger = ledger.assign(ex_date=pd.to_datetime(ledger["ex_date"]).astype("datetime64[ns]"))
        self.pairs = eq[["date", "isin"]].drop_duplicates()   # what the panel must cover
        self.master, self.handoffs = master_mod.build(eq, ledger)
        eq["sid"] = eq["isin"].map(master_mod.sid_of(self.master))
        # a security trades in one series a session; if two appear, EQ wins
        eq = eq.sort_values(["sid", "date", "series"], key=lambda c: c.ne("EQ") if c.name == "series" else c)
        self.rows = eq.drop_duplicates(["sid", "date"]).sort_values(["sid", "date"], ignore_index=True)
        self.events = corp_actions.factors(ledger, self.rows, master_mod.sid_of(self.master))

    def get(self, start=None, end=None, asof=None, adjust: str = "price") -> pd.DataFrame:
        if adjust not in ("none", "price", "total"):
            raise ValueError(f"adjust must be none, price or total, not {adjust!r}")
        asof = pd.Timestamp(asof) if asof is not None else self.rows["date"].max()
        end = min(pd.Timestamp(end), asof) if end is not None else asof
        rows = self.rows[(self.rows["date"] <= end)
                         & (self.rows["date"] >= (pd.Timestamp(start) if start is not None else self.rows["date"].min()))]
        if adjust == "none" or not len(self.events):
            return rows.reset_index(drop=True)
        ev = self.events[self.events["ex_date"] <= asof].sort_values(["sid", "ex_date"])
        col = "f" if adjust == "price" else "f_tr"
        # F(s) = product of factors of events after s: a suffix product per security
        ev = ev.assign(F=ev[::-1].groupby("sid")[col].cumprod()[::-1],
                       Fp=ev[::-1].groupby("sid")["f"].cumprod()[::-1])[["sid", "ex_date", "F", "Fp"]]
        ev = ev.sort_values("ex_date")   # merge_asof wants the join key sorted across all securities
        out = rows.sort_values("date")
        after = pd.merge_asof(out, ev, left_on="date", right_on="ex_date", by="sid", direction="forward",
                              allow_exact_matches=False)
        incl = pd.merge_asof(out[["sid", "date"]], ev, left_on="date", right_on="ex_date", by="sid",
                             direction="forward")   # prev_close belongs to the day before: include that day's event
        F, Fp, F_prev = (after["F"].fillna(1.0).to_numpy(), after["Fp"].fillna(1.0).to_numpy(),
                         incl["F"].fillna(1.0).to_numpy())
        out = out.copy()
        for c in PRICES:
            out[c] = out[c].to_numpy() * (F_prev if c == "prev_close" else F)
        for c in SHARES:
            out[c] = out[c].to_numpy() / Fp
        return out.sort_values(["sid", "date"], ignore_index=True)
