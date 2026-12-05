"""NSE's corporate-actions CSV export → the ledger `nsq check` reads (store/corp_actions.py).

The export (nseindia.com → Corporate Filings → Corporate Actions → Equity, a date range,
"Download (.csv)") has SYMBOL, SERIES, PURPOSE, FACE VALUE and EX-DATE but no ISIN, and the
action is free text. This module reads the purposes it understands:

    Dividend - Rs 9 Per Share, Interim Dividend - Re 1 Per Share, Dividend - 25%   → dividend
    Bonus 1:1                                                                       → bonus
    Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share    → split
    Consolidation Of Shares From Re 1 Per Share To Rs 10 Per Share                 → consolidation
    Rights 1:4 @ Premium Rs 245/-  (price = face value + premium), Rights 1:6 @ Rs 1257/- → rights
    Demerger                                                                        → demerger

NSE lists every action under the company's symbol today, not the symbol it traded under then
(IIFL's 2014 dividends say IIFL; SAMMAANCAP's 2014 ones say SAMMAANCAP, though it traded as
IBULHSGFIN until 2024). So each symbol is mapped to the security that uses it last in the
bronze store (or, if that one has no history yet, to the one before it), and from there to the
ISIN that security traded under on the session before the ex-date. A split or consolidation's
`new_isin` is the next ISIN that starts trading under the same symbol within NEW_ISIN_DAYS of
the ex-date: NSE often prints the old ISIN, at the split price, on the ex-date itself. Everything else (AGMs, buybacks, interest, and any wording not above) is returned
as `skipped`, so a purpose the patterns miss is seen rather than silently dropped.

FACE VALUE is mostly today's face value too, but not always (ABINFRA's 2024 rows say Rs 10, its
face value before its 2025 split). So the face value an action's "Dividend - 25%", "at par" or
"@ Premium" refers to is worked back from the symbol's latest row through its later splits and
consolidations (`face_value_then`): Tata Steel's Rs 1 today was Rs 10 before its 2024 split.

NSE's export also misses some actions outright, or names them only "Scheme Of Arrangement".
Those are entered by hand in a corrections file (config/ca_corrections.csv, read by
`corrections`): ledger rows with a `source` and a `note` each, which replace any export row
for the same ISIN, ex-date and type.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
import pandas as pd

from ..store import master as master_mod
from ..store.asof import EQUITY_SERIES
from ..store.corp_actions import LEDGER, TYPES

NEW_ISIN_DAYS = 30           # a consolidation can halt trading for a couple of weeks
NUM = r"(\d+(?:\.\d+)?)"
RS = r"r[se]\.?\s*-?\s*" + NUM                   # "Rs 9", "Re 1", "Rs.2.50", "Rs - 2"
DIV = r"\bdiv(?!ision)\w*[^/]*?"                 # not the "division" of "Sub-Division"
CAPITAL_REDUCTION = re.compile(r"capital reduction\D*?" + NUM + r".*?to\D*?" + NUM)   # face value only, shares unchanged
IGNORE = re.compile(r"annual general|generafl|agm|buy ?back|interest|redemption|egm|general meeting$|"
                    r"book closure|e\s*-\s*voting|e-?voting|distribution", re.IGNORECASE)


def purpose(text: str, face_value: float = np.nan) -> list[tuple[str, float, float, float]]:
    """(type, ratio_num, ratio_den, cash) for each action the text names; [] if none is understood."""
    t = text.lower()
    out = []
    amts = re.findall(DIV + RS, t) or re.findall(DIV + r"-\s*" + NUM + r"\s*(?:/-)?\s*per", t)  # "Dividend - 3 Per Share"
    out += [("dividend", 1.0, 1.0, float(a)) for a in amts]
    if not out:
        out += [("dividend", 1.0, 1.0, float(p) / 100 * face_value)
                for p in re.findall(DIV + r"([\d]+(?:\.\d+)?)\s*%", t)]
    if m := re.search(r"bonus(?:\s*issue)?\s*[-:]?\s*" + NUM + r"\s*:\s*" + NUM, t):   # not bonus debentures/preference
        out.append(("bonus", float(m[1]), float(m[2]), np.nan))
    for kind, word in (("split", r"(?:split|splt|sub-?division)"), ("consolidation", r"consolidation")):
        if m := re.search(word + r"\D*?" + NUM + r".*?to\D*?" + NUM, t):     # "From Rs 10/- To Re 1/-", "From 10/- To Face Value 2/-"
            out.append((kind, float(m[1]), float(m[2]), np.nan))   # shares after : before = old FV : new FV
    # "Rights 9:77 Partly Paid @ Premium Rs 100/-", "Rights 7:10 @ Prm Rs 102/-"
    if m := re.search(r"rights\D{0,12}?(\d+)\s*:\s*(\d+)[a-z\s]{0,30}?\s*(?:@|\bat\b)\s*(?:(par)|(pre?m\w*\s*(?:of\s*)?)?"
                      r"(?:r[se]\.?\s*)?" + NUM + ")", t):
        price = face_value if m[3] else float(m[5]) + (face_value if m[4] else 0.0)
        out.append(("rights", float(m[1]), float(m[2]), price))
    if "demerger" in t:
        out.append(("demerger", 1.0, 1.0, np.nan))
    return [o for o in out if not (o[0] == "dividend" and not o[3] > 0)]


def read_exports(folder: str | Path) -> pd.DataFrame:
    """Every NSE export CSV in `folder`, overlaps removed: (symbol, series, purpose, face_value, ex_date)."""
    frames = []
    for p in sorted(Path(folder).glob("*.csv")):
        df = pd.read_csv(io.StringIO(p.read_text(encoding="utf-8-sig")), dtype=str, keep_default_na=False)
        df.columns = [c.strip().strip('"').upper() for c in df.columns]
        frames.append(df)
    if not frames:
        raise FileNotFoundError(f"no NSE corporate-action CSVs in {folder}")
    df = pd.concat(frames, ignore_index=True)
    out = pd.DataFrame({
        "symbol": df["SYMBOL"].str.strip(),
        "series": df.get("SERIES", pd.Series("", index=df.index)).str.strip(),
        "purpose": df["PURPOSE"].str.strip(),
        "face_value": pd.to_numeric(df.get("FACE VALUE"), errors="coerce"),
        "ex_date": pd.to_datetime(df["EX-DATE"].str.strip(), format="%d-%b-%Y", errors="coerce"),
    })
    return out.dropna(subset=["ex_date"]).drop_duplicates(["symbol", "ex_date", "purpose"], ignore_index=True)


def face_value_then(exports: pd.DataFrame) -> pd.Series:
    """Each export row's face value on its ex-date: the symbol's latest, times old:new of every later split,
    consolidation or capital reduction ("Capital Reduction Rs 10 To Rs 3.30"). Rows' own FACE VALUE is ignored, as NSE mixes today's value with the value then."""
    sp = pd.DataFrame([(r.symbol, r.ex_date, a / b) for r in exports.itertuples(index=False)
                       for t, a, b, _ in purpose(r.purpose) if t in ("split", "consolidation")]
                      + [(r.symbol, r.ex_date, float(m[1]) / float(m[2]))
                         for r in exports.itertuples(index=False) if (m := CAPITAL_REDUCTION.search(r.purpose.lower()))],
                      columns=["symbol", "later", "r"])
    rows = exports[["symbol", "ex_date"]].reset_index(names="row").merge(sp, on="symbol")
    r = rows.loc[rows["later"] > rows["ex_date"]].groupby("row")["r"].prod()
    now = exports.sort_values("ex_date").groupby("symbol")["face_value"].transform("last").sort_index()
    return now * r.reindex(range(len(exports)), fill_value=1.0).to_numpy()


def ledger(exports: pd.DataFrame, bronze: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(ledger in store.corp_actions.LEDGER columns, skipped export rows with a `why`)."""
    acts, skipped = [], []
    fv = face_value_then(exports.reset_index(drop=True)).to_numpy()
    for r, f in zip(exports.itertuples(index=False), fv):
        got = purpose(r.purpose, f)
        if got:
            acts += [(r.symbol, r.ex_date, *a) for a in got]
        elif not IGNORE.search(r.purpose):
            skipped.append((*r, "purpose not understood"))
    acts = pd.DataFrame(acts, columns=["symbol", "ex_date", "type", "ratio_num", "ratio_den", "cash"])

    eq = (bronze.loc[bronze["series"].isin(EQUITY_SERIES), ["date", "symbol", "isin", "close"]]
          .assign(date=lambda d: d["date"].astype("datetime64[ns]")).sort_values("date"))
    master, _ = master_mod.build(eq)
    eq["sid"] = eq["isin"].map(master_mod.sid_of(master))
    # who uses each symbol, latest first: a security split off by a trading gap may hold it today
    users = (eq.groupby(["symbol", "sid"], as_index=False)["date"].max()
             .sort_values("date", ascending=False).assign(rank=lambda d: d.groupby("symbol").cumcount()))
    eq = eq.drop_duplicates(["date", "sid"])
    acts = acts.assign(ex_date=acts["ex_date"].astype("datetime64[ns]")).reset_index(names="act")
    cand = acts.merge(users[["symbol", "sid", "rank"]], on="symbol", how="left").fillna({"sid": ""})
    cand = pd.merge_asof(cand.sort_values("ex_date"),
                         eq[["date", "sid", "isin", "close", "symbol"]].rename(columns={"date": "ex_date",
                                                                                         "symbol": "traded_as"}),
                         on="ex_date", by="sid", allow_exact_matches=False)      # the session before
    prior = (cand.dropna(subset=["isin"]).sort_values("rank").drop_duplicates("act")
             .set_index("act").reindex(acts["act"]))
    acts = acts.assign(isin=prior["isin"].to_numpy(), traded_as=prior["traded_as"].fillna("").to_numpy())
    acts = acts.sort_values("ex_date", ignore_index=True)
    prior = prior.loc[acts["act"]].reset_index()
    first = eq.sort_values("date").drop_duplicates("isin")
    starts = (first.rename(columns={"isin": "next_isin", "symbol": "traded_as", "date": "ex_date"})
              .assign(start=lambda d: d["ex_date"])[["ex_date", "traded_as", "next_isin", "start"]])
    nxt = pd.merge_asof(acts[["ex_date", "traded_as"]], starts, on="ex_date", by="traded_as", direction="forward")
    acts["new_isin"] = nxt["next_isin"].where(acts["type"].isin(["split", "consolidation"])
                                              & (nxt["start"] - acts["ex_date"]).le(pd.Timedelta(days=NEW_ISIN_DAYS))
                                              & nxt["next_isin"].ne(acts["isin"]))

    lost = acts["isin"].isna()
    silly = acts["type"].eq("dividend") & acts["cash"].ge(prior["close"])   # "Rs.0125" for Rs 0.125, say
    skipped += [(s, "", "", np.nan, d, f"{t}: symbol not in the bronze store before the ex-date")
                for s, d, t in acts.loc[lost, ["symbol", "ex_date", "type"]].itertuples(index=False)]
    skipped += [(s, "", "", np.nan, d, f"dividend: Rs {c:g} is at or above the last close")
                for s, d, c in acts.loc[silly, ["symbol", "ex_date", "cash"]].itertuples(index=False)]
    led = acts[~lost & ~silly]
    skip = pd.DataFrame(skipped, columns=[*exports.columns, "why"])
    return led[LEDGER].sort_values(["ex_date", "isin"], ignore_index=True), skip


