"""Corporate actions → adjustment factors (blueprint section 3.1, equation 1).

The ledger is a CSV with one row per action:

    isin,ex_date,type,ratio_num,ratio_den,cash,new_isin

`type` is split, consolidation, bonus, rights, dividend or demerger. An optional `factor`
column, where filled, is used as the price factor instead of the one computed below: for a
hand-entered action whose ex-date price is known some other way (config/ca_corrections.csv). `isin` is the ISIN
traded before the ex-date. Ratios read "ratio_num new for ratio_den held" for bonus, rights
and demerger, and "shares after : shares before" for split and consolidation. `cash` is the
rights price or the dividend per share. `new_isin` is the ISIN after a split or consolidation,
or the demerged company's.

Each event gets a price factor `f` (applied to every price before the ex-date) and a
total-return factor `f_tr = f − D / P` (dividends reinvested), where P is the last close
before the ex-date.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

LEDGER = ["isin", "ex_date", "type", "ratio_num", "ratio_den", "cash", "new_isin"]
TYPES = {"split", "consolidation", "bonus", "rights", "dividend", "demerger"}


def load(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"isin": str, "type": str, "new_isin": str}, parse_dates=["ex_date"])
    if missing := [c for c in LEDGER if c not in df.columns]:
        raise ValueError(f"ledger lacks {', '.join(missing)}")
    if bad := set(df["type"]) - TYPES:
        raise ValueError(f"unknown corporate-action types: {', '.join(sorted(bad))}")
    return df[LEDGER + ["factor"]] if "factor" in df.columns else df[LEDGER]


def factors(ledger: pd.DataFrame, panel_raw: pd.DataFrame, sid: dict[str, str]) -> pd.DataFrame:
    """Events (sid, ex_date, f, f_tr, div, types) from the ledger; `div` is the cash per share paid.

    `panel_raw` is the unadjusted panel (sid, date, open, close), one row per sid and session.
    """
    cols = ["sid", "ex_date", "f", "f_tr", "div", "types"]
    if not len(ledger):
        return pd.DataFrame(columns=cols)
    led = ledger.assign(sid=ledger["isin"].map(sid))
    if unknown := sorted(led.loc[led["sid"].isna(), "isin"]):
        raise ValueError(f"ledger ISINs never traded: {', '.join(unknown[:5])}")
    px = panel_raw[["sid", "date", "open", "close"]].sort_values("date")
    led = led.sort_values("ex_date", ignore_index=True)
    before = pd.merge_asof(led, px[["sid", "date", "close"]].rename(columns={"date": "ex_date"}), on="ex_date",
                           by="sid", allow_exact_matches=False)          # the last close before the ex-date
    on_day = led.merge(px, left_on=["sid", "ex_date"], right_on=["sid", "date"], how="left")
    led = led.assign(p=before["close"].to_numpy(), open_ex=on_day["open"].to_numpy())
    if (missing := led[led["p"].isna()]).size:
        raise ValueError(f"no close before the ex-date for {missing[['isin', 'ex_date']].values.tolist()[:5]}")

    a, b, p = led["ratio_num"], led["ratio_den"], led["p"]
    f = pd.Series(1.0, index=led.index)
    t = led["type"]
    f[t.isin(["split", "consolidation"])] = b / a
    f[t == "bonus"] = b / (a + b)
    f[t == "rights"] = (b * p + a * led["cash"]) / (a + b) / p
    # shortcut: a demerger's factor is the ex-date's opening (special pre-open) price over the last
    # close; replace it with the company's cost-apportionment ratio when the ledger carries one.
    f[t == "demerger"] = led["open_ex"] / p
    if "factor" in led.columns:
        f = f.where(led["factor"].isna(), led["factor"])
    div = led["cash"].where(t == "dividend", 0.0).fillna(0.0)
    led = led.assign(f=f, div=div)
    # several actions on one ex-date (a dividend with a bonus, say) compound
    ev = led.groupby(["sid", "ex_date"]).agg(f=("f", "prod"), div=("div", "sum"), p=("p", "first"),
                                             types=("type", lambda x: "+".join(sorted(x))))
    ev["f_tr"] = ev["f"] - ev["div"] / ev["p"]
    return ev.reset_index()[cols]


def share_mult(events: pd.DataFrame, sids, when) -> np.ndarray:
    """Shares held on each (sid, date) per share held before the ledger began: the splits,
    consolidations and bonuses with an ex-date up to that date."""
    # shortcut: new shares of a rights issue count from the next results on, not from the ex-date
    known = {"split", "consolidation", "bonus", "dividend"}
    ev = events[np.array([set(t.split("+")) <= known for t in events["types"]], dtype=bool)]
    ev = ev[ev["f"] != 1].sort_values(["sid", "ex_date"])
    out = np.ones(len(when))
    where = pd.Series(np.arange(len(when))).groupby(np.asarray(sids)).indices
    for sid, e in ev.groupby("sid"):
        if sid in where:
            i = where[sid]
            total = np.concatenate([[1.0], (1 / e["f"].to_numpy(dtype=float)).cumprod()])
            out[i] = total[e["ex_date"].searchsorted(when[i], side="right")]
    return out
