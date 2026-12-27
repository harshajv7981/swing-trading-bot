"""scripts/backfill_bhavcopy.py, offline: URLs, the terms gate, resume, and stopping when refused."""

import io
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import backfill_bhavcopy as bf  # noqa: E402

from nsequant import synth


def test_urls_switch_layout_on_8_july_2024():
    assert bf.urls(date(2015, 1, 2), False)[0][0].endswith("/historical/EQUITIES/2015/JAN/cm02JAN2015bhav.csv.zip")
    assert bf.urls(date(2024, 7, 8), False)[0][1] == "BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv.zip"
    assert bf.urls(date(2024, 7, 5), True)[1][1] == "MTO_05072024.DAT"


def test_refuses_without_accepting_the_terms():
    with pytest.raises(SystemExit):
        bf.main(["--start", "2015-01-02", "--end", "2015-01-02"])


def test_saves_valid_files_skips_holidays_on_rerun_and_stops_when_refused(tmp_path, monkeypatch):
    day = synth.write_raw((lambda b: b[b["date"] == "2024-07-08"])(synth.generate()["bhav"]), tmp_path / "src")
    csv = next(p for p in day if "BhavCopy" in str(p))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(csv, csv.name)
    good = buf.getvalue()
    calls = []

    def fake(url):
        calls.append(url)
        if "20240709" in url:
            return None                                             # a 404: no file that day
        if "20240710" in url:
            raise bf.Refused("403")
        return good

    monkeypatch.setattr(bf, "get", fake)
    with pytest.raises(bf.Refused):
        bf.run(date(2024, 7, 8), date(2024, 7, 10), tmp_path / "out", 0, False)
    assert (tmp_path / "out/BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv.zip").exists()
    assert "20240709" in (tmp_path / "out/no_file.txt").read_text()
    calls.clear()
    with pytest.raises(bf.Refused):
        bf.run(date(2024, 7, 8), date(2024, 7, 10), tmp_path / "out", 0, False)
    assert len(calls) == 1                                          # only the day not yet settled


def test_an_error_page_is_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "get", lambda url: b"<html>Access denied</html>")
    with pytest.raises(bf.Refused):
        bf.run(date(2024, 7, 8), date(2024, 7, 12), tmp_path, 0, False)
    assert not list(tmp_path.glob("*.zip"))


def test_a_range_skips_weekends_but_named_days_do_not(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bf, "get", lambda url: calls.append(url))   # None: a 404 every time
    bf.run(date(2026, 1, 30), date(2026, 2, 2), tmp_path, 0, False)  # Fri … Mon
    assert [u[-23:-15] for u in calls] == ["20260130", "20260202"]
    calls.clear()
    bf.run(None, None, tmp_path, 0, False, days=[date(2026, 2, 1)])  # Budget Sunday
    assert [u[-23:-15] for u in calls] == ["20260201"]


def test_resume_fetches_from_the_newest_bhavcopy_on(tmp_path, monkeypatch):
    for name in ("cm02JAN2015bhav.csv.zip", "BhavCopy_NSE_CM_0_0_0_20261203_F_0000.csv.zip", "MTO_04122026.DAT"):
        (tmp_path / name).write_bytes(b"")
    assert bf.newest(tmp_path) == date(2026, 12, 3)
    seen = []
    monkeypatch.setattr(bf, "run", lambda *a, days=None, **k: seen.append(days) or {})
    assert bf.main(["--accept-nse-terms", "--resume", "--out", str(tmp_path), "--end", "2026-12-07"]) == 0
    assert seen[-1] == [date(2026, 12, d) for d in (3, 4, 5, 6, 7)]     # the 3rd for a late delivery file; weekends too
    assert bf.main(["--accept-nse-terms", "--resume", "--out", str(tmp_path), "--end", "2026-12-03"]) == 0
    assert seen[-1] == [date(2026, 12, 3)]


def test_todays_missing_file_is_tried_again(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bf, "get", lambda url: calls.append(url))   # None: a 404, NSE has not published yet
    for _ in range(2):
        bf.run(None, None, tmp_path, 0, False, days=[date.today()])
    assert len(calls) == 2 and not (tmp_path / "no_file.txt").exists()
