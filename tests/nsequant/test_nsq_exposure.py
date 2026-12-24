"""Phase 5: the exposure rules, interest on cash and the stop check, on made-up prices."""

import numpy as np
import pandas as pd
import pytest

from nsequant import sim
from nsequant.portfolio import exposure as ex
from nsequant.validate import stopcheck

DAYS = pd.bdate_range("2015-01-01", periods=700)


def walk(daily_vol, seed=0, drift=0.0, days=DAYS):
    r = np.random.default_rng(seed).normal(drift, daily_vol, len(days))
    return pd.Series(r, index=days)


def test_volatility_target_scales_between_the_floor_and_one():
    calm = pd.Series(np.linspace(100, 200, len(DAYS)), index=DAYS)       # a rising index: no brake
    at = DAYS[[10, 600]]
    assert ex.exposure(walk(0.005), calm, at).tolist() == [1.0, 1.0]
    mid = ex.exposure(walk(0.02), calm, at)
    assert mid.iloc[0] == 1.0                                            # under 42 sessions of history
    assert mid.iloc[1] == pytest.approx(0.15 / (0.02 * 252 ** 0.5), rel=0.25)
    assert ex.exposure(walk(0.08), calm, at).iloc[1] == ex.FLOOR


def crash():
    """Calm and rising for 600 sessions, then a volatile fall."""
    r = pd.Series(0.0005, index=DAYS) + walk(0.002, 1)
    r.iloc[600:] = walk(0.03, 2, drift=-0.01).iloc[600:]
    return 100 * (1 + r).cumprod()


def test_bear_brake_needs_both_a_fall_and_high_volatility():
    m = crash()
    b = ex.bear(m)
    assert not b.iloc[:600].any() and b.iloc[-1]
    up = m.copy()
    up.iloc[600:] *= 10                                                  # as volatile, but higher than a year ago
    assert not ex.bear(up).iloc[-1]
    assert ex.exposure(walk(0.001), m, DAYS[[500, -1]]).tolist() == [1.0, ex.BRAKE]


def test_exposure_uses_nothing_after_the_decision_date():
    r, m, t = walk(0.02), crash(), DAYS[[300, 650]]
    full = ex.exposure(r, m, t)
    for d in t:
        assert ex.exposure(r.loc[:d], m.loc[:d], [d]).iloc[0] == full[d]


def test_cash_earns_the_rate_from_the_second_session():
    days = DAYS[:4]
    rows = pd.DataFrame({"sid": "A", "date": days, "close": 100.0, "vwap": 100.0, "value": 1e9})
    tg = pd.DataFrame({"date": [days[0]], "sid": ["A"], "weight": [0.5]})
    rate = pd.Series(0.01, index=days)
    nav = sim.simulate(rows, tg, capital=1000.0, cash_rate=rate).nav
    assert nav.tolist() == pytest.approx([1000.0, 1010.0, 1010.0 + 5.1, 1015.1 + 5.151])
    assert sim.simulate(rows, tg, capital=1000.0).nav.tolist() == [1000.0] * 4


def test_risk_free_rate_is_spread_over_the_months_sessions():
    f = pd.DataFrame({"Date": ["2015-01", "2015-02"], "RF": [0.6, 0.4]})
    days = DAYS[:42]
    rf = stopcheck.risk_free(f, days)
    assert rf.groupby(days.to_period("M")).sum().tolist() == pytest.approx([0.006, 0.004])
    with pytest.raises(ValueError, match="2015-03"):
        stopcheck.risk_free(f, DAYS[:60])


def test_a_missing_index_close_is_carried_from_the_session_before():
    m = pd.Series([1.0, 2.0, 3.0], index=DAYS[[0, 1, 3]])
    assert stopcheck.carry(m, DAYS[:4]).tolist() == [1.0, 2.0, 2.0, 3.0]
    assert stopcheck.carry(m, DAYS[:10]).isna().sum() == 1                # not older than 5 sessions


def test_stop_check_passes_good_scores_and_fails_bad_ones():
    rng = np.random.default_rng(3)
    sids = [f"S{i:02d}" for i in range(30)]
    drift = np.linspace(-0.001, 0.002, 30)                               # S29 is the best stock, S00 the worst
    noise = rng.normal(drift, 0.01, (len(DAYS), 30)) + rng.normal(0, 0.01, (len(DAYS), 1))   # own and market-wide
    px = pd.DataFrame(100 * np.exp(np.cumsum(noise, axis=0)), index=DAYS, columns=sids)
    rows = px.rename_axis(index="date", columns="sid").stack().rename("close").reset_index()
    rows = rows.assign(vwap=rows["close"], value=1e10, half_spread=0.5)  # a spread it must ignore
    weeks = DAYS[300::5]
    grid = pd.MultiIndex.from_product([weeks, sids], names=["date", "sid"]).to_frame(index=False)
    good = grid["sid"].str[1:].astype(float)
    market = px.mean(axis=1)
    rf = pd.Series(0.0001, index=DAYS)
    for sign, passes in ((1, True), (-1, False)):
        s = grid.assign(**{f"s{i}": sign * good for i in range(9)})
        out = stopcheck.run(s, rows, market, market, rf, top=5)
        assert out["gate"]["passes"] is passes and out["gate"]["of"] == 9
        assert len(out["returns"]) == len(DAYS) - 301
        assert (out["paths"]["above_benchmark"] == passes).all()
