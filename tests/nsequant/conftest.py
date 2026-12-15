"""Shared fixtures for the nsequant tests. Synthetic data only; no NSE data."""

import numpy as np
import pandas as pd
import pytest

from nsequant.models.dataset import Dataset, grades_long


def toy(n_dates: int = 80, n_names: int = 40, *, beta: float = 0.5, horizon: int = 20, seed: int = 0,
        n_features: int = 4) -> Dataset:
    """A weekly `Dataset` with a planted signal: y = beta·f0 + noise (beta 0: no signal at all).

    Decision dates are every 5th business day; each label ends `horizon` sessions later. z is
    1 when y > 0. One context column is NaN on the first dates, as a real one is early on."""
    rng = np.random.default_rng(seed)
    sessions = pd.bdate_range("2016-01-01", periods=n_dates * 5 + horizon + 5)
    dates = sessions[: n_dates * 5 : 5]
    pos = np.repeat(np.arange(0, n_dates * 5, 5), n_names)
    date = sessions[pos]
    t1 = sessions[pos + horizon]
    sid = np.tile([f"S{i:03d}" for i in range(n_names)], n_dates)
    F = rng.standard_normal((len(date), n_features))
    y = beta * F[:, 0] + rng.standard_normal(len(date))
    meta = pd.DataFrame({"date": date, "sid": sid, "t1": t1, "y": y, "e": y * 0.01,
                         "sigma": 0.02, "weight": 1.0, "z": (y > 0).astype(float)})
    meta["relevance"] = grades_long(meta)
    # the last two carry the null composite's names, as noise, so a model on f0 beats the null
    cs = [f"f{i}" for i in range(n_features - 2)] + ["resmom_12_1", "high_52w"]
    Xz = pd.DataFrame(F, columns=cs)
    X = Xz.groupby(meta["date"].to_numpy()).rank(pct=True).reset_index(drop=True)
    ctx = np.repeat(rng.standard_normal(n_dates), n_names)
    ctx[: 3 * n_names] = np.nan
    X["mkt_ret_21"] = ctx
    assert len(dates) == n_dates
    return Dataset(meta, X, Xz, sessions, cs, ["mkt_ret_21"])


@pytest.fixture
def make_toy():
    return toy
