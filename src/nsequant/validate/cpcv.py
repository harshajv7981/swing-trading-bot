"""Combinatorial purged cross-validation (López de Prado, *AFML* ch. 12; blueprint section 4.5).

The decision dates of a dataset are cut into `n_groups` contiguous groups. Every choice of
`n_test` groups is one split: those groups are the test set and the rest, after purging and an
embargo, the training set. With the blueprint's 10 groups and 2 test groups that is C(10, 2) = 45
splits, and each group is a test group in C(9, 1) = 9 of them, so the out-of-sample predictions
can be put together into 9 complete backtest paths.

Purge and embargo, per test group (sessions are positions in the panel's session index):

- a test group spans from its first decision date to the latest label end `t1` among its rows;
- a training row is **purged** if its own label span, from its date to max(t1, date + `purge`),
  overlaps that test span: its label would share returns with a test label;
- a training row is **embargoed** if its date falls in the `embargo` sessions after the test span
  ends: serial correlation in the features would otherwise leak the test period's information
  into training.

The blueprint planned to wrap skfolio's `CombinatorialPurgedCV`. shortcut: written here in
numpy instead (about 100 lines), so the harness adds no dependency and purges on each row's
own `t1` rather than a fixed width. `walk_forward` gives the expanding-window splits of the
reference backtest (monthly retrains; a row trains only once its label has ended).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from math import comb
from typing import Callable

import numpy as np
import pandas as pd

N_GROUPS, N_TEST, PURGE, EMBARGO = 10, 2, 20, 10


@dataclass(frozen=True)
class Split:
    train: np.ndarray            # row positions
    test: np.ndarray
    test_groups: tuple[int, ...]


def _positions(dates, t1, sessions) -> tuple[np.ndarray, np.ndarray]:
    sessions = pd.DatetimeIndex(sessions)
    d = sessions.get_indexer(pd.DatetimeIndex(dates))
    e = sessions.get_indexer(pd.DatetimeIndex(t1))
    if (d < 0).any() or (e < 0).any():
        raise ValueError("every date and t1 must be a session of the panel")
    if (e < d).any():
        raise ValueError("a label ends before its decision date")
    return d, e


@dataclass(frozen=True)
class CPCV:
    n_groups: int = N_GROUPS
    n_test: int = N_TEST
    purge: int = PURGE
    embargo: int = EMBARGO

    def __post_init__(self):
        if not 1 <= self.n_test < self.n_groups:
            raise ValueError("need 1 <= n_test < n_groups")

    @property
    def n_splits(self) -> int:
        return comb(self.n_groups, self.n_test)

    @property
    def n_paths(self) -> int:
        return comb(self.n_groups - 1, self.n_test - 1)

    def groups(self, dates) -> np.ndarray:
        """Group number of each row: the sorted unique dates cut into `n_groups` contiguous blocks."""
        dates = pd.DatetimeIndex(dates)
        uniq = np.sort(dates.unique())
        if len(uniq) < self.n_groups:
            raise ValueError(f"{len(uniq)} decision dates cannot make {self.n_groups} groups")
        gid = np.empty(len(uniq), dtype=int)
        for g, block in enumerate(np.array_split(np.arange(len(uniq)), self.n_groups)):
            gid[block] = g
        return gid[np.searchsorted(uniq, dates.values)]

    def splits(self, dates, t1, sessions) -> list[Split]:
        d, e = _positions(dates, t1, sessions)
        g = self.groups(dates)
        end = np.maximum(e, d + self.purge)
        rows = np.arange(len(d))
        out = []
        for test_groups in combinations(range(self.n_groups), self.n_test):
            test = np.isin(g, test_groups)
            drop = test.copy()
            for k in test_groups:
                inside = g == k
                lo, hi = d[inside].min(), e[inside].max()
                drop |= (end >= lo) & (d <= hi)                       # purge: spans overlap
                drop |= (d > hi) & (d <= hi + self.embargo)          # embargo after the test span
            out.append(Split(rows[~drop], rows[test], test_groups))
        return out

    def path_map(self) -> list[dict[int, int]]:
        """For each path, group → the split whose test predictions fill that group."""
        seen: dict[int, list[int]] = {k: [] for k in range(self.n_groups)}
        for i, tg in enumerate(combinations(range(self.n_groups), self.n_test)):
            for k in tg:
                seen[k].append(i)
        return [{k: seen[k][p] for k in range(self.n_groups)} for p in range(self.n_paths)]


@dataclass
class Result:
    splits: list[Split]
    preds: list[pd.Series]          # one per split, indexed by row position of the test rows
    paths: pd.DataFrame             # row position × path: every row has one prediction per path

    def path(self, p: int) -> pd.Series:
        return self.paths[p]


def run(n_rows: int, dates, t1, sessions, fit_predict: Callable[[np.ndarray, np.ndarray], np.ndarray],
        cv: CPCV | None = None, splits: list[Split] | None = None) -> Result:
    """Fit on each split's training rows, predict its test rows, and assemble the paths.

    `fit_predict(train_positions, test_positions)` returns one score per test row."""
    cv = cv or CPCV()
    splits = splits if splits is not None else cv.splits(dates, t1, sessions)
    preds = []
    for s in splits:
        p = np.asarray(fit_predict(s.train, s.test), dtype=float)
        if p.shape != (len(s.test),):
            raise ValueError(f"fit_predict returned shape {p.shape}, expected {(len(s.test),)}")
        preds.append(pd.Series(p, index=s.test))
    g = cv.groups(dates)
    paths = np.full((n_rows, cv.n_paths), np.nan)
    for p, mapping in enumerate(cv.path_map()):
        for k, i in mapping.items():
            rows = np.flatnonzero(g == k)
            paths[rows, p] = preds[i].reindex(rows).to_numpy()
    return Result(splits, preds, pd.DataFrame(paths))


def kfold(cv_groups: int, dates, t1, sessions, *, purge: int = PURGE, embargo: int = EMBARGO) -> list[Split]:
    """Purged k-fold (one test group per split), for inner model selection."""
    return CPCV(cv_groups, 1, purge, embargo).splits(dates, t1, sessions)


def walk_forward(dates, t1, sessions, *, every: str = "M", min_train_dates: int = 52) -> list[Split]:
    """Expanding-window splits: retrain at the first decision date of each period (`every`, a pandas
    period alias), training on every earlier row whose label ended before that date."""
    d, e = _positions(dates, t1, sessions)
    dates = pd.DatetimeIndex(dates)
    uniq = np.sort(dates.unique())
    period = pd.DatetimeIndex(uniq).to_period(every)
    starts = [uniq[i] for i in range(len(uniq)) if i == 0 or period[i] != period[i - 1]]
    sess = pd.DatetimeIndex(sessions)
    rows = np.arange(len(d))
    out = []
    for i, c in enumerate(starts):
        nxt = starts[i + 1] if i + 1 < len(starts) else None
        test = (dates >= c) if nxt is None else (dates >= c) & (dates < nxt)
        cpos = sess.get_indexer([c])[0]
        train = e < cpos
        if pd.DatetimeIndex(dates[train]).nunique() < min_train_dates:
            continue
        out.append(Split(rows[train], rows[np.asarray(test)], (i,)))
    return out
