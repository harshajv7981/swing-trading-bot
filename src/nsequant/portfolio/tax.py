"""Capital-gains and dividend tax by lot, first in first out (blueprint Eq. 8, P5 prereg).

Today's rates for every year, a resident at the 30% slab: 20.8% on gains up to 12 months, 13% above
that over ₹1.25 lakh a year, 31.2% on dividends (4% cess included). Within a year and then from up to
8 years before, short-term losses are set off against both kinds of gain and long-term losses against
long-term gains only, before the exemption.

shortcut: trading charges are not deducted from gains, and a split, bonus, rights issue or demerger
keeps the lots' cost and dates (by law a bonus share costs nothing and starts its own 12 months); do
both properly before this is used for a real tax return.
"""

from __future__ import annotations

import pandas as pd

SHORT, LONG, DIVIDEND, EXEMPT, CARRY_YEARS = 0.208, 0.13, 0.312, 125_000.0, 8


def fiscal_year(day: pd.Timestamp) -> int:
    """The year in which the April-to-March year of `day` starts."""
    return day.year - (day.month < 4)


def assess(short: float, long: float, dividends: float, carried: list[tuple[int, float, float]]):
    """(tax, what is left of `carried`, this year's own losses as (short, long)). `carried`: (year,
    short-term loss, long-term loss), oldest first, losses positive."""
    if short < 0 < long:
        use = min(-short, long)
        short, long = short + use, long - use
    left = []
    for year, s, l in carried:
        for_short = min(s, max(short, 0.0))
        short, s = short - for_short, s - for_short
        for_long = min(s, max(long, 0.0))
        long, s = long - for_long, s - for_long
        own = min(l, max(long, 0.0))
        long, l = long - own, l - own
        if s > 0 or l > 0:
            left.append((year, s, l))
    tax = SHORT * max(short, 0.0) + LONG * max(long - EXEMPT, 0.0) + DIVIDEND * dividends
    return tax, left, (max(-short, 0.0), max(-long, 0.0))


class Ledger:
    def __init__(self):
        self.lots: dict[str, list[list]] = {}          # sid → [bought on, shares, price paid a share], oldest first
        self.short = self.long = self.dividends = 0.0  # this year's net gains and dividends
        self.carried: list[tuple[int, float, float]] = []
        self.paid = 0.0

    def trade(self, sid: str, q: float, price: float, day: pd.Timestamp) -> None:
        """Book q shares bought (q > 0) or sold (q < 0)."""
        if q > 0:
            self.lots.setdefault(sid, []).append([day, q, price])
            return
        lots, q = self.lots.get(sid, []), -q
        while q > 1e-9:
            if not lots:
                raise ValueError(f"sold more {sid} than the ledger holds")
            bought, n, cost = lots[0]
            take = min(n, q)
            gain = take * (price - cost)
            if day > bought + pd.DateOffset(years=1):
                self.long += gain
            else:
                self.short += gain
            q -= take
            lots[0][1] = n - take
            if lots[0][1] <= 1e-9:
                lots.pop(0)
        if not lots:
            self.lots.pop(sid, None)

    def split(self, sid: str, f: float) -> None:
        """Shares were divided by the price factor f; the total cost stays."""
        for lot in self.lots.get(sid, []):
            lot[1] /= f
            lot[2] *= f

    def due(self) -> float:
        """Tax owed so far this year on what was realised."""
        return assess(self.short, self.long, self.dividends, self.carried)[0]

    def settle(self, day: pd.Timestamp) -> float:
        """Close the tax year of `day`: the tax to pay; losses go forward."""
        year = fiscal_year(day)
        tax, left, own = assess(self.short, self.long, self.dividends, self.carried)
        if any(own):
            left.append((year, *own))
        self.carried = [c for c in left if year + 1 - c[0] <= CARRY_YEARS]
        self.short = self.long = self.dividends = 0.0
        self.paid += tax
        return tax

    def waiting_saves(self, sid: str, price: float, day: pd.Timestamp, days: int = 28) -> float:
        """Tax a sale now costs over one after the 12 months are up, per rupee of the holding: only for
        lots at a gain that get there within `days` calendar days."""
        lots = self.lots.get(sid, [])
        gain = sum(n * (price - cost) for bought, n, cost in lots
                   if price > cost and day <= bought + pd.DateOffset(years=1) < day + pd.Timedelta(days=days))
        return (SHORT - LONG) * gain / (price * sum(n for _, n, _ in lots)) if gain else 0.0
