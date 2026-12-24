"""Results figures from XBRL files and the features built on them (ingest.xbrl, features.fundamentals).

Synthetic prices (nsequant.synth) and made-up files; no NSE data."""

import gzip
import json

import numpy as np
import pandas as pd
import pytest

from nsequant import cli, synth
from nsequant.features import check, inputs, registry
from nsequant.ingest import xbrl
from nsequant.store import asof

NAMES = ["gross_prof", "roe", "sales_growth", "earn_yield", "book_price", "sue"]
QS = pd.date_range("2018-03-31", periods=9, freq="QE")
NO_EVENTS = pd.DataFrame(columns=["sid", "ex_date", "f", "types"])


def xml(end="2018-06-30", year_end="2019-03-31", **figures):
    """A results file: `tag=value` is the quarter's; `tag__FourD`, `tag__OneI` the other contexts."""
    facts = {"DateOfEndOfReportingPeriod": end, "DateOfEndOfFinancialYear": year_end, **figures}
    body = "".join(f'<in-bse-fin:{k.split("__")[0]} contextRef="{(k.split("__") + ["OneD"])[1]}">{v}</in-bse-fin:{k.split("__")[0]}>'
                   for k, v in facts.items())
    return f'<xbrli:xbrl xmlns:in-bse-fin="b" xmlns:xbrli="x">{body}</xbrli:xbrl>'.encode()


COMPANY = dict(RevenueFromOperations=1000, CostOfMaterialsConsumed=500, PurchasesOfStockInTrade=100,
               ChangesInInventoriesOfFinishedGoodsWorkInProgressAndStockInTrade=-50, ProfitLossForPeriod=90,
               ProfitOrLossAttributableToOwnersOfParent=80, PaidUpValueOfEquityShareCapital=200, FaceValueOfEquityShareCapital=2,
               BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations=0.8, ReserveExcludingRevaluationReserves__FourD=1800)


def test_parse_reads_a_company_and_a_bank():
    got = xbrl.parse(xml(**COMPANY))
    assert (got["sales"], got["gross"], got["profit"], got["shares"]) == (1000, 450, 80, 100)
    assert np.isnan(got["reserves"])                                           # not the year-end: reserves may be last year's
    got = xbrl.parse(xml(end="2019-03-31", **COMPANY))
    assert (got["reserves"], got["capital"], got["eps"]) == (1800, 200, 0.8)
    assert xbrl.parse(xml(**COMPANY, Equity__OneI=2500))["equity"] == 2500      # a balance sheet counts in any quarter
    bank = xbrl.parse(xml(InterestEarned=700, Income=900, ProfitLossForThePeriod=50))
    assert (bank["sales"], bank["profit"]) == (900, 50) and np.isnan(bank["gross"])


def rows(sid="A", basis=True, quarters=QS, **cols):
    n = len(quarters)
    base = pd.DataFrame({"sid": sid, "period_end": quarters, "consolidated": basis,
                         "published_at": quarters + pd.Timedelta(days=40), "file": [f"{sid}{basis}{i}.xml" for i in range(n)], "url": "u",
                         "sales": 100.0 * np.arange(1, n + 1), "gross": 10.0, "profit": 5.0, "equity": np.nan, "reserves": np.nan, "capital": 14.0, "shares": 7.0, "eps": np.nan})
    return base.assign(**cols)


def test_wanted_takes_standalone_files_only_where_they_are_needed():
    con, alone = rows(quarters=QS[3:]), rows(basis=False)      # consolidated from the fourth quarter on
    got = xbrl.wanted(pd.concat([con, alone], ignore_index=True))
    assert got["consolidated"].sum() == len(con)
    # the first consolidated chain of five ends at QS[7]; standalone chains that end before it start at QS[0]
    assert got.loc[~got["consolidated"], "period_end"].tolist() == list(QS[:7])
    both = xbrl.wanted(pd.concat([rows(), rows(basis=False)], ignore_index=True))
    assert both["consolidated"].all()


