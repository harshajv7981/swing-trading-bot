"""The bronze store: parsed NSE rows as Parquet, one file per year, rewritten whole on each ingest.

shortcut: a whole year is rewritten per ingest (about 0.7 M rows a year, seconds). Move to daily
partitions if nightly ingests get slow.

Every year is checked by `validate` before it is written. The blueprint named pandera; these are the
same rules in plain pandas, to avoid a dependency for a dozen lines. `low <= open, close <= high` is
not checked: NSE's T0 (same-day settlement) series publish the normal-market close beside T0's own
range (217 lines in 2024-26). Nor is deliv_qty <= volume (8 MTO lines in June 2019 break it).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..ingest.bhavcopy import BRONZE, ISIN

KEY = ["date", "isin", "series"]
PRICES = ["open", "high", "low", "close"]
INDICES = "indices.parquet"


def validate(df: pd.DataFrame) -> pd.DataFrame:
    """Raise ValueError naming every broken rule; return `df` unchanged if it is clean."""
    if missing := [c for c in BRONZE if c not in df.columns]:
        raise ValueError(f"bronze lacks {', '.join(missing)}")
    bad = {
        "date is not a datetime": not pd.api.types.is_datetime64_any_dtype(df["date"]),
        "a non-numeric price, volume or count": not all(
            pd.api.types.is_numeric_dtype(df[c]) for c in BRONZE[4:]),
    }
    if any(bad.values()):
        raise ValueError("bronze schema: " + "; ".join(k for k, v in bad.items() if v))
    counts = {
        "null key or symbol": df[[*KEY, "symbol"]].isna().any(axis=1).sum(),
        "duplicate (date, isin, series)": df.duplicated(KEY).sum(),
        "malformed ISIN": (~df["isin"].str.fullmatch(ISIN)).sum(),
        "missing or non-positive price": (~(df[PRICES] > 0).all(axis=1)).sum(),
        "high below low": (df["high"] < df["low"]).sum(),
        "negative or missing volume": (~(df["volume"] >= 0)).sum(),
        "negative deliverable quantity": (df["deliv_qty"] < 0).sum(),
    }
    if errs := {k: int(v) for k, v in counts.items() if v}:
        raise ValueError(f"bronze schema: {errs}")
    return df


def write(df: pd.DataFrame, root: str | Path) -> list[Path]:
    """Merge `df` into the store: a session already there is replaced by the new rows."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    years = {}
    for year, new in df.groupby(df["date"].dt.year):
        path = root / f"bronze_{year}.parquet"
        if path.exists():
            old = pd.read_parquet(path)
            new = pd.concat([old[~old["date"].isin(new["date"])], new])
        years[path] = validate(new[BRONZE])          # every year checked before any is written
    for path, new in years.items():
        new.sort_values(KEY).to_parquet(path, index=False)
    return list(years)


def read(root: str | Path) -> pd.DataFrame:
    paths = sorted(Path(root).glob("bronze_*.parquet"))
    if not paths:
        raise FileNotFoundError(f"no bronze files in {root}")
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)


def write_indices(df: pd.DataFrame, root: str | Path) -> Path:
    """Merge index closes into <root>/indices.parquet: a (date, index, kind) already there is replaced."""
    path = Path(root) / INDICES
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        df = pd.concat([pd.read_parquet(path), df]).drop_duplicates(["date", "index", "kind"], keep="last")
    # zero is real: Nifty50 Dividend Points restarts from 0 each year
    if df[["date", "index", "kind", "close"]].isna().any().any() or (df["close"] < 0).any():
        raise ValueError("index closes: a null key or a negative close")
    df.sort_values(["date", "index", "kind"]).to_parquet(path, index=False)
    return path


def read_indices(root: str | Path) -> pd.DataFrame:
    return pd.read_parquet(Path(root) / INDICES)
