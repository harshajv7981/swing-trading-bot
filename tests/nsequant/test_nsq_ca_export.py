"""NSE corporate-action CSV export → ledger (nsequant.ingest.corp_actions), offline."""

import math
from pathlib import Path

import pandas as pd
import pytest

from nsequant import cli
from nsequant.ingest import corp_actions as ca
from nsequant.store import corp_actions


@pytest.mark.parametrize("text, fv, want", [
    ("Dividend - Rs 9 Per Share", 10, [("dividend", 1, 1, 9.0)]),
    ("Interim Dividend - Re 1 Per Share", 10, [("dividend", 1, 1, 1.0)]),
    ("Interim Dividend - Rs 3 Per Share / Special Dividend - Rs 2.50 Per Share", 5,
     [("dividend", 1, 1, 3.0), ("dividend", 1, 1, 2.5)]),
    ("Annual General Meeting/Dividend - Rs.4 Per Share", 2, [("dividend", 1, 1, 4.0)]),
    ("Dividend - 25%", 10, [("dividend", 1, 1, 2.5)]),
    ("Bonus 1:1", 10, [("bonus", 1, 1, math.nan)]),
    ("Bonus 3:2", 10, [("bonus", 3, 2, math.nan)]),
    ("BONUS 1.5:1", 10, [("bonus", 1.5, 1, math.nan)]),
    ("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share", 10, [("split", 10, 1, math.nan)]),
    ("Fv Splt Frm Rs 10 To Re 1", 10, [("split", 10, 1, math.nan)]),
    ("Bonus 1:1 / Face Value Split From 10/- To Face Value 2/-", 10,
     [("bonus", 1, 1, math.nan), ("split", 10, 2, math.nan)]),
    ("Face Value Split Rs10/- To Re1/- Per Share", 10, [("split", 10, 1, math.nan)]),
    ("Dividend Rs - 2 Per Share", 10, [("dividend", 1, 1, 2.0)]),
    ("Interim Dividend - 3 Per Share", 10, [("dividend", 1, 1, 3.0)]),
    ("Bonus Issue 1 : 2", 10, [("bonus", 1, 2, math.nan)]),
    ("Dividend - Rs 3/- Per Share / Bonus - 1:2", 10, [("dividend", 1, 1, 3.0), ("bonus", 1, 2, math.nan)]),
    ("Scheme Of Arrangement - Bonus Debentures 1:1", 10, []),
    ("Rights Issue 1:4@ Premium Rs 20/-", 10, [("rights", 1, 4, 30.0)]),
    ("Rights : 1:5 At Par", 10, [("rights", 1, 5, 10.0)]),
    ("Interim Dividend", 10, []),
    ("Consolidation Of Shares From Re 1 Per Share To Rs 10 Per Share", 1, [("consolidation", 1, 10, math.nan)]),
    ("Rights 1:4 @ Premium Rs 245/-", 5, [("rights", 1, 4, 250.0)]),
    ("Rights 1:6 @ Rs 1257/-", 10, [("rights", 1, 6, 1257.0)]),
    ("Rights 9:77 Partly Paid @ Premium Rs 100/-", 10, [("rights", 9, 77, 110.0)]),
    ("Rights 7:10 @ Prm Rs 102/-", 10, [("rights", 7, 10, 112.0)]),
    ("RIGHTS 1:1 @ PRM RS 14/-", 10, [("rights", 1, 1, 24.0)]),
    ("Rights 2:7", 10, []),                                   # no price: needs a corrections row
    ("Demerger", 10, [("demerger", 1, 1, math.nan)]),
    ("Buy Back", 10, []),
    ("Annual General Meeting", 10, []),
])
def test_purpose_texts(text, fv, want):
    got = ca.purpose(text, fv)
    assert [(t, a, b) for t, a, b, _ in got] == [(t, a, b) for t, a, b, _ in want]
    assert all(c == w or (math.isnan(c) and math.isnan(w)) for (*_, c), (*_, w) in zip(got, want))


