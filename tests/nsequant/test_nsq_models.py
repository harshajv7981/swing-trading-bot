"""P4 models: weekly dataset, ridge, LightGBM ranker, Stage 1 blend, meta-labeler, monitor.

Synthetic data only (planted toy datasets and nsequant.synth); no NSE data."""

import numpy as np
import pandas as pd
import pytest

from nsequant import synth
from nsequant.features import inputs
from nsequant.labels import triple_barrier
from nsequant.models import dataset, ensemble, meta, monitor, ranker
from nsequant.models.ridge import Ridge
from nsequant.store import asof
from nsequant.validate.stats import ic_by_date


def split_half(ds):
    d = ds.meta["date"]
    cut = d.unique()[len(d.unique()) // 2]
    return ds.take(np.flatnonzero(d < cut)), ds.take(np.flatnonzero(d >= cut))


# ---------------------------------------------------------------- dataset

@pytest.fixture(scope="module")
def synth_ds():
    t = synth.generate()
    inp = inputs.build(asof.Panel(t["bhav"], t["corp_actions"]))
    return dataset.build(inp, triple_barrier=triple_barrier.label(inp))


def test_dataset_on_the_synthetic_panel(synth_ds):
    ds = synth_ds
    m = ds.meta
    assert list(m.index) == list(range(len(ds)))
    assert {"date", "sid", "t1", "y", "relevance", "e", "sigma", "weight", "z"} <= set(m.columns)
    assert (m["t1"] > m["date"]).all() and (m["weight"] > 0).all()
    assert set(m["relevance"].unique()) <= set(range(5))
    assert (pd.DatetimeIndex(m["date"]).day_of_week <= 4).all()
    assert m.groupby("sid")["date"].apply(lambda s: s.diff().dt.days.dropna().min()).min() >= 1
    assert ds.context and set(ds.cs).isdisjoint(ds.context)
    xs = ds.X[ds.cs]
    assert xs.min().min() >= 0 and xs.max().max() <= 1 and xs.notna().all().all()
    assert ds.Xz.notna().all().all() and list(ds.Xz.columns) == ds.cs
    assert ds.take([0, 2]).meta.index.tolist() == [0, 2]


def test_with_labels_recomputes_relevance(make_toy):
    ds = make_toy(n_dates=5, n_names=10)
    d2 = ds.with_labels(-ds.meta["y"].to_numpy())
    assert (d2.meta["relevance"].to_numpy() == 4 - ds.meta["relevance"].to_numpy()).all()
    assert (ds.meta["y"] != d2.meta["y"]).all()                  # the original is untouched


# ---------------------------------------------------------------- Stage 1

def test_ridge_learns_a_planted_signal(make_toy):
    tr, te = split_half(make_toy(n_dates=60, n_names=40, beta=0.5))
    r = Ridge().fit(tr)
    assert r.alpha_ in Ridge().grid and len(r.cv_ic_) == 6
    ic = ic_by_date(te.meta["date"], r.predict(te), te.meta["y"])
    assert ic.mean() > 0.25
    assert abs(r.coef_[0]) > 5 * np.abs(r.coef_[1:]).max()
    loose, tight = Ridge(alpha=1.0).fit(tr), Ridge(alpha=1e5).fit(tr)
    assert loose.alpha_ == 1.0 and np.abs(tight.coef_).sum() < np.abs(loose.coef_).sum()


def test_date_rank():
    d = pd.to_datetime(["2020-01-03"] * 3 + ["2020-01-10"])
    assert ranker.date_rank(d, [3.0, 1.0, 2.0, 7.0]).tolist() == [1.0, 0.0, 0.5, 0.5]


def test_stage1_blend_and_null(make_toy):
    tr, te = split_half(make_toy(n_dates=40, n_names=20, beta=0.5))
    s1 = ensemble.Stage1({"ridge": {"weight": 1.0, "grid": [1.0, 10.0], "inner_folds": 3}}).fit(tr)
    s = s1.predict(te)
    assert s.min() == 0.0 and s.max() == 1.0
    n = ensemble.null_score(te)
    assert ((n >= 0) & (n <= 1)).all()
    with pytest.raises(ValueError):
        ensemble.null_score(te, features=("nope",))
    with pytest.raises(ValueError):
        ensemble.make("xgb", {})
    assert ensemble.BLUEPRINT == {"lgbm": {"weight": 0.6}, "ridge": {"weight": 0.4}}


def test_lgbm_ranker(make_toy):
    pytest.importorskip("lightgbm")
    tr, te = split_half(make_toy(n_dates=60, n_names=40, beta=0.5))
    params = dict(ranker.PARAMS, min_data_in_leaf=20, num_threads=1)
    m = ranker.LGBMRanker(params=params, rounds=50, seeds=(0, 1)).fit(tr)
    ic = ic_by_date(te.meta["date"], m.predict(te), te.meta["y"])
    assert ic.mean() > 0.2
    s = ensemble.Stage1({"lgbm": {"weight": 0.6, "params": params, "rounds": 50, "seeds": [0]},
                         "ridge": {"weight": 0.4, "alpha": 10.0}}).fit(tr).predict(te)
    assert np.isfinite(s).all()


# ---------------------------------------------------------------- Stage 2

def test_bet_size_and_alpha():
    p = np.array([0.2, 0.5, 0.6, 0.9])
    m = meta.bet_size(p)
    assert m[0] == m[1] == 0 and 0 < m[2] < m[3] < 1
    assert meta.alpha([0.5, 0.9], [1.0, 0.5], [0.02, 0.02]).tolist() == pytest.approx([0.0, 0.004])
    assert meta.kappa([0.01, 0.03], [0.02, 0.06]) == pytest.approx(2.0)


def test_isotonic_is_monotone_pav():
    iso = meta.Isotonic().fit([1, 2, 3, 4], [1, 3, 2, 4])
    assert iso.predict([1, 2, 3, 4]).tolist() == [1, 2.5, 2.5, 4]
    rng = np.random.default_rng(0)
    x = rng.random(500)
    out = meta.Isotonic().fit(x, (rng.random(500) < x).astype(float)).predict(np.linspace(0, 1, 50))
    assert (np.diff(out) >= 0).all() and 0 <= out.min() and out.max() <= 1


def test_logit_recovers_the_sign_and_handles_gaps():
    rng = np.random.default_rng(1)
    X = rng.standard_normal((2000, 3))
    y = (rng.random(2000) < 1 / (1 + np.exp(-2 * X[:, 0]))).astype(float)
    X[:50, 2] = np.nan
    lg = meta.Logit().fit(X, y)
    assert lg.coef_[1] > 1 and abs(lg.coef_[2]) < 0.3 and abs(lg.coef_[3]) < 0.3
    p = lg.predict(X)
    assert np.isfinite(p).all() and ((p > 0) & (p < 1)).all()
    with pytest.raises(ValueError):
        meta.learner("svm")


def test_candidates_and_stability():
    m = pd.DataFrame({"date": pd.to_datetime(["2020-01-03"] * 3 + ["2020-01-10"] * 3), "sid": list("abc") * 2})
    s = np.array([0.1, 0.9, 0.5, 0.3, 0.2, 1.0])
    assert meta.candidates(m, s, 2).tolist() == [False, True, True, True, False, True]
    assert meta.stability(m, s).tolist() == pytest.approx([0, 0, 0, 0.2, 0.7, 0.5])


def test_meta_labeler(make_toy):
    tr, te = split_half(make_toy(n_dates=60, n_names=40, beta=0.8))
    f = lambda: ensemble.Stage1({"ridge": {"weight": 1.0, "alpha": 10.0}})   # noqa: E731
    s_tr = meta.oof_scores(tr, f, 3)
    assert np.isfinite(s_tr).mean() > 0.6
    mt = meta.Meta(top=10, learner="logit").fit(tr, s_tr)
    s_te = f().fit(tr).predict(te)
    p = mt.proba(te, s_te)
    c = meta.candidates(te.meta, s_te, 10)
    assert np.isfinite(p[c]).all() and np.isnan(p[~c]).all()
    assert ((p[c] >= 0) & (p[c] <= 1)).all()
    size = mt.size(te, s_te)
    assert (size[~c] == 0).all() and (size >= 0).all() and (size > 0).any()
    with pytest.raises(ValueError):
        meta.Meta().fit(type(tr)(tr.meta.drop(columns="z"), tr.X, tr.Xz, tr.sessions, tr.cs, tr.context), s_tr)


# ---------------------------------------------------------------- monitor

def test_monitor_switches_with_lag_and_hysteresis():
    dates = pd.date_range("2018-01-05", periods=160, freq="W-FRI")
    ic = pd.Series(np.r_[np.full(60, 0.05), np.full(50, -0.05), np.full(50, 0.05)], index=dates)
    ic += np.random.default_rng(2).normal(0, 0.01, len(ic))
    t1 = pd.Series(dates + pd.Timedelta(days=28), index=dates)           # labels end 4 weeks later
    st = monitor.states(ic, t1, long=20, short=10)
    use = st["use_model"]
    assert use.iloc[:60].all()                                    # before the bad spell
    off = use[~use].index
    assert len(off) and off[0] > dates[60] + pd.Timedelta(weeks=4)   # only once the bad ICs are known
    assert use.iloc[-1]                                           # back on after the good spell returns
    # every IC used by date d had its labels end by d
    assert (st["weeks_known"] <= np.arange(1, 161)).all() and st["weeks_known"].iloc[0] == 0
    s = np.array([0.0, 1.0, 0.0, 1.0])
    null = np.array([1.0, 0.0, 1.0, 0.0])
    d = pd.to_datetime(["2020-01-03", "2020-01-03", "2020-01-10", "2020-01-10"])
    out = monitor.blend(d, s, null, pd.Series([True, False], index=pd.to_datetime(["2020-01-03", "2020-01-10"])))
    assert out.tolist() == [0.0, 1.0, 1.0, 0.0]
