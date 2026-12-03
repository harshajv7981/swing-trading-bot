"""The bronze store: parsed NSE rows as Parquet, one file per year, rewritten whole on each ingest.

shortcut: a whole year is rewritten per ingest (about 0.7 M rows a year, seconds). Move to daily
partitions if nightly ingests get slow.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..ingest.bhavcopy import BRONZE


def write(df: pd.DataFrame, root: str | Path) -> list[Path]:
    """Merge `df` into the store: a session already there is replaced by the new rows."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for year, new in df.groupby(df["date"].dt.year):
        path = root / f"bronze_{year}.parquet"
        if path.exists():
            old = pd.read_parquet(path)
            new = pd.concat([old[~old["date"].isin(new["date"])], new])
        new[BRONZE].sort_values(["date", "isin", "series"]).to_parquet(path, index=False)
        out.append(path)
    return out


def read(root: str | Path) -> pd.DataFrame:
    paths = sorted(Path(root).glob("bronze_*.parquet"))
    if not paths:
        raise FileNotFoundError(f"no bronze files in {root}")
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)
