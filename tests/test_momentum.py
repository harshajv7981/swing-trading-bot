import json

import pandas as pd
import pytest

from swingbot import momentum
from swingbot.risk.calendar import NSECalendar

N = 10
KNOWN_2025 = NSECalendar({2025: set()})  # every weekday a session


@pytest.fixture(autouse=True)
def small_rule(monkeypatch):
    # Ten stocks: ranks 3-6 by traded value are "mid", and the best 2 of those are held.
    monkeypatch.setattr(momentum, "RANKS", (2, 6))
    monkeypatch.setattr(momentum, "TOP", 2)
    monkeypatch.setattr(momentum, "MIN_HISTORY", 30)


def write_stocks(folder, end="2025-08-29", growth=None, extra=None):
    """S0 trades the most value, S9 the least; S9 grows fastest, S0 slowest."""
    folder.mkdir(exist_ok=True)
    days = pd.bdate_range("2025-01-01", end)
    for k in range(N):
        g = (growth or {}).get(k, 0.001 * k)
        close = pd.Series([100 * (1 + g) ** t for t in range(len(days))], index=days)
        df = pd.DataFrame({"Date": days.strftime("%Y-%m-%d"), "Close": close.round(4).values,
                           "Volume": ((N - k) * 1e8 / close).astype(int).values, "Series": "EQ"})
        if extra and k in extra:
            df = extra[k](df)
        df.to_csv(folder / f"s{k}.csv", index=False)
    (folder / "nifty midcap 150.csv").write_text("Date,Close\n2025-07-31,100\n2025-08-29,110\n")


def test_select_takes_the_best_momentum_inside_the_mid_ranks(tmp_path):
    write_stocks(tmp_path / "d")
    px, val = momentum.load(tmp_path / "d")
    bucket, picks = momentum.select(px, val, pd.Timestamp("2025-07-31"))
    assert bucket == ["S2", "S3", "S4", "S5"]  # S6-S9 grow faster but are outside the ranks
    assert picks == ["S5", "S4"]


def test_select_refuses_a_day_that_is_not_a_month_end(tmp_path):
    write_stocks(tmp_path / "d")
    px, val = momentum.load(tmp_path / "d")
    with pytest.raises(ValueError, match="not the last session"):
        momentum.select(px, val, pd.Timestamp("2025-07-30"))


def test_update_books_each_finished_month_once(tmp_path):
    write_stocks(tmp_path / "d")
    ledger = tmp_path / "ledger.json"
    done = momentum.update(tmp_path / "d", ledger, KNOWN_2025, start="2025-07-01")
    assert [m["date"] for m in done] == ["2025-07-31", "2025-08-29"]
    first = done[0]
    assert set(first["holdings"]) == {"S4", "S5"}
    assert {o["side"] for o in first["orders"]} == {"buy"}
    assert first["costs"] == pytest.approx(sum(o["shares"] * o["price"] for o in first["orders"]) * 0.002)
    assert first["cash"] >= 0
    assert first["cash"] + sum(h["shares"] * h["price"] for h in first["holdings"].values()) \
        == pytest.approx(1_000_000 - first["costs"])
    assert first["indexes"] == {"Nifty Midcap 150": 100.0}
    assert momentum.update(tmp_path / "d", ledger, KNOWN_2025, start="2025-07-01") == []
    assert len(json.loads(ledger.read_text())["months"]) == 2


def test_a_month_is_not_booked_until_the_data_finishes_it(tmp_path):
    write_stocks(tmp_path / "d")
    # Without a holiday list for 2025, 29 Aug cannot be known as August's last session.
    done = momentum.update(tmp_path / "d", tmp_path / "ledger.json", NSECalendar(), start="2025-07-01")
    assert [m["date"] for m in done] == ["2025-07-31"]
    write_stocks(tmp_path / "d", end="2025-08-27")
    assert momentum.update(tmp_path / "d", tmp_path / "l2.json", KNOWN_2025, start="2025-08-01") == []


