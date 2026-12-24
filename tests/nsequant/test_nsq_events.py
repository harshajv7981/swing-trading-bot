"""Results filings and the events features (nsequant.ingest.filings, features.events).

Synthetic prices (nsequant.synth) and made-up filings; no NSE data."""

import io
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nsequant import cli, synth
from nsequant.features import check, events, inputs, registry
from nsequant.ingest import filings, xbrl
from nsequant.store import asof
from nsequant.store.master import sid_of

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import fetch_results

NAMES = ["ear_3", "results_age"]


def filing(isin, to, broadcast, exchange=None, **kw):
    return {"isin": isin, "symbol": "X", "toDate": to, "broadCastDate": broadcast, "exchdisstime": exchange or broadcast, **kw}


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


@pytest.fixture(scope="module")
def panel(tables):
    return asof.Panel(tables["bhav"], tables["corp_actions"])


@pytest.fixture(scope="module")
def filed(panel):
    """A results filing per company and quarter, at random days and times (some at night or on weekends)."""
    rng = np.random.default_rng(3)
    ends = pd.date_range(synth.START, synth.END, freq="QE")
    rows = [(s, e, e + pd.Timedelta(days=int(rng.integers(10, 45)), minutes=int(rng.integers(0, 1440))))
            for s in panel.master["sid"].unique() for e in ends]
    return pd.DataFrame(rows, columns=filings.COLUMNS)


@pytest.fixture(scope="module")
def inp(panel, filed):
    return inputs.build(panel, filings=filed)


def test_first_publication_per_period_and_the_later_of_the_two_times(tmp_path):
    A = "INE000A01011"
    (tmp_path / "Quarterly_201602.json").write_text(json.dumps([
        filing(A, "31-Dec-2015", "10-Feb-2016 15:29:00", "10-Feb-2016 15:31:00"),
        filing(A, "31-Dec-2015", "10-Feb-2016 18:00:00"),            # the consolidated results, later
        filing("INE000Z01011", "31-Dec-2015", "10-Feb-2016 12:00:00"),   # not in the panel
        filing(A, "-", "11-Feb-2016 12:00:00")]))
    (tmp_path / "Quarterly_201605.json").write_text(json.dumps({"data": [
        filing(A, "31-Mar-2016", "20-May-2016 14:00"),               # NSE's older layout has no seconds
        filing(A, "30-Sep-2015", "21-May-2016 14:00:00")]}))          # an old quarter, refiled: not news
    table, rep = filings.build(filings.read(tmp_path), {A: "SID-A"})
    assert table["published_at"].astype(str).tolist() == ["2016-02-10 15:31:00", "2016-05-20 14:00:00"]
    assert table["sid"].eq("SID-A").all()
    assert (rep["filings"], rep["no_isin_in_panel"], rep["no_period_or_time"]) == (6, 1, 1)


def test_an_announcement_weeks_before_the_structured_filing_dates_the_results(tmp_path):
    A, B = "INE000A01011", "INE000B01019"
    said = lambda isin, at, text: {"sm_isin": isin, "symbol": "X", "an_dt": at, "exchdisstime": "-", "attchmntText": f"X has submitted to the Exchange, the financial results for the period ended {text}"}
    (tmp_path / "Quarterly_201805.json").write_text(json.dumps([filing(i, "31-Mar-2018", "25-May-2018 17:55:22") for i in (A, B)]))
    (tmp_path / "Updates_201804.json").write_text(json.dumps([
        said(A, "19-Apr-2018 17:54:01", "March 31, 2018."), said(B, "20-Apr-2018 12:00:00", "31-Mar-2018."),
        said(B, "21-Apr-2018 12:00:00", "the year.")]))
    table, rep = filings.build(filings.read(tmp_path), {A: "A", B: "B"})
    assert table["published_at"].astype(str).tolist() == ["2018-04-19 17:54:01", "2018-04-20 12:00:00"]
    assert table["period_end"].eq("2018-03-31").all() and rep["no_period_or_time"] == 1


