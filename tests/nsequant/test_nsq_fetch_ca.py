"""The nightly corporate-actions download (scripts/fetch_corp_actions.py), offline, with made-up actions."""

import io
import os
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from nsequant.ingest import corp_actions, raw

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import fetch_corp_actions as fca

HEAD = '\ufeff"SYMBOL","COMPANY NAME","SERIES","PURPOSE","FACE VALUE","EX-DATE","RECORD DATE"\n'


def listing(*rows):
    return (HEAD + "".join(f'"{s}","{s} Ltd","EQ","{p}","10","{d}","-"\n' for s, p, d in rows)).encode()


@pytest.fixture
def nse(monkeypatch):
    """A stand-in for NSE: `replies` by list name, `asked` the URLs, `today` the date."""
    class Site:
        replies, asked, today = {}, [], date(2026, 12, 24)

        def open(self, url, timeout):
            self.asked.append(url)
            return io.BytesIO(self.replies["sme" if "index=sme" in url else "equities"])

    class Today(date):
        @classmethod
        def today(cls):
            return site.today

    site = Site()
    site.asked = []
    monkeypatch.setattr(fca, "session", lambda: site)
    monkeypatch.setattr(fca, "date", Today)
    monkeypatch.setattr(fca.time, "sleep", lambda s: None)
    return site


def run(folder):
    return fca.main(["--accept-nse-terms", "--out", str(folder)])


def test_a_month_is_fetched_again_and_replaced_so_an_edited_action_counts_once(tmp_path, nse):
    nse.replies = {"equities": listing(("ABC", "Dividend - Rs 2 Per Share", "23-Dec-2026")), "sme": listing()}
    assert run(tmp_path) == 0
    assert "index=equities&from_date=23-12-2026&to_date=24-12-2026&csv=true" in nse.asked[0]
    assert run(tmp_path) == 0 and len((tmp_path / raw.NAME).read_text().splitlines()) == 3   # unchanged: no new record
    nse.replies["equities"] = listing(("ABC", "Interim Dividend - Rs 2 Per Share", "23-Dec-2026"),
                                      ("XYZ", "Bonus 1:1", "24-Dec-2026"))
    assert run(tmp_path) == 0
    got = corp_actions.read_exports(tmp_path)                # the parser takes the files as they are
    assert got["purpose"].tolist() == ["Interim Dividend - Rs 2 Per Share", "Bonus 1:1"]
    check = raw.verify(tmp_path)
    assert check["files"] == 2 and not (check["changed"] or check["missing"] or check["unrecorded"])


def test_months_are_refetched_until_settled_and_missed_ones_caught_up(tmp_path):
    names = lambda today: [w[0][6:-4] for w in fca.wanted(tmp_path, today) if w[1] == "equities"]
    assert names(date(2027, 2, 10)) == ["equities-202612", "equities-202701", "equities-202702"]   # the Mac was off
    for month, looked in (("202612", datetime(2027, 1, 29)), ("202701", datetime(2027, 2, 9))):
        p = tmp_path / f"CF-CA-equities-{month}.csv"
        p.write_bytes(listing())
        os.utime(p, (looked.timestamp(),) * 2)
    assert names(date(2027, 2, 10)) == ["equities-202612", "equities-202701", "equities-202702"]
    os.utime(tmp_path / "CF-CA-equities-202612.csv", (datetime(2027, 1, 30, 21).timestamp(),) * 2)
    assert names(date(2027, 2, 10)) == ["equities-202701", "equities-202702"]


@pytest.mark.parametrize("reply, code", [
    (b"<html>Access Denied</html>", 2),
    (listing(), 3),                                                                   # the saved actions are gone
    (listing(("ABC", "Bonus 1:1", "23-Dec-2026"), ("OLD", "Bonus 1:1", "01-Dec-2025")), 3),   # not the month asked for
])
def test_a_doubtful_reply_leaves_the_saved_file(tmp_path, nse, reply, code):
    good = listing(("ABC", "Bonus 1:1", "23-Dec-2026"))
    nse.replies = {"equities": good, "sme": listing()}
    assert run(tmp_path) == 0
    nse.replies["equities"] = reply
    assert run(tmp_path) == code
    assert (tmp_path / "CF-CA-equities-202612.csv").read_bytes() == good
    assert not raw.verify(tmp_path)["changed"]


def test_a_whole_month_with_hardly_any_action_is_refused():
    few = [date(2027, 1, 5)] * 9
    assert "moved the list" in fca.doubt(few, 0, "equities", date(2027, 1, 1), date(2027, 1, 31))
    assert fca.doubt(few, 0, "equities", date(2027, 1, 1), date(2027, 1, 30)) is None    # month not over
    assert fca.doubt(few, 0, "sme", date(2027, 1, 1), date(2027, 1, 31)) is None
