"""NSE index closes → one long table: (date, index, kind, open, high, low, close, pe, pb, div_yield).

Two layouts, recognised by their header:

- **ind_close_all_DDMMYYYY.csv**, NSE's daily file of every index (price indices only), kind "price".
  Header checked on the 16 Nov 2026 file: Index Name, Index Date (DD-MM-YYYY), Open/High/Low/Closing
  Index Value, …, P/E, P/B, Div Yield.
- **niftyindices.com total-return export**, `IndexName,Date,Total Returns Index` with dates like
  "01 Jan 2009", kind "tri". Only the close is published.

Index names are upper-cased: the two sources spell them in different cases. NSE renamed most
indices on 9 Nov 2015 (CNX Nifty → Nifty 50) and some since; `RENAMED` maps the old names to the
new so each is one series. Each pair was matched on the 2014–2026 files: on the new name's first
day, close − points change equals the old name's last close.

A daily file's date is the one in its name. Inside, it is usually DD-MM-YYYY, sometimes DD/MM/YYYY,
and on 6, 10 and 11 Apr 2023 MM-DD-YYYY; every line must agree with the name read one way or the other.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pandas as pd

COLS = ["date", "index", "kind", "open", "high", "low", "close", "pe", "pb", "div_yield"]
DAILY = {"Index Name": "index", "Index Date": "date", "Open Index Value": "open", "High Index Value": "high",
         "Low Index Value": "low", "Closing Index Value": "close", "P/E": "pe", "P/B": "pb", "Div Yield": "div_yield"}
TRI = {"IndexName": "index", "Date": "date", "Total Returns Index": "close"}
RENAMED = {
    "CNX NIFTY": "NIFTY 50", "CNX NIFTY JUNIOR": "NIFTY NEXT 50", "CNX 100": "NIFTY 100", "CNX 200": "NIFTY 200",
    "CNX 500": "NIFTY 500", "CNX MIDCAP": "NIFTY MIDCAP 100", "CNX SMALLCAP": "NIFTY SMALLCAP 100",
    "CNX 100 EQUAL WEIGHT": "NIFTY100 EQUAL WEIGHT", "CNX ALPHA INDEX": "NIFTY ALPHA 50",
    "CNX HIGH BETA": "NIFTY HIGH BETA 50", "CNX LOW VOLATILITY": "NIFTY LOW VOLATILITY 50",
    "CNX DIVIDEND OPPORTUNITIES": "NIFTY DIVIDEND OPPORTUNITIES 50", "CNX NIFTY DIVIDEND": "NIFTY50 DIVIDEND POINTS",
    "CNX NIFTY SHARIAH": "NIFTY50 SHARIAH", "CNX 500 SHARIAH": "NIFTY500 SHARIAH", "CNX SHARIAH25": "NIFTY SHARIAH 25",
    "CNX AUTO": "NIFTY AUTO", "CNX BANK": "NIFTY BANK", "CNX COMMODITIES": "NIFTY COMMODITIES",
    "CNX CONSUMPTION": "NIFTY INDIA CONSUMPTION", "CNX ENERGY": "NIFTY ENERGY", "CNX FINANCE": "NIFTY FINANCIAL SERVICES",
    "CNX FMCG": "NIFTY FMCG", "CNX INFRASTRUCTURE": "NIFTY INFRASTRUCTURE", "CNX IT": "NIFTY IT", "CNX MEDIA": "NIFTY MEDIA",
    "CNX METAL": "NIFTY METAL", "CNX MNC": "NIFTY MNC", "CNX PHARMA": "NIFTY PHARMA", "CNX PSE": "NIFTY PSE",
    "CNX PSU BANK": "NIFTY PSU BANK", "CNX REALTY": "NIFTY REALTY", "CNX SERVICE SECTOR": "NIFTY SERVICES SECTOR",
    "CNX DEFTY": "NIFTY50 USD", "CPSE": "NIFTY CPSE", "NSE QUALITY 30": "NIFTY QUALITY 30", "NV 20": "NIFTY50 VALUE 20",
    "LIX 15": "NIFTY100 LIQUID 15", "LIX15 MIDCAP": "NIFTY MIDCAP LIQUID 15", "NI15": "NIFTY GROWTH SECTORS 15",
    "NIFTY PR 1X INVERSE": "NIFTY50 PR 1X INVERSE", "NIFTY PR 2X LEVERAGE": "NIFTY50 PR 2X LEVERAGE",
    "NIFTY TR 1X INVERSE": "NIFTY50 TR 1X INVERSE", "NIFTY TR 2X LEVERAGE": "NIFTY50 TR 2X LEVERAGE",
    "NSE GSECBM CLEAN PRICE INDEX": "NIFTY 10 YR BENCHMARK G-SEC (CLEAN PRICE)",
    "NIFTY INDIA INTERNET & E-COMMERCE": "NIFTY INDIA INTERNET",
    # Apr 2016 to Mar 2018 the free-float series ran under these names beside a new full-cap one
    # ("NIFTY FULL MIDCAP 100"); from 2 Apr 2018 it took the plain name back
    "NIFTY FREE FLOAT MIDCAP 100": "NIFTY MIDCAP 100", "NIFTY FREE FLOAT SMALLCAP 100": "NIFTY SMALLCAP 100",
}


def parse(text: str, day: pd.Timestamp | None = None) -> pd.DataFrame:
    """Rows of one index file; `day` (from a daily file's name) fixes the date."""
    df = pd.read_csv(io.StringIO(text.lstrip("﻿")), dtype=str, skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    if "Closing Index Value" in df.columns:
        names, fmt, kind = DAILY, "%d-%m-%Y", "price"
    elif "Total Returns Index" in df.columns:
        names, fmt, kind = TRI, "%d %b %Y", "tri"
    else:
        raise ValueError(f"not an NSE index file (columns: {list(df.columns)[:4]}…)")
    if missing := [c for c in names if c not in df.columns]:
        raise ValueError(f"index file lacks {', '.join(missing)}")
    out = df[list(names)].rename(columns=names)
    raw = out["date"].str.strip().str.replace("/", "-")
    if day is None or kind == "tri":
        out["date"] = pd.to_datetime(raw, format=fmt)
    else:
        dmy, mdy = (pd.to_datetime(raw, format=f, errors="coerce") for f in ("%d-%m-%Y", "%m-%d-%Y"))
        if not ((dmy == day) | (mdy == day)).all():
            raise ValueError(f"index file for {day:%d-%m-%Y} has lines dated {sorted(set(raw))[:3]}")
        out["date"] = day
    out["index"] = out["index"].str.strip().str.upper().replace(RENAMED)
    out["kind"] = kind
    out = out.reindex(columns=COLS)
    num = COLS[3:]
    out[num] = out[num].apply(pd.to_numeric, errors="coerce")   # "-" where NSE has no figure
    return out.dropna(subset=["close"])


def files(folder: str | Path) -> list[Path]:
    return sorted({p for pat in ("ind_close_all_*.csv", "*_tri.csv") for p in Path(folder).glob(pat)})


def day_of(name: str) -> pd.Timestamp | None:
    """The session an ind_close_all_DDMMYYYY.csv is for; None for other files."""
    m = re.match(r"ind_close_all_(\d{8})\.csv$", name)
    return pd.to_datetime(m[1], format="%d%m%Y") if m else None


def ingest(paths) -> pd.DataFrame:
    out = pd.concat([parse(Path(p).read_text(), day_of(Path(p).name)) for p in sorted(paths)], ignore_index=True)
    # overlapping TRI exports repeat days; keep the last file's figure
    return out.drop_duplicates(["date", "index", "kind"], keep="last").sort_values(
        ["date", "index", "kind"], ignore_index=True)
