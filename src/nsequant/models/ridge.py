"""The shrunk ridge half of Stage 1 (blueprint equation 4; Kelly, Malamud and Zhou 2024).

    Ridge(alpha chosen by inner purged CV on a log grid 1e0 … 1e5) on winsorised z-features

Fitted by weighted least squares in closed form on `Dataset.Xz` against y, with the uniqueness
weights; the intercept is not penalised (centred out). The penalty is chosen by purged k-fold
inside the training rows (`cpcv.kfold`): the alpha with the best mean weekly rank IC of its
out-of-fold predictions. Only the ranking matters downstream, so the score is the raw prediction.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..validate import cpcv
from ..validate.stats import ic_by_date

GRID = tuple(10.0 ** k for k in range(6))      # 1e0 … 1e5
INNER_FOLDS = 5


def _moments(X: np.ndarray, y: np.ndarray, w: np.ndarray):
    sw = w.sum()
    mx = (w[:, None] * X).sum(axis=0) / sw
    my = float((w * y).sum() / sw)
    Xc = X - mx
    return Xc.T @ (w[:, None] * Xc), Xc.T @ (w * (y - my)), mx, my


def _solve(xtx: np.ndarray, xty: np.ndarray, alpha: float) -> np.ndarray:
    return np.linalg.solve(xtx + alpha * np.eye(len(xtx)), xty)


@dataclass
class Ridge:
    grid: tuple[float, ...] = GRID
    inner_folds: int = INNER_FOLDS
    alpha: float | None = None              # fixed penalty: skip the inner CV
    coef_: np.ndarray = field(default=None, repr=False)
    mean_: np.ndarray = field(default=None, repr=False)
    alpha_: float = float("nan")
    cv_ic_: dict = field(default_factory=dict, repr=False)

    def fit(self, ds) -> "Ridge":
        X, y, w = ds.Xz[ds.cs].to_numpy(float), ds.meta["y"].to_numpy(float), ds.meta["weight"].to_numpy(float)
        if self.alpha is None and len(self.grid) > 1:
            self.alpha_ = self._choose(ds, X, y, w)
        else:
            self.alpha_ = float(self.alpha if self.alpha is not None else self.grid[0])
        xtx, xty, self.mean_, _ = _moments(X, y, w)
        self.coef_ = _solve(xtx, xty, self.alpha_)
        return self

    def _choose(self, ds, X, y, w) -> float:
        splits = cpcv.kfold(self.inner_folds, ds.meta["date"], ds.meta["t1"], ds.sessions)
        preds = {a: np.full(len(y), np.nan) for a in self.grid}
        for s in splits:
            if not len(s.train):         # a fold whose purge removed every training row
                continue
            xtx, xty, mx, _ = _moments(X[s.train], y[s.train], w[s.train])
            for a in self.grid:
                preds[a][s.test] = (X[s.test] - mx) @ _solve(xtx, xty, a)
        dates = ds.meta["date"].to_numpy()
        self.cv_ic_ = {a: float(ic_by_date(dates, p, y, min_names=2).mean()) for a, p in preds.items()}
        best = max(self.cv_ic_.items(), key=lambda kv: (np.nan_to_num(kv[1], nan=-np.inf), kv[0]))
        return float(best[0])

    def predict(self, ds) -> np.ndarray:
        return (ds.Xz[ds.cs].to_numpy(float) - self.mean_) @ self.coef_
