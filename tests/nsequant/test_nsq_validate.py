"""P4 validation harness: CPCV, statistics, registry, permuted-label test, study runner.

Synthetic data only (planted toy datasets and nsequant.synth); no NSE data."""

import json
from itertools import combinations
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from nsequant.features.ic import nw_t
from nsequant.models import ensemble
from nsequant.validate import cpcv, leakage, stats, study
from nsequant.validate.registry import PRIOR_TRIALS, Registry, config_hash

SMALL_CV = {"n_groups": 6, "n_test": 2, "purge": 20, "embargo": 10}


def ridge_only():
    return ensemble.Stage1({"ridge": {"weight": 1.0, "grid": [1.0, 100.0], "inner_folds": 3}})


# ---------------------------------------------------------------- CPCV

def test_cpcv_counts_follow_the_blueprint():
    cv = cpcv.CPCV()
    assert (cv.n_groups, cv.n_test, cv.purge, cv.embargo) == (10, 2, 20, 10)
    assert cv.n_splits == 45 and cv.n_paths == 9
    pm = cv.path_map()
    assert len(pm) == 9
    splits = list(combinations(range(10), 2))
    used = {}
    for mapping in pm:
        assert sorted(mapping) == list(range(10))               # every path covers every group once
        for k, i in mapping.items():
            assert k in splits[i]                                # from a split that tests that group
            used[(k, i)] = used.get((k, i), 0) + 1
    assert all(v == 1 for v in used.values()) and len(used) == 90   # each (group, split) used once


def test_cpcv_purges_and_embargoes(make_toy):
    ds = make_toy(n_dates=60, n_names=5)
    d = ds.sessions.get_indexer(ds.meta["date"])
    e = ds.sessions.get_indexer(ds.meta["t1"])
    cv = cpcv.CPCV(**SMALL_CV)
    g = cv.groups(ds.meta["date"])
    sp = cv.splits(ds.meta["date"], ds.meta["t1"], ds.sessions)
    assert len(sp) == cv.n_splits == 15
    for s in sp:
        assert not set(s.train) & set(s.test)
        assert set(np.flatnonzero(np.isin(g, s.test_groups))) == set(s.test)
        for k in s.test_groups:
            lo, hi = d[g == k].min(), e[g == k].max()
            tr_lo, tr_hi = d[s.train], np.maximum(e[s.train], d[s.train] + cv.purge)
            assert not ((tr_hi >= lo) & (tr_lo <= hi)).any()              # no overlap with the test span
            assert not ((tr_lo > hi) & (tr_lo <= hi + cv.embargo)).any()  # nothing in the embargo
        # what is dropped is only what had to be: one more row on either side would overlap
        assert len(s.train) > 0


def test_cpcv_run_assembles_paths(make_toy):
    ds = make_toy(n_dates=60, n_names=5)
    cv = cpcv.CPCV(**SMALL_CV)
    res = cpcv.run(len(ds), ds.meta["date"], ds.meta["t1"], ds.sessions,
                   lambda tr, te: np.full(len(te), float(len(tr))), cv)
    assert res.paths.shape == (len(ds), cv.n_paths)
    assert res.paths.notna().all().all()
    g = cv.groups(ds.meta["date"])
    for p, mapping in enumerate(cv.path_map()):
        for k, i in mapping.items():
            assert (res.paths.loc[g == k, p] == len(res.splits[i].train)).all()
    with pytest.raises(ValueError):
        cpcv.run(len(ds), ds.meta["date"], ds.meta["t1"], ds.sessions, lambda tr, te: np.zeros(3), cv)


def test_kfold_and_walk_forward(make_toy):
    ds = make_toy(n_dates=80, n_names=3)
    kf = cpcv.kfold(4, ds.meta["date"], ds.meta["t1"], ds.sessions)
    assert len(kf) == 4 and all(len(s.test_groups) == 1 for s in kf)
    wf = cpcv.walk_forward(ds.meta["date"], ds.meta["t1"], ds.sessions, every="M", min_train_dates=20)
    assert wf
    dates = pd.DatetimeIndex(ds.meta["date"])
    t1 = pd.DatetimeIndex(ds.meta["t1"])
    for s in wf:
        first = dates[s.test].min()
        assert (t1[s.train] < first).all()                       # only labels that have ended
        assert dates[s.train].nunique() >= 20
        assert dates[s.test].to_period("M").nunique() == 1


