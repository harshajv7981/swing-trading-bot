"""Phase 2: universe filter, daily simulator and the two baselines."""

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nsequant import baselines, sim, synth, universe
from nsequant.portfolio.costs import CostModel
from nsequant.store import asof

ROOT = Path(__file__).resolve().parents[2]
DAYS = pd.bdate_range(synth.START, synth.END)
EOD2 = Path(os.environ.get("NSQ_EOD2", ROOT / "data/raw/eod2_data/daily"))


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


@pytest.fixture(scope="module")
def panel(tables):
    return asof.Panel(tables["bhav"], tables["corp_actions"])


@pytest.fixture(scope="module")
def raw(panel):
    return panel.get(adjust="none")


@pytest.fixture(scope="module")
def lk(panel, raw):
    return universe.locks(raw, panel.events)


# --- universe -------------------------------------------------------------------------------------------

def test_inferred_band_finds_exactly_the_planted_locks(lk, tables):
    hit = lk[lk["upper_lock"] | lk["lower_lock"]]
    p = tables["planted"]
    planted = set(zip(*p.loc[p["kind"].str.endswith("_lock"), ["isin", "date"]].values.T))
    assert set(zip(hit["sid"], hit["date"])) == planted


def test_eligibility_follows_listing_series_suspension_and_liquidity(raw, lk):
    el = universe.eligible(raw, lk, min_value=5e7)
    ok = el.pivot(index="date", columns="sid", values="eligible").fillna(False).astype(bool)
    assert not ok.iloc[:251].any().any()                         # 252 sessions first
    assert ok.iloc[300:].any(axis=1).all()

    k, t = synth.IPO
    assert ok[synth.isin(k)].any() and ok[synth.isin(k)].idxmax() >= DAYS[t + 251]

    k, be_from, _ = synth.DELIST
    assert not ok.loc[DAYS[be_from]:, synth.isin(k)].any()      # BE: hold only

    k, a, z = synth.SUSPEND
    assert ok.loc[:DAYS[a - 1], synth.isin(k)].any()
    back = ok.loc[DAYS[z + 1]:DAYS[z + 40], synth.isin(k)]      # 15 missing sessions > 3 zero-volume days
    assert len(back) and not back.any()

    med = el.pivot(index="date", columns="sid", values="median_value")
    assert (med.where(ok) >= 5e7).where(ok).fillna(True).all().all()
    capped = universe.eligible(raw, lk, min_value=5e7, max_rank=5)
    assert capped.groupby("date")["eligible"].sum().max() == 5

    fund = {ok.iloc[-1].idxmax(): "INF000A01011"}               # the same rows as an exchange-traded fund
    el = universe.eligible(raw.replace({"sid": fund}), lk.replace({"sid": fund}), min_value=5e7)
    assert el["eligible"].any() and not el.loc[el["sid"] == "INF000A01011", "eligible"].any()


# --- simulator mechanics on a hand-made panel ------------------------------------------------------------

def toy(n=6):
    d = pd.bdate_range("2025-01-01", periods=n)
    return pd.DataFrame({"sid": "A", "date": d, "close": 100.0, "vwap": 101.0, "value": 1e9}), d


def test_fills_at_next_session_vwap_with_costs():
    rows, d = toy()
    res = sim.simulate(rows, pd.DataFrame({"date": [d[0]], "sid": ["A"], "weight": [0.5]}),
                       cost=sim.flat(0.001), capital=10_000)
    f = res.fills
    assert list(f["date"]) == [d[1]] and f["price"].item() == 101.0
    assert f["shares"].item() == 50                                # floor(0.5 × 10 000 / 100)
    assert f["cost"].item() == pytest.approx(50 * 101 * 0.001)
    assert res.nav[d[2]] == pytest.approx(10_000 - 50 * 1 - 5.05)


def test_upper_lock_blocks_a_buy_until_it_clears():
    rows, d = toy()
    rows["upper_lock"] = rows.index.isin([1, 2])
    res = sim.simulate(rows, pd.DataFrame({"date": [d[0]], "sid": ["A"], "weight": [1.0]}), capital=10_000)
    assert res.fills["date"].min() == d[3]                         # nothing on the two locked days


def test_participation_cap_splits_a_large_order():
    rows, d = toy(n=8)
    rows["value"] = 101.0 * 300                                    # 300 shares trade a day; 10% = 30
    res = sim.simulate(rows, pd.DataFrame({"date": [d[0]], "sid": ["A"], "weight": [1.0]}), capital=10_000)
    assert list(res.fills["shares"]) == [30, 30, 30, 8, 1]        # then cash, less a 0.2% margin for charges, runs out
    assert res.holdings["A"] == 99


def test_split_scales_shares_and_dividend_is_paid_in_cash():
    rows, d = toy(n=5)
    rows.loc[3:, ["close", "vwap"]] = 20.0
    events = pd.DataFrame({"sid": ["A", "A"], "ex_date": [d[3], d[4]], "f": [0.2, 1.0], "div": [0.0, 2.0]})
    res = sim.simulate(rows, pd.DataFrame({"date": [d[0]], "sid": ["A"], "weight": [0.5]}), events=events,
                       capital=10_000)
    assert res.holdings["A"] == 250
    assert res.nav[d[4]] == pytest.approx(10_000 - 50 * 1 + 250 * 2.0)   # bought at 101, marked at 100 then 20×5


