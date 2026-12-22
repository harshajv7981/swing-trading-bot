"""The as-of invariance test (blueprint section 5, P3 gate: "invariance 100%").

For a sample of dates t, every feature is computed twice:

1. from the full history, adjusted as of the last day (what a backtest reads), and
2. from inputs built as of t alone: rows dated t or earlier, corporate actions with ex-dates t or
   earlier, and history starting `registry.max_lookback()` sessions before t.

The two must agree on date t for every security. A feature that reads a row after t, a
corporate action announced after t, a price level that a later split rescales, or more history
than its registered lookback, gives a different value and is reported.

Run on real data on the Mac (prints the mismatches as JSON, exits 1 if there are any):

    .venv/bin/python -m nsequant.features.check data/bronze --ledger data/raw/ca_ledger.csv --samples 200
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from ..ingest.filings import MARKET_CLOSE
from . import inputs as inputs_mod, registry

RTOL, ATOL = 1e-7, 1e-10


def _same(a: np.ndarray, b: np.ndarray, rtol: float, atol: float) -> np.ndarray:
    both_nan = np.isnan(a) & np.isnan(b)
    with np.errstate(invalid="ignore"):
        close = np.abs(a - b) <= atol + rtol * np.abs(b)
    return both_nan | close


def mismatches(panel, dates, *, names=None, full=None, rtol: float = RTOL, atol: float = ATOL,
               market=None, vix=None, sector_map=None, filings=None, fundamentals=None) -> tuple[list[dict], int]:
    """(mismatches, values compared). Each mismatch: feature, date, sids that differ, and whether
    the raw value or only the cross-sectional rank differs."""
    full = full or inputs_mod.build(panel, market=market, vix=vix, sector_map=sector_map, filings=filings,
                                    fundamentals=fundamentals)
    full_frames = registry.compute(full, names)
    sessions = full.dates
    back = registry.max_lookback() + 5
    bad, compared = [], 0
    out_by = lambda table, t: None if table is None else table[table["published_at"] <= t + MARKET_CLOSE]
    for t in pd.DatetimeIndex(sorted(set(dates))):
        i = sessions.get_loc(t)
        start = sessions[i - back] if i >= back else None
        inp = inputs_mod.build(panel, start=start, end=t, asof=t, market=market, vix=vix, sector_map=sector_map,
                               filings=out_by(filings, t), fundamentals=out_by(fundamentals, t))
        part = registry.compute(inp, list(full_frames))
        for name, w in full_frames.items():
            a = part[name].loc[t].reindex(w.columns).to_numpy(dtype=float)
            b = w.loc[t].to_numpy(dtype=float)
            ok = _same(a, b, rtol, atol)
            # rounded first: price adjustment leaves true ties at ±1e-16, which would break them differently
            ra = registry.rank_cs(part[name].loc[[t]].reindex(columns=w.columns).round(10)).to_numpy(dtype=float)[0]
            rb = registry.rank_cs(w.loc[[t]].round(10)).to_numpy(dtype=float)[0]
            rank_ok = _same(ra, rb, 0.0, 1e-12)
            compared += int((~np.isnan(b) | ~np.isnan(a)).sum())
            if not (ok.all() and rank_ok.all()):
                bad.append({"feature": name, "date": str(t.date()),
                            "sids": list(w.columns[~(ok & rank_ok)]), "raw_differs": bool((~ok).any())})
    return bad, compared


def sample_dates(sessions: pd.DatetimeIndex, k: int, seed: int = 0, extra=()) -> pd.DatetimeIndex:
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(sessions), size=min(k, len(sessions)), replace=False)
    return pd.DatetimeIndex(sorted(set(sessions[pick]) | {d for d in extra if d in sessions}))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nsequant.features.check", description=__doc__.split("\n\n")[0])
    ap.add_argument("bronze")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--samples", type=int, default=200, help="dates to check")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--end", default="2023-12-31", help="the panel is cut here (dev period end)")
    ap.add_argument("--sectors", help="sector map CSV from `nsq sectors` (sid, valid_from, sector); without it labels are market-neutral")
    ap.add_argument("--filings", help="results publications from `nsq filings` (parquet); without it the events features are skipped")
    ap.add_argument("--fundamentals", help="results figures from `nsq fundamentals` (parquet); without it those features are skipped")
    a = ap.parse_args(argv)

    from pathlib import Path

    from ..store import asof, bronze, corp_actions

    panel = asof.Panel(bronze.read(a.bronze), corp_actions.load(a.ledger))
    market = vix = None
    if (Path(a.bronze) / bronze.INDICES).exists():
        idx = bronze.read_indices(a.bronze)
        market, vix = inputs_mod.market_from_indices(idx), inputs_mod.vix_from_indices(idx)
    smap = pd.read_csv(a.sectors) if a.sectors else None
    filed = pd.read_parquet(a.filings) if a.filings else None
    fund = pd.read_parquet(a.fundamentals) if a.fundamentals else None
    full = inputs_mod.build(panel, end=a.end, market=market, vix=vix, sector_map=smap, filings=filed, fundamentals=fund)
    # ex-dates and the session before each: where a later corporate action would show
    ev = pd.DatetimeIndex(panel.events["ex_date"].unique()) if len(panel.events) else pd.DatetimeIndex([])
    pos = full.dates.get_indexer(ev)
    extra = set(full.dates[pos[pos >= 0]]) | set(full.dates[(pos[pos >= 1] - 1)])
    rng = np.random.default_rng(a.seed)
    extra = rng.choice(sorted(extra), size=min(len(extra), a.samples // 4), replace=False) if extra else []
    dates = sample_dates(full.dates, a.samples, a.seed, extra)
    bad, n = mismatches(panel, dates, full=full, market=market, vix=vix, sector_map=smap, filings=filed, fundamentals=fund)
    print(json.dumps({"dates": len(dates), "values_compared": n, "mismatches": bad,
                      "invariance": "100%" if not bad else "FAILED"}, indent=1))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
