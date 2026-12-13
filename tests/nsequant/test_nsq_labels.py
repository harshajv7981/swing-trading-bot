"""Phase 3 labels: the Stage 1 forward-return rank, the triple barrier and uniqueness weights.

Synthetic data only (nsequant.synth); no NSE data."""

import dataclasses

import numpy as np
import pandas as pd
import pytest

from nsequant import synth
from nsequant.features import inputs
from nsequant.labels import forward, triple_barrier, weights
from nsequant.store import asof

DAYS = pd.bdate_range(synth.START, synth.END)


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


@pytest.fixture(scope="module")
def panel(tables):
    return asof.Panel(tables["bhav"], tables["corp_actions"])


@pytest.fixture(scope="module")
def inp(panel):
    return inputs.build(panel)


@pytest.fixture(scope="module")
def lab(inp):
    return forward.stage1(inp)


# --- Stage 1 ---------------------------------------------------------------------------------------------

def test_forward_return_matches_the_generators_own_total_return(lab, tables):
    """r = log(VWAP_{t+21} / VWAP_{t+1}) in total-return terms, checked against `truth` (the generator's
    total-return index), not against the panel's adjustment code. Covers every planted corporate action."""
    b, tr = tables["bhav"], tables["truth"]
    m = b.merge(tr, on=["date", "isin"])
    # an unadjusted VWAP scaled onto the total-return index: vwap / close · tr
    m["tv"] = m["vwap"] / m["close"] * m["tr"]
    tv = m.pivot(index="date", columns="security", values="tv")
    long = tv.stack()
    at = lambda d, sid: long.reindex(pd.MultiIndex.from_arrays([d, sid])).to_numpy()   # noqa: E731
    pos = {d: i for i, d in enumerate(tv.index)}
    l = lab[~lab["stale_exit"]]   # noqa: E741
    entry = tv.index[[pos[d] + 1 for d in l["date"]]]
    want = np.log(at(l["t1"], l["sid"]) / at(entry, l["sid"]))
    np.testing.assert_allclose(l["r"].to_numpy(), want, rtol=0, atol=1e-9)
    assert (l["t1"] == tv.index[[pos[d] + 21 for d in l["date"]]]).all()
    planted = tables["planted"]
    for kind in ("ca:split", "ca:bonus", "ca:rights", "ca:dividend", "ca:consolidation", "ca:demerger"):
        sid, d = planted.loc[planted["kind"] == kind, ["isin", "date"]].iloc[0]
        spans = l[(l["sid"] == sid) & (l["date"] < d) & (l["t1"] >= d)]
        assert len(spans) >= 15, kind                       # labels across the ex-date exist
        assert spans["r"].abs().max() < 0.5, kind           # and show no false jump


def test_a_label_reads_nothing_after_its_exit_session(panel, inp, lab):
    cut = inp.dates[500]
    part = forward.stage1(inputs.build(panel, end=cut))
    both = lab[lab["t1"] <= cut].merge(part, on=["date", "sid"], suffixes=("", "_cut"))
    assert len(both) == (lab["t1"] <= cut).sum() and len(both) > 10_000
    for c in ("r", "e", "sigma", "y"):
        np.testing.assert_allclose(both[c], both[f"{c}_cut"], rtol=1e-9, atol=1e-12)
    assert (both["relevance"] == both["relevance_cut"]).all()
    assert part["t1"].max() <= cut


def test_missing_rows_suspension_and_delisting(lab, inp):
    k, a, z = synth.SUSPEND
    s = lab[lab["sid"] == synth.isin(k)]
    assert not s["date"].isin(DAYS[a - 1:z]).any()           # entry at t+1 falls in the suspension: no label
    stale = s[s["stale_exit"]]
    assert set(stale["t1"]) <= set(DAYS[a:z + 1])            # exit session in the suspension: last VWAP used
    assert len(stale) == z - a + 1
    k, _, last = synth.DELIST
    d = lab[lab["sid"] == synth.isin(k)]
    assert d["date"].max() == DAYS[last - 1]                 # can still enter on the last day
    assert d.loc[d["date"] > DAYS[last - 21], "stale_exit"].all()


def test_gaussian_rank_and_grades(lab):
    g = lab.groupby("date")
    assert g["y"].mean().abs().max() < 1e-12                   # symmetric scores
    n = g.size()
    assert (g["y"].max() - (-g["y"].min())).abs().max() < 1e-9
    counts = lab.groupby(["date", "relevance"]).size().unstack()
    assert (counts.max(axis=1) - counts.min(axis=1)).max() <= 1   # five equal grades
    # the best grade holds the highest y
    worst_top = lab[lab["relevance"] == 4].groupby("date")["y"].min()
    best_rest = lab[lab["relevance"] < 4].groupby("date")["y"].max()
    assert (worst_top > best_rest).all()
    assert (lab["neutral"] == "market").all() and n.min() > 40


