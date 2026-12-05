"""NSE's daily cash-market files → the bronze table (one row per stock, series and session).

Three layouts are read, plain or zipped, recognised by their columns:

- **UDiFF bhavcopy** (from 8 Jul 2024), `BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv`.
  Header checked against real files from Nov 2026. Only `FinInstrmTp == STK` lines are kept.
- **Old bhavcopy** (to 5 Jul 2024), `cmDDMONYYYYbhav.csv`: SYMBOL, SERIES, OPEN, …, TIMESTAMP,
  TOTALTRADES, ISIN.
- **sec_bhavdata_full**, `sec_bhavdata_full_DDMMYYYY.csv`: adds the deliverable quantity. It has
  no ISIN, so it joins on (date, symbol, series).

Prices are kept exactly as published: unadjusted, with NSE's own previous close (which NSE does
not re-base on an ex-date). `vwap` is traded value / volume, the same figure as NSE's average price.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd

BRONZE = ["date", "isin", "symbol", "series", "open", "high", "low", "close", "prev_close", "volume", "value",
          "trades", "vwap", "deliv_qty"]
UDIFF = {"TradDt": "date", "ISIN": "isin", "TckrSymb": "symbol", "SctySrs": "series", "OpnPric": "open",
         "HghPric": "high", "LwPric": "low", "ClsPric": "close", "PrvsClsgPric": "prev_close",
         "TtlTradgVol": "volume", "TtlTrfVal": "value", "TtlNbOfTxsExctd": "trades"}
OLD = {"TIMESTAMP": "date", "ISIN": "isin", "SYMBOL": "symbol", "SERIES": "series", "OPEN": "open", "HIGH": "high",
       "LOW": "low", "CLOSE": "close", "PREVCLOSE": "prev_close", "TOTTRDQTY": "volume", "TOTTRDVAL": "value",
       "TOTALTRADES": "trades"}
# sec_bhavdata_full's header, checked on the 3 Dec 2026 file. NSE keeps it only for recent sessions, so the
# deliverables backfill uses the delivery-position file MTO_DDMMYYYY.DAT instead (same figures, back to 2014).
FULL = {"DATE1": "date", "SYMBOL": "symbol", "SERIES": "series", "DELIV_QTY": "deliv_qty"}
ISIN = r"IN[A-Z0-9]{9}[0-9]"
NUMERIC = ["open", "high", "low", "close", "prev_close", "volume", "value", "trades"]


def _text(path: Path) -> str:
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            return z.read(z.namelist()[0]).decode()
    return path.read_text()


def parse(text: str) -> tuple[str, pd.DataFrame]:
    """("cm", rows) for a bhavcopy, ("full", rows) for sec_bhavdata_full or a delivery-position (MTO) file."""
    if text.startswith("Security Wise Delivery Position"):
        return "full", _mto(text)
    # only an empty field is missing: "NA" is a real NSE series code (a bond tranche)
    df = pd.read_csv(io.StringIO(text), dtype=str, skipinitialspace=True, keep_default_na=False, na_values=[""])
    df.columns = [c.strip() for c in df.columns]
    df = df.apply(lambda c: c.str.strip())
    if "TckrSymb" in df.columns:
        df = df[df["FinInstrmTp"] == "STK"]
        names, fmt = UDIFF, "%Y-%m-%d"
    elif "TIMESTAMP" in df.columns:
        # "13-JUL-2020", but the 13 Jul 2020 file says "13-Jul-20"
        names, fmt = OLD, "%d-%b-%y" if df["TIMESTAMP"].str.len().max() == 9 else "%d-%b-%Y"
    elif "DELIV_QTY" in df.columns:
        out = df[list(FULL)].rename(columns=FULL)
        out["date"] = pd.to_datetime(out["date"], format="%d-%b-%Y")
        out["deliv_qty"] = pd.to_numeric(out["deliv_qty"], errors="coerce")   # "-" outside EQ
        return "full", out
    else:
        raise ValueError(f"not an NSE bhavcopy or sec_bhavdata_full file (columns: {list(df.columns)[:6]}…)")
    if missing := [c for c in names if c not in df.columns]:
        raise ValueError(f"bhavcopy lacks {', '.join(missing)}")
    out = df[list(names)].rename(columns=names)
    out["date"] = pd.to_datetime(out["date"], format=fmt)
    out[NUMERIC] = out[NUMERIC].apply(pd.to_numeric)
    return "cm", out


def ingest(paths) -> pd.DataFrame:
    """Every bhavcopy and sec_bhavdata_full file in `paths` → one bronze frame, sorted.

    A session with a bhavcopy but no sec_bhavdata_full keeps NaN deliverables. A sec_bhavdata_full
    line with no bhavcopy line is dropped: the bhavcopy is the record of what traded.
    """
    cm, full = [], []
    for p in sorted(Path(p) for p in paths):
        kind, rows = parse(_text(p))
        (cm if kind == "cm" else full).append(rows)
    if not cm:
        raise ValueError("no bhavcopy files to ingest")
    out = pd.concat(cm, ignore_index=True)
    out = out[out["isin"].str.fullmatch(ISIN, na=False)]   # e.g. one "DUMMY" partly-paid line, 16 Feb 2021
    if dup := out.duplicated(["date", "isin", "series"]).sum():
        raise ValueError(f"{dup} duplicate (date, ISIN, series) lines: the same session ingested twice?")
    deliv = (pd.concat(full, ignore_index=True).drop_duplicates(["date", "symbol", "series"]) if full
             else pd.DataFrame(columns=["date", "symbol", "series", "deliv_qty"]))
    out = out.merge(deliv, on=["date", "symbol", "series"], how="left")
    out["vwap"] = (out["value"] / out["volume"]).where(out["volume"] > 0)
    return out[BRONZE].sort_values(["date", "isin", "series"], ignore_index=True)


def _mto(text: str) -> pd.DataFrame:
    """NSE's delivery-position file: a "10,MTO,DDMMYYYY,…" header, then "20,sr,SYMBOL,SERIES,traded,delivered,%" rows."""
    lines = text.splitlines()
    day = pd.to_datetime(lines[1].split(",")[2], format="%d%m%Y")
    rows = [ln.split(",") for ln in lines if ln.startswith("20,")]
    df = pd.DataFrame([r[2:6] for r in rows], columns=["symbol", "series", "traded", "deliv_qty"])
    return pd.DataFrame({"date": day, "symbol": df["symbol"].str.strip(), "series": df["series"].str.strip(),
                         "deliv_qty": pd.to_numeric(df["deliv_qty"], errors="coerce")})


def files(folder: str | Path) -> list[Path]:
    """The NSE daily files in `folder`, by name."""
    pats = ("BhavCopy_NSE_CM_*.csv*", "cm*bhav.csv*", "sec_bhavdata_full_*.csv*", "MTO_*.DAT")
    return sorted({p for pat in pats for p in Path(folder).glob(pat)})