def test_build_by_hand():
    equity = [np.nan] * 4 + [50.0] + [np.nan] * 4                               # one balance sheet, at QS[4]
    t = xbrl.build(rows(equity=equity, profit=np.arange(1.0, 10)), NO_EVENTS).set_index("period_end")
    assert t["sales_growth"].isna().tolist() == [True] * 4 + [False] * 5
    assert t["sales_growth"].iloc[4] == pytest.approx(500 / 100 - 1)
    assert t["profit_ttm"].iloc[3] == 1 + 2 + 3 + 4 and t["profit_ttm"].iloc[:3].isna().all()
    assert t["roe"].iloc[4] == (2 + 3 + 4 + 5) / 50 and t["gross_prof"].iloc[7] == 40 / 50
    assert np.isnan(t["equity"].iloc[3]) and t["equity"].iloc[7] == 50 and np.isnan(t["equity"].iloc[8])   # stale after a year
    assert (t["published_at"] == t.index + pd.Timedelta(days=40)).all()


def test_the_two_bases_are_not_mixed():
    t = xbrl.build(pd.concat([rows(quarters=QS[4:], sales=1e6), rows(basis=False)], ignore_index=True), NO_EVENTS).set_index("period_end")
    assert t.loc[QS[4], "sales_growth"] == pytest.approx(500 / 100 - 1)        # standalone over standalone
    assert t.loc[QS[8], "sales_growth"] == 0                                    # consolidated over consolidated


def test_a_late_file_changes_no_earlier_row():
    con, alone = rows(profit=8.0), rows(basis=False)
    con.loc[2, "published_at"] = QS[6] + pd.Timedelta(days=60)                  # QS[2]'s consolidated file comes a year late
    alone.loc[3, "published_at"] += pd.Timedelta(hours=2)                       # the usual gap between the two
    files = pd.concat([con, alone], ignore_index=True)
    full = xbrl.build(files, NO_EVENTS)
    assert full["period_end"].tolist() == list(QS)
    assert (full["published_at"] - QS - pd.Timedelta(days=40)).dt.total_seconds().tolist() == [0, 0, 0, 7200] + [0] * 5
    t = full.set_index("period_end")
    assert t.loc[QS[5], "profit_ttm"] == 20 and t.loc[QS[7], "profit_ttm"] == 32   # standalone until the late file is out
    one = rows()                                                                # QS[4]'s file, a year late, is in QS[5]'s chain only for profit
    one.loc[4, "published_at"] = QS[8] + pd.Timedelta(days=60)
    late = xbrl.build(one, NO_EVENTS).set_index("period_end")
    assert QS[4] not in late.index and late.loc[QS[5], "sales_growth"] == 600 / 200 - 1 and np.isnan(late.loc[QS[5], "profit_ttm"])
    for q in QS[2:]:                                                            # the table as of any day is the full one cut there
        day = q + pd.Timedelta(days=50)
        then = xbrl.build(files[files["published_at"] <= day], NO_EVENTS)
        pd.testing.assert_frame_equal(then, full[full["published_at"] <= day].reset_index(drop=True))


def test_share_counts_around_splits_and_filing_errors():
    split = lambda day: pd.DataFrame([{"sid": "A", "ex_date": day, "f": 0.5, "types": "split"}])
    base = lambda shares, ev: xbrl.build(rows(shares=shares, quarters=QS[:len(shares)]), ev)["share_base"].tolist()
    between = split(QS[2] + pd.Timedelta(days=10))                              # after QS[2] ends, before its results
    assert base([100.0, 100, 100, 200], between) == [100] * 4                   # filed as of the quarter's end
    assert base([100.0, 100, 200, 200], between) == [100] * 4                   # filed as of the filing date
    assert base([200.0, 200, 200], split(QS[0] + pd.Timedelta(days=10))) == [100, 100]   # the first could be either date's: no row
    assert base([100.0, 1, 10, np.nan, 340], NO_EVENTS) == [100, 100, 100, 100, 340]   # wrong units, missing, a real issue


