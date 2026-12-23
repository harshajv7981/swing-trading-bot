"""The feature registry (blueprint section 4.3, M5).

Every feature is registered once with its theme and the number of past sessions it reads
(`lookback`). A feature is a pure function of an `Inputs` built as of date t; it returns a
date × sid frame of raw values, or for a context feature one value per date.

    @feature("mom_126", "momentum", lookback=126)
    def mom_126(inp): ...

- `compute(inp, names)` runs the features whose data the inputs hold. A cross-sectional feature is
  NaN on any session the security has no row.
- `rank_cs(raw, mask)` ranks each date to [0, 1] inside `mask` (the model's input).
- `winsorise(raw)` clips each date at its 1st and 99th percentile (the ridge model's input).
- `version()` hashes every feature's name, theme, lookback and source code: the `feature_version`
  written beside any stored feature table, so a changed feature is never mixed with an old one.

`lookback` must cover everything the feature reads before t, including any rolling window
nested inside another (the as-of invariance test builds inputs from `MAX_LOOKBACK` sessions
before t only, and fails if a feature needed more).
"""

from __future__ import annotations

import hashlib
import inspect
from dataclasses import dataclass
from typing import Callable, Iterator

import numpy as np
import pandas as pd

THEMES = ("momentum", "reversal", "risk", "liquidity", "context", "events", "fundamentals")


@dataclass(frozen=True)
class Feature:
    name: str
    theme: str
    lookback: int
    fn: Callable
    needs: tuple[str, ...] = ()
    kind: str = "cs"            # "cs": one value per security; "context": one value per date
    doc: str = ""


REGISTRY: dict[str, Feature] = {}


def feature(name: str, theme: str, lookback: int, *, needs: tuple[str, ...] = (), kind: str = "cs"):
    if theme not in THEMES:
        raise ValueError(f"unknown theme {theme!r}")
    if kind not in ("cs", "context"):
        raise ValueError(f"kind must be cs or context, not {kind!r}")

    def register(fn):
        if name in REGISTRY:
            raise ValueError(f"feature {name!r} registered twice")
        doc = inspect.getdoc(fn) or ""
        REGISTRY[name] = Feature(name, theme, lookback, fn, tuple(needs), kind, doc.split("\n")[0])
        return fn
    return register


def _load() -> None:
    from . import context, events, fundamentals, liquidity, momentum, reversal, risk  # noqa: F401  (registers on import)


def all_features() -> list[Feature]:
    _load()
    return list(REGISTRY.values())


def max_lookback() -> int:
    return max(f.lookback for f in all_features())


def usable(inp, names=None) -> list[Feature]:
    _load()
    feats = list(REGISTRY.values()) if names is None else [REGISTRY[n] for n in names]
    return [f for f in feats if all(inp.has(n) for n in f.needs)]


def skipped(inp) -> list[tuple[str, tuple[str, ...]]]:
    """(name, missing inputs) for every registered feature the inputs cannot feed."""
    return [(f.name, tuple(n for n in f.needs if not inp.has(n))) for f in all_features()
            if not all(inp.has(n) for n in f.needs)]


def run(f: Feature, inp) -> pd.DataFrame:
    out = f.fn(inp)
    if f.kind == "context":
        out = pd.DataFrame(np.repeat(out.reindex(inp.dates).to_numpy()[:, None], len(inp.sids), axis=1),
                           index=inp.dates, columns=inp.sids)
    out = out.reindex(index=inp.dates, columns=inp.sids).astype(float)
    return out.where(inp.close.notna()).replace([np.inf, -np.inf], np.nan)


def iter_compute(inp, names=None) -> Iterator[tuple[Feature, pd.DataFrame]]:
    """One feature at a time, so a long history need not hold every frame at once."""
    for f in usable(inp, names):
        yield f, run(f, inp)


def compute(inp, names=None) -> dict[str, pd.DataFrame]:
    return {f.name: w for f, w in iter_compute(inp, names)}


def rank_cs(raw: pd.DataFrame, mask: pd.DataFrame | None = None) -> pd.DataFrame:
    """Each date ranked to [0, 1] (lowest 0, highest 1, ties averaged; 0.5 if one name)."""
    x = raw.where(mask.reindex_like(raw).fillna(False).astype(bool)) if mask is not None else raw
    rank = x.rank(axis=1, method="average")
    n = x.notna().sum(axis=1)
    out = rank.sub(1).div((n - 1).where(n > 1), axis=0)
    return out.where(~(x.notna() & n.eq(1).to_numpy()[:, None]), 0.5)


def winsorise(raw: pd.DataFrame, lo: float = 0.01, hi: float = 0.99) -> pd.DataFrame:
    q = raw.quantile([lo, hi], axis=1)
    return raw.clip(lower=q.loc[lo], upper=q.loc[hi], axis=0)


def to_long(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """(date, sid, feature…) rows where at least one feature has a value."""
    out = pd.concat(frames, axis=1).stack(level=1)
    return out.dropna(how="all").reset_index()


def version() -> str:
    h = hashlib.sha256()
    for f in sorted(all_features(), key=lambda f: f.name):
        h.update(f"{f.name}|{f.theme}|{f.lookback}|{f.kind}|{f.needs}|".encode())
        h.update(inspect.getsource(f.fn).encode())
    return h.hexdigest()[:16]
