"""What one NSE delivery order costs, from the dated schedule in config/nse_costs.toml.

Pure arithmetic, unrounded: contract notes round each item to the paisa and STT
to the rupee per stock (tests/nsequant/test_nsq_costs_manifest_calendar.py checks a
real note). Spread and market impact are not here; they belong to the fill model.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path

DEFAULT = Path("config/nse_costs.toml")
RATES = ("stt", "exchange", "sebi", "stamp_buy", "gst")   # and optionally stamp_sell (stamp duty was on both sides before July 2020)
BROKER = ("brokerage_pct", "brokerage_max", "dp_charge")   # and optionally brokerage_min


@dataclass(frozen=True)
class Charges:
    """Rupees charged on one order."""
    stt: float
    exchange: float
    sebi: float
    stamp: float
    brokerage: float
    gst: float
    dp: float

    @property
    def total(self) -> float:
        return sum(getattr(self, f.name) for f in fields(self))


class CostModel:
    def __init__(self, schedule: list[dict], broker: dict | list[dict]):
        """`broker` is one tariff, or dated [[broker]] rows like the schedule's."""
        for row in schedule:
            if missing := [k for k in RATES if k not in row]:
                raise ValueError(f"schedule row from {row.get('from')} lacks {', '.join(missing)}")
        brokers = broker if isinstance(broker, list) else [{"from": date.min, **broker}]
        for row in brokers:
            if missing := [k for k in BROKER if k not in row]:
                raise ValueError(f"[broker] lacks {', '.join(missing)}")
        self.schedule = _dated(schedule)
        self.brokers = _dated(brokers)
        if not self.schedule:
            raise ValueError("the cost schedule is empty")

    @classmethod
    def load(cls, path: str | Path = DEFAULT) -> CostModel:
        raw = tomllib.loads(Path(path).read_text())
        return cls(raw.get("schedule", []), raw.get("broker", {}))

    def rates(self, on: date) -> dict:
        """The schedule row in force on `on`."""
        return _live(self.schedule, on, "NSE cost rates")

    def broker(self, on: date) -> dict:
        """The broker tariff in force on `on`."""
        return _live(self.brokers, on, "broker tariff")

    def charges(self, side: str, value: float, on: date) -> Charges:
        """Charges on one `side` ("buy" or "sell") order of `value` rupees traded on `on`."""
        if side not in ("buy", "sell"):
            raise ValueError(f"side must be buy or sell, not {side!r}")
        if value < 0:
            raise ValueError("value traded can't be negative")
        r, b, sell = self.rates(on), self.broker(on), side == "sell"
        # "Rs 20 or 0.1%, whichever is lower, at least Rs 2"
        brokerage = max(min(value * b["brokerage_pct"], b["brokerage_max"]), b.get("brokerage_min", 0.0)) if value else 0.0
        exchange, sebi = value * r["exchange"], value * r["sebi"]
        return Charges(stt=value * r["stt"], exchange=exchange, sebi=sebi,
                       stamp=value * (r.get("stamp_sell", 0.0) if sell else r["stamp_buy"]), brokerage=brokerage,
                       gst=r["gst"] * (brokerage + exchange + sebi),
                       dp=b["dp_charge"] if sell and value > 0 else 0.0)


def _dated(rows: list[dict]) -> list[dict]:
    return sorted(({**r, "from": r["from"] if isinstance(r["from"], date) else date.fromisoformat(str(r["from"]))}
                   for r in rows), key=lambda r: r["from"])


def _live(rows: list[dict], on: date, what: str) -> dict:
    live = [r for r in rows if r["from"] <= on]
    if not live:
        raise ValueError(f"no {what} before {rows[0]['from']} (asked for {on})")
    return live[-1]
