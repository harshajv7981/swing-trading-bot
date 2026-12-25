"""One week's portfolio (blueprint Eq. 7 as changed in the P5 prereg), solved with cvxpy and CLARABEL:

    maximise  αᵀw − Σ costs of the trades − Σ impact·|trade|^1.5 − Σ τ·sold
    subject to  w ≥ 0, Σw ≤ E, w ≤ each stock's limit, each sector ≤ 25%, forecast volatility ≤ 16%·E

then `tidy`: small weights dropped, the rest scaled back up while the limits have room.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cvxpy as cp
import numpy as np

from .risk import Risk

SECTOR, VOL = 0.25, 0.16
SMALLEST, NO_TRADE = 0.015, 1e-4
# trades in percent of NAV and a large objective: with plain fractions the solver stops at "inaccurate"
SCALE, PCT, TOL = 1e6, 100.0, 1e-7


@dataclass
class Problem:
    """One entry per stock. Weights are fractions of NAV."""
    alpha: np.ndarray
    held: np.ndarray            # weights now
    limit: np.ndarray           # largest weight allowed
    fixed: np.ndarray           # bool: cannot trade, keeps `held`
    sector: np.ndarray          # integer code
    buy: np.ndarray             # cost of buying, per unit of weight
    sell: np.ndarray            # cost of selling, with the tax that waiting would save
    impact: np.ndarray          # × |trade|^1.5
    risk: Risk
    exposure: float
    # the portfolio's own limits, raised only as far as the fixed holdings need
    budget: float = field(init=False)
    vol_cap: float = field(init=False)
    sector_cap: np.ndarray = field(init=False)

    def __post_init__(self):
        stuck = np.where(self.fixed, self.held, 0.0)
        self.limit = np.where(self.fixed, self.held, self.limit)
        self.budget = max(self.exposure, stuck.sum())
        self.vol_cap = max(VOL * self.exposure, self.risk.vol(stuck) * (1 + 1e-6))
        self.sector_cap = np.maximum(SECTOR, self.by_sector(stuck))

    def by_sector(self, w: np.ndarray) -> np.ndarray:
        return np.bincount(self.sector, weights=w, minlength=self.sector.max() + 1)

    def objective(self, w: np.ndarray) -> float:
        t = w - self.held
        return float(self.alpha @ w - self.buy @ t.clip(0) - self.sell @ (-t).clip(0) - self.impact @ np.abs(t) ** 1.5)

    def broken(self, w: np.ndarray, tol: float = 1e-6) -> list[str]:
        """The limits w breaks."""
        checks = {"negative": (w < -tol).any(), "stock": (w > self.limit + tol).any(),
                  "fixed": (np.abs(w - self.held)[self.fixed] > tol).any(), "budget": w.sum() > self.budget + tol,
                  "sector": (self.by_sector(w) > self.sector_cap + tol).any(), "vol": self.risk.vol(w) > self.vol_cap + tol}
        return [k for k, bad in checks.items() if bad]


def solve(p: Problem) -> tuple[np.ndarray, dict]:
    """(weights, dual values of the limits in the objective's own units)."""
    i = np.flatnonzero(~p.fixed)
    if not len(i):
        return p.held.copy(), {}
    b, s = cp.Variable(len(i), nonneg=True), cp.Variable(len(i), nonneg=True)
    w = PCT * p.held[i] + b - s
    stuck = PCT * np.where(p.fixed, p.held, 0.0)
    spread = np.sqrt(p.risk.specific)
    risk = cp.hstack([p.risk.root[i].T @ w + p.risk.root.T @ stuck, cp.multiply(spread[i], w),
                      [np.linalg.norm(spread * stuck)]])
    codes = np.unique(p.sector[i])
    member = (p.sector[i][None, :] == codes[:, None]).astype(float)
    limits = {"floor": w >= 0, "stock": w <= PCT * p.limit[i], "budget": cp.sum(w) <= PCT * p.budget - stuck.sum(),
              "sector": member @ w <= (PCT * p.sector_cap - p.by_sector(stuck))[codes],
              "vol": cp.norm(risk, 2) <= PCT * p.vol_cap}
    gain = (p.alpha[i] @ w - p.buy[i] @ b - p.sell[i] @ s
            - p.impact[i] / PCT ** 0.5 @ (cp.power(b, 1.5) + cp.power(s, 1.5)))
    prob = cp.Problem(cp.Maximize(SCALE / PCT * gain), list(limits.values()))
    prob.solve(solver=cp.CLARABEL, tol_gap_abs=TOL, tol_gap_rel=TOL, tol_feas=TOL)
    if prob.status not in ("optimal", "optimal_inaccurate"):
        raise RuntimeError(f"the optimiser ended with status {prob.status}")
    out = p.held.copy()
    out[i] = np.clip(w.value / PCT, 0.0, p.limit[i])
    return out, {k: np.asarray(c.dual_value) * PCT / SCALE for k, c in limits.items()} | {"status": prob.status}


def tidy(p: Problem, w: np.ndarray) -> np.ndarray:
    """Drop weights under 1.5%, scale the rest back up to the same total within the limits, and leave
    a stock alone when its trade would be under 0.01% of NAV."""
    total = w.sum()
    free = (w >= SMALLEST) & ~p.fixed
    low = np.where(free | p.fixed, w, 0.0)
    v = low.copy()
    for _ in range(100):
        gap = total - v.sum()
        room = p.sector_cap - p.by_sector(v)
        open_ = free & (v < p.limit - 1e-12) & (room > 1e-12)[p.sector]
        if gap < 1e-9 or not open_.any():
            break
        add = np.where(open_, np.minimum(v * gap / v[open_].sum(), p.limit - v), 0.0)
        need = p.by_sector(add)
        v = v + add * np.minimum(1.0, room.clip(0) / np.where(need > 0, need, 1.0))[p.sector]
    if p.risk.vol(v) > p.vol_cap:                      # go only as far from `low` as the risk limit lets
        if p.risk.vol(low) > p.vol_cap:                # dropping a hedge can raise risk: scale down instead
            low, v = np.where(p.fixed, p.held, 0.0), low
        a, z = 0.0, 1.0
        for _ in range(50):
            mid = (a + z) / 2
            a, z = (mid, z) if p.risk.vol(low + mid * (v - low)) <= p.vol_cap else (a, mid)
        v = low + a * (v - low)
    same = (np.abs(v - p.held) < NO_TRADE) & (p.held <= p.limit)
    for keep in (same, same & (v > p.held)):           # all of them, or if that breaks a limit only the skipped buys
        out = np.where(keep, p.held, v)
        if not p.broken(out):
            return out
    return v
