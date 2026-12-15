"""Stage 2, the meta-labeler (blueprint section 3.3, equation 6; Joubert 2022; Meyer, Barziy and
Joubert 2023).

On each decision date the top `top` (40) names by the Stage 1 score are the candidates. A binary
classifier predicts the triple-barrier outcome z (win after costs) from

    x_i ⊕ s_i ⊕ rank stability ⊕ context

(`Dataset.X` holds the ranked features and the context; rank stability is |s_t − s_prev week|),
its output is calibrated by isotonic regression, and the probability becomes a bet size:

    z = (p − 0.5) / √(p(1 − p)),   m_i = max(0, 2Φ(z) − 1)                  (AFML, long-only)
    α_i = κ · (s_i − 0.5) · m_i · σ̂_i,60

**No in-sample Stage 1 scores.** Stage 2 learns from Stage 1's scores, so on the training rows
those scores must be out of sample too: `oof_scores` refits Stage 1 in a purged k-fold inside the
training rows (nested CV). The isotonic map is fitted on the classifier's own out-of-fold
probabilities, then the classifier is refitted on all candidates.

Learners: `lgbm` (the blueprint's LightGBM binary classifier; needs lightgbm) or `logit` (an L2
logistic regression in numpy, used by the tests and as a fallback). The classifier's settings are
part of the registry config, so a change is a new trial.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Callable

import numpy as np
import pandas as pd

from ..validate import cpcv
from .ranker import lightgbm

TOP = 40
INNER_FOLDS = 3
LGBM_PARAMS = {
    "objective": "binary", "learning_rate": 0.02, "num_leaves": 15, "min_data_in_leaf": 200,
    "feature_fraction": 0.7, "bagging_fraction": 0.7, "bagging_freq": 1, "lambda_l2": 10.0,
    "deterministic": True, "force_row_wise": True, "num_threads": 4, "verbose": -1, "seed": 0,
}
LGBM_ROUNDS = 300
_PHI = np.vectorize(NormalDist().cdf, otypes=[float])


def candidates(meta: pd.DataFrame, s, top: int = TOP) -> np.ndarray:
    """True for the `top` highest Stage 1 scores on each date."""
    r = pd.Series(np.asarray(s, float), index=meta.index).groupby(meta["date"].to_numpy()).rank(
        ascending=False, method="first")
    return (r <= top).to_numpy()


def stability(meta: pd.DataFrame, s) -> np.ndarray:
    """|s_t − s at the security's previous decision date in `meta`| (0 when it had none)."""
    df = pd.DataFrame({"date": meta["date"].to_numpy(), "sid": meta["sid"].to_numpy(), "s": np.asarray(s, float)})
    order = df.sort_values(["sid", "date"], kind="stable").index
    d = df.loc[order].groupby("sid")["s"].diff().abs()
    return d.reindex(df.index).fillna(0.0).to_numpy()


def features(ds, s, stab) -> np.ndarray:
    return np.column_stack([ds.X.to_numpy(float), np.asarray(s, float), np.asarray(stab, float)])


def bet_size(p) -> np.ndarray:
    p = np.clip(np.asarray(p, float), 1e-9, 1 - 1e-9)
    z = (p - 0.5) / np.sqrt(p * (1 - p))
    return np.maximum(0.0, 2 * _PHI(z) - 1)


def alpha(s, m, sigma, kappa: float = 1.0) -> np.ndarray:
    return kappa * (np.asarray(s, float) - 0.5) * np.asarray(m, float) * np.asarray(sigma, float)


def kappa(raw_alpha, realised) -> float:
    """Scale so the mean predicted α matches the mean realised excess return (dev period)."""
    a, r = np.asarray(raw_alpha, float), np.asarray(realised, float)
    ok = np.isfinite(a) & np.isfinite(r)
    den = a[ok].mean() if ok.any() else 0.0
    return float(r[ok].mean() / den) if den else float("nan")


class Isotonic:
    """Weighted pool-adjacent-violators: a non-decreasing step map, interpolated between steps."""

    def fit(self, x, y, w=None) -> "Isotonic":
        x, y = np.asarray(x, float), np.asarray(y, float)
        w = np.ones_like(y) if w is None else np.asarray(w, float)
        o = np.argsort(x, kind="stable")
        x, y, w = x[o], y[o], w[o]
        vals, wts, lo, hi = [], [], [], []
        for xi, yi, wi in zip(x, y, w):
            vals.append(yi), wts.append(wi), lo.append(xi), hi.append(xi)
            while len(vals) > 1 and vals[-2] > vals[-1]:
                v2, w2, h2 = vals.pop(), wts.pop(), hi.pop()
                lo.pop()
                vals[-1] = (vals[-1] * wts[-1] + v2 * w2) / (wts[-1] + w2)
                wts[-1] += w2
                hi[-1] = h2
        self.x_ = np.ravel(np.column_stack([lo, hi]))
        self.y_ = np.repeat(vals, 2)
        return self

    def predict(self, x) -> np.ndarray:
        return np.interp(np.asarray(x, float), self.x_, self.y_)


