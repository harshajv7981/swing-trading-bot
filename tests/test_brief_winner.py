"""From the October 2027 booking the brief lists the race's winner (docs/research/oct-2027-race-prereg.md)."""

import json

import pandas as pd
import pytest
from test_momentum import write_stocks

from swingbot import adviser_brief, momentum, quality
from swingbot.markets.skills import Skills
from swingbot.risk.calendar import NSECalendar

CAL = NSECalendar({y: set() for y in (2025, 2026, 2027)})
OCT = 12   # the October 2027 booking's place in a ledger that starts in October 2026


@pytest.fixture(autouse=True)
def small_rule(monkeypatch):
    monkeypatch.setattr(momentum, "RANKS", (2, 6))
    monkeypatch.setattr(momentum, "TOP", 2)
    monkeypatch.setattr(momentum, "MIN_HISTORY", 30)


@pytest.fixture(scope="module")
def year(tmp_path_factory):
    """13 bookings, Oct 2026 to Nov 2027. M6 holds S4 and S5, which rise about 10% a month."""
    root = tmp_path_factory.mktemp("year")
    with pytest.MonkeyPatch.context() as mp:
        for name, value in (("RANKS", (2, 6)), ("TOP", 2), ("MIN_HISTORY", 30)):
            mp.setattr(momentum, name, value)
        write_stocks(root / "d", end="2027-11-30")
        momentum.update(root / "d", root / "l.json", CAL, start="2026-10-30")
    return root / "d", json.loads((root / "l.json").read_text()), momentum.load(root / "d")


class Race:
    def __init__(self, year, state, index=0.01, gold=0.0, name="nse-momentum", params=None):
        """The index and gold rise by a fixed share a month; the challenger holds S2 and S3."""
        self.data, ledger, (self.px, self.val) = year
        self.ledger = json.loads(json.dumps(ledger))
        self.state, self.skills = state, Skills(state)
        self.key = self.skills.propose("nse", name, params or {"lookback": 12, "n": 2}, "test", ["x"], owner="Harsha")
        self.status("shadow")
        for i, m in enumerate(self.ledger["months"]):
            m["indexes"] = {adviser_brief.FUND: 100 * (1 + index) ** i, momentum.GOLD: 100 * (1 + gold) ** i}
            m["ew"]["level"] = 1.0
            m["shadow"] = {self.key: ["S2", "S3"]}

    def status(self, new):
        self.skills._append("nse", {"kind": "skill_status", "skill": self.key, "status": new, "by": "Harsha",
                                    "why": "test"})

    def returns(self, *rets):
        """The challenger's return in each month from November 2026's list on."""
        for m, r in zip(self.ledger["months"][1:], rets, strict=False):
            self.skills.record_shadow("nse", self.key, m["date"][:7], r, 0.0)
        return self

    def brief(self, i=OCT, cap=100_000):
        return adviser_brief.brief(self.ledger, self.px, self.val, self.ledger["months"][i], {}, None, cap, self.state)


def listed(text):
    return [r.split("|")[3].strip() for r in text.splitlines() if r.startswith(("| 1 |", "| 2 |"))]


def test_before_october_2027_the_list_is_m6s_whichever_method_leads(year, tmp_path):
    text = Race(year, tmp_path).returns(*[0.3] * 11).brief(OCT - 1)
    assert sorted(listed(text)) == ["S4", "S5"] and "whichever method leads" in text


def test_the_method_furthest_ahead_of_the_index_gets_the_list_with_actions_and_sizes(year, tmp_path):
    race = Race(year, tmp_path).returns(*[0.3] * 11)
    race.ledger["months"][OCT - 1]["shadow"][race.key] = ["S1", "S3"]   # so S3 stayed, S2 is new, S1 left
    text = race.brief()
    assert sorted(listed(text)) == ["S2", "S3"] and "CLEARED FOR ADVISER REVIEW" in text
    assert "| BUY | S2 |" in text and "| HOLD | S3 |" in text and "**SELL (dropped from the list):** S1" in text
    s2 = race.px.loc[race.ledger["months"][OCT]["date"], "S2"]
    assert f"| {int(50_000 // s2):,} | new |" in text
    assert f"`{race.key}`" in text.split("## The list")[0]        # the status says whose list it is
    assert "12-1 month return (the ranking)" in text and "past 12 months, skipping the latest month" in text
    assert "not of this method" in text                           # M6's backtest is not the winner's


def test_m6_keeps_the_list_when_it_wins(year, tmp_path):
    text = Race(year, tmp_path).returns(*[0.02] * 11).brief()
    assert sorted(listed(text)) == ["S4", "S5"] and "not of this method" not in text
    assert "M6, the trial's rule won" in text


