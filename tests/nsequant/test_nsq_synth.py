"""The synthetic panel: deterministic, and every planted event visible in the raw rows."""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nsequant import synth

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def tables():
    return synth.generate()


def test_same_seed_same_tables_other_seed_differs(tables):
    assert synth.hashes(synth.generate()) == synth.hashes(tables)
    assert synth.hashes(synth.generate(seed=8))["bhav"] != synth.hashes(tables)["bhav"]


def test_same_hashes_in_fresh_processes_with_different_hash_seeds():
    def run(hash_seed: str) -> dict:
        env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONPATH": str(ROOT / "src")}
        out = subprocess.run([sys.executable, "-m", "nsequant.synth"], cwd=ROOT, env=env,
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)
    assert run("1") == run("2")


def test_every_planted_kind_is_there(tables):
    kinds = set(tables["planted"]["kind"])
    for ca in ("split", "bonus", "rights", "dividend", "consolidation", "demerger"):
        assert f"ca:{ca}" in kinds
    assert set(tables["corp_actions"]["type"]) == {"split", "bonus", "rights", "dividend", "consolidation",
                                                   "demerger"}
    assert {"delisted", "series_be", "rename", "suspended", "listing", "upper_lock", "lower_lock"} <= kinds
    assert tables["truth"]["security"].nunique() == 61
    assert tables["bhav"]["isin"].nunique() == 63   # the split and the consolidation each bring a new ISIN


def test_ohlc_volume_sane(tables):
    b = tables["bhav"]
    assert (b["low"] <= b[["open", "close"]].min(axis=1)).all()
    assert (b["high"] >= b[["open", "close"]].max(axis=1)).all()
    assert b["vwap"].between(b["low"], b["high"]).all()
    assert (b["volume"] > 0).all() and (b["deliv_qty"] <= b["volume"]).all()


def test_exactly_the_planted_circuit_locks_meet_the_lock_rule(tables):
    b = tables["bhav"].merge(tables["truth"], on=["date", "isin"])
    ret = b["close"] / (b["prev_close"] * b["f"] - b["div"]) - 1   # the economic move, not the ex-date jump
    up = (b["close"] == b["high"]) & (ret >= b["band"] - 0.0005)
    down = (b["close"] == b["low"]) & (ret <= 0.0005 - b["band"])
    found = set(zip(b.loc[up | down, "isin"], b.loc[up | down, "date"]))
    p = tables["planted"]
    planted = set(zip(*p.loc[p["kind"].str.endswith("_lock"), ["isin", "date"]].values.T))
    assert len(planted) == 5 and found == planted


def test_prev_close_is_never_rebased_and_isin_changes_on_split_and_consolidation(tables):
    b = tables["bhav"].merge(tables["truth"], on=["date", "isin"])
    for col in ("close", "isin"):
        b[f"last_{col}"] = b.groupby("security")[col].shift()
    b = b.dropna(subset=["last_close"])
    assert (b["f"] != 1).sum() == 5   # split, bonus, rights, consolidation, demerger (not the dividends)
    assert (b["prev_close"] == b["last_close"]).all()
    changed = b.loc[b["isin"] != b["last_isin"], ["last_isin", "date"]]
    ca = tables["corp_actions"]
    assert set(zip(changed["last_isin"], changed["date"])) == set(
        zip(*ca.loc[ca["type"].isin(["split", "consolidation"]), ["isin", "ex_date"]].values.T))


def test_truth_is_recoverable_from_raw_rows_and_ledger(tables):
    b = tables["bhav"].merge(tables["truth"], on=["date", "isin"])
    b["last"] = b.groupby("security")["close"].shift()
    step = (b["close"] / (b["last"] * b["f"] - b["div"])).fillna(1.0)
    rebuilt = step.groupby(b["security"]).cumprod() * (b.groupby("security")["tr"].transform("first"))
    assert np.allclose(rebuilt, b["tr"], rtol=1e-12)


def test_lifecycle_events(tables):
    b, days = tables["bhav"], pd.bdate_range(synth.START, synth.END)
    k, be_from, last = synth.DELIST
    rows = b[b["isin"] == synth.isin(k)]
    assert rows["date"].max() == days[last]
    assert (rows.loc[rows["date"] >= days[be_from], "series"] == "BE").all()

    k, a, z = synth.SUSPEND
    assert not b[(b["isin"] == synth.isin(k)) & b["date"].between(days[a], days[z])].size

    k, t, new = synth.RENAME
    renamed = b[b["isin"] == synth.isin(k)]
    assert set(renamed.loc[renamed["date"] >= days[t], "symbol"]) == {new}
    assert set(renamed.loc[renamed["date"] < days[t], "symbol"]) == {f"SYN{k:03d}"}

    k, t = synth.IPO
    assert b.loc[b["isin"] == synth.isin(k), "date"].min() == days[t]

    child = b[b["isin"] == synth.isin(60)]
    assert child["date"].min() == days[synth.CHILD_LISTS]
    parent_cum = b[(b["isin"] == synth.isin(6)) & (b["date"] == days[349])]["close"].item()
    assert child["prev_close"].iloc[0] == pytest.approx(0.3 * parent_cum, abs=0.01)
