"""Phase 3 features: the registry, the as-of invariance test, hand checks and the rank-IC table.

Synthetic data only (nsequant.synth); no NSE data."""

import dataclasses

import numpy as np
import pandas as pd
import pytest

from nsequant import synth
from nsequant.features import check, ic, inputs, registry
from nsequant.features.registry import REGISTRY, Feature
from nsequant.store import asof

DAYS = pd.bdate_range(synth.START, synth.END)


FUND = {"gross_prof", "roe", "sales_growth", "earn_yield", "book_price", "sue"}


@pytest.fixture(scope="module")
def tables():
    t = synth.generate()
    # the synthetic bhavcopy has no trade counts; add some so trades_per_cr_20 is exercised too
    t["bhav"] = t["bhav"].assign(trades=(t["bhav"]["volume"] // 50).clip(lower=1))
    return t


@pytest.fixture(scope="module")
def panel(tables):
    return asof.Panel(tables["bhav"], tables["corp_actions"])


@pytest.fixture(scope="module")
def inp(panel):
    return inputs.build(panel)


@pytest.fixture(scope="module")
def frames(inp):
    return registry.compute(inp)


@pytest.fixture
def extra_feature():
    """Register throwaway features for one test and remove them after."""
    added = []

    def add(name, fn, lookback=1, theme="reversal"):
        registry.all_features()
        REGISTRY[name] = Feature(name, theme, lookback, fn)
        added.append(name)
    yield add
    for name in added:
        REGISTRY.pop(name, None)


# --- the registry ----------------------------------------------------------------------------------------

def test_registry_lists_every_feature_once_with_theme_and_doc(inp, frames):
    feats = registry.all_features()
    assert len({f.name for f in feats}) == len(feats) >= 30
    assert {f.theme for f in feats} == {"momentum", "reversal", "risk", "liquidity", "context", "events", "fundamentals"}
    assert all(f.doc and f.lookback >= 0 for f in feats)
    # everything the synthetic inputs can feed is computed; only sector, filings, fundamentals and VIX features are skipped
    assert {n for n, _ in registry.skipped(inp)} == {"ind_mom_126", "vix", "vix_chg_20", "ear_3", "results_age"} | FUND
    assert set(frames) == {f.name for f in feats} - {"ind_mom_126", "vix", "vix_chg_20", "ear_3", "results_age"} - FUND
    for name, w in frames.items():
        assert w.shape == inp.close.shape, name
        assert w.notna().to_numpy().mean() > 0.5, name                   # each produces values
        assert not w.where(inp.close.isna()).notna().any().any(), name   # none on a day with no row


def test_version_tracks_the_code(extra_feature):
    v = registry.version()
    assert v == registry.version()
    extra_feature("tmp_feature", lambda inp: inp.close / inp.close.shift(3))
    assert registry.version() != v


def test_rank_and_winsorise():
    raw = pd.DataFrame([[3.0, 1.0, 2.0, np.nan], [5.0, np.nan, np.nan, np.nan], [1.0, 1.0, 2.0, 4.0]])
    r = registry.rank_cs(raw)
    np.testing.assert_allclose(r.iloc[0, :3], [1.0, 0.0, 0.5])
    assert r.iloc[1, 0] == 0.5 and r.iloc[1, 1:].isna().all()
    np.testing.assert_allclose(r.iloc[2], [1 / 6, 1 / 6, 2 / 3, 1.0])
    mask = pd.DataFrame(True, index=raw.index, columns=raw.columns)
    mask.iloc[0, 0] = False
    assert registry.rank_cs(raw, mask).iloc[0, 0] != registry.rank_cs(raw, mask).iloc[0, 0]   # NaN outside
    w = registry.winsorise(pd.DataFrame([np.arange(101.0)]))
    assert w.iloc[0].min() == 1.0 and w.iloc[0].max() == 99.0


# --- the as-of invariance test (blueprint P3 gate: 100%) --------------------------------------------------

def test_every_feature_is_as_of_invariant(panel, inp, tables):
    """Each planted event's date and the session before it (where a later corporate action, lock or
    listing would show), plus random sessions: well over 200 (date, security) values per feature."""
    planted = tables["planted"]["date"]
    pos = inp.dates.get_indexer(planted)
    extra = set(inp.dates[pos]) | set(inp.dates[pos[pos > 0] - 1])
    dates = check.sample_dates(inp.dates, 8, seed=1, extra=extra)
    bad, compared = check.mismatches(panel, dates, full=inp)
    assert bad == []
    assert compared / len(registry.usable(inp)) >= 200


def test_the_invariance_test_catches_leaks(panel, inp, extra_feature):
    extra_feature("leak_next_close", lambda i: i.close.shift(-1) / i.close)         # reads t+1
    extra_feature("leak_price_level", lambda i: i.close, lookback=0)                # rescaled by later actions
    extra_feature("leak_all_history", lambda i: i.close / i.close.expanding().max(), lookback=10)
    before_split = DAYS[99]                                                          # stock 1 splits on day 100
    dates = [before_split, DAYS[400], DAYS[700]]
    bad, _ = check.mismatches(panel, dates, full=inp,
                              names=["leak_next_close", "leak_price_level", "leak_all_history", "mom_63"])
    caught = {b["feature"] for b in bad}
    assert caught == {"leak_next_close", "leak_price_level", "leak_all_history"}
    level = [b for b in bad if b["feature"] == "leak_price_level" and b["date"] == str(before_split.date())]
    assert level and synth.isin(1) in level[0]["sids"]


# --- hand checks against the generator -------------------------------------------------------------------

def true_params(seed=7, n=60):
    """The generator's per-stock beta and sigma, drawn in the same order as synth.generate."""
    rng = np.random.default_rng(seed)
    rng.normal(0.0004, 0.009, len(DAYS))
    out = {}
    for k in range(n + 1):
        beta, sigma = rng.uniform(0.6, 1.4), rng.uniform(0.012, 0.03)
        rng.uniform(80, 2000)
        rng.uniform(7.3, 9.3)
        out[synth.isin(k)] = (beta, sigma)
    return pd.DataFrame(out, index=["beta_true", "sigma_true"]).T


def test_momentum_is_total_return_across_corporate_actions(frames, tables, inp):
    tr = tables["truth"].pivot(index="date", columns="security", values="tr")
    k = 1                                                   # split on day 100
    sid, t = synth.isin(k), DAYS[100 + 30]
    want = tr.at[t, sid] / tr.at[DAYS[100 + 30 - 63], sid] - 1
    assert frames["mom_63"].at[t, sid] == pytest.approx(want, rel=1e-9)
    k = 4                                                   # dividend on day 250
    sid, t = synth.isin(k), DAYS[260]
    want = tr.at[DAYS[260 - 21], sid]
    assert frames["ret_21"].at[t, sid] == pytest.approx(tr.at[t, sid] / want - 1, rel=1e-9)
    assert (frames["high_52w"].stack().dropna() <= 1 + 1e-12).all()


def test_risk_features_recover_the_generators_beta_and_volatility(frames):
    p = true_params()
    t = DAYS[-1]
    est = pd.DataFrame({"beta": frames["beta_252"].loc[t], "vol": frames["ivol_60"].loc[t]}).join(p).dropna()
    assert len(est) > 50
    assert est["beta"].corr(est["beta_true"]) > 0.6
    assert est["vol"].corr(est["sigma_true"]) > 0.9


def test_liquidity_features_see_planted_locks_and_series(frames, tables):
    k = 14                                                 # lower locks on days 420 and 421
    lc = frames["lock_count_20"][synth.isin(k)]
    assert lc[DAYS[419]] == 0 and lc[DAYS[421]] == 2 and lc[DAYS[439]] == 2 and lc[DAYS[440]] == 1
    k, be_from, last = synth.DELIST
    ne = frames["not_eq"][synth.isin(k)]
    assert ne[DAYS[be_from - 1]] == 0 and ne[DAYS[be_from]] == 1 and np.isnan(ne[DAYS[last + 1]])
    assert (frames["ar_spread_20"].stack().dropna() >= 0).all()
    assert frames["deliv_20"].stack().dropna().between(0.2, 0.8).all()   # generator: 20–80% delivered


def test_context_features_are_one_value_per_date(frames, inp):
    for name in ("mkt_ret_21", "mkt_vol_20", "breadth_200", "disp_21"):
        w = frames[name]
        assert (w.nunique(axis=1) <= 1).all(), name
    assert frames["breadth_200"].stack().dropna().between(0, 1).all()


# --- the rank-IC table -----------------------------------------------------------------------------------

def test_rank_ic_and_newey_west():
    rng = np.random.default_rng(0)
    d = pd.bdate_range("2020-01-01", periods=60)
    f = pd.DataFrame(rng.normal(size=(60, 50)), index=d)
    assert ic.rank_ic(f, f).round(12).eq(1).all()
    assert ic.rank_ic(f, -f).round(12).eq(-1).all()
    assert ic.rank_ic(f, f ** 3).round(12).eq(1).all()           # ranks only
    noise = pd.Series(rng.normal(0.0, 1.0, 5000))
    assert abs(ic.nw_t(noise)) < 4
    assert ic.nw_t(noise + 0.2) > 8
    assert list(ic.week_ends(pd.bdate_range("2026-12-01", "2026-12-15"))) == [
        pd.Timestamp("2026-12-04"), pd.Timestamp("2026-12-11"), pd.Timestamp("2026-12-15")]


def test_ic_run_on_the_synthetic_panel(inp):
    mask = pd.DataFrame(True, index=inp.dates, columns=inp.sids)
    by_date, tab, themes, comp, skipped = ic.run(inp, mask, start=inp.dates[300])
    cs = {f.name for f in registry.usable(inp) if f.kind == "cs"}
    assert set(tab["feature"]) == cs
    assert (by_date["date"] >= inp.dates[300]).all() and len(by_date) > 80
    assert not tab["leak_flag"].any()                            # the generator plants no predictability
    assert set(themes["theme"]) == {"momentum", "reversal", "risk", "liquidity"}
    assert set(comp["theme"]) == {"momentum", "reversal", "risk", "liquidity"}
    assert comp["mean_ic"].abs().lt(ic.LEAK_IC).all()


def test_every_feature_has_a_preregistered_sign():
    cs = {f.name for f in registry.all_features() if f.kind == "cs"}
    assert set(ic.SIGNS) == cs
    assert set(ic.SIGNS.values()) <= {-1, 0, 1}


def test_composite_follows_the_signs():
    """A theme whose feature predicts the label passes with the right sign and fails with the wrong one."""
    rng = np.random.default_rng(0)
    dates = pd.bdate_range("2020-01-01", periods=120)
    sids = [f"S{i}" for i in range(40)]
    y = pd.DataFrame(rng.standard_normal((120, 40)), index=dates, columns=sids)
    good = y + rng.standard_normal((120, 40))
    noise = pd.DataFrame(rng.standard_normal((120, 40)), index=dates, columns=sids)
    raws = {"a": good, "b": noise, "c": -good}
    theme_of = {"a": "t1", "b": "t1", "c": "t2"}
    _, tab = ic.composites(raws, theme_of, y, None, dates, signs={"a": 1, "b": 0, "c": -1})
    assert tab.set_index("theme")["passes"].to_dict() == {"t1": True, "t2": True}
    assert tab.set_index("theme")["features"].to_dict() == {"t1": 1, "t2": 1}
    _, tab = ic.composites(raws, theme_of, y, None, dates, signs={"a": -1, "b": 0, "c": 1})
    assert not tab["passes"].any()
    with pytest.raises(ValueError):
        ic.composites(raws, theme_of, y, None, dates, signs={"a": 1})


def test_ic_command_line_runs_end_to_end(tmp_path, tables, monkeypatch, capsys):
    """The Mac command, with the bronze store swapped for the synthetic panel."""
    from nsequant.store import bronze
    monkeypatch.setattr(bronze, "read", lambda root: tables["bhav"])
    led = tmp_path / "ledger.csv"
    tables["corp_actions"].to_csv(led, index=False)
    out = tmp_path / "ic"
    assert ic.main([str(tmp_path), "--ledger", str(led), "--start", "2025-03-01", "--end", "2026-06-30",
                    "--min-value", "5e7", "--out", str(out)]) == 0
    for f in ("ic_by_date.csv", "ic_table.csv", "ic_themes.csv", "ic_composites.csv", "run_manifest.json"):
        assert (out / f).exists(), f
    by_date = pd.read_csv(out / "ic_by_date.csv", parse_dates=["date"])
    # nothing after --end is read: the last IC date is at least 21 sessions before it
    assert by_date["date"].max() <= DAYS[DAYS.get_loc(pd.Timestamp("2026-06-30")) - 21]
    assert '"theme":"momentum"' in capsys.readouterr().out.replace(" ", "")


# --- property tests (run when Hypothesis is installed) ----------------------------------------------------

def test_rank_properties_hypothesis():
    hyp = pytest.importorskip("hypothesis")
    st = pytest.importorskip("hypothesis.strategies")
    from nsequant.labels import forward

    @hyp.settings(max_examples=200, deadline=None)
    @hyp.given(st.lists(st.floats(-1e6, 1e6, allow_nan=False), min_size=2, max_size=40))
    def prop(xs):
        raw = pd.DataFrame([xs])
        r = registry.rank_cs(raw)
        assert r.min().min() >= 0 and r.max().max() <= 1
        pd.testing.assert_frame_equal(r, registry.rank_cs(np.exp(raw / 1e6)))   # any increasing map
        y = forward.gauss_rank(raw)
        assert abs(y.iloc[0].mean()) < 1e-9
        assert ic.rank_ic(raw, raw * 2 + 1, min_names=2).round(9).isin([1.0]).all() or raw.nunique(axis=1).iloc[0] < 2

    prop()


def test_invariance_on_random_dates_hypothesis(panel, inp):
    hyp = pytest.importorskip("hypothesis")
    st = pytest.importorskip("hypothesis.strategies")

    @hyp.settings(max_examples=10, deadline=None)
    @hyp.given(st.integers(0, len(inp.dates) - 1))
    def prop(i):
        bad, _ = check.mismatches(panel, [inp.dates[i]], full=inp)
        assert bad == []

    prop()


def test_inputs_with_a_sector_map_feed_industry_momentum(inp):
    from nsequant import sectors
    sec = pd.DataFrame({"sid": inp.sids, "valid_from": inp.dates[0], "sector": [i % 3 for i in range(len(inp.sids))]})
    inp2 = dataclasses.replace(inp, sector=sectors.asof_wide(sec, inp.dates, inp.sids))
    w = registry.compute(inp2, ["ind_mom_126"])["ind_mom_126"]
    t = inp.dates[-1]
    assert w.loc[t].dropna().nunique() == 3


def test_lock_band_spans_sessions_not_rows():
    """A stock that skips days: a 15% move 260 sessions back is outside the 250-session band window."""
    from types import SimpleNamespace
    from nsequant.features import liquidity

    dates = pd.bdate_range("2020-01-01", periods=300)
    keep = [i for i in range(300) if i >= 200 or i % 2 == 0]      # every other day early on
    close = np.full(300, 100.0)
    close[39] = 115.0                                             # 15% move: band 0.20 on day 40 ...
    close[40:] = 115.0
    close[299] = 115.0 * 1.05                                     # ... a 5% upper lock on the last day
    rows = pd.DataFrame({"sid": "A", "date": dates[keep], "close": close[keep]})
    rows["prev_close"] = rows["close"].shift(1).fillna(100.0)
    rows["high"], rows["low"] = rows["close"], rows["close"].clip(upper=rows["prev_close"])
    rows = rows.reset_index(drop=True)
    inp = SimpleNamespace(rows=rows, dates=dates, sids=pd.Index(["A"]))
    assert liquidity.lock_count_20(inp).iloc[-1, 0] == 1.0


def test_frog_in_pan_ignores_float_noise_on_flat_days():
    from types import SimpleNamespace
    from nsequant.features import momentum

    dates = pd.bdate_range("2020-01-01", periods=300)
    close = pd.DataFrame({"A": 100 * 1.001 ** np.arange(300)}, index=dates)
    close.iloc[::3] = np.nan
    close = close.ffill()
    ret = close / close.shift(1) - 1
    noisy = ret.mask(ret.eq(0), 1e-16)
    clean, dirty = (momentum.frog_in_pan(SimpleNamespace(close=close, ret=r)) for r in (ret, noisy))
    pd.testing.assert_frame_equal(clean, dirty)


def test_frog_in_pan_is_zero_when_the_year_is_flat_to_float_noise():
    from types import SimpleNamespace
    from nsequant.features import momentum

    # uneven moves (one jump, many small falls) back to the starting price, give or take 1e-16
    close = pd.DataFrame({"A": np.linspace(110, 100, 300)}, index=pd.bdate_range("2020-01-01", periods=300))
    close.iloc[-1 - momentum.Y] = 100 * (1 + 2e-16)
    close.iloc[-1] = 100 * (1 - 2e-16)
    assert close.iloc[-1, 0] / close.iloc[-1 - momentum.Y, 0] != 1
    got = momentum.frog_in_pan(SimpleNamespace(close=close, ret=close / close.shift(1) - 1))
    assert got.iloc[-1, 0] == 0


def test_check_ignores_float_noise_that_breaks_ties(monkeypatch):
    from types import SimpleNamespace

    t = pd.Timestamp("2020-01-01")
    full = pd.DataFrame({"A": [0.0], "B": [0.0], "C": [1.0]}, index=[t])
    noisy = pd.DataFrame({"A": [1e-16], "B": [-1e-16], "C": [1.0]}, index=[t])
    monkeypatch.setattr(registry, "compute", lambda inp, names=None: {"f": inp.frame})
    monkeypatch.setattr(inputs, "build", lambda *a, **k: SimpleNamespace(frame=noisy))
    bad, _ = check.mismatches(None, [t], full=SimpleNamespace(frame=full, dates=pd.DatetimeIndex([t])))
    assert bad == []


def test_breadth_ignores_a_flat_close_sitting_on_its_average():
    from types import SimpleNamespace
    from nsequant.features import context

    dates = pd.bdate_range("2020-01-01", periods=200)
    close = pd.DataFrame({"A": np.full(200, 5.9), "B": np.full(200, 5.9)}, index=dates)
    close.iloc[-1, 1] = 5.9 * (1 + 2e-16)            # float noise from price adjustment
    assert context.breadth_200(SimpleNamespace(close=close)).iloc[-1] == 0.0
