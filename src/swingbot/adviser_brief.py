"""The monthly adviser brief: the M6 rule's stock list, with the data behind each pick, to take to a
SEBI-registered adviser before any real money moves.

    swingbot-momentum brief --data data/raw/eod2_data/daily [--month 2026-10]

Written to runs/momentum-trial/brief-YYYY-MM.md (git-ignored, private). The nightly job writes a new one
after each month-end booking and sends a notification. The list is a rule's output, not a recommendation.
"""

from __future__ import annotations

import json
import math
from datetime import timedelta
from pathlib import Path

import pandas as pd

from .momentum import LEDGER, LOOKBACK, load, select
from .risk.portfolio import load_sectors
from .technicals import _wilder, true_range

OUT = Path("runs/momentum-trial")
YEAR = 250  # trading days
# The paper gate and the action columns: docs/research/momentum-paper-trial.md, "The paper gate" (fixed 2026-11-14).
GATE_MONTHS, FUND = 6, "Nifty Midcap150 Momentum 50"
ATR_DAYS, STOP_ATRS, CAP = 14, 2.0, 250_000.0

# The backtest and test results behind the rule, from docs/research (fixed numbers, not recomputed here).
EVIDENCE = """\
- **Backtest, Jan 2010 – Sep 2026, after costs:** the rule made +14.8% a year, or +12.0% after 20.8%
  short-term tax. Its worst fall was -59%. Nifty 50 buy-and-hold made +10.7% (+9.9% after tax), with a
  worst fall of -35% (book-rules-prereg.md).
- **Overfitting check:** 87 related versions were tried. The deflated Sharpe ratio is 0.78, short of the
  usual 0.95 bar, so the real edge is probably about half the backtest's (momentum-overfit-prereg.md).
- **Against the cheap alternative:** after tax, the rule trailed a Nifty Midcap150 Momentum 50 index fund
  over 2010–2026, but led it over the 49 months since that index launched. By the rule fixed beforehand,
  the fund wins (passive-twin-prereg.md).
- **Missing data:** companies that were later delisted are absent from the price history, which flatters
  a mid-cap rule. The size of that effect is unmeasured (survivorship-free-m6-prereg.md).
- **Turnover:** about half the list changes each month, so nearly every gain is short-term."""

QUESTIONS = """\
1. Does a 20-stock, equal-weight mid-cap list suit my risk profile and the money I can afford to lose?
2. Are any of these stocks under exchange surveillance (ASM/GSM), heavily pledged, or carrying governance
   or results concerns that price data can't show?
3. Is the list too concentrated in one sector, theme or business group?
4. Given about 50% monthly turnover and 20.8% short-term tax, is holding these directly better for me
   than a Midcap150 Momentum 50 index fund held over a year?
5. How much should go in, if anything, and how does it fit my written limits: a Rs 2.5 lakh cap, and
   stopping additions after a 25% fall?"""


def _month_end(ledger: dict, month: str | None) -> dict:
    months = ledger["months"]
    if not months:
        raise ValueError("no month booked yet")
    if month is None:
        return months[-1]
    m = next((m for m in months if m["date"].startswith(month)), None)
    if m is None:
        raise ValueError(f"no booking for {month}; booked: {', '.join(x['date'][:7] for x in months)}")
    return m


def rows(px: pd.DataFrame, val: pd.DataFrame, asof: pd.Timestamp, picks: list[str]) -> pd.DataFrame:
    """The numbers behind each pick, from data up to `asof` only."""
    px, val = px[px.index <= asof], val[val.index <= asof]
    me_px = px.ffill(limit=5).groupby(px.index.to_period("M")).tail(1)
    i = len(me_px) - 1
    score = me_px.iloc[i - 1] / me_px.iloc[i - LOOKBACK] - 1
    year = px.iloc[-YEAR:]
    daily = year.pct_change()
    out = pd.DataFrame(index=picks)
    out["score"] = score.reindex(picks)
    out["last_month"] = (me_px.iloc[i] / me_px.iloc[i - 1] - 1).reindex(picks)
    out["twelve_months"] = (me_px.iloc[i] / me_px.iloc[max(i - 12, 0)] - 1).reindex(picks)
    out["volatility"] = (daily.std() * math.sqrt(YEAR)).reindex(picks)
    out["worst_fall"] = (year / year.cummax() - 1).min().reindex(picks)
    out["traded_cr"] = (val.rolling(60, min_periods=40).median().iloc[-1] / 1e7).reindex(picks)
    out["close"] = px.iloc[-1].reindex(picks)
    return out.sort_values("score", ascending=False)


