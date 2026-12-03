"""Phase 1's data gate: is the adjusted panel complete and are its jumps all explained?

NSE does not re-base the previous close on an ex-date (seen in real UDiFF files, Nov 2026), so
there is no published factor to compare the ledger against. Instead:

1. **Coverage:** every equity (date, ISIN) in bronze is a panel row.
2. **ISIN changes are explained:** every ISIN that continues another is named by a ledger
   split or consolidation.
3. **Ledger factors are plausible:** on each ex-date the total-return-adjusted move from the
   last close is inside ±MAX_EVENT_MOVE: past NSE's widest circuit band (20%), with room for
   stocks that have no band. A wrong ratio shows up as a move of 50% or more. At least 99.9% must pass.
4. **No unexplained jumps:** no adjusted daily move beyond ±MAX_MOVE on a day without an event,
   except dates listed in `allow` after a look by hand.
5. **Canaries:** each named symbol is present to its expected last session.
"""

from __future__ import annotations

import pandas as pd

from .asof import Panel

MAX_EVENT_MOVE = 0.25
MAX_MOVE = 0.35
MIN_PLAUSIBLE = 0.999


def check(panel: Panel, canaries: dict[str, str | None] | None = None,
          allow: set[tuple[str, str]] = frozenset()) -> dict:
    adj = panel.get(adjust="total")
    adj["ret"] = adj["close"] / adj.groupby("sid")["close"].shift() - 1
    ev_days = set(zip(panel.events["sid"], panel.events["ex_date"]))
    is_event = pd.Series([k in ev_days for k in zip(adj["sid"], adj["date"])], index=adj.index)

    on_ev = adj[is_event]
    plausible = on_ev["ret"].abs().le(MAX_EVENT_MOVE)
    jumps = adj[~is_event & adj["ret"].abs().gt(MAX_MOVE)]
    jumps = jumps.loc[[(s, str(d.date())) not in allow for s, d in zip(jumps["sid"], jumps["date"])]]
    unexplained = panel.handoffs[~panel.handoffs["explained"]]

    last = panel.rows.merge(panel.master[["isin", "symbol"]].drop_duplicates(), on=["isin", "symbol"])
    last = last.groupby("symbol")["date"].max()
    canary = {sym: {"last_seen": str(last[sym].date()) if sym in last else None, "expected": exp,
                    "ok": sym in last and (exp is None or str(last[sym].date()) == exp)}
              for sym, exp in (canaries or {}).items()}

    gates = {
        "coverage": len(panel.pairs) == len(adj),
        "isin_changes_explained": unexplained.empty,
        "event_factors_plausible": bool(plausible.mean() >= MIN_PLAUSIBLE) if len(on_ev) else True,
        "no_unexplained_jumps": jumps.empty,
        "canaries_present": all(c["ok"] for c in canary.values()),
    }
    return {
        "passed": all(gates.values()),
        "gates": gates,
        "rows": len(adj), "securities": adj["sid"].nunique(), "events": len(on_ev),
        "implausible_events": on_ev.loc[~plausible, ["sid", "date", "ret"]].astype(str).values.tolist(),
        "unexplained_isin_changes": unexplained.astype(str).values.tolist(),
        "unexplained_jumps": jumps[["sid", "date", "ret"]].astype(str).values.tolist()[:50],
        "canaries": canary,
    }
