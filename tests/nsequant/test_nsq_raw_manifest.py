"""The raw-file manifest (nsequant.ingest.raw) and its use by the download scripts, offline."""

import sys
from datetime import date
from pathlib import Path

from nsequant import cli
from nsequant.ingest import raw

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import backfill_bhavcopy as bf

MTO = "Security Wise Delivery Position - Compulsory Rolling Settlement\n10,MTO,08072024,1,0\n20,1,ABC,EQ,100,40,40.00\n"


def test_scan_then_verify_catches_a_changed_a_vanished_and_a_new_file(tmp_path):
    (tmp_path / "a.csv").write_text("one")
    (tmp_path / "b.csv").write_text("two")
    (tmp_path / "no_file.txt").write_text("c.csv\n")                       # bookkeeping, not data
    assert cli.main(["manifest", str(tmp_path)]) == 0
    assert raw.scan(tmp_path) == 0                                           # a second scan adds nothing
    assert cli.main(["manifest", str(tmp_path), "--verify"]) == 0
    m = raw.load(tmp_path)
    assert list(m.index) == ["a.csv", "b.csv"] and m.at["a.csv", "bytes"] == "3" and m.at["a.csv", "url"] == ""
    (tmp_path / "a.csv").write_text("ONE")
    (tmp_path / "b.csv").unlink()
    (tmp_path / "d.csv").write_text("four")
    assert raw.verify(tmp_path) == {"files": 2, "changed": ["a.csv"], "missing": ["b.csv"], "unrecorded": ["d.csv"]}
    assert cli.main(["manifest", str(tmp_path), "--verify"]) == 1


def test_backfill_records_what_it_saves(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "get", lambda url: MTO.encode() if "MTO_" in url else None)
    bf.run(date(2024, 7, 8), date(2024, 7, 8), tmp_path, 0, True)
    m = raw.load(tmp_path)
    assert list(m.index) == ["MTO_08072024.DAT"]
    assert m.at["MTO_08072024.DAT", "url"].endswith("/archives/equities/mto/MTO_08072024.DAT")
    assert raw.verify(tmp_path)["changed"] == []