def gate(ledger: dict, month: dict) -> tuple[bool, list[str]]:
    """Whether the paper record clears the fixed bar at `month`, and each condition's result."""
    first = ledger["months"][0]
    results = sum(1 for m in ledger["months"] if m["date"] <= month["date"]) - 1
    paper = month["value"] / ledger["capital"] - 1
    ew = month["ew"]["level"] - 1
    a, b = first["indexes"].get(FUND), month["indexes"].get(FUND)
    fund = b / a - 1 if a and b else None
    checks = [
        (results >= GATE_MONTHS, f"{results} of {GATE_MONTHS} monthly results booked"),
        (paper > 0, f"paper account {paper:+.1%} since the start"),
        (paper > ew, f"mid-cap equal weight {ew:+.1%}"),
        (fund is not None and paper > fund, f"{FUND} index " + (f"{fund:+.1%}" if fund is not None else "n/a")),
    ]
    return all(ok for ok, _ in checks), [("pass: " if ok else "not yet: ") + text for ok, text in checks]


def stop_levels(data: Path, asof: pd.Timestamp, picks: list[str]) -> pd.Series:
    """Latest close minus STOP_ATRS x the 14-day Wilder average true range, from the raw OHLC files."""
    out = {}
    for sym in picks:
        p = data / f"{sym.lower()}.csv"
        if not p.exists():
            continue
        try:
            df = pd.read_csv(p, usecols=["Date", "High", "Low", "Close", "Series"], parse_dates=["Date"], index_col="Date")
        except ValueError:
            continue
        df = df[(df["Series"].fillna("EQ") == "EQ") & (df.index <= asof)]
        df = df[~df.index.duplicated()].sort_index().tail(120).rename(columns=str.lower)
        if df.empty or df.index[-1] != asof:   # the file stops before the month-end: no stop beats a stale one
            continue
        atr = _wilder(true_range(df), ATR_DAYS).iloc[-1]
        if pd.notna(atr):
            out[sym] = float(df["close"].iloc[-1] - STOP_ATRS * atr)
    return pd.Series(out, dtype=float)


def streak(ledger: dict, upto: str, sym: str) -> int:
    """Consecutive month-ends, ending at `upto`, that held `sym`."""
    n = 0
    for m in reversed([m for m in ledger["months"] if m["date"] <= upto]):
        if sym not in m["picks"]:
            break
        n += 1
    return n