def test_universe_mask_and_sector_neutrality(inp):
    mask = pd.DataFrame(True, index=inp.dates, columns=inp.sids)
    mask.iloc[:, :10] = False
    sec = pd.DataFrame({"sid": inp.sids, "valid_from": inp.dates[0],
                        "sector": ["A" if i % 2 else "B" for i in range(len(inp.sids))]})
    # one security changes sector halfway: the label follows the date it became public
    sec = pd.concat([sec, pd.DataFrame({"sid": [inp.sids[11]], "valid_from": [inp.dates[400]], "sector": ["B"]})])
    from nsequant import sectors
    inp2 = dataclasses.replace(inp, sector=sectors.asof_wide(sec, inp.dates, inp.sids))
    lab = forward.stage1(inp2, mask)
    assert not lab["sid"].isin(inp.sids[:10]).any()
    assert (lab["neutral"] == "sector").all()
    sector_of = lambda r: inp2.sector.at[r.date, r.sid]   # noqa: E731
    lab["sector"] = [sector_of(r) for r in lab.itertuples()]
    assert lab.groupby(["date", "sector"])["e"].mean().abs().max() < 1e-12
    moved = lab[lab["sid"] == inp.sids[11]]
    assert set(moved.loc[moved["date"] < inp.dates[400], "sector"]) == {"A"}
    assert set(moved.loc[moved["date"] >= inp.dates[400], "sector"]) == {"B"}


# --- triple barrier on a hand-made panel -------------------------------------------------------------------

def toy_inputs(paths: dict[str, np.ndarray], n_hist: int = 40) -> inputs.Inputs:
    """Each stock: n_hist sessions alternating ±1% (σ ≈ 1%), then the given closes. VWAP = close."""
    hist = 100 * np.cumprod(np.r_[1.0, np.tile([1.01, 1 / 1.01], n_hist // 2)[: n_hist - 1]])
    cols = {k: np.r_[hist, hist[-1] * np.asarray(v)] for k, v in paths.items()}
    d = pd.bdate_range("2025-01-01", periods=len(next(iter(cols.values()))), name="date")
    close = pd.DataFrame(cols, index=d)
    z = close * 0
    return inputs.Inputs(close=close, open=close, high=close, low=close, vwap=close, prev_close=close.shift(),
                         value=z + 1e9, volume=z + 1e6, deliv=z + 5e5, series=z.astype(str).replace("0.0", "EQ"),
                         market=close.pct_change().mean(axis=1), market_name="toy")


def test_triple_barrier_outcomes():
    flat = np.ones(25)
    up = flat.copy()
    up[3:] = 1.15                    # +15% from the close of t+4 (t = the last history day; path[j] is t+1+j)
    down = flat.copy()
    down[1:] = 0.90                  # −10% from t+2
    drift = np.linspace(1.0, 1.05, 25)
    inp = toy_inputs({"UP": up, "DOWN": down, "DRIFT": drift, "FLAT": flat})
    t = inp.dates[39]
    tb = triple_barrier.label(inp).set_index(["date", "sid"])
    r = tb.loc[t]
    assert r.at["UP", "hit"] == "upper" and r.at["UP", "z"] == 1 and r.at["UP", "t1"] == inp.dates[39 + 4]
    assert r.at["DOWN", "hit"] == "lower" and r.at["DOWN", "z"] == 0 and r.at["DOWN", "t1"] == inp.dates[39 + 2]
    assert r.at["DRIFT", "hit"] == "vertical" and r.at["DRIFT", "t1"] == inp.dates[39 + 21]
    assert r.at["DRIFT", "z"] == 1 and r.at["FLAT", "z"] == 0    # beat the universe EW by more than costs, or not
    assert r.at["DRIFT", "excess"] > triple_barrier.ROUND_TRIP
    # a cost above the excess turns the vertical win into a 0
    costly = triple_barrier.label(inp, cost=1.0).set_index(["date", "sid"]).loc[t]
    assert costly.at["DRIFT", "z"] == 0 and costly.at["UP", "z"] == 1


def test_triple_barrier_on_the_synthetic_panel(inp, lab):
    tb = triple_barrier.label(inp)
    assert set(tb["hit"]) == {"upper", "lower", "vertical"}
    assert (tb["t1"] > tb["date"]).all()
    span = inp.dates.get_indexer(tb["t1"]) - inp.dates.get_indexer(tb["date"])
    assert span.min() >= 1 and span.max() == 21
    v = tb[tb["hit"] == "vertical"].merge(lab, on=["date", "sid"])
    np.testing.assert_allclose(v["ret"], v["r"], atol=1e-12)   # same exit as the Stage 1 label
    assert tb.loc[tb["hit"] == "upper", "z"].eq(1).all() and tb.loc[tb["hit"] == "lower", "z"].eq(0).all()


# --- uniqueness ------------------------------------------------------------------------------------------

def test_uniqueness_by_hand():
    s = pd.bdate_range("2025-01-01", periods=8)
    labels = pd.DataFrame({"date": [s[0], s[1], s[0], s[5]], "sid": ["A", "A", "B", "A"],
                           "t1": [s[3], s[4], s[3], s[7]]})
    u = weights.uniqueness(labels, s)
    # A spans sessions 1–3 and 2–4: concurrency 1, 2, 2, 1, so each is (1 + ½ + ½) / 3
    assert u.iloc[0] == pytest.approx(2 / 3) and u.iloc[1] == pytest.approx(2 / 3)
    assert u.iloc[2] == 1.0 and u.iloc[3] == 1.0              # B alone; A's last label overlaps nothing


def test_uniqueness_of_daily_labels(inp):
    tb = triple_barrier.label(inp)
    u = weights.uniqueness(tb, inp.dates)
    assert u.between(0, 1).all()
    assert u.median() == pytest.approx(1 / 21, rel=0.05)     # daily labels, 21-session spans
