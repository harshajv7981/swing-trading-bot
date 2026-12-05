"""Phase 1: raw files → bronze → security master → as-of adjusted panel → reconciliation gate."""

import numpy as np
import pandas as pd
import pytest

from nsequant import synth
from nsequant.ingest import bhavcopy
from nsequant.store import asof, bronze, reconcile

DAYS = pd.bdate_range(synth.START, synth.END)


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


@pytest.fixture(scope="module")
def raw(tables, tmp_path_factory):
    folder = tmp_path_factory.mktemp("raw")
    synth.write_raw(tables["bhav"], folder)
    return bhavcopy.ingest(bhavcopy.files(folder))


@pytest.fixture(scope="module")
def panel(raw, tables):
    return asof.Panel(raw, tables["corp_actions"])


def test_raw_files_parse_back_to_the_generated_rows(raw, tables):
    want = tables["bhav"].sort_values(["date", "isin"], ignore_index=True)
    got = raw.sort_values(["date", "isin"], ignore_index=True)
    assert len(got) == len(want)
    for c in ("date", "isin", "symbol", "series"):
        assert (got[c].to_numpy() == want[c].to_numpy()).all(), c
    for c in ("open", "high", "low", "close", "prev_close", "volume", "value"):
        assert np.allclose(got[c], want[c]), c
    assert np.allclose(got["vwap"], want["vwap"], rtol=1e-3)     # value / volume, not the generator's vwap
    eq = got["series"] == "EQ"
    assert np.array_equal(got.loc[eq, "deliv_qty"], want.loc[eq, "deliv_qty"])
    assert got.loc[~eq, "deliv_qty"].isna().all()                  # NSE prints "-" outside EQ


def test_ingest_refuses_the_same_session_twice(tables, tmp_path):
    paths = synth.write_raw(tables["bhav"][tables["bhav"]["date"] == DAYS[300]], tmp_path)
    cm = [p for p in paths if "sec_bhavdata" not in str(p)]
    with pytest.raises(ValueError):
        bhavcopy.ingest(cm + cm)


def test_bronze_roundtrip_and_a_reingested_session_replaces_the_old_one(raw, tmp_path):
    bronze.write(raw, tmp_path)
    back = bronze.read(tmp_path).sort_values(["date", "isin", "series"], ignore_index=True)
    assert len(back) == len(raw) and np.allclose(back["close"], raw.sort_values(
        ["date", "isin", "series"])["close"])
    day = raw[raw["date"] == DAYS[10]].assign(close=1.0)
    bronze.write(day, tmp_path)
    again = bronze.read(tmp_path)
    assert len(again) == len(raw)
    assert (again.loc[again["date"] == DAYS[10], "close"] == 1.0).all()


def test_master_links_isin_changes_and_keeps_renames_delistings_and_spinoffs_apart(panel):
    h = panel.handoffs
    assert set(zip(h["old_isin"], h["isin"])) == {(synth.isin(1), synth.isin(1, 2)),
                                                  (synth.isin(5), synth.isin(5, 2))}
    assert h["explained"].all()
    m = panel.master
    assert m["sid"].nunique() == 61
    k, t, new = synth.RENAME
    renamed = m[m["sid"] == synth.isin(k)]
    assert list(renamed["symbol"]) == [f"SYN{k:03d}", new]
    assert renamed["valid_from"].iloc[1] == DAYS[t]
    assert m.loc[m["isin"] == synth.isin(60), "sid"].item() == synth.isin(60)   # the demerged child
    assert m.loc[m["sid"] == synth.isin(synth.DELIST[0]), "valid_to"].max() == DAYS[synth.DELIST[2]]


