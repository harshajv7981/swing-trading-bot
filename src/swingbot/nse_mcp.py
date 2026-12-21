"""Cross-check the nightly bhavcopy against NSE's own MCP server, for the paper trial's holdings.

    python -m swingbot.nse_mcp [--ledger data/state/momentum_trial.json]
                               [--bhavcopy data/raw/nse_archive data/raw/bhavcopy] [--out data/raw/nse_mcp_check.json]

NSE runs a free, read-only MCP server with end-of-day bhavcopy data (https://www.nseindia.com/nse-mcp,
no login). It is a second, independent route to the same numbers, so a close in the newest bhavcopy
file on disk that NSE's server reports differently points at a bad or half-written download.

For each stock the trial holds, this asks the server for the stock's recent daily history
(`get_stock_history`) and compares the close on the bhavcopy's date, series by series. It does not
use `get_ltp_by_date`: that tool ignores the series and has returned a warrant's price for a stock
(HDFC W3 for HDFC EQ on 30 Jun 2023).

NSE's MCP terms: informational, non-commercial use; not for real-time trading; no AI training on the
data. The answers are NSE data: the report stays in git-ignored data/raw/.

Exit code 0 when every close matches, 1 on any mismatch or a stock the server lacks, 2 when the
server or the files can't be read. The nightly Mac job notifies on anything but 0.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from collections.abc import Callable
from datetime import date
from pathlib import Path

from .bhavcopy import _texts, parse

URL = "https://mcp.nseindia.in/bhavcopy/cm/mcp"
LEDGER = Path("data/state/momentum_trial.json")
FOLDERS = (Path("data/raw/nse_archive"), Path("data/raw/bhavcopy"))
OUT = Path("data/raw/nse_mcp_check.json")
TOLERANCE = 0.005   # rupees: closes are quoted to the paisa
_UDIFF = re.compile(r"BhavCopy_NSE_CM_(?:0_0_0_)?(\d{8})", re.IGNORECASE)

Post = Callable[[dict, dict], tuple[dict, str]]   # (headers, body) -> (response headers, response text)


def _post(headers: dict, body: dict, url: str = URL, timeout: float = 60) -> tuple[dict, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "User-Agent": "swingbot-mcp-check/1.0", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return {k.lower(): v for k, v in resp.headers.items()}, resp.read().decode("utf-8", "replace")


def _message(text: str) -> dict:
    """A JSON-RPC reply sent as plain JSON or as server-sent events (the last `data:` line with a result)."""
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    found = {}
    for line in text.splitlines():
        if line.startswith("data:"):
            msg = json.loads(line[5:].strip())
            if "result" in msg or "error" in msg:
                found = msg
    if not found:
        raise ValueError("no JSON-RPC reply in the server's answer")
    return found


class Client:
    """The few JSON-RPC calls this needs over MCP's streamable HTTP transport."""

    def __init__(self, post: Post = _post):
        self.post, self.headers, self.next_id = post, {}, 1

    def _call(self, method: str, params: dict) -> tuple[dict, dict]:
        body = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        self.next_id += 1
        head, text = self.post(self.headers, body)
        msg = _message(text)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg["result"], head

    def start(self) -> None:
        _, head = self._call("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                            "clientInfo": {"name": "swingbot-mcp-check", "version": "1.0"}})
        if head.get("mcp-session-id"):
            self.headers["mcp-session-id"] = head["mcp-session-id"]
        self.post(self.headers, {"jsonrpc": "2.0", "method": "notifications/initialized"})

    def tool(self, name: str, args: dict) -> dict:
        result, _ = self._call("tools/call", {"name": name, "arguments": args})
        if result.get("isError"):
            raise RuntimeError(f"{name}: {result.get('content')}")
        text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        return json.loads(text)

    def closes(self, symbol: str, day: date) -> dict[str, float]:
        """The symbol's close on `day`, by series, from about a month of history ending that day."""
        hist = self.tool("get_stock_history", {"symbol": symbol, "months": 1, "endDate": day.isoformat()})
        return {r["series"]: float(r["close"]) for r in hist.get("data", []) if r.get("date") == day.isoformat()}


def latest_bhavcopy(folders) -> tuple[date, Path]:
    """The newest UDiFF bhavcopy (by the date in its name) across `folders`."""
    found = [(date(int(m[1][:4]), int(m[1][4:6]), int(m[1][6:])), p)
             for f in folders if f.is_dir() for p in f.iterdir() if (m := _UDIFF.search(p.name))]
    if not found:
        raise FileNotFoundError(f"no bhavcopy in {', '.join(map(str, folders))}")
    return max(found)


def holdings(ledger: Path) -> list[str]:
    months = json.loads(ledger.read_text()).get("months", [])
    if not months:
        raise ValueError(f"{ledger} has no booked month")
    return sorted(months[-1]["holdings"])


def check(symbols: list[str], day: date, file: Path, client: Client) -> dict:
    rows = parse(next(_texts(file)))
    rows = rows[rows["Symbol"].isin(symbols)]
    client.start()
    out = {"date": day.isoformat(), "file": file.name, "checked": 0, "mismatches": [], "missing": []}
    for sym in symbols:
        mine = {r.Series: float(r.Close) for r in rows[rows["Symbol"] == sym].itertuples()}
        if not mine:
            continue   # not traded that day: nothing to compare
        theirs = client.closes(sym, day)
        for series, close in mine.items():
            if series not in theirs:
                out["missing"].append({"symbol": sym, "series": series, "bhavcopy": close})
            elif abs(theirs[series] - close) > TOLERANCE:
                out["mismatches"].append({"symbol": sym, "series": series, "bhavcopy": close, "mcp": theirs[series]})
            else:
                out["checked"] += 1
    return out


def main(argv: list[str] | None = None, post: Post = _post) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--bhavcopy", type=Path, nargs="+", default=list(FOLDERS))
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    try:
        day, file = latest_bhavcopy(args.bhavcopy)
        report = check(holdings(args.ledger), day, file, Client(post))
    except Exception as e:   # noqa: BLE001 - one line for the nightly log, never a traceback
        print(f"NSE MCP check could not run: {e}", file=sys.stderr)
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    bad = len(report["mismatches"]) + len(report["missing"])
    print(f"NSE MCP check {report['date']}: {report['checked']} closes match, {bad} differ or missing")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
