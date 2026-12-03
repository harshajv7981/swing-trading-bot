"""What one NSE delivery order costs, from the dated schedule in config/nse_costs.toml.

Pure arithmetic, unrounded: contract notes round some items per stock, and that
rounding is matched against a real note in phase 2. Spread and market impact are
not here; they belong to the fill model.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path

DEFAULT = Path("config/nse_costs.toml")
RATES = ("stt", "exchange", "sebi", "stamp_buy", "gst")
BROKER = ("brokerage_pct", "brokerage_max", "dp_charge")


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
    def __init__(self, schedule: list[dict], broker: dict):
        for row in schedule:
            if missing := [k for k in RATES if k not in row]:
                raise ValueError(f"schedule row from {row.get('from')} lacks {', '.join(missing)}")
        if missing := [k for k in BROKER if k not in broker]:
            raise ValueError(f"[broker] lacks {', '.join(missing)}")
        self.schedule = sorted(({**r, "from": date.fromisoformat(str(r["from"]))} for r in schedule),
                               key=lambda r: r["from"])
        if not self.schedule:
            raise ValueError("the cost schedule is empty")
        self.broker = broker

    @classmethod
    def load(cls, path: str | Path = DEFAULT) -> CostModel:
        raw = tomllib.loads(Path(path).read_text())
        return cls(raw.get("schedule", []), raw.get("broker", {}))

    def rates(self, on: date) -> dict:
        """The schedule row in force on `on`."""
        live = [r for r in self.schedule if r["from"] <= on]
        if not live:
            raise ValueError(f"no NSE cost rates before {self.schedule[0]['from']} (asked for {on})")
        return live[-1]

    def charges(self, side: str, value: float, on: date) -> Charges:
        """Charges on one `side` ("buy" or "sell") order of `value` rupees traded on `on`."""
        if side not in ("buy", "sell"):
            raise ValueError(f"side must be buy or sell, not {side!r}")
        if value < 0:
            raise ValueError("value traded can't be negative")
        r, b, sell = self.rates(on), self.broker, side == "sell"
        brokerage = min(value * b["brokerage_pct"], b["brokerage_max"])
        exchange, sebi = value * r["exchange"], value * r["sebi"]
        return Charges(stt=value * r["stt"], exchange=exchange, sebi=sebi,
                       stamp=0.0 if sell else value * r["stamp_buy"], brokerage=brokerage,
                       gst=r["gst"] * (brokerage + exchange + sebi),
                       dp=b["dp_charge"] if sell and value > 0 else 0.0)
