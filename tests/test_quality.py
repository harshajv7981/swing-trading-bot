import json
from datetime import date

import pandas as pd
import pytest
from test_momentum import write_stocks

from swingbot import momentum, quality
from swingbot.markets.skills import SkillRefused, Skills
from swingbot.risk.calendar import NSECalendar

CAL = NSECalendar({2025: set()})
FIGS = {"S2": {"roe": 0.30, "de": 20.0, "sector": "Industrials"},
        "S3": {"roe": 0.25, "de": 150.0, "sector": "Industrials"},      # too much debt
        "S4": {"roe": 0.40, "de": 10.0, "sector": "Financial Services"},  # lender
        "S5": {"roe": 0.10, "de": 0.0, "sector": "Technology"}}


@pytest.fixture(autouse=True)
def small_rule(monkeypatch):
    monkeypatch.setattr(momentum, "RANKS", (2, 6))
    monkeypatch.setattr(momentum, "TOP", 2)
    monkeypatch.setattr(momentum, "MIN_HISTORY", 30)


def q20_in_shadow(state):
    s = Skills(state)
    key = s.propose("nse", "nse-quality", {"n": 2}, "Q20 prereg", ["docs/research/quality-screen-prereg.md"],
                    owner="Harsha")
    s.decide("nse", key, "shadow", "Harsha", "forward-only entrant")   # no replay needed
    return s, key


@pytest.fixture
def shadow_since_2025(monkeypatch):
    """The registry stamps today's time; these tests book 2025 month-ends, after an earlier shadow day."""
    monkeypatch.setattr(quality, "_shadow_day", lambda rec: "2025-01-01")


def test_picks_keep_low_debt_non_lenders_and_rank_by_return_on_equity():
    assert quality.picks(FIGS, 2, 100.0) == ["S2", "S5"]
    assert quality.picks({"S9": {"roe": None, "de": 1.0}, "S2": FIGS["S2"]}, 2, 100.0) == ["S2"]


def test_a_quality_skill_is_forward_only(tmp_path):
    s, key = q20_in_shadow(tmp_path)
    assert s.all("nse")[key]["params"] == {"kind": "quality", "n": 2, "max_de": 100.0}
    with pytest.raises(SkillRefused, match="forward only"):
        s.replay("nse", key, pd.DataFrame(), None, "x")


def test_month_end_figures_are_taken_once_and_settled_at_the_next_booking(tmp_path, shadow_since_2025):
    state = tmp_path / "state"
    s, key = q20_in_shadow(state)
    ledger = state / "momentum_trial.json"
    write_stocks(tmp_path / "d", end="2025-08-29")
    momentum.update(tmp_path / "d", ledger, CAL, start="2025-07-01")
    asked = []
    fetch = lambda sym: asked.append(sym) or FIGS[sym]
    assert "picked 2 for 2025-08-29" in quality.run(ledger, date(2025, 8, 30), fetch)
    assert "nothing to pick" in quality.run(ledger, date(2025, 8, 31), fetch)
    assert sorted(asked) == ["S2", "S3", "S4", "S5"]   # the bucket, once
    aug = json.loads(ledger.read_text())["months"][-1]
    assert aug["shadow"][key] == ["S2", "S5"]
    snap = json.loads((state / "markets/nse/fundamentals/2025-08.json").read_text())
    assert snap["date"] == "2025-08-29" and snap["taken_utc"]

    write_stocks(tmp_path / "d", end="2025-09-30")
    momentum.update(tmp_path / "d", ledger, CAL, start="2025-07-01")
    rec = s.all("nse")[key]["shadow"]["2025-08"]
    px, _ = momentum.load(tmp_path / "d", since="2023-01-01")
    me = px.ffill(limit=5).groupby(px.index.to_period("M")).tail(1)
    gross = sum(me.at[pd.Timestamp("2025-09-30"), n] / me.at[pd.Timestamp("2025-08-29"), n] - 1
                for n in ["S2", "S5"]) / 2
    assert rec["ret"] == pytest.approx(gross - momentum.COST_SIDE)   # first list, bought from cash


def test_figures_are_not_taken_late(tmp_path, shadow_since_2025):
    state = tmp_path / "state"
    q20_in_shadow(state)
    ledger = state / "momentum_trial.json"
    write_stocks(tmp_path / "d", end="2025-08-29")
    momentum.update(tmp_path / "d", ledger, CAL, start="2025-07-01")
    assert "too late" in quality.run(ledger, date(2025, 9, 2), lambda s: FIGS[s])
    assert not json.loads(ledger.read_text())["months"][-1].get("shadow")


def test_no_list_for_a_month_end_before_the_skill_went_to_shadow(tmp_path):
    state = tmp_path / "state"
    q20_in_shadow(state)   # today, so after any 2025 month-end
    ledger = state / "momentum_trial.json"
    write_stocks(tmp_path / "d", end="2025-08-29")
    momentum.update(tmp_path / "d", ledger, CAL, start="2025-07-01")
    assert "nothing to pick" in quality.run(ledger, date(2025, 8, 30), lambda s: FIGS[s])
    assert not json.loads(ledger.read_text())["months"][-1].get("shadow")
    assert not (state / "markets/nse/fundamentals").exists()
