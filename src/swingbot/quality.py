"""Q20, the mid-cap quality screen (docs/research/quality-screen-prereg.md), forward only.

    python -m swingbot.quality [--ledger data/state/momentum_trial.json]

Run by the Mac's nightly job after `swingbot-momentum update`. For the newest booked
month-end it takes Yahoo's figures for that month's mid-cap bucket once, saves them with
the time they were taken (`<state>/markets/nse/fundamentals/YYYY-MM.json`), and adds the
pick of every quality skill in shadow to the month's shadow lists. The next booking
settles them like any shadow pick. Only figures taken within FRESH_DAYS of the month-end
are used; a month without them has no Q20 list. The adviser brief is written at the
booking, before this list exists, so it is written again here.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from .markets.skills import Skills
from .momentum import LEDGER

FRESH_DAYS = 3
FIELDS = {"returnOnEquity": "roe", "debtToEquity": "de", "sector": "sector", "mostRecentQuarter": "quarter"}


def yahoo(sym: str) -> dict:
    import yfinance as yf
    info = yf.Ticker(f"{sym}.NS").info or {}
    return {short: info.get(key) for key, short in FIELDS.items()}


def take(names: list[str], fetch=yahoo) -> dict[str, dict]:
    out = {}
    for s in names:
        try:
            out[s] = fetch(s)
        except Exception as e:  # noqa: BLE001 - one stock's failure leaves it out, not the month
            out[s] = {"error": str(e)[:200]}
    return out


def picks(figures: dict[str, dict], n: int, max_de: float) -> list[str]:
    keep = {s: f["roe"] for s, f in figures.items()
            if isinstance(f.get("roe"), (int, float)) and isinstance(f.get("de"), (int, float))
            and f["de"] <= max_de and f.get("sector") != "Financial Services"}
    return sorted(keep, key=lambda s: (-keep[s], s))[:n]


def _shadow_day(rec: dict) -> str:
    """The UTC day the skill last went to shadow, from its history ("<at_utc> shadow by ...")."""
    return next(h[:10] for h in reversed(rec["history"]) if h.split()[1] == "shadow")


def run(ledger_path: Path = LEDGER, today: date | None = None, fetch=yahoo) -> str:
    state = Path(ledger_path).parent
    quality = {k: v for k, v in Skills(state).racing("nse").items() if v["params"].get("kind") == "quality"}
    if not quality or not Path(ledger_path).exists():
        return "quality: no quality skill in shadow"
    ledger = json.loads(Path(ledger_path).read_text())
    month = ledger["months"][-1]
    # a skill's first list is the first month-end after it went to shadow (the prereg's "First list")
    todo = [k for k in quality if k not in (month.get("shadow") or {}) and month["date"] > _shadow_day(quality[k])]
    if not todo:
        return f"quality: nothing to pick for {month['date']}"
    snap = state / "markets" / "nse" / "fundamentals" / f"{month['date'][:7]}.json"
    if not snap.exists():
        if ((today or date.today()) - date.fromisoformat(month["date"])).days > FRESH_DAYS:
            return f"quality: no figures for {month['date']}, too late to take them now; no Q20 list this month"
        snap.parent.mkdir(parents=True, exist_ok=True)
        figures = take(month["ew"]["names"], fetch)
        snap.write_text(json.dumps({"date": month["date"], "taken_utc": datetime.now(UTC).isoformat(timespec="seconds"),
                                    "source": "Yahoo (yfinance .info)", "figures": figures}, indent=1))
    figures = json.loads(snap.read_text())["figures"]
    month["shadow"] = {**(month.get("shadow") or {}),
                       **{k: picks(figures, quality[k]["params"]["n"], quality[k]["params"]["max_de"]) for k in todo}}
    tmp = Path(ledger_path).with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=1))
    tmp.replace(ledger_path)
    return "quality: " + "; ".join(f"{k} picked {len(month['shadow'][k])} for {month['date']}" for k in todo)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m swingbot.quality", description=__doc__.split("\n\n")[0])
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--data", type=Path, default=Path("data/raw/eod2_data/daily"))
    ap.add_argument("--bhavcopy", type=Path, default=Path("data/raw/bhavcopy"))
    ap.add_argument("--out", type=Path, default=Path("runs/momentum-trial"))
    args = ap.parse_args(argv)
    said = run(args.ledger)
    print(said)
    if " picked " in said:
        from . import adviser_brief, momentum
        from .bhavcopy import read_dir
        try:
            print(f"rewrote {adviser_brief.write(args.data, None, args.ledger, args.out, read_dir(args.bhavcopy))}")
        except Exception as e:  # noqa: BLE001 - the list is saved; only the brief lacks it
            print(f"adviser brief not rewritten: {e!r}", file=sys.stderr)
            momentum.notify("The adviser brief lacks the quality list: see ~/Library/Logs/swingbot/momentum.log")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