def test_files_in_a_wrong_unit_are_left_out():
    f = rows(profit=700.0, eps=1.0, shares=700.0, capital=1400.0, reserves=600.0)
    hundredfold = ["sales", "gross", "profit", "reserves"]
    f.loc[3, hundredfold] *= 100                                                # the whole file, not the share count
    f.loc[5, ["capital", "shares"]] *= 1000                                     # only the capital
    f.loc[6, ["sales", "profit", "eps"]] = [0.1, -90.0, -0.13]                  # a terrible quarter is not an error
    got = xbrl.clean(f, NO_EVENTS)
    assert got.index[got["wrong_unit"]].tolist() == [3] and got.loc[3, ["sales", "profit", "equity"]].isna().all()
    assert got["share_base"].eq(700).all()
    assert got["equity"].drop(3).tolist() == [2000, 2000, 2000, 2000, 600, 2000, 2000, 2000]
    f = rows(profit=700.0, eps=1.0, shares=700.0)
    f.loc[2, "shares"] *= 9.99                                                  # must not make the right counts after it look wrong
    f.loc[6, "shares"] *= 5                                                     # a wrong face value; EPS says otherwise
    f.loc[4, "profit"] = np.nan                                                 # nothing to compare: the sales stay
    got = xbrl.clean(f, NO_EVENTS)
    assert got["share_base"].eq(700).all() and not got["wrong_unit"].any()
    first = rows(profit=700.0, eps=1.0, shares=[7e5] + [700.0] * 8)             # a first count far from what EPS implies
    assert np.isnan(xbrl.clean(first, NO_EVENTS)["share_base"].iloc[0]) and xbrl.clean(first, NO_EVENTS)["share_base"].iloc[1] == 700


def test_a_file_listed_under_two_periods_counts_for_its_own(tmp_path):
    row = {"isin": "INE001A01011", "consolidated": "Consolidated", "broadCastDate": "18-Jun-2018 18:00:00", "exchdisstime": "-", "xbrl": "https://x/a.xml"}
    (tmp_path / "Quarterly_201806.json").write_text(json.dumps([{**row, "toDate": d} for d in ("31-Mar-2017", "31-Mar-2018")]))
    assert xbrl.listed(tmp_path, {"INE001A01011": "A"})["period_end"].astype(str).tolist() == ["2018-03-31"]


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


@pytest.fixture(scope="module")
def panel(tables):
    return asof.Panel(tables["bhav"], tables["corp_actions"])


@pytest.fixture(scope="module")
def fund(panel):
    """A row per company and quarter with random figures, published at random days and times."""
    rng = np.random.default_rng(5)
    keys = [(s, e) for s in panel.master["sid"].unique() for e in pd.date_range(synth.START, synth.END, freq="QE")]
    t = pd.DataFrame(keys, columns=["sid", "period_end"])
    t["published_at"] = t["period_end"] + pd.to_timedelta(rng.integers(10 * 1440, 45 * 1440, len(t)), unit="min")
    for c in xbrl.COLUMNS[3:]:
        t[c] = np.where(rng.random(len(t)) < 0.1, np.nan, rng.uniform(1, 2, len(t)))
    return t


def test_market_value_is_continuous_over_a_split(panel, tables):
    d = pd.DatetimeIndex(sorted(tables["bhav"]["date"].unique()))
    sid = panel.master.loc[panel.master["isin"] == synth.isin(1), "sid"].iloc[0]                # splits on day 100
    f = panel.events.query("sid == @sid and types == 'split'")["f"].iloc[0]
    row = dict.fromkeys(xbrl.COLUMNS[3:], 1.0) | {"sid": sid, "share_base": 1000.0, "profit_ttm": 500.0, "equity": 2000.0}
    before = pd.DataFrame([{**row, "period_end": d[60], "published_at": d[80] + pd.Timedelta(hours=10)}])
    after = before.assign(period_end=d[101], published_at=d[105] + pd.Timedelta(hours=10))
    inp = inputs.build(panel, fundamentals=pd.concat([before, after], ignore_index=True))
    got = registry.compute(inp, ["earn_yield", "book_price"])
    raw = inp.raw_close[sid]
    assert np.isnan(got["earn_yield"][sid].iloc[79])
    assert got["earn_yield"][sid].iloc[90] == pytest.approx(500 / (1000 * raw.iloc[90]))
    for i in (100, 103, 106):                                                  # after the split, before and after new results
        assert got["earn_yield"][sid].iloc[i] == pytest.approx(500 / (1000 / f * raw.iloc[i]))
    assert got["book_price"][sid].iloc[90] == pytest.approx(4 * got["earn_yield"][sid].iloc[90])