def integrated(symbol, quarter, at, **kw):
    return {"symbol": symbol, "qe_Date": quarter, "broadcast_Date": at, "creation_Date": at, "type": "Integrated Filing- Financials",
            "type_Sub": "Original", "consolidated": "Consolidated", "xbrl": f"https://x/{symbol}.xml", **kw}


def test_the_lists_nse_uses_since_2025(tmp_path):
    A, B = "INE000A01011", "INE000B01019"
    said = lambda isin, symbol, at, text: {"sm_isin": isin, "symbol": symbol, "an_dt": at, "exchdisstime": at, "desc": "Outcome of Board Meeting", "attchmntText": text}
    (tmp_path / "BoardMeeting_202611.json").write_text(json.dumps([
        said(A, "AAA", "10-Nov-2026 16:00:00", "AAA has submitted to the Exchange, the financial results for the period ended September 30, 2026."),
        said(B, "BBB", "09-Nov-2026 16:00:00", "BBB: the board approved a fund raise for the period ended September 30, 2026.")]))   # not results
    (tmp_path / "Integrated_202611.json").write_text(json.dumps({"totalCount": 4, "data": [
        integrated("AAA", "30-SEP-2026", "12-Nov-2026 23:50:15"), integrated("BBB", "30-SEP-2026", "13-Nov-2026 10:00:00"),
        integrated("BBB", "30-SEP-2026", "08-Nov-2026 10:00:00", type="Integrated Filing- Governance", consolidated=None),
        integrated("NEW", "30-SEP-2026", "13-Nov-2026 10:00:00")]}))      # a symbol no other list ties to an ISIN
    table, rep = filings.build(filings.read(tmp_path), {A: "A", B: "B"})
    assert dict(zip(table["sid"], table["published_at"].astype(str))) == {"A": "2026-11-10 16:00:00", "B": "2026-11-13 10:00:00"}
    assert table["period_end"].eq("2026-09-30").all() and rep["no_isin_in_panel"] == 1
    files = xbrl.listed(tmp_path, {A: "A", B: "B"})
    assert files["sid"].tolist() == ["A", "B"] and files["consolidated"].all() and files["file"].tolist() == ["AAA.xml", "BBB.xml"]


def test_a_cut_reply_or_a_list_that_ran_dry_is_not_taken_for_a_month(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="only 1 of 2"):
        fetch_results.rows(b'{"totalCount": 2, "data": [{}]}')
    assert len(fetch_results.rows(b"[{}, {}]")) == 2

    class Opener:
        def open(self, url, timeout):
            return io.BytesIO(b'{"totalCount": 1, "data": [{}]}')

    monkeypatch.setattr(fetch_results, "session", Opener)
    monkeypatch.setattr(fetch_results.time, "sleep", lambda s: None)
    run = lambda month: fetch_results.main(["--accept-nse-terms", "--list", "Integrated", "--start", month, "--end", month, "--out", str(tmp_path)])
    assert run("2025-08") == 3 and not list(tmp_path.glob("*.json"))      # most companies report in August
    assert run("2025-09") == 0 and (tmp_path / "Integrated_202509.json").exists()


def test_a_replaced_isin_or_a_bonds_is_matched_by_issuer_code_only_if_unambiguous():
    ids = {"INE280A01028": "TITAN", "INE111B01024": "OLD", "INE111B01032": "NEW", "INE333C08019": "BOND"}
    old = ["INE280A01010", "INE111B01016", "INE333C01014", "INE280A08015", "-"]   # second: two shares; third: no share in the panel; fourth: a bond of TITAN's
    raw = pd.DataFrame({"isin": pd.array(old, dtype="string"), "period_end": pd.Timestamp("2015-12-31"), "published_at": pd.Timestamp("2016-02-10")})
    table, rep = filings.build(raw, ids)
    assert table["sid"].tolist() == ["TITAN"] and (rep["by_issuer_code"], rep["no_isin_in_panel"]) == (2, 3)


