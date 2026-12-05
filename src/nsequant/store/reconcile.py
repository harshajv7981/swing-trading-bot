"""Phase 1's data gate: is the adjusted panel complete and are its jumps all explained?

NSE does not re-base the previous close on an ex-date (seen in real UDiFF files, Nov 2026), so
there is no published factor to compare the ledger against. Instead:

1. **Coverage:** every equity (date, ISIN) in bronze is a panel row.
2. **ISIN changes are explained:** every share ISIN that continues another is named by a ledger
   split or consolidation. Fund units (ETFs, ISINs starting INF) are left out: their ISIN
   changes are fund events, not share corporate actions.
3. **Ledger factors are plausible:** on each ex-date the total-return-adjusted move from the
   last close is inside ±MAX_EVENT_MOVE: past NSE's widest circuit band (20%), with room for
   stocks that have no band. A wrong ratio shows up as a move of 50% or more. At least 99.9% must pass.
4. **No unexplained jumps:** no adjusted daily move beyond ±MAX_MOVE on a day without an event.
   A jump is accepted as a real move when NSE's own previous close shows the same move (so the
   data are not broken) and it cannot be a missed bonus, split or demerger: it is a rise, or the
   stock was under ₹PENNY (one price tick is a big move there), or it is the first trade after
   a halt. After a halt longer than HALT sessions the first trade passes even unconfirmed:
   NSE then prints a placeholder previous close (₹1.00 on relisting) or one from a venue
   outside this panel. NSE does not re-base its previous close on ex-dates, so a confirmed *fall* in an
   ordinary stock is exactly what a missed action looks like, and stays flagged. Fund units are
   left out (their unit splits are not in the ledger). shortcut: a missed consolidation (a rise)
   is only caught by gate 2, through its new ISIN.
   A smaller fall is flagged too when the adjusted open is more than MAX_OPEN_FALL below the
   last close: past NSE's widest daily band (20%), so on an ordinary day only an unbanded stock
   can open there, while a missed 1:2 bonus (-33%) or demerger opens there however the day ends.
   Only the long-halt exception applies to these.

Gates 2 and 4 skip (ISIN or sid, date) pairs in `allow`, a hand-reviewed list
(config/reconcile_allow.csv, loaded with `load_allow`).
5. **Canaries:** each named symbol is present to its expected last session.
"""

from __future__ import annotations

import pandas as pd

from .asof import Panel

MAX_EVENT_MOVE = 0.25
MAX_MOVE = 0.35
MIN_PLAUSIBLE = 0.999
CONFIRM_TOL = 0.02     # our adjusted move and NSE's close / previous close agree within 2%
PENNY = 1.0
HALT = 5               # sessions without a row
MAX_OPEN_FALL = 0.21
OPEN_MIN_PRICE = 5.0   # below this, one tick moves the open by a percent


def load_allow(path) -> set[tuple[str, str]]:
    """(ISIN or sid, YYYY-MM-DD) pairs from a CSV with columns id, date, check, reason."""
    df = pd.read_csv(path, dtype=str, comment="#").fillna("")
    if missing := {"id", "date", "check", "reason"} - set(df.columns):
        raise ValueError(f"allow-list lacks {', '.join(sorted(missing))}")
    if (df["reason"].str.strip() == "").any():
        raise ValueError("every allow-list entry needs a reason")
    return set(zip(df["id"], df["date"]))


def check(panel: Panel, canaries: dict[str, str | None] | None = None,
          allow: set[tuple[str, str]] = frozenset()) -> dict:
    adj = panel.get(adjust="total")
    prev = adj.groupby("sid")["date"].shift()
    adj["ret"] = adj["close"] / adj.groupby("sid")["close"].shift() - 1
    sessions = pd.Series(range(adj["date"].nunique()), index=sorted(adj["date"].unique()))
    gap = sessions.reindex(adj["date"]).to_numpy() - sessions.reindex(prev.fillna(adj["date"])).to_numpy()
    raw_prev = adj[["sid", "date"]].merge(panel.rows[["sid", "date", "prev_close"]], how="left")["prev_close"]
    # on a day without an event the adjusted close / previous close is NSE's own move
    confirmed = ((1 + adj["ret"]) / (adj["close"] / adj["prev_close"]) - 1).abs().lt(CONFIRM_TOL)
    real = (confirmed & (adj["ret"].gt(0) | raw_prev.lt(PENNY).to_numpy() | (gap > 1))) | (gap > HALT)
    fund = adj["sid"].str.startswith("INF")
    ev_days = set(zip(panel.events["sid"], panel.events["ex_date"]))
    is_event = pd.Series([k in ev_days for k in zip(adj["sid"], adj["date"])], index=adj.index)

    on_ev = adj[is_event]
    plausible = on_ev["ret"].abs().le(MAX_EVENT_MOVE)
    gap_open = (adj["open"] / adj.groupby("sid")["close"].shift()).fillna(1.0).to_numpy()
    open_break = (gap_open < 1 - MAX_OPEN_FALL) & raw_prev.ge(OPEN_MIN_PRICE).to_numpy() & (gap <= HALT)
    jumps = adj[~is_event & ~fund & ((adj["ret"].abs().gt(MAX_MOVE) & ~real) | open_break)]
    jumps = jumps.loc[[(s, str(d.date())) not in allow for s, d in zip(jumps["sid"], jumps["date"])]]
    h = panel.handoffs
    unexplained = h[~h["explained"] & ~h["isin"].str.startswith("INF")
                    & pd.Series([(i, str(pd.Timestamp(d).date())) not in allow for i, d in zip(h["isin"], h["date"])],
                                index=h.index, dtype=bool)]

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
        "jumps_accepted_as_real": int((~is_event & adj["ret"].abs().gt(MAX_MOVE) & real & ~fund & ~open_break).sum()),
        "unexplained_jump_count": len(jumps),
        "unexplained_jumps": jumps[["sid", "symbol", "date", "ret"]].astype(str).values.tolist()[:50],
        "canaries": canary,
    }
