"""Phase 5, run B: the risk model, the optimiser, the tax ledger and the weekly decision, on made-up data."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from nsequant import sim
from nsequant.portfolio import optimise, risk, tax, weekly
from nsequant.portfolio.costs import CostModel
from nsequant.validate import portfolio_study as study
from nsequant.validate.stats import nw_ols
from nsequant.validate.study import Config

T = pd.Timestamp


# ---------------------------------------------------------------- risk

def factor_returns(n=60, sessions=252, seed=0):
    rng = np.random.default_rng(seed)
    m = rng.normal(0, 0.01, sessions)
    beta, sd = rng.uniform(0.5, 1.5, n), rng.uniform(0.01, 0.02, n)
    style = rng.normal(0, 0.008, sessions)[:, None] * rng.normal(0, 1, n)
    return m[:, None] * beta + style + rng.normal(0, 1, (sessions, n)) * sd, m


def test_risk_model_forecasts_the_volatility_of_portfolios():
    r, m = factor_returns()
    model = risk.fit(r, m, np.ones(60, bool))
    rng = np.random.default_rng(1)
    for _ in range(5):
        w = rng.dirichlet(np.ones(60))
        assert model.vol(w) == pytest.approx((r @ w).std() * 252 ** 0.5, rel=0.1)


def test_a_stock_outside_the_core_does_not_change_the_others():
    r, m = factor_returns()
    core = np.arange(60) < 50
    a, b = risk.fit(r, m, core), risk.fit(r[:, :50], m, core[:50])
    np.testing.assert_allclose(a.root[:50], b.root, atol=1e-12)
    np.testing.assert_allclose(a.specific[:50], b.specific)
    w = np.zeros(60)
    w[55] = 1
    assert a.vol(w) == pytest.approx(r[:, 55].std() * 252 ** 0.5, rel=0.15)


def test_ledoit_wolf_shrinks_noise_a_lot_and_a_clear_structure_little():
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 1, (60, 9))
    off = lambda c: np.abs(c - np.diag(np.diag(c))).max()                       # noqa: E731
    assert off(risk.ledoit_wolf(noise)) < 0.3 * off(noise.T @ noise / 60)
    x = rng.normal(0, 1, (5000, 9)) * np.arange(1, 10)
    np.testing.assert_allclose(risk.ledoit_wolf(x), x.T @ x / 5000, atol=0.6)


# ---------------------------------------------------------------- optimiser

def problem(seed, n=60, **kw):
    rng = np.random.default_rng(seed)
    r, m = factor_returns(n, seed=seed)
    held = np.where(rng.random(n) < 0.35, rng.uniform(0.01, 0.09, n), 0.0)
    held *= min(1.0, 0.98 / held.sum())
    fixed = (held > 0) & (rng.random(n) < 0.1)
    d = dict(alpha=weekly.KAPPA * (rng.random(n) - 0.5) * 0.02, held=held,
             limit=np.where(rng.random(n) < 0.1, np.minimum(held, 0.06), rng.choice([0.06, 0.03], n)), fixed=fixed,
             sector=rng.integers(0, 7, n), buy=rng.uniform(0.001, 0.003, n), sell=rng.uniform(0.001, 0.02, n),
             impact=rng.uniform(0.001, 0.01, n), risk=risk.fit(r, m, np.ones(n, bool)), exposure=rng.uniform(0.3, 1.0))
    return optimise.Problem(**{**d, **kw})


@pytest.mark.parametrize("seed", range(12))
def test_limits_hold_before_and_after_tidying(seed):
    p = problem(seed)
    w, info = optimise.solve(p)
    assert info["status"] == "optimal" and p.broken(w) == []
    v = optimise.tidy(p, w)
    assert p.broken(v) == [] and v.sum() <= w.sum() + 1e-6
    small = (v > 0) & (v < optimise.SMALLEST - 1e-9) & ~p.fixed & (np.abs(v - p.held) > 1e-12)
    assert not small.any()


@pytest.mark.parametrize("seed", range(6))
def test_solution_satisfies_the_kkt_conditions(seed):
    p = problem(seed)
    w, y = optimise.solve(p)
    free = ~p.fixed
    t = (w - p.held)[free]
    vol = p.risk.vol(w)
    codes = {c: k for k, c in enumerate(np.unique(p.sector[free]))}
    assert all((np.atleast_1d(y[k]) >= -1e-7).all() for k in ("floor", "stock", "budget", "sector", "vol"))
    price = (y["stock"] - y["floor"] + y["budget"] + y["sector"][[codes[c] for c in p.sector[free]]]
             + y["vol"] * ((p.risk.root @ (p.risk.root.T @ w) + p.risk.specific * w)[free] / vol))
    net = p.alpha[free] - price                                                 # marginal gain before trading costs
    up = p.buy[free] + 1.5 * p.impact[free] * np.sqrt(t.clip(0))
    down = p.sell[free] + 1.5 * p.impact[free] * np.sqrt((-t).clip(0))
    moved = 1e-5
    np.testing.assert_allclose(net[t > moved], up[t > moved], atol=2e-5)
    np.testing.assert_allclose(net[t < -moved], -down[t < -moved], atol=2e-5)
    idle = np.abs(t) <= moved
    assert (net[idle] <= up[idle] + 5e-5).all() and (net[idle] >= -down[idle] - 5e-5).all()
    for dual, slack in ((y["floor"], w[free]), (y["stock"], (p.limit - w)[free]), (y["budget"], p.budget - w.sum()),
                        (y["vol"], p.vol_cap - vol)):
        assert np.abs(dual * slack).max() < 1e-6                                # a limit has a price only if it binds


def test_no_feasible_move_does_better():
    rng = np.random.default_rng(9)
    p = problem(3)
    w, _ = optimise.solve(p)
    best = p.objective(w)
    tried = 0
    for _ in range(3000):
        v = np.clip(w + rng.normal(0, 0.01, len(w)) * (rng.random(len(w)) < 0.1), 0, None)
        v[p.fixed] = p.held[p.fixed]
        if not p.broken(v, 0):
            tried += 1
            assert p.objective(v) <= best + 1e-8
    assert tried > 100


def test_a_locked_holding_over_the_limits_is_kept_and_nothing_is_added():
    n = 60
    held = np.zeros(n)
    held[0], held[1] = 0.40, 0.30
    fixed = np.arange(n) == 0
    p = problem(1, held=held, fixed=fixed, sector=np.r_[0, np.ones(n - 1, int)], exposure=0.35, limit=np.full(n, 0.06))
    w = optimise.tidy(p, optimise.solve(p)[0])
    assert w[0] == 0.40 and p.broken(w) == [] and w[1:].sum() < 1e-6


# ---------------------------------------------------------------- tax

def test_a_worked_financial_year():
    """Bought 1 Apr 2016: 1,000 at 100; 1 Dec 2016: 1,000 at 200. Sold 1 Jun 2017: 1,500 at 400.
    First 1,000 held 14 months: long gain 3,00,000. Next 500 held 6 months: short gain 1,00,000.
    Dividend 10,000. Tax: 13% of (3,00,000 − 1,25,000) = 22,750; 20.8% of 1,00,000 = 20,800; 3,120."""
    b = tax.Ledger()
    b.trade("A", 1000, 100.0, T("2016-04-01"))
    b.trade("A", 1000, 200.0, T("2016-12-01"))
    b.trade("A", -1500, 400.0, T("2017-06-01"))
    b.dividends += 10_000
    assert (b.long, b.short) == (300_000, 100_000)
    assert b.due() == pytest.approx(22_750 + 20_800 + 3_120)
    assert b.settle(T("2018-03-28")) == pytest.approx(46_670) and b.due() == 0
    assert b.lots["A"] == [[T("2016-12-01"), 500, 200.0]]


def test_set_off_and_losses_carried_forward():
    assert tax.assess(-50_000, 300_000, 0, [])[0] == pytest.approx(0.13 * 125_000)     # short loss against long gain
    assert tax.assess(100_000, -300_000, 0, [])[0] == pytest.approx(20_800)            # a long loss waits for long gains
    b = tax.Ledger()
    b.short, b.long = -80_000, -40_000
    assert b.settle(T("2016-03-31")) == 0 and b.carried == [(2015, 80_000, 40_000)]
    b.short, b.long = 50_000, 200_000                                                   # 50k + 30k of the short loss, 40k
    assert b.due() == pytest.approx(0.13 * (200_000 - 30_000 - 40_000 - 125_000))
    b.short = b.long = 0.0
    for year in range(2017, 2024):
        b.settle(T(f"{year}-03-31"))
        assert b.carried
    b.settle(T("2024-03-31"))                                                           # the eighth year after 2015-16 is over
    assert b.carried == []


def test_twelve_months_are_up_the_day_after_the_anniversary():
    for sold, kind in (("2017-04-03", "short"), ("2017-04-04", "long")):
        b = tax.Ledger()
        b.trade("A", 10, 100.0, T("2016-04-03"))
        b.trade("A", -10, 150.0, T(sold))
        assert getattr(b, kind) == 500


def test_a_split_keeps_cost_and_date_and_overselling_is_an_error():
    b = tax.Ledger()
    b.trade("A", 10, 1000.0, T("2016-04-01"))
    b.split("A", 0.2)
    assert b.lots["A"] == [[T("2016-04-01"), 50, 200.0]]
    with pytest.raises(ValueError, match="more A"):
        b.trade("A", -51, 200.0, T("2016-05-01"))


def test_waiting_saves_only_on_gains_about_to_turn_long_term():
    b = tax.Ledger()
    b.trade("A", 100, 100.0, T("2016-04-01"))
    b.trade("A", 100, 100.0, T("2016-09-01"))
    at = lambda d, px=200.0: b.waiting_saves("A", px, T(d))                             # noqa: E731
    assert at("2017-03-15") == pytest.approx(0.078 * 100 * 100 / (200 * 200))          # only the first lot, spread over both
    assert at("2017-02-01") == at("2017-04-02") == at("2017-03-15", 90.0) == 0


# ---------------------------------------------------------------- the simulator's hooks

def flat_prices(days, **px):
    return pd.concat([pd.DataFrame({"sid": s, "date": days, "close": v, "vwap": v, "value": 1e12}) for s, v in px.items()],
                     ignore_index=True)


def test_nav_is_after_tax_which_is_paid_in_march_and_on_the_last_day():
    days = pd.bdate_range("2016-03-28", "2016-04-05")
    up = np.array([100.0, 100, 150, 150, 150, 150, 200])
    plan = {days[0]: {"A": 0.5}, days[2]: {"A": 0.25}}
    book = tax.Ledger()
    res = sim.simulate(flat_prices(days, A=up), capital=1e6, book=book,
                       decide=lambda d, nav, shares, last: (plan.get(d), []))
    # 5,000 bought at 100; 1.25M at the third close, a quarter of it is 2,083 shares; 2,917 sold at 150
    owed = 0.208 * 2917 * 50
    assert res.nav.iloc[2] == 1_250_000
    assert res.nav.iloc[3] == pytest.approx(1_250_000 - owed)                    # sold on 31 March: owed, then paid
    assert res.nav.iloc[4] == pytest.approx(res.nav.iloc[3])
    left = 0.208 * 2083 * 100
    assert res.nav.iloc[-1] == pytest.approx(1_250_000 + 2083 * 50 - owed - left)
    assert book.paid == pytest.approx(owed + left) and res.holdings == {"A": 2083}


def test_a_weight_that_means_keep_trades_nothing_and_exits_leave_other_orders():
    days = pd.bdate_range("2016-04-04", periods=12)
    rows = flat_prices(days, A=np.linspace(100, 173.7, 12), B=np.linspace(50, 31.3, 12))

    def decide(d, nav, shares, last):
        if d == days[0]:
            return {"A": 0.4, "B": 0.4}, []
        if d == days[9]:
            return None, ["B"]
        return {s: q * last[s] / nav for s, q in shares.items()}, []
    res = sim.simulate(rows, capital=1e6, decide=decide)
    assert list(zip(res.fills["sid"], res.fills["side"])) == [("A", "buy"), ("B", "buy"), ("B", "sell")] or \
        list(zip(res.fills["sid"], res.fills["side"])) == [("B", "buy"), ("A", "buy"), ("B", "sell")]
    with pytest.raises(ValueError, match="either"):
        sim.simulate(rows)


# ---------------------------------------------------------------- the weekly decision

COSTS = CostModel([{"from": date(2010, 1, 1), "stt": 0.001, "exchange": 3e-5, "sebi": 1e-6, "stamp_buy": 1.5e-4, "gst": 0.18}],
                  {"brokerage_pct": 0.0, "brokerage_max": 0.0, "dp_charge": 15.0})


@pytest.fixture(scope="module")
def world():
    """80 stocks over 460 sessions. Each has a slow drift that changes every 10 sessions and that the score knows."""
    rng = np.random.default_rng(5)
    days, sids = pd.bdate_range("2015-01-01", periods=460), [f"S{i:02d}" for i in range(80)]
    drift = np.repeat(rng.normal(0, 0.004, (46, 80)), 10, axis=0)
    r = drift + rng.normal(0, 0.012, (460, 80)) + rng.normal(0.0003, 0.007, (460, 1))
    px = pd.DataFrame(100 * np.exp(np.cumsum(r, axis=0)), index=days, columns=sids)
    long = px.rename_axis(index="date", columns="sid").stack().rename("close").reset_index()
    mid = np.exp(rng.normal(0, 0.002, len(long)))
    rows = long.assign(vwap=long["close"] * mid, high=long["close"] * 1.008, low=long["close"] * 0.992, value=2e9,
                       series="EQ", upper_lock=False, lower_lock=False)
    # the score at a week's first session sees the drift of the ten sessions after it, plus noise
    seen = pd.DataFrame(np.vstack([drift[1:], drift[-1:]]) + rng.normal(0, 0.003, (460, 80)), index=days, columns=sids)
    s = seen.rank(axis=1, pct=True).iloc[260::5]
    scores = s.rename_axis(index="date", columns="sid").stack().rename("s").reset_index()
    market = px.mean(axis=1)
    return rows, scores, market, pd.Series([f"sector {i % 8}" for i in range(80)], index=sids)


def play(rows, scores, market, sectors, *, taxed=True):
    full = rows.merge(sim.frictions(rows), on=["sid", "date"])
    data = weekly.Data.build(full, rows, market, sectors)
    book = tax.Ledger() if taxed else None
    pol = weekly.Weekly(data, scores, COSTS, book)
    res = sim.simulate(full[full["date"] >= scores["date"].min()], decide=pol, book=book, cost=sim.nse(COSTS), capital=1e7)
    return res, pol


@pytest.fixture(scope="module")
def played(world):
    return play(*world)


def test_weekly_portfolio_earns_from_a_planted_signal(world, played):
    res, pol = played
    r = res.nav.pct_change().dropna()
    assert r.mean() / r.std() * 252 ** 0.5 > 1
    log = pd.DataFrame(pol.log)
    assert (log["invested"] <= log["exposure"] + 1e-6).all() and (log["vol"] <= 0.16 * log["exposure"] + 1e-6).all()
    assert log["names"].max() <= 66 and log["names"].iloc[5:].min() >= 5


def test_one_session_later_is_not_better(world, played):
    rows, scores, market, sectors = world
    days = pd.DatetimeIndex(sorted(rows["date"].unique()))
    late = scores.assign(date=days[days.get_indexer(scores["date"]) + 1])
    sharpe = lambda res: (lambda r: r.mean() / r.std())(res.nav.loc[late["date"].min():].pct_change().dropna())  # noqa: E731
    assert sharpe(play(rows, late, market, sectors)[0]) <= sharpe(played[0]) + 0.01


def test_decisions_use_nothing_after_their_close(world, played):
    rows, scores, market, sectors = world
    cut = sorted(scores["date"].unique())[20]
    after = rows.loc[rows["date"] > cut, "date"].min()                          # nothing is decided on the last session
    short = play(rows[rows["date"] <= after], scores[scores["date"] <= cut], market.loc[:after], sectors)[1]
    assert short.log == played[1].log[:len(short.log)] and len(short.log) == 21


def test_locked_and_be_series_holdings_are_sold_and_one_lock_is_not_enough(world, played):
    rows, scores, market, sectors = world
    held = played[0].fills.query("side == 'buy'")["sid"].iloc[:3].tolist()
    days = pd.DatetimeIndex(sorted(rows["date"].unique()))
    start = days.get_loc(scores["date"].min())
    x = rows.copy()
    mark = lambda sid, i, col, v: x.__setitem__(col, x[col].mask((x["sid"] == sid) & x["date"].isin(days[i]), v))  # noqa: E731
    mark(held[0], [start + 2, start + 3], "lower_lock", True)
    mark(held[1], [start + 2], "lower_lock", True)
    mark(held[2], list(range(start + 2, start + 9)), "series", "BE")
    f = play(x, scores, market, sectors)[0].fills
    first = {s: f[(f["sid"] == s) & (f["side"] == "sell")]["date"].min() for s in held}
    assert first[held[0]] == days[start + 4] and first[held[2]] == days[start + 3]
    assert not first[held[1]] <= days[start + 4]


# ---------------------------------------------------------------- the study

def months(n=60):
    return pd.period_range("2015-01", periods=n, freq="M")


def test_newey_west_regression_recovers_a_planted_alpha():
    rng = np.random.default_rng(0)
    x = rng.normal(0, 1, (4000, 2))
    y = 0.1 + x @ [0.5, -0.2] + rng.normal(0, 1, 4000)
    b, t = nw_ols(y, x, lags=6)
    np.testing.assert_allclose(b, [0.1, 0.5, -0.2], atol=0.05)
    assert t[0] == pytest.approx(0.1 * 4000 ** 0.5, rel=0.35)
    x1 = np.column_stack([np.ones(4000), x])                                    # no lags: the White standard errors
    u = x1 * (y - x1 @ b)[:, None]
    inv = np.linalg.inv(x1.T @ x1)
    np.testing.assert_allclose(nw_ols(y, x, lags=0)[1], b / np.sqrt(np.diag(inv @ (u.T @ u) @ inv)))


def test_every_mark_is_needed():
    rng = np.random.default_rng(1)
    days = pd.bdate_range("2015-01-01", periods=1500)
    bench = pd.Series(rng.normal(0.0004, 0.01, 1500), index=days)
    good = bench * 0.3 + rng.normal(0.0015, 0.005, 1500)
    paths = pd.DataFrame({f"s{i}": good + rng.normal(0, 0.0005, 1500) for i in range(9)}, index=days)
    rf = pd.Series(0.0002, index=days)
    f = pd.DataFrame(rng.normal(0, 3, (90, 4)), columns=["MF", "SMB", "HML", "WML"]).assign(
        RF=0.4, Date=[str(m) for m in months(90)])
    table = pd.DataFrame({c: study.summary(paths[c], rf) for c in paths}).T
    ok = {"sharpe": 1.5}
    call = lambda table=table, null=ok, doubled=ok, n=111: study.gate(  # noqa: E731
        table, paths, bench, null, doubled, rf, f, n, 0.001)
    out = call()
    assert out["passes"] and len(out["marks"]) == 8 and all(m["passes"] for m in out["marks"].values())
    failed = lambda o: [k for k, m in o["marks"].items() if not m["passes"]]                               # noqa: E731
    assert failed(call(null={"sharpe": 99.0})) == ["8_paths_above_null"] and not call(null={"sharpe": 99.0})["passes"]
    assert failed(call(doubled={"sharpe": -1.0})) == ["7_sharpe_costs_doubled"]
    weak = table.assign(sharpe=[-1.0] * 3 + list(table["sharpe"][3:]))
    assert failed(call(table=weak)) == ["2_paths_above_benchmark", "8_paths_above_null"]


def test_the_whole_study_runs_the_same_on_one_process_and_two(world):
    rows, scores, market, sectors = world
    keep = sorted(scores["date"].unique())[:14]
    s = scores[scores["date"].isin(keep)]
    full = rows.merge(sim.frictions(rows), on=["sid", "date"])
    w = {"rows": full.loc[(full["date"] >= keep[0]) & (full["date"] <= keep[-1]), study.ROWS], "events": None, "costs": COSTS,
         "rf": pd.Series(0.0002, index=sorted(rows["date"].unique())), "data": weekly.Data.build(full, rows, market, sectors)}
    paths = s.rename(columns={"s": "s0"}).assign(s1=1 - s["s"], s2=s["s"].sample(frac=1, random_state=0).to_numpy())
    one = study.run(w, paths, s, s[s["date"] >= keep[4]])
    two = study.run(w, paths, s, s[s["date"] >= keep[4]], workers=2)
    pd.testing.assert_frame_equal(one["returns"], two["returns"])
    t = one["table"]["sharpe"]
    assert t["s0"] > t["s1"] and one["median"] == t.sort_values().index[1]
    runs = one["runs"]
    pd.testing.assert_series_equal(runs["null"]["returns"], runs["s0"]["returns"])       # the same scores, the same result
    assert len(runs["walk_forward"]["returns"]) < len(runs["s0"]["returns"])
    dear = study.play(w, s, times=2.0)["info"]                                            # on scores that know something
    assert dear["cagr"] < runs["s0"]["info"]["cagr"] and dear["turnover"] < runs["s0"]["info"]["turnover"]
    assert runs["five_crore"]["info"]["final_nav"] > 4 * runs[one["median"]]["info"]["final_nav"]


def test_walk_forward_scores_only_use_the_past(make_toy):
    cfg = Config(stage1={"ridge": {"weight": 1.0, "grid": [1.0], "inner_folds": 3}})
    ds = make_toy(n_dates=80, n_names=30)
    a = study.walk_forward(ds, cfg)
    changed = make_toy(n_dates=80, n_names=30)
    last = a["date"] < a["date"].max() - pd.Timedelta(days=60)
    late = changed.meta["date"] >= a.loc[last, "date"].max()
    changed.meta.loc[late, "y"] *= -1
    b = study.walk_forward(changed, cfg)
    pd.testing.assert_frame_equal(a[last], b[last])
    assert not a["s"].equals(b["s"]) and a["date"].min() > ds.meta["date"].min() + pd.Timedelta(days=52 * 7)
