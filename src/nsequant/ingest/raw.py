"""The raw-file manifest: each downloaded file's SHA256, size, download time and source, so a later
run (or a paper's reader) can check that the files it used are the ones fetched.

One `manifest.csv` per raw folder, columns `file, sha256, bytes, fetched_at, url`. It is a CSV
appended to, not the blueprint's manifest.parquet: an append survives a crash mid-run, and Parquet
would be rewritten whole on every file. A later row for the same file replaces an earlier one.

Files fetched before the manifest existed are recorded by `scan` with the file's modification time
and no URL (`url` empty).
"""

from __future__ import annotations

import csv
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

NAME = "manifest.csv"
COLS = ["file", "sha256", "bytes", "fetched_at", "url"]
SKIP = {NAME, "no_file.txt", ".DS_Store"}


def _sha(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _append(folder: Path, rows: list[list]) -> None:
    path = folder / NAME
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(COLS)
        w.writerows(rows)


def record(folder: str | Path, name: str, blob: bytes, url: str, when: datetime | None = None) -> None:
    """Note a file just saved as `folder/name` from `url`."""
    when = (when or datetime.now(UTC)).isoformat(timespec="seconds")
    _append(Path(folder), [[name, _sha(blob), len(blob), when, url]])


def load(folder: str | Path) -> pd.DataFrame:
    path = Path(folder) / NAME
    if not path.exists():
        return pd.DataFrame(columns=COLS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    return df.drop_duplicates("file", keep="last").set_index("file")


def files(folder: str | Path) -> list[Path]:
    return sorted(p for p in Path(folder).iterdir()
                  if p.is_file() and p.name not in SKIP and not p.name.endswith(".tmp"))


def scan(folder: str | Path) -> int:
    """Record every file in `folder` the manifest lacks; return how many."""
    have = set(load(folder).index)
    rows = []
    for p in files(folder):
        if p.name not in have:
            when = datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat(timespec="seconds")
            blob = p.read_bytes()
            rows.append([p.name, _sha(blob), len(blob), when, ""])
    if rows:
        _append(Path(folder), rows)
    return len(rows)


def verify(folder: str | Path) -> dict:
    """Hash every file again: which changed, which the manifest lists but are gone, which it lacks."""
    m = load(folder)
    on_disk = {p.name: p for p in files(folder)}
    changed = [n for n, p in on_disk.items() if n in m.index and _sha(p.read_bytes()) != m.at[n, "sha256"]]
    return {"files": len(on_disk), "changed": changed,
            "missing": sorted(set(m.index) - set(on_disk)),
            "unrecorded": sorted(set(on_disk) - set(m.index))}
