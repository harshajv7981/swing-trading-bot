"""The LightGBM half of Stage 1 (blueprint equation 4).

    LGBMRanker(objective="lambdarank", n_estimators=600, learning_rate=0.02, num_leaves=31,
               min_child_samples=500, feature_fraction=0.7, bagging_fraction=0.7, bagging_freq=1,
               lambda_l2=10, label_gain=[0,1,3,7,15]) × seeds {0..4}, group = date

Trained on `Dataset.X` (ranked cross-sectional features plus raw context) against the lambdarank
grades `relevance` (0 … 4), one query group per decision date, weighted by uniqueness. With
LightGBM's deterministic flags and a fixed thread count, the same data gives the same model bit for
bit. The score of a row is the mean over seeds of its within-date rank (0 … 1).

LightGBM is imported only when a ranker is fitted: it is not in the lock file yet (see the P4
pre-registration's open questions). Everything else in P4 runs without it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

PARAMS = {
    "objective": "lambdarank", "learning_rate": 0.02, "num_leaves": 31, "min_data_in_leaf": 500,
    "feature_fraction": 0.7, "bagging_fraction": 0.7, "bagging_freq": 1, "lambda_l2": 10.0,
    "label_gain": [0, 1, 3, 7, 15], "deterministic": True, "force_row_wise": True, "num_threads": 4,
    "verbose": -1,
}
ROUNDS = 600
SEEDS = (0, 1, 2, 3, 4)


def lightgbm():
    try:
        import lightgbm as lgb
    except ImportError as e:     # pragma: no cover - depends on the environment
        raise ImportError("the Stage 1 LightGBM ranker needs lightgbm: `uv add lightgbm` "
                          "(not in the lock yet; see docs/research/nsq-p4-models-prereg.md)") from e
    return lgb


def date_rank(dates, score) -> np.ndarray:
    """Within-date rank of `score` scaled to 0 … 1 (0.5 for a lone row)."""
    s = pd.Series(np.asarray(score, float))
    d = pd.Series(pd.DatetimeIndex(dates))
    r = s.groupby(d).rank(method="average")
    n = s.groupby(d).transform("count")
    out = (r - 1) / (n - 1).where(n > 1)
    return out.fillna(0.5).to_numpy()


@dataclass
class LGBMRanker:
    params: dict = field(default_factory=lambda: dict(PARAMS))
    rounds: int = ROUNDS
    seeds: tuple[int, ...] = SEEDS
    models_: list = field(default_factory=list, repr=False)
    features_: list = field(default_factory=list, repr=False)

    def fit(self, ds) -> "LGBMRanker":
        lgb = lightgbm()
        order = np.argsort(ds.meta["date"].to_numpy(), kind="stable")    # query groups must be contiguous
        meta = ds.meta.iloc[order]
        X = ds.X.iloc[order]
        self.features_ = list(X.columns)
        group = meta.groupby("date", sort=True).size().to_numpy()
        self.models_ = []
        for seed in self.seeds:
            data = lgb.Dataset(X.to_numpy(float), label=meta["relevance"].to_numpy(),
                               weight=meta["weight"].to_numpy(float), group=group,
                               feature_name=self.features_, free_raw_data=False)
            self.models_.append(lgb.train({**self.params, "seed": seed}, data, num_boost_round=self.rounds))
        return self

    def predict(self, ds) -> np.ndarray:
        X = ds.X[self.features_].to_numpy(float)
        dates = ds.meta["date"].to_numpy()
        return np.mean([date_rank(dates, m.predict(X)) for m in self.models_], axis=0)