def test_total_adjusted_closes_track_the_true_total_return(panel, tables):
    adj = panel.get(adjust="total")
    t = tables["truth"].rename(columns={"security": "sid"})
    b = adj.merge(t[["date", "sid", "tr"]], on=["date", "sid"])
    assert len(b) == len(adj)
    ratio = b["close"] / b["tr"]
    spread = ratio.groupby(b["sid"]).agg(lambda r: r.max() / r.min() - 1)
    assert (spread < 2e-4).all(), spread[spread >= 2e-4]   # demerger open is rounded to the paisa


def test_price_adjustment_leaves_dividends_in_and_shares_move_the_other_way(panel, tables):
    raw, price = panel.get(adjust="none"), panel.get(adjust="price")
    sid = synth.isin(1)                              # the 1→5 split
    ex = tables["corp_actions"].query("type == 'split'")["ex_date"].item()
    r, p = (x[(x["sid"] == sid) & (x["date"] < ex)] for x in (raw, price))
    assert np.allclose(p["close"], r["close"] * 0.2) and np.allclose(p["volume"], r["volume"] * 5)
    div_sid = synth.isin(4)
    assert np.allclose(price.loc[price["sid"] == div_sid, "close"], raw.loc[raw["sid"] == div_sid, "close"])


def test_asof_sees_neither_later_rows_nor_later_splits(panel, tables):
    ex = tables["corp_actions"].query("type == 'split'")["ex_date"].item()
    before = ex - pd.Timedelta(days=1)
    seen = panel.get(asof=before, adjust="total")
    assert seen["date"].max() <= before
    raw = panel.get(asof=before, adjust="none")
    one = seen["sid"] == synth.isin(1)
    assert np.allclose(seen.loc[one, "close"], raw.loc[raw["sid"] == synth.isin(1), "close"])


def test_gate_passes_on_the_synthetic_panel(panel):
    r = reconcile.check(panel, canaries={"SYN008": str(DAYS[synth.DELIST[2]].date()), "SYN007N": None})
    assert r["passed"], r
    assert r["securities"] == 61 and r["events"] == 7


def test_gate_fails_without_the_split_row(raw, tables):
    ca = tables["corp_actions"]
    r = reconcile.check(asof.Panel(raw, ca[ca["type"] != "split"]))
    assert not r["gates"]["isin_changes_explained"] and not r["gates"]["no_unexplained_jumps"]
    assert not r["passed"]


def test_gate_fails_on_a_wrong_bonus_ratio(raw, tables):
    ca = tables["corp_actions"].copy()
    ca.loc[ca["type"] == "bonus", "ratio_num"] = 3          # 3:1 instead of 1:1
    r = reconcile.check(asof.Panel(raw, ca))
    assert not r["gates"]["event_factors_plausible"] and not r["passed"]


def test_gate_fails_when_a_canary_is_missing_or_ends_early(panel):
    r = reconcile.check(panel, canaries={"NOSUCH": None, "SYN008": str(DAYS[400].date())})
    assert not r["gates"]["canaries_present"]
    assert r["canaries"]["NOSUCH"]["last_seen"] is None


def test_cli_ingest_then_check(tables, tmp_path, capsys):
    from nsequant import cli
    synth.write_raw(tables["bhav"], tmp_path / "raw")
    tables["corp_actions"].to_csv(tmp_path / "ca.csv", index=False)
    assert cli.main(["ingest", str(tmp_path / "raw"), str(tmp_path / "bronze")]) == 0
    capsys.readouterr()
    assert cli.main(["check", str(tmp_path / "bronze"), "--ledger", str(tmp_path / "ca.csv"),
                     "--canary", f"SYN008={DAYS[synth.DELIST[2]].date()}"]) == 0
    assert '"passed": true' in capsys.readouterr().out
    assert cli.main(["check", str(tmp_path / "bronze"), "--ledger", str(tmp_path / "ca.csv"),
                     "--canary", "NOSUCH"]) == 1