def corrections(path: str | Path) -> pd.DataFrame:
    """Hand-entered ledger rows: LEDGER columns plus `factor`, `source` and `note`."""
    df = pd.read_csv(path, dtype={"isin": str, "type": str, "new_isin": str, "source": str, "note": str},
                     parse_dates=["ex_date"], comment="#")
    if missing := [c for c in [*LEDGER, "factor", "source", "note"] if c not in df.columns]:
        raise ValueError(f"corrections lack {', '.join(missing)}")
    if bad := set(df["type"]) - TYPES:
        raise ValueError(f"unknown corporate-action types in corrections: {', '.join(sorted(bad))}")
    if (df["source"].fillna("").str.strip().eq("") | df["note"].fillna("").str.strip().eq("")).any():
        raise ValueError("every correction needs a source and a note")
    return df


def apply(ledger: pd.DataFrame, fixes: pd.DataFrame) -> pd.DataFrame:
    """The ledger with `fixes` added, each replacing an export row with the same ISIN, ex-date and type."""
    key = ["isin", "ex_date", "type"]
    kept = ledger.merge(fixes[key].drop_duplicates(), on=key, how="left", indicator=True)
    kept = kept[kept["_merge"] == "left_only"].drop(columns="_merge")
    out = pd.concat([kept.assign(factor=kept.get("factor", np.nan)), fixes[[*LEDGER, "factor"]]], ignore_index=True)
    return out.sort_values(["ex_date", "isin"], ignore_index=True)