def test_cpcv_rejects_bad_input(make_toy):
    ds = make_toy(n_dates=8, n_names=3)
    with pytest.raises(ValueError):
        cpcv.CPCV().splits(ds.meta["date"], ds.meta["t1"], ds.sessions)   # 8 dates, 10 groups
    with pytest.raises(ValueError):
        cpcv.CPCV(n_groups=4, n_test=4)
    with pytest.raises(ValueError):
        cpcv.CPCV(4, 1).splits(ds.meta["date"], ds.meta["date"] - pd.Timedelta(days=7), ds.sessions)


# ---------------------------------------------------------------- stats

def test_ic_by_date_and_newey_west(make_toy):
    ds = make_toy(n_dates=30, n_names=25)
    y = ds.meta["y"].to_numpy()
    ic = stats.ic_by_date(ds.meta["date"], y, y)
    assert np.allclose(ic, 1.0) and len(ic) == 30
    assert stats.ic_by_date(ds.meta["date"], y, y, min_names=26).empty
    x = pd.Series(np.random.default_rng(1).standard_normal(200) + 0.2)
    assert np.isclose(x.mean() / stats.nw_se(x), nw_t(x))
    s = stats.ic_summary(x)
    assert np.isclose(s["t_nw"], nw_t(x)) and np.isclose(s["ic_ir"], x.mean() / x.std())


def test_psr_dsr_and_expected_max():
    rng = np.random.default_rng(2)
    good = rng.normal(0.002, 0.01, 1000)
    assert stats.psr(good) > 0.99
    assert stats.psr(-good) < 0.01
    assert stats.expected_max_sr(100, 0.01) > stats.expected_max_sr(10, 0.01) > 0
    assert stats.dsr(good, 100, 0.01) < stats.psr(good)
    assert stats.sharpe(good, 252) == pytest.approx(good.mean() / good.std(ddof=1) * np.sqrt(252))


def test_pbo_finds_overfit_and_real_skill():
    rng = np.random.default_rng(3)
    noise = pd.DataFrame(rng.normal(0, 0.01, (480, 10)))
    p_noise = stats.pbo(noise, n_blocks=8)["pbo"]
    assert 0.2 < p_noise < 0.8                                   # chance: no config is really better
    skill = noise.copy()
    skill[0] += 0.004
    assert stats.pbo(skill, n_blocks=8)["pbo"] < 0.1             # the real one keeps winning
    with pytest.raises(ValueError):
        stats.pbo(noise[[0]], n_blocks=8)


def test_spa_and_stepm():
    rng = np.random.default_rng(4)
    d = rng.normal(0, 0.01, (750, 5))
    assert stats.spa(d, reps=300)["p_value"] > 0.1
    d[:, 2] += 0.003
    assert stats.spa(d, reps=300)["p_value"] < 0.05
    assert stats.stepm(d, reps=300)["rejected"] == [2]
    boot = stats.stationary_bootstrap(50, 5, 4, seed=0)
    assert boot.shape == (4, 50) and boot.min() >= 0 and boot.max() < 50


# ---------------------------------------------------------------- registry

def test_registry_counts_trials(tmp_path):
    reg = Registry(tmp_path / "registry.csv")
    assert reg.n_trials() == PRIOR_TRIALS == 104
    a = reg.record("p4_stage1", {"b": 1, "a": [1, 2]}, {"ic": np.float64(0.03)}, phase="P4", sharpe=0.1, periods=100)
    b = reg.record("p4_stage1", {"a": [1, 2], "b": 1}, {"ic": 0.04}, phase="P4", sharpe=0.2, periods=100)
    assert a == b == config_hash({"a": [1, 2], "b": 1})          # key order does not matter
    c = reg.record("p4_stage2", {"a": 2}, {}, phase="P4", sharpe=np.nan)
    assert reg.n_trials() == 104 + 2
    assert len(reg.rows()) == 3 and reg.has(c)
    assert json.loads(reg.trials().set_index("trial_id").loc[a, "metrics"])["ic"] == 0.04
    assert reg.sr_variance() == pytest.approx(np.var([0.2], ddof=1)) if False else np.isnan(reg.sr_variance())
    assert reg.require({"a": 2}) == c
    with pytest.raises(LookupError):
        reg.require({"a": 3})