def test_export_to_ledger_maps_isins_and_feeds_check(tmp_path):
    d = pd.bdate_range("2024-01-01", periods=6)
    bronze = pd.DataFrame({
        "date": list(d) * 2, "series": "EQ",
        "symbol": ["ABC"] * 6 + ["OLDXYZ"] * 3 + ["XYZ"] * 3,          # XYZ was renamed, same ISIN
        "isin": ["INE000A01010"] * 4 + ["INE000A01028"] * 2 + ["INE111B01011"] * 6,   # old ISIN on the ex-date too
        "open": [100, 100, 100, 10, 10, 10] + [50] * 6, "close": [100, 100, 100, 10, 10, 10] + [50] * 6})
    exp = tmp_path / "exports"
    exp.mkdir()
    csv = ('﻿"SYMBOL","COMPANY NAME","SERIES","PURPOSE","FACE VALUE","EX-DATE","RECORD DATE"\n'
           '"ABC","Abc Ltd","EQ","Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share",'
           f'"10","{d[3]:%d-%b-%Y}","-"\n'
           f'"XYZ","Xyz Ltd","EQ","Dividend - Rs 2 Per Share","1","{d[1]:%d-%b-%Y}","-"\n'
           f'"XYZ","Xyz Ltd","EQ","Scheme Of Amalgamation","1","{d[5]:%d-%b-%Y}","-"\n'
           f'"GONE","Gone Ltd","EQ","Bonus 1:1","10","{d[2]:%d-%b-%Y}","-"\n'
           f'"XYZ","Xyz Ltd","EQ","Dividend - Rs.0125 Per Share","1","{d[5]:%d-%b-%Y}","-"\n')
    (exp / "2024.csv").write_text(csv)
    (exp / "2024_again.csv").write_text(csv)                      # overlapping exports are fine

    led, skipped = ca.ledger(ca.read_exports(exp), bronze)
    assert led[["isin", "type", "cash"]].values.tolist()[0] == ["INE111B01011", "dividend", 2.0]   # under its old symbol
    assert led[["isin", "type", "ratio_num", "ratio_den", "new_isin"]].values.tolist()[1] == \
        ["INE000A01010", "split", 10, 1, "INE000A01028"]
    assert len(led) == 2
    assert sorted(skipped["why"].str[:6]) == ["bonus:", "divide", "purpos"]

    (tmp_path / "bronze").mkdir()
    bronze.to_parquet(tmp_path / "bronze" / "bronze_2024.parquet", index=False)
    out = tmp_path / "ca.csv"
    assert cli.main(["ledger", str(exp), str(tmp_path / "bronze"), str(out)]) == 0
    assert corp_actions.load(out)["type"].tolist() == ["dividend", "split"]


def test_a_split_across_a_trading_gap_still_finds_both_isins():
    # GAP's new ISIN starts after a halt, so the master sees two securities; today's symbol
    # holder (the new one) has no history before the split
    d = pd.bdate_range("2024-01-01", periods=8)
    bronze = pd.DataFrame({"date": [*d[:2], *d[5:]], "series": "EQ", "symbol": "GAP",
                           "isin": ["INE222C01011"] * 2 + ["INE222C01029"] * 3, "close": [100.0, 100, 10, 10, 10]})
    exports = pd.DataFrame({"symbol": "GAP", "series": "EQ", "face_value": 10.0,
                            "purpose": ["Dividend - Rs 2 Per Share", "Face Value Split From Rs 10/- To Re 1/-"],
                            "ex_date": [d[1], d[2]]})
    led, skipped = ca.ledger(exports, bronze)
    assert led[["isin", "type", "new_isin"]].fillna("").values.tolist() == [
        ["INE222C01011", "dividend", ""], ["INE222C01011", "split", "INE222C01029"]]
    assert skipped.empty