@dataclass
class Logit:
    l2: float = 1.0
    iters: int = 50

    def fit(self, X, y, w=None) -> "Logit":
        X, y = np.asarray(X, float), np.asarray(y, float)
        w = np.ones_like(y) if w is None else np.asarray(w, float)
        with np.errstate(all="ignore"):
            mu, sd = np.nanmean(X, axis=0), np.nanstd(X, axis=0)
        self.mu_ = np.nan_to_num(mu)
        self.sd_ = np.where(np.isfinite(sd) & (sd > 0), sd, 1.0)
        Z = self._design(X)
        b = np.zeros(Z.shape[1])
        pen = self.l2 * np.r_[0.0, np.ones(Z.shape[1] - 1)]
        for _ in range(self.iters):
            p = 1 / (1 + np.exp(-Z @ b))
            g = Z.T @ (w * (p - y)) + pen * b
            H = (Z * (w * p * (1 - p))[:, None]).T @ Z + np.diag(pen + 1e-9)
            step = np.linalg.solve(H, g)
            b -= step
            if np.abs(step).max() < 1e-8:
                break
        self.coef_ = b
        return self

    def _design(self, X) -> np.ndarray:
        """Standardised columns with a missing value at the training mean (0), plus an intercept."""
        Z = np.nan_to_num((np.asarray(X, float) - self.mu_) / self.sd_, nan=0.0)
        return np.column_stack([np.ones(len(Z)), Z])

    def predict(self, X) -> np.ndarray:
        return 1 / (1 + np.exp(-self._design(X) @ self.coef_))


@dataclass
class LGBMBinary:
    params: dict = field(default_factory=lambda: dict(LGBM_PARAMS))
    rounds: int = LGBM_ROUNDS

    def fit(self, X, y, w=None) -> "LGBMBinary":
        lgb = lightgbm()
        self.model_ = lgb.train(self.params, lgb.Dataset(np.asarray(X, float), label=np.asarray(y), weight=w),
                                num_boost_round=self.rounds)
        return self

    def predict(self, X) -> np.ndarray:
        return self.model_.predict(np.asarray(X, float))


def learner(name: str, opts: dict | None = None):
    opts = opts or {}
    if name == "logit":
        return Logit(**opts)
    if name == "lgbm":
        return LGBMBinary(**opts)
    raise ValueError(f"unknown Stage 2 learner {name!r}")


def oof_scores(ds, stage1_factory: Callable, folds: int = INNER_FOLDS) -> np.ndarray:
    """Out-of-fold Stage 1 scores for every row of `ds`, by purged k-fold inside it."""
    out = np.full(len(ds), np.nan)
    for s in cpcv.kfold(folds, ds.meta["date"], ds.meta["t1"], ds.sessions):
        if not len(s.train):
            continue
        out[s.test] = stage1_factory().fit(ds.take(s.train)).predict(ds.take(s.test))
    return out


@dataclass
class Meta:
    top: int = TOP
    learner: str = "lgbm"
    learner_opts: dict = field(default_factory=dict)
    inner_folds: int = INNER_FOLDS

    def fit(self, ds, s) -> "Meta":
        """`ds` holds the training rows with z; `s` their out-of-sample Stage 1 scores."""
        if "z" not in ds.meta:
            raise ValueError("Stage 2 needs the triple-barrier label z in the dataset")
        s = np.asarray(s, float)
        stab = stability(ds.meta, s)
        c = candidates(ds.meta, s, self.top) & ds.meta["z"].notna().to_numpy()
        sub = ds.take(np.flatnonzero(c))
        F, y, w = features(sub, s[c], stab[c]), sub.meta["z"].to_numpy(float), sub.meta["weight"].to_numpy(float)
        raw = np.full(len(y), np.nan)
        for sp in cpcv.kfold(self.inner_folds, sub.meta["date"], sub.meta["t1"], sub.sessions):
            if not len(sp.train):
                continue
            raw[sp.test] = learner(self.learner, self.learner_opts).fit(F[sp.train], y[sp.train], w[sp.train]).predict(F[sp.test])
        ok = np.isfinite(raw)
        self.iso_ = Isotonic().fit(raw[ok], y[ok], w[ok])
        self.clf_ = learner(self.learner, self.learner_opts).fit(F, y, w)
        self.base_rate_ = float(np.average(y, weights=w))
        return self

    def proba(self, ds, s) -> np.ndarray:
        """Calibrated P(win) for the candidates of each date; NaN for the other rows."""
        s = np.asarray(s, float)
        c = candidates(ds.meta, s, self.top)
        out = np.full(len(ds), np.nan)
        if c.any():
            sub = ds.take(np.flatnonzero(c))
            out[c] = self.iso_.predict(self.clf_.predict(features(sub, s[c], stability(ds.meta, s)[c])))
        return out

    def size(self, ds, s) -> np.ndarray:
        """Bet size m (0 for non-candidates)."""
        p = self.proba(ds, s)
        return np.where(np.isfinite(p), bet_size(np.nan_to_num(p, nan=0.5)), 0.0)