def test_holdings_are_marked_to_the_next_month_end(tmp_path):
    write_stocks(tmp_path / "d")
    jul, aug = momentum.update(tmp_path / "d", tmp_path / "ledger.json", KNOWN_2025, start="2025-07-01")
    px = {k: pd.read_csv(tmp_path / "d" / f"s{k}.csv", index_col="Date")["Close"] for k in (4, 5)}
    held = sum(jul["holdings"][f"S{k}"]["shares"] * px[k]["2025-08-29"] for k in (4, 5))
    assert aug["value"] == pytest.approx(jul["cash"] + held)
    assert aug["ew"]["level"] < 1.1 and aug["ew"]["names"] == ["S2", "S3", "S4", "S5"]


def test_a_split_after_booking_scales_the_shares(tmp_path):
    write_stocks(tmp_path / "d")
    _, aug = momentum.update(tmp_path / "d", tmp_path / "ledger.json", KNOWN_2025, start="2025-07-01")

    def split(df):  # 2-for-1 on 11 Aug, left unadjusted in the file as eod2_data sometimes does
        df.loc[df["Date"] >= "2025-08-11", "Close"] /= 2
        return df

    write_stocks(tmp_path / "d2", end="2025-08-08")  # July booked before the split
    momentum.update(tmp_path / "d2", tmp_path / "l2.json", KNOWN_2025, start="2025-07-01")
    write_stocks(tmp_path / "d2", extra={5: split})
    (aug2,) = momentum.update(tmp_path / "d2", tmp_path / "l2.json", KNOWN_2025, start="2025-07-01")
    assert aug2["value"] == pytest.approx(aug["value"], rel=1e-6)
    assert any(n.startswith("S5: back-adjusted close") for n in aug2["notes"])


def test_a_holding_moved_to_the_be_series_is_still_priced_and_sold(tmp_path):
    def to_be(df):
        df.loc[df["Date"] >= "2025-08-01", "Series"] = "BE"
        return df

    write_stocks(tmp_path / "d", extra={5: to_be})
    jul, aug = momentum.update(tmp_path / "d", tmp_path / "ledger.json", KNOWN_2025, start="2025-07-01")
    assert "S5" in jul["holdings"] and "S5" not in aug["holdings"]  # out of the ranking, sold in BE
    sale = next(o for o in aug["orders"] if o["symbol"] == "S5")
    assert sale["side"] == "sell"
    assert sale["price"] == pytest.approx(pd.read_csv(tmp_path / "d" / "s5.csv", index_col="Date")["Close"]["2025-08-29"])


def test_report_shows_months_holdings_and_orders(tmp_path):
    write_stocks(tmp_path / "d")
    ledger = tmp_path / "ledger.json"
    assert "No month booked yet" in momentum.report(momentum.new_ledger())
    momentum.update(tmp_path / "d", ledger, KNOWN_2025, start="2025-07-01")
    text = momentum.report(json.loads(ledger.read_text()))
    assert "| 2025-08-29 |" in text and "Holdings from 2025-08-29" in text and "| S5 |" in text


def test_gold_shadow_holds_30_percent_gold_and_rebalances_in_december():
    def month(date, value, gold):
        return {"date": date, "value": value, "indexes": {momentum.GOLD: gold}}

    ledger = {"capital": 100.0, "months": [month("2025-10-31", 100.0, 10.0), month("2025-11-28", 110.0, 10.0),
                                           month("2025-12-31", 110.0, 20.0), month("2026-01-30", 110.0, 20.0)]}
    out = momentum.gold_mix(ledger)
    gold0 = 0.3 * (1 - momentum.GOLD_COST)
    assert out[0] == pytest.approx(0.7 + gold0)
    assert out[1] == pytest.approx(0.77 + gold0)  # stocks up 10%, gold flat
    total = 0.77 + 2 * gold0  # gold doubled, then back to 70/30 at the December booking
    moved = 2 * gold0 - 0.3 * total
    assert out[2] == pytest.approx(total - moved * (momentum.COST_SIDE + momentum.GOLD_COST))
    assert out[3] == pytest.approx(out[2])
    ledger["months"][1]["indexes"] = {}
    assert momentum.gold_mix(ledger)[1:] == [None, None, None]


