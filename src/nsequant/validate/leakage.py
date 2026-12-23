"""Leakage tests that run on a trained model (blueprint section 4.4).

**Permuted-label test.** The labels are shuffled across securities within each decision date, which
keeps every date's label distribution and the CV layout but breaks any link between features and
labels. The same model is then put through the same CPCV. If nothing leaks (no row is in both a
training and a test set, no label overlaps a test label, no feature reads the future), its
out-of-sample rank IC against the shuffled labels is noise: the gate is |mean IC| within 2
Newey–West standard errors of 0. The per-date IC is averaged over the paths first (each date has
one prediction per path), then over several shuffles, which makes a small leak easier to see.

The two other deterministic tests live elsewhere: as-of invariance in `features.check` (P3), and
the future-shift test with the portfolio simulator (P5).
"""

from __future__ import annotations

from typing import Callable

import numpy as np

from . import cpcv
from .stats import ic_by_date, ic_summary

BAR_SE = 2.0


def fit_predict(ds, factory: Callable) -> Callable:
    """A `cpcv.run` callback: fit `factory()` on the training rows, score the test rows."""
    return lambda train, test: factory().fit(ds.take(train)).predict(ds.take(test))


def permute_within_dates(meta, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    y = meta["y"].to_numpy(float).copy()
    for idx in meta.groupby("date").indices.values():
        y[idx] = y[rng.permutation(idx)]
    return y


def path_ic(ds, result: cpcv.Result, y=None, lags: int = 4) -> tuple[list[dict], "pd.Series"]:  # noqa: F821
    """IC summary per path, and the per-date IC averaged over paths."""
    import pandas as pd
    y = ds.meta["y"].to_numpy(float) if y is None else np.asarray(y, float)
    dates = ds.meta["date"].to_numpy()
    per = [ic_by_date(dates, result.paths[p].to_numpy(), y) for p in result.paths.columns]
    return [ic_summary(s, lags) for s in per], pd.concat(per, axis=1).mean(axis=1)


def permuted_label_test(ds, factory: Callable, cv: cpcv.CPCV | None = None, *, seeds=(0,),
                        lags: int = 4, splits=None) -> dict:
    import pandas as pd
    cv = cv or cpcv.CPCV()
    per = {}
    for seed in seeds:
        yp = permute_within_dates(ds.meta, seed)
        dp = ds.with_labels(yp)
        res = cpcv.run(len(dp), dp.meta["date"], dp.meta["t1"], dp.sessions, fit_predict(dp, factory), cv, splits)
        per[seed] = path_ic(dp, res, yp, lags)[1]
    s = ic_summary(pd.concat(per, axis=1).mean(axis=1), lags)
    se = s["se_nw"]
    ok = bool(np.isfinite(se) and abs(s["mean_ic"]) <= BAR_SE * abs(se))
    return {**s, "mean_ic_by_seed": {k: float(v.mean()) for k, v in per.items()}, "bar": f"|mean IC| <= {BAR_SE} s.e.", "passes": ok}