def test_na_is_a_series_code_not_a_missing_value():
    row = dict.fromkeys(synth.UDIFF_HEADER, "")
    row.update(TradDt="2025-01-02", FinInstrmTp="STK", ISIN="INE000A07AA1", TckrSymb="ABCNCD", SctySrs="NA",
               OpnPric="1000", HghPric="1001", LwPric="999", ClsPric="1000", PrvsClsgPric="1000",
               TtlTradgVol="10", TtlTrfVal="10000", TtlNbOfTxsExctd="2")
    kind, rows = bhavcopy.parse(",".join(row) + "\n" + ",".join(row.values()) + "\n")
    assert kind == "cm" and rows["series"].tolist() == ["NA"]


def test_a_delivery_position_file_gives_deliverables():
    mto = ("Security Wise Delivery Position - Compulsory Rolling Settlement\n10,MTO,02062014,441976900,0001364\n"
           "Trade Date <02-JUN-2014>,Settlement Type <N>\nRecord Type,Sr No,Name of Security,Quantity Traded,"
           "Deliverable Quantity(gross across client level),% of Deliverable Quantity to Traded Quantity\n"
           "20,1,20MICRONS,EQ,29888,8710,29.14\n20,2,ABC,BE,100,100,100.00\n")
    kind, rows = bhavcopy.parse(mto)
    assert kind == "full" and rows.values.tolist() == [
        [pd.Timestamp("2014-06-02"), "20MICRONS", "EQ", 8710.0], [pd.Timestamp("2014-06-02"), "ABC", "BE", 100.0]]


@pytest.mark.parametrize("stamp", ["13-JUL-2020", "13-Jul-20"])
def test_old_bhavcopy_dates_with_a_two_digit_year(stamp):
    row = dict.fromkeys(bhavcopy.OLD, "1")
    row.update(TIMESTAMP=stamp, ISIN="INE000A01010", SYMBOL="ABC", SERIES="EQ")
    kind, rows = bhavcopy.parse(",".join(row) + "\n" + ",".join(row.values()) + "\n")
    assert kind == "cm" and rows["date"].tolist() == [pd.Timestamp("2020-07-13")]


def test_adjusting_works_when_deliverables_are_missing():
    # the archive bhavcopy has no deliverables: deliv_qty arrives as None objects
    b = pd.DataFrame({"date": pd.to_datetime(["2024-01-01", "2024-01-02"]), "isin": "X", "symbol": "X", "series": "EQ",
                      "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "prev_close": 10.0, "volume": 5,
                      "value": 50.0, "trades": 1, "vwap": 10.0, "deliv_qty": [None, None]})
    led = pd.DataFrame({"isin": ["X"], "ex_date": ["2024-01-02"], "type": ["split"], "ratio_num": [2],
                        "ratio_den": [1], "cash": [None], "new_isin": [None]})
    out = asof.Panel(b, led).get()
    assert out["close"].tolist() == [5.0, 10.0] and out["volume"].tolist() == [10.0, 5.0]


def _rows(isin, symbol, closes, days, series="EQ"):
    # prev_close is NSE's: the last close it printed, never re-based for an ex-date
    return pd.DataFrame({"date": days, "isin": isin, "symbol": symbol, "series": series,
                         "open": closes, "high": closes, "low": closes, "close": closes,
                         "prev_close": [closes[0], *closes[:-1]], "volume": 100, "value": 1e6, "trades": 1,
                         "vwap": closes, "deliv_qty": None})


