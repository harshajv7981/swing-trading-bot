import json

import pytest

from swingbot import nse_mcp

HEAD = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,"
        "StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,"
        "SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,"
        "Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4\n")


def row(day, sym, series, close):
    return (f"{day},{day},CM,NSE,STK,1,INE000000000,{sym},{series},,,,,{sym} LTD,1,1,1,{close},{close},1,,"
            f"{close},,,100,1,1,F1,1,,,,,\n")


class FakeServer:
    """NSE's MCP server: answers initialize and get_stock_history from `closes` {(sym, day): {series: close}}."""

    def __init__(self, closes, sse=False):
        self.closes, self.sse, self.calls = closes, sse, []

    def __call__(self, headers, body):
        self.calls.append((dict(headers), body))
        if "id" not in body:
            return {}, ""
        if body["method"] == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {}}
            return {"mcp-session-id": "abc"}, self._wrap(body, result)
        assert headers.get("mcp-session-id") == "abc"
        args = body["params"]["arguments"]
        day = args["endDate"]
        data = [{"symbol": args["symbol"], "series": s, "close": c, "date": day}
                for s, c in self.closes.get((args["symbol"], day), {}).items()]
        data.append({"symbol": args["symbol"], "series": "EQ", "close": 1.0, "date": "2026-11-01"})
        content = [{"type": "text", "text": json.dumps({"symbol": args["symbol"], "data": data})}]
        return {}, self._wrap(body, {"content": content})

    def _wrap(self, body, result):
        msg = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        return f"event: message\ndata: {msg}\n\n" if self.sse else msg


@pytest.fixture
def setup(tmp_path):
    arch = tmp_path / "nse_archive"
    arch.mkdir()
    (arch / "BhavCopy_NSE_CM_0_0_0_20261217_F_0000.csv").write_text(HEAD + row("2026-12-17", "AAA", "EQ", 99))
    (arch / "BhavCopy_NSE_CM_0_0_0_20261218_F_0000.csv").write_text(
        HEAD + row("2026-12-18", "AAA", "EQ", "100.50") + row("2026-12-18", "BBB", "BE", "20.05")
        + row("2026-12-18", "ZZZ", "EQ", 5))
    ledger = tmp_path / "trial.json"
    ledger.write_text(json.dumps({"months": [
        {"date": "2026-11-30", "holdings": {"AAA": {}, "BBB": {}, "CCC": {}}}]}))
    return tmp_path, arch, ledger


def run(tmp_path, arch, ledger, server):
    out = tmp_path / "report.json"
    code = nse_mcp.main(["--ledger", str(ledger), "--bhavcopy", str(arch), str(tmp_path / "none"),
                         "--out", str(out)], post=server)
    return code, json.loads(out.read_text()) if out.exists() else None


@pytest.mark.parametrize("sse", [False, True])
def test_all_match_on_the_newest_file(setup, sse):
    tmp_path, arch, ledger = setup
    server = FakeServer({("AAA", "2026-12-18"): {"EQ": 100.5}, ("BBB", "2026-12-18"): {"BE": 20.05}}, sse)
    code, rep = run(tmp_path, arch, ledger, server)
    assert code == 0
    assert rep["date"] == "2026-12-18" and rep["checked"] == 2 and not rep["mismatches"] and not rep["missing"]
    asked = [b["params"]["arguments"]["symbol"] for _, b in server.calls if b.get("method") == "tools/call"]
    assert asked == ["AAA", "BBB"]   # CCC did not trade that day; ZZZ is not held


def test_mismatch_and_series_kept_apart(setup):
    tmp_path, arch, ledger = setup
    # AAA's warrant line at another price must not stand in for its EQ line (the get_ltp_by_date trap)
    server = FakeServer({("AAA", "2026-12-18"): {"W3": 100.5, "EQ": 101.0}, ("BBB", "2026-12-18"): {"EQ": 20.05}})
    code, rep = run(tmp_path, arch, ledger, server)
    assert code == 1
    assert rep["mismatches"] == [{"symbol": "AAA", "series": "EQ", "bhavcopy": 100.5, "mcp": 101.0}]
    assert rep["missing"] == [{"symbol": "BBB", "series": "BE", "bhavcopy": 20.05}]


def test_server_down_is_code_2(setup, capsys):
    tmp_path, arch, ledger = setup

    def down(headers, body):
        raise OSError("connection refused")

    code, rep = run(tmp_path, arch, ledger, down)
    assert code == 2 and rep is None
    assert "could not run" in capsys.readouterr().err


def test_no_bhavcopy_is_code_2(tmp_path):
    ledger = tmp_path / "trial.json"
    ledger.write_text(json.dumps({"months": [{"holdings": {"AAA": {}}}]}))
    assert nse_mcp.main(["--ledger", str(ledger), "--bhavcopy", str(tmp_path), "--out", str(tmp_path / "r.json")],
                        post=FakeServer({})) == 2


def test_server_error_reply(setup):
    tmp_path, arch, ledger = setup

    def err(headers, body):
        return {}, json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32000, "message": "busy"}})

    code, _ = run(tmp_path, arch, ledger, err)
    assert code == 2
