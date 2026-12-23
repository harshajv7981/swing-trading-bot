"""Stage 1 as configured, and the null composite it must beat (blueprint section 3.3, eq. 4).

    s_i,t = rank_CS( 0.6 · mean_rank(LGBM seeds) + 0.4 · rank(Ridge) )

A Stage 1 config is a dict of components and their weights, for example

    {"lgbm": {"weight": 0.6, "rounds": 600, "seeds": [0, 1, 2, 3, 4]},
     "ridge": {"weight": 0.4, "grid": [1, 10, 100, 1000, 10000, 100000]}}

The config is what the registry hashes: any change to it is a new trial. Each component's
predictions are ranked within each date, the ranks are averaged with the weights, and the result
is ranked again to [0, 1].

The **null composite** (blueprint section 3.3) is the equal-weight mean of the cross-sectional
z-scores of residual momentum 12-1, 52-week-high proximity, industry momentum and gross
profitability (the last two only when the dataset has them). Industry momentum is one value per
sector, so against sector-neutral labels it only adds noise; `PRICE_NULL`, the first two alone, is
the composite the first P4 attempt lost to, and the study makes Stage 1 beat both.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

import numpy as np

from .ranker import LGBMRanker, date_rank
from .ridge import Ridge

BLUEPRINT = {"lgbm": {"weight": 0.6}, "ridge": {"weight": 0.4}}
NULL_FEATURES = ("resmom_12_1", "high_52w", "ind_mom_126", "gross_prof")
PRICE_NULL = NULL_FEATURES[:2]


def make(name: str, opts: dict):
    opts = {k: v for k, v in opts.items() if k != "weight"}
    if name == "lgbm":
        return LGBMRanker(**{k: tuple(v) if k == "seeds" else v for k, v in opts.items()})
    if name == "ridge":
        return Ridge(**{k: tuple(v) if k == "grid" else v for k, v in opts.items()})
    raise ValueError(f"unknown Stage 1 component {name!r}")


@dataclass
class Stage1:
    config: dict = field(default_factory=lambda: copy.deepcopy(BLUEPRINT))
    models_: dict = field(default_factory=dict, repr=False)

    def fit(self, ds) -> "Stage1":
        self.models_ = {name: make(name, opts).fit(ds) for name, opts in self.config.items()}
        return self

    def predict(self, ds) -> np.ndarray:
        dates = ds.meta["date"].to_numpy()
        total = sum(float(o.get("weight", 1.0)) for o in self.config.values())
        mix = sum(float(self.config[n].get("weight", 1.0)) / total * date_rank(dates, m.predict(ds))
                  for n, m in self.models_.items())
        return date_rank(dates, mix)


def null_score(ds, features=NULL_FEATURES) -> np.ndarray:
    """The null composite's score per row, ranked within each date to 0 … 1."""
    have = [f for f in features if f in ds.Xz.columns]
    if not have:
        raise ValueError(f"none of the null composite's features {features} is in the dataset")
    return date_rank(ds.meta["date"].to_numpy(), ds.Xz[have].mean(axis=1).to_numpy())