def test_fundamentals_are_as_of_invariant_and_a_leak_is_caught(panel, fund):
    full = inputs.build(panel, fundamentals=fund)
    dates = check.sample_dates(full.dates, 25, seed=2)
    bad, n = check.mismatches(panel, dates, names=NAMES, full=full, fundamentals=fund)
    assert bad == [] and n > 1000
    early = inputs.build(panel, fundamentals=fund.assign(published_at=fund["period_end"] + pd.Timedelta(hours=12)))   # dated by the period
    bad, _ = check.mismatches(panel, dates, names=NAMES, full=early, fundamentals=fund)
    assert {b["feature"] for b in bad} == set(NAMES)


def test_nsq_fundamentals_writes_the_table(tmp_path, tables, panel, capsys):
    synth.write_raw(tables["bhav"], tmp_path / "raw")
    assert cli.main(["ingest", str(tmp_path / "raw"), str(tmp_path / "bronze")]) == 0
    tables["corp_actions"].to_csv(tmp_path / "ca.csv", index=False)
    isin = panel.master["isin"].iloc[0]
    (tmp_path / "res").mkdir(), (tmp_path / "xbrl").mkdir()
    (tmp_path / "res" / "Quarterly_201808.json").write_text(json.dumps([
        {"isin": isin, "toDate": "30-Jun-2018", "consolidated": "Consolidated", "broadCastDate": "10-Aug-2018 12:00:00",
         "exchdisstime": "10-Aug-2018 12:01:00", "xbrl": f"https://x/{n}"} for n in ("a.xml", "-")]))
    (tmp_path / "xbrl" / "a.xml.gz").write_bytes(gzip.compress(xml(**COMPANY)))
    capsys.readouterr()
    assert cli.main(["fundamentals", str(tmp_path / "res"), str(tmp_path / "xbrl"), str(tmp_path / "bronze"),
                     "--ledger", str(tmp_path / "ca.csv")]) == 0
    assert json.loads(capsys.readouterr().out)["files"] == 1
    got = pd.read_parquet(tmp_path / "bronze" / "fundamentals.parquet")
    assert list(got.columns) == xbrl.COLUMNS and got["share_base"].tolist() == [100]
    assert str(got["published_at"].iloc[0]) == "2018-08-10 12:01:00"


def test_the_download_survives_a_reply_cut_short_a_lost_network_and_a_missing_file(tmp_path, monkeypatch):
    import http.client
    import importlib.util
    import io
    import socket
    import urllib.error
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "fetch_xbrl.py"
    spec = importlib.util.spec_from_file_location("fetch_xbrl", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    (tmp_path / "raw/results").mkdir(parents=True)
    (tmp_path / "raw/results/Quarterly_201808.json").write_text(json.dumps([
        {"isin": f"INE00{i}A01011", "toDate": "30-Jun-2018", "consolidated": "Consolidated", "broadCastDate": "10-Aug-2018 12:00:00",
         "exchdisstime": "10-Aug-2018 12:01:00", "xbrl": f"https://x/{i}.xml"} for i in range(4)]))
    ids = {f"INE00{i}A01011": f"S{i}" for i in range(4)}
    asked = []

    class Site:
        def open(self, url, timeout):
            asked.append(url)
            if len(asked) == 1:
                raise http.client.IncompleteRead(b"<x")
            if 2 <= len(asked) <= 9:                                            # longer than three tries: still no refusal
                raise urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided"))
            if url.endswith("2.xml") and len(asked) > 1:
                raise urllib.error.HTTPError(url, 404, "gone", {}, None)
            return io.BytesIO(xml(**COMPANY))

    monkeypatch.setattr(script, "session", Site)
    monkeypatch.setattr(script, "ever_eligible", lambda *a: (set(ids.values()), ids))
    monkeypatch.setattr(script.time, "sleep", lambda s: None)
    run = ["--accept-nse-terms", "--data", str(tmp_path)]
    assert script.main(run) == 0 and script.main(run) == 0                  # the second run picks up what the first missed
    out = tmp_path / "raw/xbrl"
    assert sorted(p.name for p in out.glob("*.gz")) == ["0.xml.gz", "1.xml.gz", "3.xml.gz"]
    assert (out / "no_file.txt").read_text().split() == ["2.xml"]
    n = len(asked)
    assert script.main(run) == 0 and len(asked) == n                        # nothing left to ask for
