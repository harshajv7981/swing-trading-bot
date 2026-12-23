"""The trial registry (blueprint section 4.4, "Multiple testing / selection").

Every model configuration that is evaluated on real data is one trial and one row here: its
config hash, when it ran, the code and data it ran on, and its metrics. Two things read it:

- the deflated Sharpe ratio, with N = distinct trials in the registry + the trials counted before
  the registry existed (`PRIOR_TRIALS`, from docs/research/trials-ledger.md), and V[SR] from the
  trials' per-period Sharpe ratios;
- promotion: a config with no row cannot be promoted (`require`).

The registry holds results from NSE data, so it lives in the git-ignored `runs/` on the Mac
(`runs/registry.csv`). shortcut: an append-only CSV instead of the blueprint's
`registry.parquet`, for the reason the raw-file manifest is one (P1): an append survives a crash,
a Parquet file is rewritten on every row.

A config hash covers the config only (canonical JSON). Running the same config again on the same
data is not a new trial; on new data (a later `data` hash) it is still the same trial for N.
"""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

PRIOR_TRIALS = 104       # trials-ledger.md: 94, + 4 (P3 IC table, 14 Dec 2026), + 6 (its second run, nsq-p4-second-prereg.md)
COLUMNS = ["trial_id", "recorded_at", "phase", "name", "config", "code", "data", "sharpe", "periods", "metrics"]


def canonical(cfg: dict) -> str:
    return json.dumps(cfg, sort_keys=True, separators=(",", ":"), default=str)


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(canonical(cfg).encode()).hexdigest()[:16]


class Registry:
    def __init__(self, path: str | Path, prior: int = PRIOR_TRIALS):
        self.path = Path(path)
        self.prior = prior

    def rows(self) -> pd.DataFrame:
        if not self.path.exists():
            return pd.DataFrame(columns=COLUMNS)
        return pd.read_csv(self.path, dtype={"trial_id": str})

    def record(self, name: str, cfg: dict, metrics: dict, *, phase: str, sharpe: float | None = None,
               periods: int | None = None, code: str = "", data: str = "", at: datetime | None = None) -> str:
        """Append one evaluation; returns its trial id (the config hash)."""
        tid = config_hash(cfg)
        row = {"trial_id": tid, "recorded_at": (at or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
               "phase": phase, "name": name, "config": canonical(cfg), "code": code, "data": data,
               "sharpe": "" if sharpe is None or not np.isfinite(sharpe) else repr(float(sharpe)),
               "periods": "" if periods is None else int(periods),
               "metrics": json.dumps(metrics, sort_keys=True, default=_plain)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        with self.path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
            if new:
                w.writeheader()
            w.writerow(row)
        return tid

    def trials(self) -> pd.DataFrame:
        """The latest row of each distinct trial."""
        r = self.rows()
        return r.drop_duplicates("trial_id", keep="last").reset_index(drop=True)

    def n_trials(self) -> int:
        return int(self.trials()["trial_id"].nunique()) + self.prior

    def sr_variance(self) -> float:
        """Variance of the per-period Sharpe ratios of the registered trials (NaN under two)."""
        s = pd.to_numeric(self.trials()["sharpe"], errors="coerce").dropna()
        return float(s.var(ddof=1)) if len(s) > 1 else float("nan")

    def has(self, trial_id: str) -> bool:
        return trial_id in set(self.trials()["trial_id"])

    def require(self, cfg: dict) -> str:
        """The config's trial id, or an error if it was never evaluated (no promotion without a row)."""
        tid = config_hash(cfg)
        if not self.has(tid):
            raise LookupError(f"config {tid} has no registry row: evaluate it (one trial) before promoting it")
        return tid


def _plain(x):
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, np.ndarray):
        return x.tolist()
    return str(x)