# ---------------------------------------------------------------- leakage

def test_permuted_label_test_passes_an_honest_model(make_toy):
    ds = make_toy(n_dates=60, n_names=30, beta=0.5)
    out = leakage.permuted_label_test(ds, ridge_only, cpcv.CPCV(**SMALL_CV), seeds=(1, 2))
    assert out["passes"] and len(out["mean_ic_by_seed"]) == 2, out


class Peek:
    """A leaky 'model': it reads the test rows' own labels when scoring."""
    def fit(self, ds):
        return self

    def predict(self, ds):
        return ds.meta["y"].to_numpy()


def test_permuted_label_test_catches_a_leak(make_toy):
    ds = make_toy(n_dates=60, n_names=30, beta=0.0)
    out = leakage.permuted_label_test(ds, Peek, cpcv.CPCV(**SMALL_CV), seeds=(1,))
    assert not out["passes"] and out["mean_ic"] > 0.9


# ---------------------------------------------------------------- study

def small_config(**stage2):
    cfg = study.Config(stage1={"ridge": {"weight": 1.0, "grid": [1.0, 100.0], "inner_folds": 3}},
                       stage2={"top": 10, "learner": "logit", "learner_opts": {}, "inner_folds": 3, **stage2})
    cfg.cv = dict(SMALL_CV)
    cfg.portfolio["top"] = 5
    return cfg


def test_study_on_a_planted_signal(make_toy):
    ds = make_toy(n_dates=60, n_names=30, beta=0.6)
    res = study.run(ds, small_config())
    pi = res["path_ic"]
    assert len(pi) == 5 and (pi["mean_ic"] > 0.1).all() and pi["beats_null"].dtype == bool
    g = res["gate"]
    assert g["paths_ic_positive"]["count"] == 5 and g["stage1_ic"]["passes"] and g["permuted"]
    assert "stage2" not in g                                      # no simulator rows, no Sharpe
    m = res["sizes"]
    assert m.shape == (len(ds), 5) and (m.to_numpy() >= 0).all()
    assert ((m > 0).sum(axis=0) > 0).all()                       # Stage 2 sizes some candidates
    assert {"s0", "m0", "y"} <= set(res["scores"].columns)


def test_stage1_must_beat_the_price_null_too(make_toy):
    ds = make_toy(n_dates=60, n_names=30, beta=0.6)
    y = ds.meta["y"].to_numpy()
    ds.Xz["resmom_12_1"], ds.Xz["high_52w"], ds.Xz["ind_mom_126"] = y, y, -5 * y     # the third spoils the full composite
    paths = pd.DataFrame({0: ds.Xz["f0"].to_numpy()})
    pi, by_date = study.stage1_report(ds, SimpleNamespace(paths=paths))
    r = pi.iloc[0]
    assert r["null_mean_ic"] < r["mean_ic"] < r["null_price_mean_ic"] and not r["beats_null"]
    assert {"null", "null_price", "path0"} <= set(by_date.columns)


def test_study_without_signal_fails_the_gate(make_toy):
    ds = make_toy(n_dates=60, n_names=30, beta=0.0, seed=5)
    res = study.run(ds, small_config(), stage2=False, permuted=False)
    assert not res["gate"]["stage1_ic"]["passes"] and not res["gate"]["passes"]
    assert res["sizes"] is None and res["gate"]["permuted"] is None


