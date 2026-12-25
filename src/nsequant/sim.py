"""The daily simulator (blueprint M9): target weights in, a NAV series and every fill out.

Signals are formed at the close of a target date t. With `fill="vwap_next"` (the default) orders
fill at the next session's VWAP each stock trades, plus slippage and the NSE cost model:

- a buy is blocked by an upper circuit lock, a sell by a lower one; the order rolls to the next
  session (until the next target date replaces it);
- at most `participation` of the day's traded value fills; the rest rolls;
- sells go first; buys are scaled down to the cash there is;
- on an ex-date, held shares are divided by the price factor and the dividend is paid in cash.
  shortcut: a demerger is booked as extra parent shares of equal value, not as shares of the
  new company; book the child separately if a strategy should be able to keep it;
- cash earns `cash_rate` (by session: the fraction earned since the one before), nothing by default;
- a held stock with no row for `delist_after` sessions is realised at its last close × `haircut`.

`fill="close"` fills at the target date's own close with no locks, participation or slippage:
the legacy same-close mode, kept only so the golden test can compare with the old studies.

A portfolio that depends on its own past passes `decide` instead of `targets`: called at every close but the last
with (date, NAV, shares, last prices), it returns (weights or None, stocks to sell out of). Weights
replace all open orders; None leaves them. `book` (`portfolio.tax.Ledger`) sees every trade and
dividend: NAV is then after the tax owed so far, which is paid on the tax year's last session, and on
the last day what is still held is taxed as if sold.

`rows` are unadjusted prices: (sid, date, close, vwap, value) and optionally upper_lock,
lower_lock (from `universe.locks`) and half_spread, sigma, adv (from `frictions`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .portfolio.tax import fiscal_year

ETA = 0.8   # square-root impact coefficient (blueprint table of costs)


def flat(rate: float):
    """A cost function charging `rate` of the value traded on either side."""
    return lambda side, value, day: rate * value


def nse(model):
    """A cost function from a `portfolio.costs.CostModel`."""
    return lambda side, value, day: model.charges(side, value, day.date()).total


def frictions(adjusted: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """(sid, date, half_spread, sigma, adv) known at the close before each date.

    Takes a price-adjusted panel (so ex-dates make no false moves). half_spread is half the
    Abdi–Ranaldo (2017) close-high-low estimate, sigma the daily log-return st. dev., adv the
    median traded value, all over the last `window` sessions and lagged one session.
    """
    p = adjusted.sort_values(["sid", "date"])
    g = p.groupby("sid")
    c, eta = np.log(p["close"]), (np.log(p["high"]) + np.log(p["low"])) / 2
    s2 = 4 * (c - eta) * (c - eta.groupby(p["sid"]).shift(-1))
    roll = lambda x, f: x.groupby(p["sid"]).transform(lambda y: getattr(y.rolling(window, min_periods=5), f)())  # noqa: E731
    out = pd.DataFrame({"sid": p["sid"], "date": p["date"],
                        "half_spread": np.sqrt(roll(s2, "mean").clip(lower=0)) / 2,
                        "sigma": roll(c - g["close"].shift().pipe(np.log), "std"),
                        "adv": roll(p["value"], "median")})
    cols = ["half_spread", "sigma", "adv"]
    out[cols] = out.groupby("sid")[cols].shift(2)   # s2 at t uses t+1; lag so all is known by t−1's close
    return out.reset_index(drop=True)


@dataclass
class Result:
    nav: pd.Series            # by session, before that session's same-close trades
    fills: pd.DataFrame       # date, sid, side, shares, price, value, cost, why
    holdings: dict            # sid → shares at the end


def simulate(rows: pd.DataFrame, targets: pd.DataFrame | None = None, *, events: pd.DataFrame | None = None,
             fill: str = "vwap_next", cost=flat(0.0), capital: float = 1e7, whole_shares: bool = True,
             participation: float = 0.10, delist_after: int | None = 20, haircut: float = 0.7,
             eta: float = ETA, cash_rate: pd.Series | None = None,
             decide=None, book=None) -> Result:
    if fill not in ("vwap_next", "close"):
        raise ValueError(f"fill must be vwap_next or close, not {fill!r}")
    if (targets is None) == (decide is None):
        raise ValueError("pass either targets or decide")
    rows = rows.dropna(subset=["close"])
    sessions = sorted(rows["date"].unique())
    day_rows = {d: g.set_index("sid") for d, g in rows.groupby("date")}
    tgt = {} if targets is None else {d: dict(zip(g["sid"], g["weight"])) for d, g in targets.groupby("date")}
    if bad := sorted(set(tgt) - set(day_rows)):
        raise ValueError(f"target dates that are not sessions: {[str(d.date()) for d in bad[:5]]}")
    evs = {} if events is None or not len(events) else {
        d: list(zip(g["sid"], g["f"], g["div"])) for d, g in events.groupby("ex_date")}

    interest = {} if cash_rate is None else cash_rate.to_dict()
    shares, cash, last, seen, pending = {}, float(capital), {}, {}, {}
    nav, fills = {}, []

    def trade(d, sid, q, px, why):
        nonlocal cash
        side = "buy" if q > 0 else "sell"
        val = abs(q) * px
        c = cost(side, val, d)
        cash -= q * px + c
        shares[sid] = shares.get(sid, 0.0) + q
        if abs(shares[sid]) < 1e-9:
            del shares[sid]
        fills.append((d, sid, side, abs(q), px, val, c, why))
        if book is not None:
            book.trade(sid, q, px, d)

    for i, d in enumerate(sessions):
        today = day_rows[d]
        if i:
            cash *= 1 + interest.get(d, 0.0)
        for sid, f, div in evs.get(d, []):
            if sid in shares:
                cash += shares[sid] * div
                if book is not None:
                    book.dividends += shares[sid] * div
                    book.split(sid, f)
                shares[sid] /= f
            if sid in pending:
                pending[sid] /= f
            if sid in last:
                last[sid] /= f

        if fill == "vwap_next" and pending:
            orders = []
            for sid, want in list(pending.items()):
                q = want - shares.get(sid, 0.0)
                if abs(q) < (1 if whole_shares else 1e-9):
                    del pending[sid]
                    continue
                if sid not in today.index:
                    continue
                r = today.loc[sid]
                if r.get("upper_lock" if q > 0 else "lower_lock", False) == True:   # noqa: E712 (NaN is no lock)
                    continue
                cap = participation * r["value"] / r["vwap"]
                q = math.copysign(min(abs(q), cap), q)
                if whole_shares:
                    q = float(math.trunc(q))
                if q:
                    orders.append((sid, q, r))
            orders.sort(key=lambda o: o[1])                      # sells first
            for sid, q, r in orders:
                slip = r.get("half_spread", 0.0)
                if "sigma" in r and pd.notna(r["sigma"]) and r.get("adv", 0) > 0:
                    slip += eta * r["sigma"] * math.sqrt(abs(q) * r["vwap"] / r["adv"])
                px = r["vwap"] * (1 + math.copysign(slip if pd.notna(slip) else 0.0, q))
                if q > 0:
                    afford = cash / (px * 1.002)                 # leave room for the charges
                    q = min(q, math.floor(afford) if whole_shares else afford)
                    if q <= 0:
                        continue
                trade(d, sid, q, px, "order")

        traded = today["close"].dropna()
        last.update(traded)
        seen.update(dict.fromkeys(traded.index, i))
        if delist_after is not None:
            for sid in [s for s in shares if i - seen.get(s, i) >= delist_after]:
                trade(d, sid, -shares[sid], last[sid] * haircut, "delisted")
                pending.pop(sid, None)

        value = cash + sum(q * last[s] for s, q in shares.items())
        if book is not None:
            if i == len(sessions) - 1:
                for sid, q in shares.items():
                    book.trade(sid, -q, last[sid], d)
            value -= book.due()
            if i == len(sessions) - 1 or fiscal_year(sessions[i + 1]) != fiscal_year(d):
                cash -= book.settle(d)
        nav[d] = value
        if decide is not None and i < len(sessions) - 1:         # an order from the last close never fills
            w, out_of = decide(d, value, shares, last)
            if w is not None:                                    # + 1e-6: a weight that means "keep" keeps every share
                pending = {sid: math.floor(w.get(sid, 0.0) * value / last[sid] + 1e-6) if whole_shares
                           else w.get(sid, 0.0) * value / last[sid] for sid in set(w) | set(shares)}
            pending.update(dict.fromkeys(out_of, 0.0))
        if d in tgt:
            w = tgt[d]
            pending = {}
            for sid in set(w) | set(shares):
                px = last.get(sid)
                if px is None or not px > 0:
                    continue
                want = w.get(sid, 0.0) * value / px
                pending[sid] = float(math.floor(want)) if whole_shares else want
            if fill == "close":
                for sid, want in sorted(pending.items(), key=lambda kv: kv[1] - shares.get(kv[0], 0.0)):
                    q = want - shares.get(sid, 0.0)
                    if abs(q) > 1e-12:
                        trade(d, sid, q, last[sid], "order")
                pending = {}

    out = pd.DataFrame(fills, columns=["date", "sid", "side", "shares", "price", "value", "cost", "why"])
    return Result(pd.Series(nav, name="nav"), out, dict(shares))