def test_jump_gate_flags_falls_that_look_like_missed_actions_only(tmp_path):
    d = pd.bdate_range("2024-01-01", periods=4)
    b = pd.concat([
        _rows("INE00000UP11", "UP", [100.0, 100, 150, 150], d),          # a real rally
        _rows("INE00000BN11", "BONUS", [100.0, 100, 50, 50], d),         # a 1:1 bonus not in the ledger
        _rows("INE00000PY11", "PENNY", [0.10, 0.10, 0.05, 0.05], d),     # one price tick
        _rows("INE00000HT11", "HALT", [100.0, 40, 40], d[[0, 2, 3]]),    # back after a short halt, 60% down
        _rows("INF000000ET1", "GOLDETF", [3000.0, 3000, 30, 30], d),     # a fund-unit split
        _rows("INE00000BN20", "BONUS-RE", [5.0, 5, 2, 2], d, "BE"),      # a rights entitlement
    ], ignore_index=True)
    panel = asof.Panel(b)
    assert "BONUS-RE" not in set(panel.rows["symbol"])
    r = reconcile.check(panel)
    # NSE confirms HALT's fall, but an open 60% down could be a bonus missed while it was not trading
    assert [j[1] for j in r["unexplained_jumps"]] == ["BONUS", "HALT"] and r["jumps_accepted_as_real"] == 2
    (tmp_path / "allow.csv").write_text("id,date,check,reason\nINE00000BN11,2024-01-03,jump,checked by hand\n"
                                       "INE00000HT11,2024-01-03,jump,checked by hand\n")
    r = reconcile.check(panel, allow=reconcile.load_allow(tmp_path / "allow.csv"))
    assert r["gates"]["no_unexplained_jumps"]
    (tmp_path / "bad.csv").write_text("id,date,check,reason\nINE00000BN11,2024-01-03,jump,\n")
    with pytest.raises(ValueError, match="reason"):
        reconcile.load_allow(tmp_path / "bad.csv")


def test_fund_isin_changes_are_not_share_actions():
    d = pd.bdate_range("2024-01-01", periods=4)
    b = pd.concat([_rows("INF000000ET1", "ETF", [10.0, 10], d[:2]), _rows("INF000000ET2", "ETF", [10.0, 10], d[2:]),
                   _rows("INE00000AA11", "AAA", [10.0, 10], d[:2]), _rows("INE00000AA29", "AAA", [10.0, 10], d[2:])],
                  ignore_index=True)
    r = reconcile.check(asof.Panel(b))
    assert [x[1] for x in r["unexplained_isin_changes"]] == ["INE00000AA29"]
    r = reconcile.check(asof.Panel(b), allow={("INE00000AA29", "2024-01-03")})
    assert r["gates"]["isin_changes_explained"]


def test_a_relisting_after_a_long_halt_passes_the_jump_gate():
    d = pd.bdate_range("2024-01-01", periods=12)
    b = _rows("INE00000RL11", "RELIST", [5.0, 5, 40], d[[0, 1, 11]])   # suspended, back at a new price
    b.loc[2, "prev_close"] = 1.0                                         # NSE's relisting placeholder
    b = pd.concat([b, _rows("INE00000AL11", "ALWAYS", [10.0] * 12, d)], ignore_index=True)   # the market kept trading
    r = reconcile.check(asof.Panel(b))
    assert r["gates"]["no_unexplained_jumps"] and r["jumps_accepted_as_real"] == 1


def test_an_opening_fall_past_the_widest_band_is_flagged_even_inside_the_jump_limit():
    d = pd.bdate_range("2024-01-01", periods=4)
    b = pd.concat([
        _rows("INE00000BN11", "BONUS12", [90.0, 90, 60, 60], d),        # a 1:2 bonus not in the ledger: -33%
        _rows("INE00000LC11", "LOWERCKT", [90.0, 90, 72, 72], d),       # a 20% lower-circuit open
        _rows("INE00000SM11", "SMALL", [3.0, 3, 2, 2], d),              # under Rs 5: ticks
    ], ignore_index=True)
    r = reconcile.check(asof.Panel(b))
    assert [j[1] for j in r["unexplained_jumps"]] == ["BONUS12"]
    led = pd.DataFrame({"isin": ["INE00000BN11"], "ex_date": [d[2]], "type": ["bonus"], "ratio_num": [1.0],
                        "ratio_den": [2.0], "cash": [np.nan], "new_isin": [None]})
    assert reconcile.check(asof.Panel(b, led))["gates"]["no_unexplained_jumps"]