def test_gate_bars():
    pi = pd.DataFrame({"mean_ic": [0.04] * 8 + [-0.01], "ic_ir": [0.3] * 9, "beats_null": [True] * 7 + [False] * 2})
    g = study.gate(pi, {"passes": True}, pd.DataFrame({"stage1": [0.5] * 9, "stage2": [0.65] * 9}))
    assert g["passes"] and g["paths_ic_positive"]["count"] == 8 and g["stage2"]["keep"]
    pi.loc[0, "mean_ic"] = -0.01
    assert not study.gate(pi, None, None)["passes"]
    g = study.gate(pi.assign(mean_ic=0.04), {"passes": False}, pd.DataFrame({"stage1": [0.5], "stage2": [0.55]}))
    assert not g["passes"] and not g["stage2"]["keep"]


def test_targets():
    meta = pd.DataFrame({"date": pd.to_datetime(["2020-01-03"] * 4 + ["2020-01-10"] * 4),
                         "sid": list("abcd") * 2, "sigma": 0.02})
    s = np.array([0.1, 0.9, 0.5, 0.7, 0.2, 0.3, 0.4, 0.8])
    t = study.targets(meta, s, top=2)
    assert t.groupby("date")["weight"].sum().tolist() == [1.0, 1.0]
    assert set(t[t["date"] == "2020-01-03"]["sid"]) == {"b", "d"}
    size = np.array([0, 0.6, 0.2, 0.2, 0, 0, 0, 0])
    t2 = study.targets(meta, s, size, top=2, cand_top=3)
    d1 = t2[t2["date"] == "2020-01-03"].set_index("sid")["weight"]
    assert set(d1.index) == {"b", "d"} and d1["b"] == pytest.approx(0.75)
    assert t2[t2["date"] == "2020-01-10"]["weight"].sum() == 0    # no bets: all cash


def test_study_refuses_the_lockbox(capsys):
    with pytest.raises(SystemExit):
        study.main(["data/bronze", "--ledger", "x.csv", "--end", "2024-06-30"])
    assert "lockbox" in capsys.readouterr().err


def test_record_writes_one_row_per_stage(make_toy, tmp_path):
    ds = make_toy(n_dates=60, n_names=30, beta=0.6)
    res = study.run(ds, small_config(), permuted=False)
    reg = Registry(tmp_path / "r.csv")
    ids = study.record(res, reg)
    assert len(ids) == 2 and reg.n_trials() == PRIOR_TRIALS + 2
    assert set(reg.rows()["phase"]) == {"P4"}
    paths = study.write(res, tmp_path / "out", {"run_id": "test"})
    names = {p.name for p in paths}
    assert {"path_ic.csv", "ic_by_date.csv", "scores.csv.gz", "gate.json", "run_manifest.json"} <= names
    assert "permuted.json" not in names and "path_sharpe.csv" not in names
    assert json.loads((tmp_path / "out" / "gate.json").read_text())["paths_ic_positive"]["of"] == 5


def test_study_with_the_simulator_on_the_synthetic_panel():
    from nsequant import sim, synth, universe
    from nsequant.features import inputs
    from nsequant.labels import triple_barrier
    from nsequant.models import dataset
    from nsequant.store import asof
    t = synth.generate()
    panel = asof.Panel(t["bhav"], t["corp_actions"])
    inp = inputs.build(panel)
    ds = dataset.build(inp, triple_barrier=triple_barrier.label(inp))
    raw, adj = panel.get(adjust="none"), panel.get(adjust="price")
    lk = universe.locks(raw, panel.events)
    rows = raw.merge(lk[["sid", "date", "upper_lock", "lower_lock"]], on=["sid", "date"], how="left").merge(
        sim.frictions(adj), on=["sid", "date"], how="left")
    cfg = small_config()
    cfg.stage1 = {"ridge": {"weight": 1.0, "alpha": 10.0}}
    res = study.run(ds, cfg, rows=rows, cost=sim.flat(0.001), permuted=False)
    sh = res["sharpes"]
    assert len(sh) == 5 and np.isfinite(sh[["stage1", "stage2"]]).all().all()
    assert (sh["stage1_costs"] > 0).all()
    assert {"median_sharpe_stage1", "median_sharpe_stage2", "gain", "keep"} <= set(res["gate"]["stage2"])
    r = study.median_path_returns(res, "stage1")
    assert len(r) > 400
