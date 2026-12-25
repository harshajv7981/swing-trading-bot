"""The statistics a candidate is judged by (blueprint section 4.5, step 2).

- `ic_by_date`, `ic_summary`: weekly Spearman rank IC and its mean, IC-IR and Newey–West t.
- `sharpe`, `psr`, `dsr`: the Sharpe ratio, the probabilistic Sharpe ratio (Bailey and López de
  Prado 2012) and the deflated Sharpe ratio (2014), which raises the bar for the number of trials
  N and the variance of their Sharpe ratios. Sharpe ratios here are per period (not annualised),
  as the formulas need.
- `pbo`: the probability of backtest overfitting by combinatorially symmetric CV (Bailey, Borwein,
  López de Prado and Zhu 2017) over a T × N matrix of the returns of N configurations.
- `stationary_bootstrap`, `spa`, `stepm`: Politis–Romano resampling, Hansen's (2005) test for
  superior predictive ability and Romano–Wolf (2005) StepM, all on a T × K matrix of
  performance differentials against the benchmark.

shortcut: the blueprint planned `arch.bootstrap.SPA` and `StepM`. They are written here in numpy
(the consistent SPA p-value and the studentised StepM) so the harness adds no dependency; a test
checks them on planted data.
"""

from __future__ import annotations

from itertools import combinations
from statistics import NormalDist

import numpy as np
import pandas as pd


_N = NormalDist()
EULER = 0.5772156649015329


def ic_by_date(dates, pred, y, min_names: int = 20) -> pd.Series:
    """Spearman correlation of `pred` and `y` across rows of each date (dates with fewer than
    `min_names` rows having both are dropped)."""
    df = pd.DataFrame({"date": pd.DatetimeIndex(dates), "p": np.asarray(pred, float), "y": np.asarray(y, float)})
    df = df.dropna()
    g = df.groupby("date")
    df["rp"] = g["p"].rank()
    df["ry"] = g["y"].rank()
    df["rp"] -= df.groupby("date")["rp"].transform("mean")
    df["ry"] -= df.groupby("date")["ry"].transform("mean")
    agg = df.assign(xy=df["rp"] * df["ry"], xx=df["rp"] ** 2, yy=df["ry"] ** 2).groupby("date")[["xy", "xx", "yy"]].sum()
    n = g.size()
    den = np.sqrt(agg["xx"] * agg["yy"])
    ic = agg["xy"] / den.where(den > 0)
    return ic.where(n >= min_names).dropna().rename("ic")


def nw_se(x, lags: int = 4) -> float:
    """Newey–West (Bartlett) standard error of the mean of x (the denominator of `nw_t`)."""
    v = np.asarray(pd.Series(x).dropna(), dtype=float)
    n = len(v)
    if n < 3:
        return float("nan")
    e = v - v.mean()
    s = e @ e / n
    for k in range(1, min(lags, n - 1) + 1):
        s += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    return float(np.sqrt(s / n)) if s > 0 else float("nan")


def nw_ols(y: np.ndarray, x: np.ndarray, lags: int) -> tuple[np.ndarray, np.ndarray]:
    """OLS of y on a constant and the columns of x: (coefficients, Newey–West t values), constant first."""
    x = np.column_stack([np.ones(len(y)), x])
    inv = np.linalg.inv(x.T @ x)
    b = inv @ x.T @ y
    u = x * (y - x @ b)[:, None]
    s = u.T @ u
    for k in range(1, lags + 1):
        g = u[k:].T @ u[:-k]
        s += (1 - k / (lags + 1)) * (g + g.T)
    return b, b / np.sqrt(np.diag(inv @ s @ inv))


def ic_summary(ic: pd.Series, lags: int = 4) -> dict:
    ic = ic.dropna()
    sd = ic.std()
    se = nw_se(ic, lags)
    return {"dates": int(len(ic)), "mean_ic": float(ic.mean()) if len(ic) else float("nan"),
            "ic_ir": float(ic.mean() / sd) if sd > 0 else float("nan"),
            "t_nw": float(ic.mean() / se) if se > 0 else float("nan"), "se_nw": se,
            "share_positive": float((ic > 0).mean()) if len(ic) else float("nan")}


def sharpe(r, periods: int = 1) -> float:
    """Mean over st. dev. of `r`, times √periods (periods=1: the per-period ratio)."""
    r = np.asarray(pd.Series(r).dropna(), float)
    sd = r.std(ddof=1) if len(r) > 1 else 0.0
    return float(r.mean() / sd * np.sqrt(periods)) if sd > 0 else float("nan")


def _moments(r: np.ndarray) -> tuple[float, float]:
    z = (r - r.mean()) / r.std(ddof=0)
    return float((z ** 3).mean()), float((z ** 4).mean())     # skew, (non-excess) kurtosis


def psr(r, sr_star: float = 0.0) -> float:
    """P(true per-period Sharpe > sr_star) given the sample's length, skew and kurtosis."""
    r = np.asarray(pd.Series(r).dropna(), float)
    if len(r) < 3 or r.std() == 0:
        return float("nan")
    sr = sharpe(r)
    g3, g4 = _moments(r)
    den = 1 - g3 * sr + (g4 - 1) / 4 * sr ** 2
    if den <= 0:
        return float("nan")
    return float(_N.cdf((sr - sr_star) * np.sqrt(len(r) - 1) / np.sqrt(den)))


