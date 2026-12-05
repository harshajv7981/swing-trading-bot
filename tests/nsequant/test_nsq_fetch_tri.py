"""scripts/fetch_tri.py, offline: request body, reply parsing, and a file nsq indices reads."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import fetch_tri as ft

from nsequant.ingest import indices


def test_reply_to_a_file_nsq_indices_reads(tmp_path, monkeypatch):
    body = json.loads(ft.body("NIFTY 500", date(2014, 1, 1), date(2014, 12, 31)))
    assert "'startDate': '01-Jan-2014'" in body["cinfo"]
    reply = json.dumps({"d": json.dumps([{"Index Name": "Nifty 500", "Date": "02 Jan 2014", "TotalReturnsIndex": "1,234.5"},
                                         {"Index Name": "Nifty 500", "Date": "01 Jan 2014", "TotalReturnsIndex": "1230"}])})
    assert ft.rows(reply.encode()) == [(date(2014, 1, 2), 1234.5), (date(2014, 1, 1), 1230.0)]
    plain = json.dumps([{"RequestNumber": "TRI1", "Index Name": "Nifty 500", "Date": "10 Jan 2014",
                         "TotalReturnsIndex": "1240.5", "NTR_Value": "-"}])      # the Dec 2026 reply
    assert ft.rows(plain.encode()) == [(date(2014, 1, 10), 1240.5)]
    assert ft.years(date(2014, 6, 1), date(2015, 2, 3)) == [(date(2014, 6, 1), date(2014, 12, 31)),
                                                           (date(2015, 1, 1), date(2015, 2, 3))]
    monkeypatch.setattr(ft, "fetch", lambda *a: sorted(ft.rows(reply.encode())))
    assert ft.main(["--accept-nse-terms", "--out", str(tmp_path / "nifty500_tri.csv")]) == 0
    got = indices.ingest(indices.files(tmp_path))
    assert got[["index", "kind", "close"]].values.tolist() == [["NIFTY 500", "tri", 1230.0], ["NIFTY 500", "tri", 1234.5]]


def test_refuses_without_accepting_the_terms():
    with pytest.raises(SystemExit):
        ft.main([])