def test_a_stock_that_stops_trading_is_realised_at_a_haircut():
    rows, d = toy(n=30)
    rows = rows[(rows.index <= 2) | (rows["sid"] != "A")]
    rows = pd.concat([rows, pd.DataFrame({"sid": "B", "date": d, "close": 10.0, "vwap": 10.0, "value": 1e9})])
    res = sim.simulate(rows, pd.DataFrame({"date": [d[0]], "sid": ["A"], "weight": [0.5]}), capital=10_000,
                       delist_after=20)
    last = res.fills.iloc[-1]
    assert last["why"] == "delisted" and last["date"] == d[22] and last["price"] == pytest.approx(70.0)
    assert "A" not in res.holdings


# --- simulator on the synthetic panel --------------------------------------------------------------------

@pytest.mark.parametrize("k", [1, 2, 3, 5, 6])   # split, bonus, rights, consolidation, demerger
def test_buy_and_hold_through_a_corporate_action_tracks_the_true_return(raw, panel, tables, k):
    sid = synth.isin(k)
    rows = raw[raw["sid"] == sid]
    res = sim.simulate(rows, pd.DataFrame({"date": [rows["date"].iloc[0]], "sid": [sid], "weight": [1.0]}),
                       events=panel.events, fill="close", whole_shares=False, delist_after=None)
    tr = tables["truth"].query("security == @sid").set_index("date")["tr"]
    assert np.allclose(res.nav / res.nav.iloc[0], tr / tr.iloc[0], rtol=2e-4)


@pytest.fixture(scope="module")
def run(panel, raw, lk):
    adj = panel.get(adjust="price")
    px = adj.pivot(index="date", columns="sid", values="close")
    val = adj.pivot(index="date", columns="sid", values="value")
    tg = baselines.m6(px, val, ranks=(0, 40), top=10, min_value=0, min_history=120)
    rows = (raw.merge(lk[["sid", "date", "upper_lock", "lower_lock"]], on=["sid", "date"])
            .merge(sim.frictions(adj), on=["sid", "date"]))
    model = CostModel.load(ROOT / "config/nse_costs.toml")
    return tg, rows, model, sim.simulate(rows, tg, events=panel.events, cost=sim.nse(model), capital=1e7)


def test_m6_on_the_synthetic_panel_trades_only_the_next_session_within_the_rules(run):
    tg, rows, model, res = run
    f = res.fills[res.fills["why"] == "order"]
    assert len(f) and (res.nav > 0).all()
    sessions = pd.Index(sorted(rows["date"].unique()))
    first_after = {d: sessions[sessions.get_loc(d) + 1] for d in tg["date"].unique()}
    assert not f["date"].isin(tg["date"].unique()).any()            # never on the signal day
    assert set(first_after.values()) <= set(f["date"])
    j = f.merge(rows, on=["sid", "date"], suffixes=("", "_row"))
    assert not (j["upper_lock"] & (j["side"] == "buy")).any() and not (j["lower_lock"] & (j["side"] == "sell")).any()
    assert ((j["price"] / j["vwap"] - 1) * np.where(j["side"] == "buy", 1, -1) >= 0).all()   # slippage hurts
    assert (j["shares"] * j["vwap"] <= 0.10 * j["value_row"] + j["vwap"]).all()
    want = sum(model.charges(s, v, d.date()).total for s, v, d in zip(f["side"], f["value"], f["date"]))
    assert f["cost"].sum() == pytest.approx(want)


def test_null_composite_picks_only_eligible_names(panel, raw, lk):
    tot = panel.get(adjust="total")
    px = tot.pivot(index="date", columns="sid", values="close")
    el = universe.eligible(raw, lk, min_value=5e7).pivot(index="date", columns="sid", values="eligible")
    tg = baselines.null_composite(px, el.reindex_like(px), top=5, min_months=12)
    assert len(tg) and tg.groupby("date").size().max() <= 5
    chosen = tg.merge(el.stack().rename("ok").reset_index(), on=["date", "sid"])
    assert chosen["ok"].all()


# --- golden test against the legacy M6 study (local only: eod2_data is never in CI) -----------------------

@pytest.mark.skipif(not EOD2.is_dir(), reason="eod2_data not on this machine")
def test_engine_reproduces_the_legacy_m6_series():
    sys.path.insert(0, str(ROOT / "scripts/research"))
    from momentum_gold_study import m6_and_ew
    from swingbot.momentum import load
    px, val = load(EOD2)
    me = baselines.month_ends(px)
    legacy, _ = m6_and_ew(px, val, me)
    rows = px.ffill(limit=5).loc[me].rename_axis(index="date", columns="sid").stack().rename("close").reset_index()
    res = sim.simulate(rows, baselines.m6(px, val, me), fill="close", cost=sim.flat(0.002), whole_shares=False,
                       delist_after=None, capital=1.0)
    new = res.nav.pct_change().reindex(legacy.index)
    assert new.notna().all()
    assert (new - legacy).abs().max() < 0.0005                      # the P2 bar: within 0.05% a month
