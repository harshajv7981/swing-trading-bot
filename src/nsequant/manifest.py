"""The run manifest: what a run read and ran with, so any output can be traced and redone.

`run_id` hashes everything except the time it was written. Two runs of the same
code on the same configs, data and seeds therefore get the same id, and any
difference in output between them is a determinism bug.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

import pandas as pd

PACKAGES = ("numpy", "pandas", "pyarrow", "polars", "duckdb", "lightgbm", "scikit-learn", "cvxpy", "clarabel")


def file_hash(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def frame_hash(df: pd.DataFrame) -> str:
    """A content hash that is stable across processes (unlike Python's own hash())."""
    return hashlib.sha256(df.to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def _git(root: Path) -> dict | None:
    def run(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    try:
        return {"commit": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain"))}
    except (OSError, subprocess.CalledProcessError):
        return None


def _versions() -> dict[str, str]:
    out = {}
    for p in PACKAGES:
        try:
            out[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pass
    return out


def build(*, configs: list[str | Path] = (), data: dict[str, str] | None = None,
          seeds: dict[str, int] | None = None, params: dict | None = None, root: str | Path = ".") -> dict:
    """`params`, if given, are the run's own settings (a strategy's knobs); they enter the run_id."""
    body = {
        "git": _git(Path(root)),
        "python": platform.python_version(),
        "packages": _versions(),
        "configs": {str(p): file_hash(p) for p in configs},
        "data": dict(sorted((data or {}).items())),
        "seeds": dict(sorted((seeds or {}).items())),
    }
    if params is not None:   # only when given, so runs without params keep the ids they had
        body["params"] = params
    run_id = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return {"run_id": run_id, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **body}


def write(manifest: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return path