def test_the_gold_mix_wins_with_70_30_sizes(year, tmp_path):
    race = Race(year, tmp_path, gold=0.3).returns(*[0.02] * 11)
    text = race.brief()
    oct_ = race.ledger["months"][OCT]
    assert sorted(listed(text)) == ["S4", "S5"] and "CLEARED FOR ADVISER REVIEW" in text
    s4 = race.px.loc[oct_["date"], "S4"]
    assert f"| {int(35_000 // s4):,} |" in text                   # half of 70% of Rs 1 lakh
    assert f"{int(30_000 // oct_['indexes'][momentum.GOLD]):,} units of GOLDBEES" in text


def test_with_no_eligible_method_the_answer_is_the_index_fund_and_nothing_is_actionable(year, tmp_path):
    race = Race(year, tmp_path, index=0.5).returns(*[0.3] * 11)
    text = race.brief()
    assert "## Status: INDEX FUND" in text and "| BUY |" not in text and "| HOLD |" not in text
    # A paper account that clears its own gate does not overturn the race.
    race.ledger["months"][OCT]["value"] = race.ledger["capital"] * 131   # the index: 129.7 times
    assert adviser_brief.gate(race.ledger, race.ledger["months"][OCT])[0]
    assert "## Status: INDEX FUND" in race.brief()


def test_a_method_rejected_before_october_cannot_win(year, tmp_path):
    race = Race(year, tmp_path).returns(*[0.3] * 8)
    race.status("rejected")
    text = race.brief()
    assert sorted(listed(text)) == ["S4", "S5"] and "no longer running" in text


def test_the_october_winner_stays_but_loses_its_actions_when_it_falls_behind(year, tmp_path):
    race = Race(year, tmp_path).returns(*[0.3] * 11, -0.99)        # the last one settles in November 2027
    assert "CLEARED FOR ADVISER REVIEW" in race.brief(OCT)
    text = race.brief(OCT + 1)
    assert sorted(listed(text)) == ["S2", "S3"] and "PAPER ONLY" in text and "| BUY |" not in text


def test_a_winner_without_this_months_list_says_so_instead_of_showing_another_methods(year, tmp_path):
    race = Race(year, tmp_path, name="nse-quality", params={"n": 2}).returns(*[0.3] * 11)
    del race.ledger["months"][OCT]["shadow"][race.key]
    text = race.brief()
    assert listed(text) == [] and "no list for this month" in text and "CLEARED" not in text
    race.ledger["months"][OCT]["shadow"][race.key] = ["S3", "S2"]
    text = race.brief()
    assert listed(text) == ["S3", "S2"]                            # ranked by company figures, not by price
    assert "return on equity" in text and "no backtest" in text and "(the ranking)" not in text


def test_an_approved_method_stays_in_the_race(tmp_path):
    write_stocks(tmp_path / "d", end="2025-09-30")
    state = tmp_path / "state"
    sk = Skills(state)
    key = sk.propose("nse", "nse-momentum", {"lookback": 3, "n": 2}, "test", ["x"], owner="Harsha")
    for status in ("shadow", "approved"):
        sk._append("nse", {"kind": "skill_status", "skill": key, "status": status, "by": "Harsha", "why": "test"})
    ledger = state / "momentum_trial.json"
    momentum.update(tmp_path / "d", ledger, CAL, start="2025-07-01")
    assert set(sk.all("nse")[key]["shadow"]) == {"2025-07", "2025-08"}
    assert all(set(m["shadow"]) == {key} for m in json.loads(ledger.read_text())["months"])   # and never M6 itself


def test_the_brief_is_rewritten_once_the_quality_list_is_in(tmp_path, monkeypatch):
    write_stocks(tmp_path / "d")
    state = tmp_path / "state"
    sk = Skills(state)
    key = sk.propose("nse", "nse-quality", {"n": 2}, "test", ["x"], owner="Harsha")
    sk.decide("nse", key, "shadow", by="Harsha", why="test")
    monkeypatch.setattr(quality, "_shadow_day", lambda rec: "2025-01-01")
    monkeypatch.setattr(quality, "FRESH_DAYS", 10_000)
    monkeypatch.setattr(quality, "take", lambda names, fetch: {s: {"roe": 0.2, "de": 1.0, "sector": "IT"} for s in names})
    monkeypatch.setattr(adviser_brief, "DECISION", "2025-08")
    ledger = state / "momentum_trial.json"
    momentum.update(tmp_path / "d", ledger, CAL, start="2025-07-01")
    args = ["--ledger", str(ledger), "--data", str(tmp_path / "d"), "--bhavcopy", str(tmp_path / "none"),
            "--out", str(tmp_path / "out")]
    assert quality.main(args) == 0
    path = tmp_path / "out" / "brief-2025-08.md"
    assert path.exists()
    path.unlink()
    assert quality.main(args) == 0 and not path.exists()           # nothing new picked, nothing rewritten

    said = []
    monkeypatch.setattr(momentum, "notify", said.append)
    months = json.loads(ledger.read_text())
    del months["months"][-1]["shadow"]
    ledger.write_text(json.dumps(months))
    monkeypatch.setattr(adviser_brief, "write", lambda *a: 1 / 0)
    assert quality.main(args) == 0 and "brief" in said[0]          # a failure is told, and doesn't stop the night