def brief(ledger: dict, px: pd.DataFrame, val: pd.DataFrame, month: dict, sectors: dict[str, str],
          data: Path | None = None, cap: float = CAP, state_root: Path | None = None) -> str:
    asof = pd.Timestamp(month["date"])
    bucket, picks = select(px, val, asof)
    if sorted(picks) != sorted(month["picks"]):
        raise ValueError(f"the data no longer gives the booked picks for {month['date']}; check booking notes")
    prev = [m for m in ledger["months"] if m["date"] < month["date"]]
    before = set(prev[-1]["picks"]) if prev else set()
    t = rows(px, val, asof, picks)
    cleared, checks = gate(ledger, month)
    stops = stop_levels(data, asof, picks) if data is not None else pd.Series(dtype=float)
    slice_ = cap / len(picks)
    lines = [
        f"# Monthly stock list for adviser review: {asof:%B %Y}",
        "",
        f"As of the close on {asof.date()}. **The output of a fixed rule, not a recommendation.** It is for "
        "discussion with a SEBI-registered investment adviser before any money is invested. Past results don't "
        "predict future ones.",
        "",
        f"## Status: {'CLEARED FOR ADVISER REVIEW' if cleared else 'PAPER ONLY'}",
        "",
        "The paper gate, fixed before any result existed (momentum-paper-trial.md):",
        "",
        *[f"- {c}" for c in checks],
        "",
        ("The paper record clears the bar: actions, stop levels and sizes are filled in below for the adviser "
         "to confirm or reject." if cleared else
         "The paper record doesn't clear the bar yet, so there are no buy/sell actions or sizes. "
         "The list below is what the rule holds on paper; stop levels are shown for information."),
        "",
        "## The list",
        "",
        "Equal weight (about 5% each), held until the next month-end, then re-ranked.",
        "",
        "| # | Action | Stock | Sector | 6-1 month return (the ranking) | Last month | 12 months | Volatility | "
        f"Worst fall, past year | Traded value (Rs cr/day) | Close | Stop level (info only) | "
        f"Shares for Rs {slice_:,.0f} | In the list |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k, (sym, r) in enumerate(t.iterrows(), 1):
        held = sym in before
        status = f"{streak(ledger, month['date'], sym)} months" if held else "new"
        action = ("HOLD" if held else "BUY") if cleared else "paper"
        stop = f"{stops[sym]:,.2f} ({stops[sym] / r['close'] - 1:+.0%})" if sym in stops.index else "–"
        shares = f"{math.floor(slice_ / r['close']):,}" if cleared else "–"
        lines.append(f"| {k} | {action} | {sym} | {sectors.get(sym, '–')} | {r['score']:+.0%} | "
                     f"{r['last_month']:+.0%} | {r['twelve_months']:+.0%} | {r['volatility']:.0%} | "
                     f"{r['worst_fall']:.0%} | {r['traded_cr']:,.0f} | {r['close']:,.2f} | {stop} | {shares} | "
                     f"{status} |")
    added, dropped = sorted(set(picks) - before), sorted(before - set(picks))
    if prev:
        lines += ["", f"**Changes since {prev[-1]['date']}:** added {', '.join(added) or 'none'}; "
                      f"dropped {', '.join(dropped) or 'none'}."]
        if cleared and dropped:
            last = px[px.index <= asof].iloc[-1]
            lines += ["", "**SELL (dropped from the list):** " + ", ".join(
                f"{s} at about {last[s]:,.2f}" if s in last.index and pd.notna(last[s]) else s for s in dropped)]
    if len(stops):
        lines += ["", f"Stop levels are {STOP_ATRS:g} x the {ATR_DAYS}-day average true range below the close. "
                      "They are **information only**: the tested rule has no stop-loss and exits only at the month-end "
                      "re-rank. Stops of 2x and 3x ATR were tested on M6 over Nov 2021 - Oct 2026 and failed: they cut the "
                      "after-tax return by 11-13 points a year and did not make the worst fall shallower "
                      "(docs/research/m6-stop-loss-prereg.md)."]
    lines += [
        "",
        "## How the list is made",
        "",
        f"- **Universe:** NSE stocks ranked 101–250 by 60-day median traded value (a stand-in for the "
        f"mid-cap list), with at least ₹5 crore traded a day and a year of history. {len(bucket)} qualified "
        "this month.",
        "- **Ranking:** each stock's return over the past 6 months, skipping the latest month.",
        "- **Selection:** the top 20, equal weight, rebalanced at each month-end.",
        "- **What it ignores:** price data only. No earnings, valuation, news or governance checks.",
        "",
        "## What the evidence says about trusting it",
        "",
        EVIDENCE,
    ]
    if ledger["months"]:
        first, last = ledger["months"][0], month
        lines += [f"- **Forward paper trial:** started {first['date']}. As of {last['date']}, "
                  f"{last['value'] / ledger['capital'] - 1:+.1%} since the start, against "
                  f"{last['ew']['level'] - 1:+.1%} for the equal-weight mid-cap bucket. Judged in October 2027."]
    if state_root is not None:
        lines += ["", "## How the system is learning", "", *learning(state_root)]
    lines += ["", "## Questions to ask the adviser", "", QUESTIONS, ""]
    return "\n".join(lines)


TRIAL_SKILL = "nse-momentum@v1"  # the rule the running paper trial books; changing it needs a new pre-registration


def learning(state_root: Path) -> list[str]:
    """The closed loop's record (episodes, mistakes, lessons, skills), read-only, for the brief."""
    from collections import Counter

    from .markets.memory import Memory
    from .markets.skills import Skills

    mem, sk = Memory(state_root), Skills(state_root)
    skills = sk.all("nse")
    rule = skills.get(TRIAL_SKILL, {})
    p = rule.get("params", {})
    out = [f"- **Made by:** `{TRIAL_SKILL}`, the trial's rule ({p.get('lookback')}-{p.get('skip')} month momentum, "
           f"top {p.get('n')}), approved by {rule.get('approved_by', 'its pre-registration')}."]
    newer = sk.approved("nse", "nse-momentum")
    if newer and newer != TRIAL_SKILL:
        out.append(f"- **Newer approved version:** `{newer}`. It isn't making this list yet: putting it to work "
                   "needs its own pre-registration.")
    settled = [e for e in mem.episodes("nse").values() if e.get("status") == "settled"]
    mistakes = Counter(m for e in settled for m in e["mistakes"])
    out.append(f"- **Experience:** {len(settled)} settled month(s)"
               + (f"; mistakes found: {', '.join(f'{k} ({n})' for k, n in mistakes.most_common())}" if mistakes
                  else "; no mistakes recorded yet") + ".")
    lessons = mem.lessons("nse").values()
    approved = [x for x in lessons if x["status"] == "approved"]
    waiting = sum(1 for x in lessons if x["status"] == "proposed")
    out.append(f"- **Lessons approved:** {len(approved)}" + "".join(f"\n  - {x['text']}" for x in approved)
               + (f"\n- **Lessons waiting for your decision:** {waiting}" if waiting else ""))
    trying = {k: v for k, v in skills.items() if v["status"] in ("candidate", "shadow")}
    if not trying:
        out.append("- **Candidates being tested:** none.")
    for k, v in sorted(trying.items()):
        r = v["replays"][-1]["verdict"] if v["replays"] else "not replayed"
        sh = v["shadow"]
        rec = ""
        if sh:
            a = b = 1.0
            for x in sh.values():
                a, b = a * (1 + x["ret"]), b * (1 + x["current"])
            rec = f"; shadow {a - 1:+.1%} against {b - 1:+.1%} for the running rule"
        q = v["params"]
        out.append(f"- **Candidate `{k}`** ({q['lookback']}-{q['skip']}, top {q['n']}, band {q['band']:g}): "
                   f"{v['status']}, replay {r}, {len(sh)} of 6 shadow months{rec}. Reason: {v['reason']}.")
    out.append("- **The rule:** nothing changes this list on its own. A candidate needs a passing replay on the last 5 years "
               "of data, 6 forward months in shadow, and your sign-off.")
    return out


def _cap() -> float:
    """The written cap from config/real_money.toml, if it's there."""
    try:
        from .realpos import load_config
        return float(load_config()["cap"])
    except (OSError, KeyError, ValueError):
        return CAP


def write(data: Path, month: str | None = None, ledger_path: Path = LEDGER, out: Path = OUT,
          extra: pd.DataFrame | None = None) -> Path:
    """`extra`: the bhavcopy rows a month was booked with, when eod2_data hadn't reached it."""
    ledger = json.loads(ledger_path.read_text())
    m = _month_end(ledger, month)
    asof = pd.Timestamp(m["date"])
    # The same window `update` loaded when it booked this month, so the history cut-off ranks the same.
    px, val = load(data, since=str((asof.date().replace(day=1) - timedelta(days=800))), extra=extra)
    path = out / f"brief-{m['date'][:7]}.md"
    out.mkdir(parents=True, exist_ok=True)
    path.write_text(brief(ledger, px, val, m, load_sectors(), data, _cap(), Path(ledger_path).parent))
    return path
