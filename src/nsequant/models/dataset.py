"""The training table both stages read: one row per (decision date, security).

Decision dates are the last session of each week (blueprint section 3.3: weekly decisions). On
each, the rows are the securities in the eligible universe that have a Stage 1 label.

- `meta`: date, sid, t1 (the label's last session, for purging), y and relevance (Stage 1 label),
  e (the neutralised forward return), sigma (σ̂_60), weight (average uniqueness of the weekly
  labels, AFML ch. 4), and, when triple-barrier labels are passed, z (the Stage 2 label).
- `X`: the tree input. Cross-sectional features ranked to [0, 1] across the eligible names that
  date (missing → 0.5, the middle), plus context features as raw values (one per date), which a
  tree can use for interactions.
- `Xz`: the ridge input. Cross-sectional features winsorised at 1/99% and z-scored across the
  eligible names that date (missing → 0). Context features are left out: a value shared by every
  name on a date cannot change a ranking within that date in a linear model.

Rows keep their position (0 … n−1) as their index, which is what the CPCV splits refer to.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..features import registry
from ..features.ic import week_ends
from ..labels import forward, weights


@dataclass
class Dataset:
    meta: pd.DataFrame
    X: pd.DataFrame
    Xz: pd.DataFrame
    sessions: pd.DatetimeIndex
    cs: list[str] = field(default_factory=list)
    context: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.meta)

    def take(self, pos) -> "Dataset":
        pos = np.asarray(pos)
        return Dataset(self.meta.iloc[pos], self.X.iloc[pos], self.Xz.iloc[pos], self.sessions, self.cs, self.context)

    def with_labels(self, y) -> "Dataset":
        """A copy with y replaced (and relevance recomputed per date): the permuted-label test."""
        meta = self.meta.copy()
        meta["y"] = np.asarray(y, float)
        meta["relevance"] = grades_long(meta)
        return Dataset(meta, self.X, self.Xz, self.sessions, self.cs, self.context)

    @property
    def dates(self) -> pd.DatetimeIndex:
        return pd.DatetimeIndex(self.meta["date"])


def grades_long(meta: pd.DataFrame, k: int = forward.GRADES) -> np.ndarray:
    """Quantile bucket 0 … k−1 of y within each date (as `forward.grades`, on a long table)."""
    g = meta.groupby("date")["y"]
    rank = g.rank(method="first")
    n = g.transform("count")
    return np.floor(k * (rank - 1) / n).clip(upper=k - 1).fillna(0).astype(int).to_numpy()


def zscore_cs(raw: pd.DataFrame, mask: pd.DataFrame | None) -> pd.DataFrame:
    x = raw.where(mask) if mask is not None else raw
    x = registry.winsorise(x)
    sd = x.std(axis=1)
    return x.sub(x.mean(axis=1), axis=0).div(sd.where(sd > 0), axis=0)


def build(inp, mask: pd.DataFrame | None = None, *, start=None, end=None, names=None,
          triple_barrier: pd.DataFrame | None = None, dates: pd.DatetimeIndex | None = None) -> Dataset:
    """The weekly dataset from `Inputs` (features.inputs) and the eligibility mask.

    `start`/`end` bound the decision dates; the panel in `inp` must run 21 sessions past `end` for
    the last weeks to have labels (as in features.ic, cut the panel itself at the period's end so no
    label reads past it)."""
    if mask is not None:
        mask = mask.reindex(index=inp.dates, columns=inp.sids).fillna(False).astype(bool)
    lab = forward.stage1(inp, mask)
    if dates is None:
        dates = week_ends(inp.dates)
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]
    if end is not None:
        dates = dates[dates <= pd.Timestamp(end)]
    lab = lab[lab["date"].isin(dates)].sort_values(["date", "sid"], ignore_index=True)
    if not len(lab):
        raise ValueError("no labelled rows on the decision dates")

    cs, ctx, rk, zs = [], [], {}, {}
    for f, raw in registry.iter_compute(inp, names):
        sub = raw.reindex(dates)
        if f.kind == "context":
            ctx.append(f.name)
            rk[f.name] = sub
        else:
            cs.append(f.name)
            m = None if mask is None else mask.reindex(dates)
            rk[f.name] = registry.rank_cs(sub, m)
            zs[f.name] = zscore_cs(sub, m)
    key = pd.MultiIndex.from_arrays([lab["date"], lab["sid"]])

    def pick(frames: dict[str, pd.DataFrame], names: list[str]) -> pd.DataFrame:
        cols = {n: frames[n].stack().reindex(key).to_numpy() for n in names}
        return pd.DataFrame(cols, index=lab.index, columns=names)

    X = pick(rk, cs + ctx)
    X[cs] = X[cs].fillna(0.5)
    Xz = pick(zs, cs).fillna(0.0)
    meta = lab[["date", "sid", "t1", "y", "relevance", "e", "sigma"]].copy()
    meta["weight"] = weights.uniqueness(meta, inp.dates).to_numpy()
    if triple_barrier is not None:
        tb = triple_barrier.set_index(["date", "sid"])["z"]
        meta["z"] = tb.reindex(key).to_numpy()
    return Dataset(meta, X, Xz, inp.dates, cs, ctx)