def test_corrections_replace_export_rows_and_can_fix_the_factor(tmp_path):
    led = pd.DataFrame({"isin": ["INE111B01011", "INE111B01011"], "ex_date": pd.to_datetime(["2024-01-02", "2024-01-04"]),
                        "type": ["dividend", "split"], "ratio_num": [1.0, 10], "ratio_den": [1.0, 5], "cash": [2.0, None],
                        "new_isin": [None, None]})
    (tmp_path / "fix.csv").write_text(
        "# a comment line\n"
        "isin,ex_date,type,ratio_num,ratio_den,cash,new_isin,factor,source,note\n"
        "INE111B01011,2024-01-04,split,10,1,,INE111B01029,,company notice,ratio was 10:1 not 10:5\n"
        "INE111B01011,2024-01-03,demerger,,,,,0.4,newspaper,no pre-open price\n")
    out = ca.apply(led, ca.corrections(tmp_path / "fix.csv"))
    assert out[["type", "ratio_den", "factor"]].fillna(-1).values.tolist() == [
        ["dividend", 1.0, -1], ["demerger", -1, 0.4], ["split", 1.0, -1]]
    out.to_csv(tmp_path / "led.csv", index=False)
    loaded = corp_actions.load(tmp_path / "led.csv")
    d = pd.bdate_range("2024-01-01", periods=4)
    px = pd.DataFrame({"sid": "S", "date": d, "open": [100.0, 100, 30, 10], "close": [100.0, 100, 40, 10]})
    ev = corp_actions.factors(loaded, px, {"INE111B01011": "S", "INE111B01029": "S"})
    assert ev.set_index("types")["f"].round(3).to_dict() == {"dividend": 1.0, "demerger": 0.4, "split": 0.1}
    (tmp_path / "bad.csv").write_text("isin,ex_date,type,ratio_num,ratio_den,cash,new_isin,factor,source,note\n"
                                      "INE111B01011,2024-01-04,split,10,1,,,,,\n")
    with pytest.raises(ValueError, match="source and a note"):
        ca.corrections(tmp_path / "bad.csv")


def test_the_committed_corrections_file_loads():
    fixes = ca.corrections(Path(__file__).resolve().parents[2] / "config/ca_corrections.csv")
    assert len(fixes) and fixes["isin"].str.match(r"^IN[A-Z0-9]{10}$").all()


def test_face_value_is_worked_back_through_later_splits():
    # NSE's export mostly gives today's face value (Rs 1) for old rows, but sometimes the value then (10)
    exports = pd.DataFrame({"symbol": "TS", "series": "EQ", "face_value": [1.0, 10, 1, 1, 1], "ex_date": pd.to_datetime(
        ["2016-07-01", "2018-01-31", "2020-07-01", "2024-07-01", "2025-07-01"]), "purpose": [
        "Dividend - 100%", "Rights 4:25 @ Premium Rs 500/-", "Consolidation From Rs 5 To Rs 10",
        "Face Value Split From Rs 10/- To Re 1/-", "Dividend - Rs 3.60 Per Share"]})
    assert ca.face_value_then(exports).tolist() == [5.0, 5.0, 10.0, 1.0, 1.0]
    d = pd.bdate_range("2016-06-01", "2025-08-01")
    bronze = pd.DataFrame({"date": d, "series": "EQ", "symbol": "TS", "isin": "INE000T01011", "close": 1000.0})
    led, _ = ca.ledger(exports, bronze)
    cash = led.dropna(subset=["cash"])
    assert cash[["type", "cash"]].values.tolist() == [["dividend", 5.0], ["rights", 505.0], ["dividend", 3.6]]


def test_a_capital_reduction_changes_the_face_value_but_is_not_a_price_event():
    # MI: Rs 10 -> 3.30 -> consolidated back to 10; GF: Rs 10 -> 4, export says 4 today
    exports = pd.DataFrame({
        "symbol": ["MI", "MI", "GF", "GF", "GF"], "series": "EQ", "face_value": [10.0, 10, 10, 10, 4],
        "ex_date": pd.to_datetime(["2016-01-04", "2018-08-29", "2019-01-07", "2020-01-06", "2021-01-04"]),
        "purpose": ["Rights 1:2 At Par", "Capital Reduction Rs 10 To Rs 3.30 / Consolidation Rs 3.30 To Rs.10",
                    "Dividend - 10%", "Capital Reduction - From Rs 10/- To Rs 4/- Per Share", "Bonus 1:1"]})
    assert ca.face_value_then(exports).round(2).tolist() == [10.0, 10.0, 10.0, 4.0, 4.0]
    assert ca.purpose(exports.loc[3, "purpose"]) == []
