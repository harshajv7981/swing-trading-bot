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
    # STT 100 + exchange 3.07 + SEBI 0.10 + stamp 15 + brokerage 20 (capped) + GST 18% of (20 + 3.07 + 0.10)
    assert (buy.stt, buy.stamp, buy.brokerage, buy.dp) == pytest.approx((100, 15, 20, 0))
    assert buy.gst == pytest.approx(4.1706)
    assert buy.total == pytest.approx(142.3406)
    sell = m.charges("sell", 100_000, date(2026, 6, 1))
    assert sell.stamp == 0 and sell.dp == pytest.approx(23.60)
    assert sell.total == pytest.approx(150.9406)


def test_a_real_groww_contract_note():
    # 27-11-2024, one NSE delivery sell of Rs 242.68 (2 shares at 121.34). The note's lines:
    # brokerage 2.00, exchange 0.01, IGST 0.36, STT 0.00, SEBI 0.00, stamp 0.00, net receivable 240.31;
    # DP statement 18.25 + 3.29 IGST = 21.54
    note = {"brokerage": 2.00, "exchange": 0.01, "gst": 0.36, "stt": 0.00, "sebi": 0.00, "stamp": 0.00, "dp": 21.54}
    c = CostModel.load(COSTS).charges("sell", 242.68, date(2024, 11, 27))
    ours = {k: round(getattr(c, k), 2) for k in note} | {"stt": round(c.stt)}   # STT is rounded to the rupee per stock
    assert ours == note
    assert round(242.68 - c.brokerage - c.exchange - c.sebi - c.gst, 2) == 240.31
    assert abs(c.total - sum(note.values())) < 1.0                              # the P2 gate: within Rs 1


def test_rates_before_the_schedule_are_refused():
    with pytest.raises(ValueError, match="no NSE cost rates before 2014-01-01"):
        CostModel.load(COSTS).charges("buy", 1000, date(2013, 12, 31))


@pytest.mark.parametrize("on, exchange, sebi, gst", [
    (date(2016, 1, 4), 3.2501, 0.20, 0.145),     # service tax with Swachh Bharat cess
    (date(2020, 7, 1), 3.2501, 0.05, 0.18),      # SEBI fee halved
    (date(2022, 6, 1), 3.4501, 0.10, 0.18),
    (date(2024, 5, 2), 3.32, 0.10, 0.18),
])
def test_older_rates_follow_the_circulars(on, exchange, sebi, gst):
    c = CostModel.load(COSTS).charges("buy", 100_000, on)       # Rs 1 lakh
    assert (round(c.exchange, 4), round(c.sebi, 4)) == (exchange, sebi)
    assert c.gst == pytest.approx(gst * (c.brokerage + c.exchange + c.sebi))



@pytest.mark.parametrize("on, side, stamp, brokerage, dp", [
    (date(2018, 6, 1), "sell", 5.0, 0.0, 15.93),     # both sides paid the state's stamp duty; no delivery brokerage
    (date(2018, 6, 1), "buy", 5.0, 0.0, 0.0),
    (date(2022, 6, 1), "buy", 15.0, 20.0, 0.0),       # 0.05% = Rs 50, capped at Rs 20
    (date(2022, 6, 1), "sell", 0.0, 20.0, 15.93),
])
def test_stamp_duty_and_broker_tariff_by_date(on, side, stamp, brokerage, dp):
    c = CostModel.load(COSTS).charges(side, 100_000, on)
    assert (round(c.stamp, 2), c.brokerage, c.dp) == (stamp, brokerage, dp)

def test_brokerage_cap_and_bad_input():
    rates = {"from": "2024-10-01", "stt": 0.001, "exchange": 0.0, "sebi": 0.0, "stamp_buy": 0.0, "gst": 0.18}
    m = CostModel([rates], {"brokerage_pct": 0.0003, "brokerage_max": 20.0, "dp_charge": 0.0})
    c = m.charges("buy", 1_000_000, date(2025, 1, 1))
    assert c.brokerage == 20.0 and c.gst == pytest.approx(3.6)
    m = CostModel([rates], {"brokerage_pct": 0.001, "brokerage_max": 20.0, "brokerage_min": 5.0, "dp_charge": 0.0})
    assert [m.charges("buy", v, date(2025, 1, 1)).brokerage for v in (0, 1_000, 10_000, 100_000)] == [0, 5, 10, 20]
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
