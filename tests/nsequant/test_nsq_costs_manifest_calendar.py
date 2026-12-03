"""Cost schedule arithmetic, the run manifest and the ported calendar."""

from datetime import date
from pathlib import Path

import pytest

from nsequant import manifest
from nsequant.calendar import NSECalendar
from nsequant.portfolio.costs import CostModel

ROOT = Path(__file__).resolve().parents[2]
COSTS = ROOT / "config" / "nse_costs.toml"


def test_worked_delivery_round_trip():
    m = CostModel.load(COSTS)
    buy = m.charges("buy", 100_000, date(2026, 6, 1))
    # STT 100 + exchange 3.07 + SEBI 0.10 + stamp 15 + GST 18% of (3.07 + 0.10)
    assert (buy.stt, buy.stamp, buy.dp) == pytest.approx((100, 15, 0))
    assert buy.gst == pytest.approx(0.5706)
    assert buy.total == pytest.approx(118.7406)
    sell = m.charges("sell", 100_000, date(2026, 6, 1))
    assert sell.stamp == 0 and sell.dp == pytest.approx(15.34)
    assert sell.total == pytest.approx(119.0806)


def test_rates_before_the_schedule_are_refused():
    with pytest.raises(ValueError, match="no NSE cost rates before 2024-10-01"):
        CostModel.load(COSTS).charges("buy", 1000, date(2024, 9, 30))


def test_brokerage_cap_and_bad_input():
    rates = {"from": "2024-10-01", "stt": 0.001, "exchange": 0.0, "sebi": 0.0, "stamp_buy": 0.0, "gst": 0.18}
    m = CostModel([rates], {"brokerage_pct": 0.0003, "brokerage_max": 20.0, "dp_charge": 0.0})
    c = m.charges("buy", 1_000_000, date(2025, 1, 1))
    assert c.brokerage == 20.0 and c.gst == pytest.approx(3.6)
    with pytest.raises(ValueError):
        m.charges("short", 1000, date(2025, 1, 1))
    with pytest.raises(ValueError, match="lacks stt"):
        CostModel([{"from": "2024-10-01"}], {})


def test_manifest_run_id_tracks_inputs_not_time(tmp_path):
    a = manifest.build(configs=[COSTS], data={"bhav": "abc"}, seeds={"model": 0}, root=ROOT)
    b = manifest.build(configs=[COSTS], data={"bhav": "abc"}, seeds={"model": 0}, root=ROOT)
    assert a["run_id"] == b["run_id"] and len(a["git"]["commit"]) == 40
    assert manifest.build(configs=[COSTS], seeds={"model": 1}, root=ROOT)["run_id"] != a["run_id"]
    assert a["configs"][str(COSTS)] == manifest.file_hash(COSTS)
    assert '"run_id"' in manifest.write(a, tmp_path / "run" / "run_manifest.json").read_text()


def test_calendar_port():
    cal = NSECalendar.load(ROOT / "config" / "nse_holidays.toml")
    assert not cal.is_session(date(2026, 1, 26)) and cal.is_session(date(2026, 1, 27))
    assert cal.add_sessions(date(2026, 1, 23), 1) == date(2026, 1, 27)
