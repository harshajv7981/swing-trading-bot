"""A synthetic NSE panel with known answers, for tests and CI. It is never real NSE data.

`generate()` returns four tables:

- `bhav`: raw, unadjusted daily rows as the exchange publishes them (date,
  symbol, isin, series, open, high, low, close, prev_close, vwap, volume,
  value, deliv_qty).
- `corp_actions`: the ledger (isin, ex_date, type, ratio_num, ratio_den, cash,
  new_isin).
- `truth`: what the generator really did per (date, isin): its total-return
  index `tr`, the price factor `f` on an ex-date (1 otherwise), the cash
  dividend `div` and the price band in force `band`.
- `planted`: one row per planted event (kind, isin, date, detail).

Later phases must recover `truth` from `bhav` plus `corp_actions`.

Conventions (blueprint section 3.1, equation 1):
- Ledger ratios are "a new for b held" (ratio_num : ratio_den) for bonus and
  rights, and "shares after : shares before" for split and consolidation. A
  demerger gives ratio_num child shares (new_isin) for ratio_den held.
- On an ex-date, `prev_close` is the previous close times f, as NSE re-bases it.
  It is not re-based for a cash dividend; phase 1 checks that against real files.
- A day's return r is earned on base = close[t-1]·f − D. So the true total
  return is Π(1 + r), and close[t] / (close[t-1]·f − D) recovers each step.
- Days use weekdays (pandas bdate_range), not the NSE holiday file, so the
  fixture never changes when holidays are added.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

START, END = "2024-01-01", "2026-12-31"
BE_BAND = 0.05      # trade-for-trade (BE series) price band
MARGIN = 0.005      # ordinary days stay this far inside the band, so only planted days lock
COLUMNS = ["date", "symbol", "isin", "series", "open", "high", "low", "close", "prev_close", "vwap",
           "volume", "value", "deliv_qty"]

# Planted events: (stock, day index) -> event. Stock numbers are fixed so tests can find them.
ACTIONS = {
    (1, 100): ("split", 5, 1, None),             # face value 10 -> 2
    (2, 150): ("bonus", 1, 1, None),             # 1 new for 1 held
    (3, 200): ("rights", 1, 4, 0.7),             # 1 new for 4 held, at 70% of the last close
    (4, 250): ("dividend", 0, 0, 0.03),          # cash 3% of the last close
    (4, 500): ("dividend", 0, 0, 0.02),
    (5, 300): ("consolidation", 1, 10, None),    # 10 shares become 1
    (6, 350): ("demerger", 1, 1, 0.3),           # child worth 30% of the parent, 1 for 1
}
LOCKS = {(11, 120): 1, (12, 220): 1, (13, 320): 1, (14, 420): -1, (14, 421): -1}
RENAME = (7, 400, "SYN007N")                     # stock, from day, new symbol (ISIN unchanged)
DELIST = (8, 480, 500)                           # stock, moves to BE from day, last trading day
SUSPEND = (9, 520, 534)                          # stock, no rows on these days (inclusive)
IPO = (10, 300)                                  # stock, first trading day
CHILD_LISTS = 360                                # the demerged company's first trading day


def isin(k: int) -> str:
    return f"INESYN{k:03d}01{k % 10}"


def generate(seed: int = 7, n: int = 60) -> dict[str, pd.DataFrame]:
    if n < 16:
        raise ValueError("events are planted in stocks 1 to 15, so n must be at least 16")
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(START, END)
    mkt = rng.normal(0.0004, 0.009, len(days))
    child = n   # the demerged company is stock n
    stocks = [{
        "beta": rng.uniform(0.6, 1.4), "sigma": rng.uniform(0.012, 0.03), "price0": rng.uniform(80, 2000),
        "value": 10 ** rng.uniform(7.3, 9.3),           # median traded value, Rs 2 cr to Rs 200 cr
        "band": (0.20, 0.10, 0.20, 0.05)[k % 4],
    } for k in range(n + 1)]
    rows, truth, ledger, planted = [], [], [], []

    def plant(kind: str, k: int, t: int, detail: str = "") -> None:
        planted.append({"kind": kind, "isin": isin(k), "date": days[t], "detail": detail})

    for k in range(n + 1):
        s = stocks[k]
        first = IPO[1] if k == IPO[0] else CHILD_LISTS if k == child else 0
        last = DELIST[2] if k == DELIST[0] else len(days) - 1
        if k in (IPO[0], child):
            plant("listing", k, first)
        close, tr = None, 1.0
        for t in range(first, last + 1):
            if k == SUSPEND[0] and SUSPEND[1] <= t <= SUSPEND[2]:
                if t == SUSPEND[1]:
                    plant("suspended", k, t, f"no rows to {days[SUSPEND[2]].date()}")
                continue
            series = "BE" if k == DELIST[0] and t >= DELIST[1] else "EQ"
            band = BE_BAND if series == "BE" else s["band"]
            f, div = 1.0, 0.0
            if close is None:   # listing day: no previous close
                base = prev = round(s["price0"], 2)
            else:
                if (k, t) in ACTIONS:
                    kind, a, b, x = ACTIONS[(k, t)]
                    cash, new = None, None
                    if kind in ("split", "consolidation"):
                        f = b / a
                    elif kind == "bonus":
                        f = b / (a + b)
                    elif kind == "rights":
                        cash = round(x * close, 2)
                        f = (b * close + a * cash) / (a + b) / close   # TERP / cum price
                    elif kind == "dividend":
                        div = cash = round(x * close, 2)
                    else:   # demerger
                        f, new = 1 - x, isin(child)
                        stocks[child]["price0"] = x * close * b / a
                    ledger.append({"isin": isin(k), "ex_date": days[t], "type": kind, "ratio_num": a,
                                   "ratio_den": b, "cash": cash, "new_isin": new})
                    plant(f"ca:{kind}", k, t)
                base, prev = close * f - div, round(close * f, 2)
            lock = LOCKS.get((k, t), 0)
            if lock:
                r = lock * band
                plant("upper_lock" if lock > 0 else "lower_lock", k, t)
            else:
                r = float(np.clip(s["beta"] * mkt[t] + rng.normal(0, s["sigma"]), MARGIN - band, band - MARGIN))
            c = round(base * (1 + r), 2)
            o = round(base * (1 + r * rng.uniform(-0.3, 0.8)), 2)
            wick = abs(rng.normal(0, s["sigma"] / 2, 2))
            hi = max(round(min(max(o, c) * (1 + wick[0]), base * (1 + band)), 2), o, c)
            lo = min(round(max(min(o, c) * (1 - wick[1]), base * (1 - band)), 2), o, c)
            if lock > 0:
                hi = c
            elif lock < 0:
                lo = c
            vwap = round((hi + lo + c) / 3, 2)
            volume = max(1, int(s["value"] * rng.lognormal(0, 0.5) * (0.1 if lock else 1) / vwap))
            tr *= c / base
            symbol = RENAME[2] if k == RENAME[0] and t >= RENAME[1] else f"SYN{k:03d}"
            rows.append((days[t], symbol, isin(k), series, o, hi, lo, c, prev, vwap, volume,
                         round(volume * vwap, 2), int(volume * rng.uniform(0.2, 0.8))))
            truth.append({"date": days[t], "isin": isin(k), "tr": tr, "f": f, "div": div, "band": band})
            close = c
        if k == RENAME[0]:
            plant("rename", k, RENAME[1], f"SYN{k:03d}->{RENAME[2]}")
        if k == DELIST[0]:
            plant("series_be", k, DELIST[1])
            plant("delisted", k, last)

    bhav = pd.DataFrame(rows, columns=COLUMNS).sort_values(["date", "isin"], ignore_index=True)
    return {
        "bhav": bhav,
        "corp_actions": pd.DataFrame(ledger).sort_values(["ex_date", "isin"], ignore_index=True),
        "truth": pd.DataFrame(truth).sort_values(["date", "isin"], ignore_index=True),
        "planted": pd.DataFrame(planted).sort_values(["date", "isin", "kind"], ignore_index=True),
    }


def hashes(tables: dict[str, pd.DataFrame]) -> dict[str, str]:
    from .manifest import frame_hash
    return {name: frame_hash(df) for name, df in sorted(tables.items())}


if __name__ == "__main__":   # prints the fixture's table hashes, for the cross-process determinism test
    import json
    print(json.dumps(hashes(generate()), sort_keys=True))
