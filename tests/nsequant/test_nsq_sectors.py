"""The sector map built from NSE constituent lists (nsequant.sectors.build, `nsq sectors`).

Synthetic data only (nsequant.synth, made-up lists and industry names); no NSE data."""

import json

import pandas as pd
import pytest

from nsequant import cli, sectors, synth
from nsequant.store import asof


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


@pytest.fixture(scope="module")
def panel(tables):
    return asof.Panel(tables["bhav"], tables["corp_actions"])


VOCAB = {"banks": "Financial Services", "financial services": "Financial Services",
         "computers - software": "Information Technology", "it": "Information Technology",
         "information technology": "Information Technology"}


def write_lists(folder, rows_by_file):
    folder.mkdir(exist_ok=True)
    for name, rows in rows_by_file.items():
        pd.DataFrame(rows, columns=["Company Name", "Industry", "Symbol", "Series", "ISIN Code"]).to_csv(
            folder / name, index=False)
    (folder / "manifest.csv").write_text("file,sha256,bytes,fetched_at,url\n")   # skipped by read_lists


def test_latest_list_wins_old_labels_are_mapped_and_unlisted_names_are_kept(tmp_path, panel):
    a, b, c = synth.isin(1), synth.isin(2), synth.isin(3)
    write_lists(tmp_path / "lists", {
        # 2014: the old fine industries, upper case
        "20140122000000_ind_cnx500list.csv": [["A", "BANKS", "AAA", "EQ", a], ["B", "COMPUTERS - SOFTWARE", "BBB", "EQ", b],
                                              ["X", "BANKS", "XXX", "EQ", "INE000X99999"]],
        # 2020: A reclassified; B gone from the list (keeps its 2014 sector)
        "20200725000000_ind_nifty500list.csv": [["A", " IT ", "AAA", "EQ", a], ["C", "Financial  Services", "CCC", "EQ", c]],
    })
    lists = sectors.read_lists(tmp_path / "lists")
    assert lists["date"].nunique() == 2 and len(lists) == 5
    smap, rep = sectors.build(lists, panel.master, VOCAB)
    got = smap.set_index("sid")["sector"]
    assert got[a] == "Information Technology"          # the latest list that names it
    assert got[b] == "Information Technology"          # the 2014 label, mapped to the 2021 name
    assert got[c] == "Financial Services"              # spacing and case don't matter
    assert set(got.drop([a, b, c])) == {sectors.UNCLASSIFIED}   # every other security stays, unclassified
    assert len(smap) == panel.master["sid"].nunique() and rep["classified"] == 3
    assert rep["isins_not_in_panel"] == 1              # X is not in the panel
    # one fixed row per security, valid from the panel's start, so every date has a sector
    assert (smap["valid_from"] == panel.master["valid_from"].min()).all()
    wide = sectors.asof_wide(smap, pd.DatetimeIndex(panel.rows["date"].unique()), pd.Index(smap["sid"]))
    assert wide.notna().all().all()


def test_old_lists_with_a_title_line_are_read(tmp_path):
    folder = tmp_path / "lists"
    folder.mkdir()
    (folder / "20140709000000_ind_cnx500list.csv").write_text(
        "Constituents list of S&P CNX 500,,,,\n\nCompany Name,Industry,Symbol,Series,ISIN Code\n"
        "A Ltd,BANKS,AAA,EQ,INE000A01011\n,,,,\n")
    lists = sectors.read_lists(folder)
    assert lists[["isin", "industry"]].values.tolist() == [["INE000A01011", "BANKS"]]


def test_an_unknown_industry_stops_the_build(tmp_path, panel):
    write_lists(tmp_path / "lists", {"20180309000000_ind_niftysmallcap250list.csv":
                                     [["A", "Banks", "AAA", "EQ", synth.isin(1)], ["D", "Shipping", "DDD", "EQ", synth.isin(4)]]})
    with pytest.raises(ValueError, match="shipping"):
        sectors.build(sectors.read_lists(tmp_path / "lists"), panel.master, VOCAB)


def test_nsq_sectors_writes_the_map(tmp_path, tables, capsys):
    synth.write_raw(tables["bhav"], tmp_path / "raw")
    assert cli.main(["ingest", str(tmp_path / "raw"), str(tmp_path / "bronze")]) == 0
    tables["corp_actions"].to_csv(tmp_path / "ca.csv", index=False)
    write_lists(tmp_path / "lists", {"20240207000000_ind_nifty500list.csv": [["A", "Banks", "AAA", "EQ", synth.isin(1)]]})
    pd.DataFrame({"industry": list(VOCAB), "sector": list(VOCAB.values())}).to_csv(tmp_path / "vocab.csv", index=False)
    capsys.readouterr()
    assert cli.main(["sectors", str(tmp_path / "lists"), str(tmp_path / "bronze"), "--ledger", str(tmp_path / "ca.csv"),
                     "--out", str(tmp_path / "map.csv"), "--vocab", str(tmp_path / "vocab.csv")]) == 0
    rep = json.loads(capsys.readouterr().out)
    smap = pd.read_csv(tmp_path / "map.csv")
    assert list(smap.columns) == sectors.COLUMNS and rep["classified"] == 1
    assert smap.set_index("sid").loc[synth.isin(1), "sector"] == "Financial Services"