def expected_max_sr(n_trials: int, var_sr: float) -> float:
    """Expected maximum of n_trials per-period Sharpe ratios with variance var_sr under the null."""
    if n_trials < 2 or not var_sr > 0:
        return 0.0
    return float(np.sqrt(var_sr) * ((1 - EULER) * _N.inv_cdf(1 - 1 / n_trials)
                                    + EULER * _N.inv_cdf(1 - 1 / (n_trials * np.e))))


def dsr(r, n_trials: int, var_sr: float) -> float:
    """The deflated Sharpe ratio: PSR against the expected best Sharpe of n_trials null trials."""
    return psr(r, expected_max_sr(n_trials, var_sr))


def pbo(returns: pd.DataFrame, n_blocks: int = 16, periods: int = 1) -> dict:
    """PBO by CSCV. `returns`: T × N (rows in time order, one column per configuration).

    Rows are cut into `n_blocks` contiguous blocks; for every half of the blocks taken as in-sample,
    the configuration with the best in-sample Sharpe is ranked out of sample. PBO is the share of
    combinations where it lands at or below the median (logit ≤ 0)."""
    m = np.asarray(returns, float)
    if m.shape[1] < 2:
        raise ValueError("PBO needs at least two configurations")
    if n_blocks % 2:
        raise ValueError("n_blocks must be even")
    blocks = np.array_split(np.arange(len(m)), n_blocks)
    logits = []
    for ins in combinations(range(n_blocks), n_blocks // 2):
        i_rows = np.concatenate([blocks[b] for b in ins])
        o_rows = np.concatenate([blocks[b] for b in range(n_blocks) if b not in ins])
        sr_in = _sr_cols(m[i_rows], periods)
        sr_out = _sr_cols(m[o_rows], periods)
        best = int(np.nanargmax(sr_in))
        rank = (np.sum(sr_out < sr_out[best]) + 0.5 * (np.sum(sr_out == sr_out[best]) - 1) + 1)
        w = rank / (m.shape[1] + 1)
        logits.append(np.log(w / (1 - w)))
    logits = np.array(logits)
    return {"pbo": float((logits <= 0).mean()), "logits": logits, "combinations": len(logits)}


def _sr_cols(m: np.ndarray, periods: int) -> np.ndarray:
    sd = m.std(axis=0, ddof=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(sd > 0, m.mean(axis=0) / sd * np.sqrt(periods), np.nan)


def stationary_bootstrap(n: int, block: float, reps: int, seed: int = 0) -> np.ndarray:
    """reps × n row indices: blocks of geometric length (mean `block`) that wrap around."""
    rng = np.random.default_rng(seed)
    idx = np.empty((reps, n), dtype=int)
    idx[:, 0] = rng.integers(0, n, reps)
    new = rng.random((reps, n)) < 1 / block
    starts = rng.integers(0, n, (reps, n))
    for t in range(1, n):
        idx[:, t] = np.where(new[:, t], starts[:, t], (idx[:, t - 1] + 1) % n)
    return idx


def spa(diff, block: float = 20, reps: int = 1000, seed: int = 0) -> dict:
    """Hansen's SPA test. `diff`: T × K performance of each model minus the benchmark (higher is
    better). H0: no model beats the benchmark. Returns the consistent p-value and the statistic."""
    d = np.atleast_2d(np.asarray(diff, float).T).T
    n, k = d.shape
    mean = d.mean(axis=0)
    idx = stationary_bootstrap(n, block, reps, seed)
    boot = d[idx].mean(axis=1)                                    # reps × K
    omega = np.sqrt(n) * boot.std(axis=0, ddof=0)
    omega = np.where(omega > 0, omega, np.inf)
    stat = max(0.0, float(np.max(np.sqrt(n) * mean / omega)))
    thresh = -np.sqrt(2 * np.log(np.log(n))) * omega / np.sqrt(n)   # Hansen's consistent recentring
    mu_c = np.where(mean >= thresh, mean, 0.0)
    sim = np.max(np.sqrt(n) * (boot - mu_c) / omega, axis=1)
    sim = np.maximum(sim, 0.0)
    return {"stat": stat, "p_value": float((sim >= stat).mean()), "models": k, "periods": n}


def stepm(diff, alpha: float = 0.10, block: float = 20, reps: int = 1000, seed: int = 0) -> dict:
    """Romano–Wolf StepM (studentised). Returns the columns that beat the benchmark at level alpha,
    controlling the family-wise error rate."""
    d = np.atleast_2d(np.asarray(diff, float).T).T
    n, k = d.shape
    mean = d.mean(axis=0)
    idx = stationary_bootstrap(n, block, reps, seed)
    boot = d[idx].mean(axis=1)
    se = boot.std(axis=0, ddof=0)
    se = np.where(se > 0, se, np.inf)
    t = mean / se
    centred = (boot - mean) / se
    active = np.ones(k, dtype=bool)
    rejected = np.zeros(k, dtype=bool)
    while active.any():
        crit = np.quantile(centred[:, active].max(axis=1), 1 - alpha)
        new = active & (t > crit)
        if not new.any():
            break
        rejected |= new
        active &= ~new
    return {"rejected": np.flatnonzero(rejected).tolist(), "t": t.tolist()}