def test_booking_also_records_nse_memory_and_never_fails_because_of_it(tmp_path, monkeypatch, capsys):
    write_stocks(tmp_path / "d")
    ledger = tmp_path / "state" / "momentum_trial.json"
    momentum.update(tmp_path / "d", ledger, KNOWN_2025, start="2025-07-01")
    assert "3 new episode records" in momentum.record_memory(ledger)       # July opened and settled, Aug opened
    episodes = tmp_path / "state" / "markets" / "nse" / "memory" / "episodes.jsonl"
    assert episodes.exists()
    assert "0 new" in momentum.record_memory(ledger)                        # once only
    ledger.write_text("not json")
    assert momentum.record_memory(ledger).startswith("memory not updated:")  # reported, not raised

    calls = []
    monkeypatch.setattr(momentum, "update", lambda *a, **k: [{"date": "2025-08-29", "value": 1.0, "orders": [],
                                                              "costs": 0.0}])
    monkeypatch.setattr(momentum, "record_memory", lambda path: calls.append(path) or "memory: ok")
    monkeypatch.setattr(momentum, "REPORT", tmp_path / "report.md")
    monkeypatch.setattr(momentum, "_scorecard", lambda *a: tmp_path / "card.html")
    ledger.write_text(json.dumps(momentum.new_ledger()))
    assert momentum.main(["update", "--data", str(tmp_path / "d"), "--ledger", str(ledger)]) == 0
    assert calls == [ledger]


def test_pull_retries_a_network_blip_then_notifies_and_raises(tmp_path, monkeypatch):
    import subprocess

    def flaky(fails):
        calls = []

        def run(cmd, check, timeout=None):
            calls.append("osascript" if cmd[0] == "osascript" else next(x for x in cmd if x in ("fetch", "reset")))
            if cmd[0] != "osascript":
                assert timeout and "http.lowSpeedTime=60" in cmd  # a stalled transfer can't hang the job
                if len(calls) <= fails:
                    raise (subprocess.TimeoutExpired(cmd, timeout) if len(calls) == 1 else
                           subprocess.CalledProcessError(128, cmd))
        return run, calls

    sleeps = []
    run, calls = flaky(1)  # the first fetch fails, the retry works
    momentum.pull(tmp_path / "daily", run=run, sleep=sleeps.append)
    assert calls == ["fetch", "fetch", "reset"] and sleeps == [60]

    monkeypatch.setattr(momentum.shutil, "which", lambda name: "/usr/bin/" + name)
    run, calls = flaky(99)
    with pytest.raises(subprocess.CalledProcessError):
        momentum.pull(tmp_path / "daily", run=run, sleep=sleeps.append)
    assert calls == ["fetch", "fetch", "fetch", "osascript"]


def test_shortfall_compares_the_next_session_with_the_booked_close(tmp_path):
    def ohlc(df):  # opens 1% above the close; high and low equal to it
        return df.assign(Open=df["Close"] * 1.01, High=df["Close"], Low=df["Close"])

    write_stocks(tmp_path / "d", extra={k: ohlc for k in range(N)})
    ledger = tmp_path / "ledger.json"
    momentum.update(tmp_path / "d", ledger, KNOWN_2025, start="2025-07-01")
    jul, aug = json.loads(ledger.read_text())["months"]
    assert "shortfall" not in aug  # 29 Aug is the data's last day: no next session yet
    s = jul["shortfall"]  # all buys; S4 and S5 grow 0.4% and 0.5% a day
    assert 1.01 * 1.004 - 1 < s["open"] < 1.01 * 1.005 - 1
    assert 0.004 < s["typical"] < 0.005
    assert s["value"] == pytest.approx(sum(o["shares"] * o["price"] for o in jul["orders"]))
    assert "| 2025-08-29 | pending |" in momentum.report(json.loads(ledger.read_text()))