def test_the_table_as_of_a_date_is_the_full_table_cut_there():
    rng = np.random.default_rng(0)
    q = pd.date_range("2015-03-31", periods=12, freq="QE")
    raw = pd.DataFrame({"isin": rng.choice(["A", "B", "C"], 300), "period_end": rng.choice(q, 300)})
    raw["published_at"] = raw["period_end"] + pd.to_timedelta(rng.integers(1, 900, 300), unit="D")
    ids = {k: k for k in "ABC"}
    full, _ = filings.build(raw, ids)
    for t in pd.date_range("2015-06-01", "2020-01-01", periods=15):
        cut, _ = filings.build(raw[raw["published_at"] <= t], ids)
        pd.testing.assert_frame_equal(cut, full[full["published_at"] <= t].reset_index(drop=True))


def test_day_zero_turns_at_the_close():
    s = pd.DatetimeIndex(["2016-02-10", "2016-02-11", "2016-02-12", "2016-02-15"])
    at = pd.Series(pd.to_datetime(["2016-02-10 15:30", "2016-02-10 15:31", "2016-02-11 08:00", "2016-02-13 12:00", "2016-02-15 16:00"]))
    assert filings.day0(at, s).tolist() == [0, 1, 1, 3, 4]


def test_values_by_hand(panel):
    full = inputs.build(panel)
    sid, d = full.sids[5], full.dates
    pub = pd.DataFrame({"sid": sid, "period_end": d[0], "published_at": [d[300] + pd.Timedelta(hours=12), d[360] + pd.Timedelta(hours=20)]})
    got = registry.compute(inputs.build(panel, filings=pub), NAMES)
    ear, age = got["ear_3"][sid], got["results_age"][sid]
    want = lambda k: (full.ret[sid] - full.market).iloc[k - 1:k + 2].sum()
    assert ear.iloc[:301].isna().all() and age.iloc[:300].isna().all()   # known from the session after day 0
    assert ear.iloc[301] == pytest.approx(want(300)) == pytest.approx(ear.iloc[361])
    assert ear.iloc[362] == pytest.approx(want(361))                     # the evening filing: day 0 is the next session
    assert age.iloc[[300, 360, 361, 400]].tolist() == [0, 60, 0, 39]
    assert age.iloc[361 + events.KEEP] == events.KEEP and np.isnan(age.iloc[362 + events.KEEP])   # then it is stale
    others = [s for s in full.sids if s != sid]
    assert got["ear_3"][others].isna().all().all()


def test_events_are_as_of_invariant_and_a_leak_is_caught(panel, inp, filed):
    dates = check.sample_dates(inp.dates, 25, seed=2)
    bad, n = check.mismatches(panel, dates, names=NAMES, full=inp, filings=filed)
    assert bad == [] and n > 1000
    # a table dated a day too early (as if by the period or the board meeting) shows a filing before it is out
    early = inputs.build(panel, filings=filed.assign(published_at=filed["published_at"] - pd.Timedelta(days=3)))
    bad, _ = check.mismatches(panel, dates, names=NAMES, full=early, filings=filed)
    assert {b["feature"] for b in bad} == set(NAMES)


def test_nsq_filings_writes_the_table(tmp_path, tables, panel, capsys):
    synth.write_raw(tables["bhav"], tmp_path / "raw")
    assert cli.main(["ingest", str(tmp_path / "raw"), str(tmp_path / "bronze")]) == 0
    tables["corp_actions"].to_csv(tmp_path / "ca.csv", index=False)
    new = panel.master[panel.master["isin"] != panel.master["sid"]].iloc[0]       # an ISIN given by a split
    (tmp_path / "res").mkdir()
    (tmp_path / "res" / "Quarterly_201602.json").write_text(json.dumps([filing(new["isin"], "31-Dec-2015", "10-Feb-2016 12:00:00")]))
    capsys.readouterr()
    assert cli.main(["filings", str(tmp_path / "res"), str(tmp_path / "bronze"), "--ledger", str(tmp_path / "ca.csv")]) == 0
    assert json.loads(capsys.readouterr().out)["first_publications"] == 1
    got = pd.read_parquet(tmp_path / "bronze" / "filings.parquet")
    assert list(got.columns) == filings.COLUMNS and got["sid"].tolist() == [sid_of(panel.master)[new["isin"]]]
