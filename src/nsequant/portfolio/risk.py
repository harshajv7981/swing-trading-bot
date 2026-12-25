"""The statistical risk model (blueprint M7): Σ = B Ω Bᵀ + D on daily returns.

A market factor (the index) plus principal components of what it leaves, standardised by stock;
Ω with Ledoit–Wolf shrinkage; D an exponentially weighted specific variance.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SESSIONS, FACTORS, HALFLIFE = 252, 8, 63
YEAR = 252


@dataclass(frozen=True)
class Risk:
    """Yearly risk: variance of w = |rootᵀw|² + Σ specific·w²."""
    root: np.ndarray          # n × factors, B·chol(Ω)
    specific: np.ndarray      # n

    def vol(self, w: np.ndarray) -> float:
        return float(np.sqrt(((self.root.T @ w) ** 2).sum() + (self.specific * w ** 2).sum()))


def ledoit_wolf(f: np.ndarray) -> np.ndarray:
    """Covariance of the columns of f (mean zero), shrunk towards a multiple of the identity (2004)."""
    t, p = f.shape
    s = f.T @ f / t
    target = np.trace(s) / p * np.eye(p)
    d2 = ((s - target) ** 2).sum()
    b2 = sum(((np.outer(x, x) - s) ** 2).sum() for x in f) / t ** 2
    k = min(b2, d2) / d2 if d2 > 0 else 0.0
    return k * target + (1 - k) * s


def fit(returns: np.ndarray, market: np.ndarray, core: np.ndarray) -> Risk:
    """`returns`: sessions × stocks (a missing one counts as no move); `market`: the index's returns;
    `core`: which stocks the components are estimated on. The others only get loadings on them."""
    r = np.nan_to_num(np.asarray(returns, float))
    r = r - r.mean(axis=0)
    m = np.asarray(market, float) - np.mean(market)
    left = r - np.outer(m, m @ r / (m @ m))
    z = left[:, core]
    sd = z.std(axis=0)
    u = np.linalg.svd(z / np.where(sd > 0, sd, np.inf), full_matrices=False)[0][:, :FACTORS]
    q = np.column_stack([m / np.linalg.norm(m), u])            # orthonormal: `left` has no market in it
    load = r.T @ q
    size = np.linalg.norm(load[core], axis=0)                  # unit loadings, so factors are in return units
    size = np.where(size > 0, size, 1.0)
    omega = ledoit_wolf(q * size)
    decay = 0.5 ** (np.arange(len(r))[::-1] / HALFLIFE)
    specific = decay @ (r - q @ load.T) ** 2 / decay.sum()
    # load/size are the loadings B on factors q·size, whose covariance is omega
    return Risk(load / size @ np.linalg.cholesky(omega) * YEAR ** 0.5, specific * YEAR)
