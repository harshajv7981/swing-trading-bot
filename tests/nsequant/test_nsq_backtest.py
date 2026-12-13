"""`nsq backtest m6` on the synthetic panel: outputs, benchmark alignment, determinism, legacy wiring.

The TRI here is a made-up series; nothing in this file is NSE data.
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nsequant import backtest, cli, synth
from nsequant.portfolio.costs import CostModel
from nsequant.store import asof, bronze

ROOT = Path(__file__).resolve().parents[2]
COSTS = ROOT / "config/nse_costs.toml"
DAYS = pd.bdate_range(synth.START, synth.END)
TRI_FROM = "2024-11-01"     # the made-up benchmark starts after M6's first picks
SMALL = ["--ranks", "0", "40", "--top", "10", "--min-value", "0", "--min-history", "120"]


def made_up_tri() -> pd.DataFrame:
    d = DAYS[DAYS >= TRI_FROM]
    rng = np.random.default_rng(1)
    tri = pd.DataFrame({"date": d, "index": backtest.DEFAULT_BENCHMARK, "kind": "tri",
                        "close": 1000 * np.cumprod(1 + rng.normal(0.0005, 0.01, len(d)))})
    for c in ("open", "high", "low", "pe", "pb", "div_yield"):
        tri[c] = np.nan
    return tri


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    root = tmp_path_factory.mktemp("store")
    t = synth.generate()
    bronze.write(t["bhav"].assign(trades=(t["bhav"]["volume"] // 50).clip(lower=1)), root / "bronze")
    bronze.write_indices(made_up_tri(), root / "bronze")
    t["corp_actions"].to_csv(root / "ledger.csv", index=False)
    return root


def nsq(store, out, *extra):
    args = ["backtest", "m6", str(store / "bronze"), "--ledger", str(store / "ledger.csv"), "--out", str(out),
            "--costs", str(COSTS), *SMALL, *extra]
    assert cli.main(args) == 0
    return out


@pytest.fixture(scope="module")
def out(store, tmp_path_factory):
    return nsq(store, tmp_path_factory.mktemp("run"))


def monthly(folder) -> pd.DataFrame:
    return pd.read_csv(folder / "monthly.csv", index_col="date", parse_dates=["date"])


def test_outputs_and_manifest(out, store):
    for name in ("monthly.csv", "fills.csv", "targets.csv", "summary.json", "run_manifest.json"):
        assert (out / name).is_file(), name
    man = json.loads((out / "run_manifest.json").read_text())
    summary = json.loads((out / "summary.json").read_text())
    assert summary["run_id"] == man["run_id"]
    assert man["configs"] == {str(COSTS): backtest.hashlib.sha256(COSTS.read_bytes()).hexdigest()}
    bronze_files = sorted((store / "bronze").glob("bronze_*.parquet"))
    assert set(man["data"]) == {f"bronze/{f.name}" for f in bronze_files} | {"ledger", "indices"}
    assert man["params"]["ranks"] == [0, 40] and man["params"]["top"] == 10
    assert summary["params"] == man["params"]


def test_monthly_series_follows_the_nav_and_the_fills(out):
    m = monthly(out)
    fills = pd.read_csv(out / "fills.csv", parse_dates=["date"])
    targets = pd.read_csv(out / "targets.csv", parse_dates=["date"])
    first = targets["date"].min()
    assert m.index[0] > first and m.index[0].to_period("M") == first.to_period("M") + 1
    assert (targets.groupby("date").size() == 10).all()
    nav = m["nav"]
    assert np.allclose(m["m6"].iloc[1:], (nav / nav.shift() - 1).iloc[1:])
    assert m[["m6", "m6_close"]].notna().all().all()
    assert m["costs"].sum() == pytest.approx(fills["cost"].sum())
    assert m["traded"].sum() == pytest.approx(fills["value"].sum())
    assert 0.4 < m["turnover"].iloc[0] <= 0.5                  # the first month buys the book from cash
    assert not fills["date"].isin(targets["date"]).any()       # never on the signal day
    assert list(m["month"]) == [str(p) for p in m.index.to_period("M")]


def test_benchmark_is_month_end_to_month_end_and_missing_before_it_starts(out):
    m = monthly(out)
    col = backtest.column(backtest.DEFAULT_BENCHMARK)
    tri = made_up_tri().set_index("date")["close"]
    me = m.index
    have = m[col].dropna()
    assert have.index[0].to_period("M") == pd.Period(TRI_FROM, "M") + 1    # its first month needs a prior month-end
    assert m.loc[:TRI_FROM, col].isna().all()
    for d in have.index:
        prev = me[me.get_loc(d) - 1]
        assert have[d] == pytest.approx(tri.asof(d) / tri.asof(prev) - 1)
    common = json.loads((out / "summary.json").read_text())["common_window"]
    assert common["months"] == len(have)
    assert common["m6_vs"][col]["months"] == len(have)


def test_the_same_inputs_give_the_same_run_id_and_bytes(out, store, tmp_path):
    again = nsq(store, tmp_path / "again")
    assert (json.loads((again / "run_manifest.json").read_text())["run_id"]
            == json.loads((out / "run_manifest.json").read_text())["run_id"])
    for name in ("monthly.csv", "fills.csv", "targets.csv"):
        assert (again / name).read_bytes() == (out / name).read_bytes(), name


def test_start_and_end_bound_the_run_and_change_the_run_id(out, store, tmp_path):
    cut = nsq(store, tmp_path / "cut", "--start", "2025-01-01", "--end", "2026-06-30", "--no-benchmark")
    m = monthly(cut)
    assert m.index[0] == pd.Timestamp("2025-02-28") and m.index[-1] == pd.Timestamp("2026-06-30")
    assert backtest.column(backtest.DEFAULT_BENCHMARK) not in m.columns
    targets = pd.read_csv(cut / "targets.csv", parse_dates=["date"])
    assert targets["date"].min() == pd.Timestamp("2025-01-31") and targets["date"].max() < pd.Timestamp("2026-06-30")
    assert (json.loads((cut / "run_manifest.json").read_text())["run_id"]
            != json.loads((out / "run_manifest.json").read_text())["run_id"])


def test_missing_benchmark_data_is_an_error(store, tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["backtest", "m6", str(store / "bronze"), "--ledger", str(store / "ledger.csv"),
                  "--out", str(tmp_path), "--costs", str(COSTS), *SMALL, "--benchmark", "NIFTY 500"])


def test_legacy_column_reproduces_the_close_mode_run_on_the_same_stocks(store, tmp_path, monkeypatch):
    """eod2_data-style files holding every synthetic stock: legacy M6 and m6_close must agree,
    so the runner lines the legacy series up with its own months (the golden test's bar, 0.05%)."""
    panel = asof.Panel(bronze.read(store / "bronze"), pd.read_csv(store / "ledger.csv", parse_dates=["ex_date"]))
    adj = panel.get(adjust="price")
    eod2 = tmp_path / "eod2"
    eod2.mkdir()
    for sid, g in adj[adj["series"] == "EQ"].groupby("sid"):
        pd.DataFrame({"Date": g["date"].dt.strftime("%Y-%m-%d"), "Close": g["close"],
                      "Volume": g["value"] / g["close"], "Series": "EQ"}).to_csv(eod2 / f"{sid}.csv", index=False)
    sys.path.insert(0, str(ROOT / "scripts/research"))
    import momentum_gold_study as legacy_study
    for k, v in {"LO": 0, "HI": 40, "TOP": 10, "MIN_VALUE": 0}.items():
        monkeypatch.setattr(legacy_study, k, v)
    p = backtest.M6Params(ranks=(0, 40), top=10, min_value=0, min_history=260, benchmarks=())
    res = backtest.run_m6(panel, CostModel.load(COSTS), p, legacy=backtest.legacy_m6(eod2, None))
    m = res["monthly"].dropna(subset=["legacy_m6"])
    assert len(m) >= 12
    assert (m["m6_close"] - m["legacy_m6"]).abs().max() < 0.0005
    assert res["summary"]["common_window"]["m6_close_vs_legacy_m6"]["months"] == len(m)
