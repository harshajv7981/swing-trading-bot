"""Index closes (nsequant.ingest.indices), the bronze schema check, and backfill --indices, offline."""

import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from nsequant import cli, synth
from nsequant.ingest import bhavcopy
from nsequant.store import bronze

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import backfill_bhavcopy as bf

DAILY = ("Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,"
         "Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n"
         "Nifty 500,{d},1000,1010,990,1005.5,5.5,.55,1000,10,20,3,1.2\n"
         "Nifty Midcap150 Momentum 50,{d},2000,2001,1950,1960.25,-39.75,-1.99,500,5,-,-,-\n")
TRI = ("﻿IndexName,Date,Total Returns Index\n"
       "NIFTY MIDCAP150 MOMENTUM 50,13 Nov 2026,3000.5\nNIFTY MIDCAP150 MOMENTUM 50,16 Nov 2026,3010.75\n")


def test_index_files_parse_store_and_merge(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "ind_close_all_16112026.csv").write_text(DAILY.format(d="16-11-2026"))
    (raw / "momentum50_tri.csv").write_text(TRI)
    (raw / "cm16NOV2026bhav.csv").write_text("not read by nsq indices")
    assert cli.main(["indices", str(raw), str(tmp_path / "bronze")]) == 0
    got = bronze.read_indices(tmp_path / "bronze")
    assert got[["index", "kind", "close"]].values.tolist() == [
        ["NIFTY MIDCAP150 MOMENTUM 50", "tri", 3000.5],
        ["NIFTY 500", "price", 1005.5], ["NIFTY MIDCAP150 MOMENTUM 50", "price", 1960.25],
        ["NIFTY MIDCAP150 MOMENTUM 50", "tri", 3010.75]]
    assert got["pe"].isna().tolist() == [True, False, True, True]           # "-" and TRI have no P/E
    # a later run replaces a day already stored and adds new ones
    (raw / "ind_close_all_16112026.csv").write_text(DAILY.format(d="16-11-2026").replace("1005.5", "1006.5"))
    (raw / "ind_close_all_17112026.csv").write_text(DAILY.format(d="17-11-2026"))
    assert cli.main(["indices", str(raw), str(tmp_path / "bronze")]) == 0
    got = bronze.read_indices(tmp_path / "bronze").set_index(["date", "index", "kind"])["close"]
    assert len(got) == 6 and got[("2026-11-16", "NIFTY 500", "price")] == 1006.5


def test_an_index_file_that_is_not_one_is_refused():
    from nsequant.ingest import indices
    with pytest.raises(ValueError, match="not an NSE index file"):
        indices.parse("<html>Access denied</html>\n")


def test_bronze_schema_names_every_broken_rule(tmp_path):
    good = bhavcopy.ingest(synth.write_raw(synth.generate()["bhav"], tmp_path / "raw"))
    assert bronze.validate(good) is good
    bad = good.copy()
    bad.loc[0, "isin"] = "DUMMY"
    bad.loc[1, "high"] = bad.loc[1, "low"] - 1
    bad.loc[2, "close"] = 0
    bad = pd.concat([bad, bad.iloc[[5]]])
    with pytest.raises(ValueError) as e:
        bronze.validate(bad)
    for rule in ("duplicate", "malformed ISIN", "non-positive price", "high below low"):
        assert rule in str(e.value)
    later = good.copy()
    later.loc[len(later) - 1, ["date", "close"]] = [pd.Timestamp("2031-01-02"), 0.0]   # only a later year is bad
    with pytest.raises(ValueError, match="bronze schema"):
        bronze.write(later, tmp_path / "bronze")
    assert not list((tmp_path / "bronze").glob("*.parquet"))               # nothing half-written


def test_backfill_fetches_and_checks_index_closes(tmp_path):
    assert bf.urls(date(2014, 1, 2), False, True)[1] == (
        f"{bf.BASE}/content/indices/ind_close_all_02012014.csv", "ind_close_all_02012014.csv")
    bf.check("ind_close_all_02012014.csv", DAILY.format(d="02-01-2014").encode())
    bf.check("ind_close_all_18062014.csv", DAILY.format(d="18/06/2014").encode())
    bf.check("ind_close_all_10042023.csv", DAILY.format(d="04-10-2023").encode())    # NSE's month-first files
    with pytest.raises(ValueError, match="has lines dated"):
        bf.check("ind_close_all_11042023.csv", DAILY.format(d="12-04-2023").encode())


def test_old_index_names_join_the_new_series(tmp_path):
    from nsequant.ingest import indices
    (tmp_path / "ind_close_all_06112015.csv").write_text(DAILY.format(d="06-11-2015").replace("Nifty 500", "CNX 500"))
    (tmp_path / "ind_close_all_10042023.csv").write_text(DAILY.format(d="04-10-2023"))
    got = indices.ingest(indices.files(tmp_path))
    assert got.loc[got["index"] == "NIFTY 500", "date"].dt.strftime("%Y-%m-%d").tolist() == ["2015-11-06", "2023-04-10"]
    with pytest.raises(ValueError):
        bf.check("ind_close_all_02012014.csv", b"<html>Access denied</html>")