def test_the_nightly_pull_warns_when_the_data_stops_moving(tmp_path, monkeypatch):
    write_stocks(tmp_path / "d")  # last bar 2025-08-29, long past
    said = []
    monkeypatch.setattr(momentum, "pull", lambda data: None)
    monkeypatch.setattr(momentum, "notify", said.append)
    monkeypatch.setattr(momentum, "REPORT", tmp_path / "report.md")
    monkeypatch.setattr(momentum, "_scorecard", lambda *a: tmp_path / "card.html")
    monkeypatch.setattr(momentum, "record_memory", lambda *a: "")
    args = ["update", "--data", str(tmp_path / "d"), "--ledger", str(tmp_path / "l.json")]
    momentum.main(args)
    assert said == []  # no --pull: no warning
    momentum.main(args + ["--pull"])
    assert len(said) == 1 and "days old" in said[0]


def test_a_benchmark_that_arrives_late_reaches_the_report(tmp_path, monkeypatch):
    write_stocks(tmp_path / "d")
    ledger, late = tmp_path / "l.json", tmp_path / "d" / "nifty midcap 150.csv"
    index = late.read_text()
    late.unlink()
    momentum.update(tmp_path / "d", ledger, KNOWN_2025, start="2025-07-01")
    monkeypatch.setattr(momentum, "REPORT", tmp_path / "report.md")
    monkeypatch.setattr(momentum, "_scorecard", lambda *a: tmp_path / "card.html")
    monkeypatch.setattr(momentum, "due", lambda *a: [])         # nothing new to book
    late.write_text(index)
    momentum.main(["update", "--data", str(tmp_path / "d"), "--ledger", str(ledger)])
    months = json.loads(ledger.read_text())["months"]
    assert months[1]["indexes"] and (tmp_path / "report.md").read_text() == momentum.report(json.loads(ledger.read_text()))


def test_bhavcopy_books_a_month_end_eod2_lacks_and_the_benchmark_fills_in_later(tmp_path):
    write_stocks(tmp_path / "full")
    write_stocks(tmp_path / "d", end="2025-08-15")
    (tmp_path / "d" / "nifty midcap 150.csv").write_text("Date,Close\n2025-07-31,100\n")
    rows = [pd.read_csv(tmp_path / "full" / f"s{k}.csv", parse_dates=["Date"]).assign(Symbol=f"S{k}")
            for k in range(N)]
    extra = pd.concat(rows)
    extra = extra[extra["Date"] > "2025-08-15"][["Date", "Symbol", "Series", "Close", "Volume"]]

    want = momentum.update(tmp_path / "full", tmp_path / "want.json", KNOWN_2025, start="2025-07-01")[1]
    jul, aug = momentum.update(tmp_path / "d", tmp_path / "l.json", KNOWN_2025, start="2025-07-01", extra=extra)
    assert aug["date"] == "2025-08-29" and aug["source"] == "eod2_data + bhavcopy"
    assert aug["picks"] == want["picks"] and aug["value"] == pytest.approx(want["value"])
    assert aug["holdings"] == want["holdings"]
    assert any("logged deviation" in n for n in aug["notes"])
    assert aug["indexes"] == {} and "shortfall" not in aug

    write_stocks(tmp_path / "d")  # eod2_data catches up: nothing rebooked, the benchmark fills in
    assert momentum.update(tmp_path / "d", tmp_path / "l.json", KNOWN_2025, start="2025-07-01") == []
    months = json.loads((tmp_path / "l.json").read_text())["months"]
    assert months[1]["indexes"] == {"Nifty Midcap 150": 110.0} and months[1]["picks"] == want["picks"]
