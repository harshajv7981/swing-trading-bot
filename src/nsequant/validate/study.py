"""The P4 study: Stage 1 and Stage 2 through combinatorial purged CV, judged by the P4 gate
(blueprint section 5; pre-registrations docs/research/nsq-p4-models-prereg.md and nsq-p4-second-prereg.md).

Run on real data on the Mac only (NSE data never leaves it):

    .venv/bin/python -m nsequant.validate.study data/bronze --ledger data/raw/ca_ledger.csv \\
        --out runs/p4_cpcv --registry runs/registry.csv

What it does, in order:

1. Builds the weekly dataset (`models.dataset`) on the dev period. The panel is cut at `--end`
   (at most 2023-12-31), so no label reads a lockbox price; a later `--end` is refused.
2. **Stage 1 through CPCV** (10 groups, 2 test, purge 20, embargo 10: 45 fits, 9 paths). Per path:
   the weekly rank IC against y, its mean, IC-IR and Newey–West t, and on the same dates the IC of
   the null composite and of its two price features alone. Stage 1 must beat both.
3. **Permuted-label test**: the same Stage 1 config and CV on labels shuffled within each date
   (`SHUFFLES` times).
4. **Stage 2 through the same splits**: on each split, Stage 1 is refitted in a purged k-fold inside
   the training rows to get out-of-sample scores to learn from, then the meta-labeler is fitted and
   sizes the test candidates.
5. **Net Sharpe per path**, with and without Stage 2, from the daily simulator (T+1 VWAP, NSE
   costs, slippage, circuit locks). shortcut: the P5 optimiser does not exist yet, so the
   portfolio is the pre-registered placeholder: each week the top `top` names by Stage 1 score at
   equal weight, or with Stage 2 the top `top` by α among the candidates with a bet size, weighted
   by bet size.
6. The gate, the outputs, and one registry row per configuration evaluated (Stage 1, Stage 2).

Outputs in `--out`: path_ic.csv, ic_by_date.csv, scores.csv.gz, permuted.json, path_sharpe.csv,
gate.json and run_manifest.json.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..models import ensemble, meta as meta_mod
from . import cpcv, leakage
from .stats import ic_by_date, ic_summary, sharpe

DEV_START, DEV_END, LOCKBOX_START = "2015-07-01", "2023-12-31", "2024-01-01"
LAGS = 4
SHUFFLES = 5
GATE = {"permuted_se": 2.0, "ic": 0.03, "ic_ir": 0.25, "paths_ic_positive": 8, "paths_beat_null": 7,
        "stage2_sharpe_gain": 0.1}


@dataclass
class Config:
    """Everything that defines the trial. Its hash (with `stage`) is the registry's trial id."""
    stage1: dict = field(default_factory=lambda: copy.deepcopy(ensemble.BLUEPRINT))
    stage2: dict = field(default_factory=lambda: {"top": meta_mod.TOP, "learner": "lgbm", "learner_opts": {},
                                                  "inner_folds": meta_mod.INNER_FOLDS})
    cv: dict = field(default_factory=lambda: {"n_groups": cpcv.N_GROUPS, "n_test": cpcv.N_TEST,
                                              "purge": cpcv.PURGE, "embargo": cpcv.EMBARGO})
    portfolio: dict = field(default_factory=lambda: {"top": 20, "stage2_weights": "bet_size"})
    data: dict = field(default_factory=lambda: {"start": DEV_START, "end": DEV_END, "neutral": "market",
                                                "decisions": "weekly", "min_value": 1e8})

    def stage1_trial(self) -> dict:
        return {"stage": "stage1", "stage1": self.stage1, "cv": self.cv, "data": self.data}

    def stage2_trial(self) -> dict:
        return {"stage": "stage2", **self.stage1_trial(), "stage2": self.stage2, "portfolio": self.portfolio}


def stage1_factory(cfg: Config):
    return lambda: ensemble.Stage1(copy.deepcopy(cfg.stage1))


def make_cv(cfg: Config) -> cpcv.CPCV:
    return cpcv.CPCV(**cfg.cv)


def stage1_cpcv(ds, cfg: Config, splits=None) -> cpcv.Result:
    cv = make_cv(cfg)
    return cpcv.run(len(ds), ds.meta["date"], ds.meta["t1"], ds.sessions,
                    leakage.fit_predict(ds, stage1_factory(cfg)), cv, splits)


def stage1_report(ds, res: cpcv.Result, lags: int = LAGS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(path_ic: one row per path, ic_by_date: date × path ICs plus the two null composites')."""
    dates = ds.meta["date"].to_numpy()
    y = ds.meta["y"].to_numpy(float)
    null = ic_by_date(dates, ensemble.null_score(ds), y)
    price = ic_by_date(dates, ensemble.null_score(ds, ensemble.PRICE_NULL), y)
    by_date = {"null": null, "null_price": price}
    rows = []
    for p in res.paths.columns:
        ic = ic_by_date(dates, res.paths[p].to_numpy(), y)
        by_date[f"path{p}"] = ic
        s = ic_summary(ic, lags)
        nl, pr = float(null.reindex(ic.index).mean()), float(price.reindex(ic.index).mean())
        rows.append({"path": p, **s, "null_mean_ic": nl, "null_price_mean_ic": pr,
                     "beats_null": bool(s["mean_ic"] > max(nl, pr))})
    return pd.DataFrame(rows), pd.DataFrame(by_date).rename_axis("date").reset_index()


def stage2_cpcv(ds, cfg: Config, res: cpcv.Result) -> pd.DataFrame:
    """Bet size per row and path (0 outside the candidates), from the splits of the Stage 1 run."""
    s1 = stage1_factory(cfg)
    opts = cfg.stage2
    sizes = []
    for split, pred in zip(res.splits, res.preds):
        train, test = ds.take(split.train), ds.take(split.test)
        s_train = meta_mod.oof_scores(train, s1, opts.get("inner_folds", meta_mod.INNER_FOLDS))
        m = meta_mod.Meta(top=opts.get("top", meta_mod.TOP), learner=opts.get("learner", "lgbm"),
                          learner_opts=opts.get("learner_opts", {}),
                          inner_folds=opts.get("inner_folds", meta_mod.INNER_FOLDS))
        m.fit(train, s_train)
        sizes.append(pd.Series(m.size(test, pred.to_numpy()), index=split.test))
    out = np.full(res.paths.shape, np.nan)
    g = make_cv(cfg).groups(ds.meta["date"])
    for p, mapping in enumerate(make_cv(cfg).path_map()):
        for k, i in mapping.items():
            rows = np.flatnonzero(g == k)
            out[rows, p] = sizes[i].reindex(rows).to_numpy()
    return pd.DataFrame(out)


def targets(meta: pd.DataFrame, s, size=None, top: int = 20, cand_top: int = meta_mod.TOP) -> pd.DataFrame:
    """Weekly targets (date, sid, weight). Without `size`: top `top` by s, equal weight. With it: the
    candidates with size > 0, top `top` by α = (s − 0.5)·m·σ̂, weighted by m (all cash if none)."""
    df = pd.DataFrame({"date": meta["date"].to_numpy(), "sid": meta["sid"].to_numpy(), "s": np.asarray(s, float),
                       "sigma": meta["sigma"].to_numpy(float)})
    df = df[np.isfinite(df["s"])]
    out = []
    for d, g in df.groupby("date", sort=True):
        if size is None:
            pick = g.nlargest(top, "s")
            out.append(pick.assign(weight=1 / len(pick))[["date", "sid", "weight"]])
            continue
        m = pd.Series(np.asarray(size, float), index=meta.index).reindex(g.index).fillna(0.0)
        cand = g.assign(m=m.to_numpy())
        cand = cand[(cand["s"].rank(ascending=False, method="first") <= cand_top) & (cand["m"] > 0)]
        cand = cand.assign(a=meta_mod.alpha(cand["s"], cand["m"], cand["sigma"])).nlargest(top, "a")
        if len(cand):
            out.append(cand.assign(weight=cand["m"] / cand["m"].sum())[["date", "sid", "weight"]])
        else:    # nothing to buy: a zero weight on one name makes the simulator sell everything
            out.append(g.nlargest(1, "s").assign(weight=0.0)[["date", "sid", "weight"]])
    return pd.concat(out, ignore_index=True)


def net_sharpe(rows: pd.DataFrame, tg: pd.DataFrame, *, events=None, cost=None, capital: float = 1e7) -> dict:
    """Annualised Sharpe of the simulator's daily NAV from the first target date on."""
    from .. import sim
    first = tg["date"].min()
    res = sim.simulate(rows[rows["date"] >= first], tg, events=events, cost=cost or sim.flat(0.0), capital=capital)
    r = res.nav.pct_change().dropna()
    return {"sharpe": sharpe(r, 252), "sharpe_period": sharpe(r), "days": len(r),
            "costs": float(res.fills["cost"].sum()), "final_nav": float(res.nav.iloc[-1]), "returns": r}


def gate(path_ic: pd.DataFrame, permuted: dict | None, sharpes: pd.DataFrame | None) -> dict:
    g = GATE
    med_ic, med_ir = float(path_ic["mean_ic"].median()), float(path_ic["ic_ir"].median())
    out = {
        "permuted": None if permuted is None else bool(permuted["passes"]),
        "stage1_ic": {"median_path_ic": med_ic, "median_path_ic_ir": med_ir,
                      "passes": bool(med_ic >= g["ic"] and med_ir >= g["ic_ir"])},
        "paths_ic_positive": {"count": int((path_ic["mean_ic"] > 0).sum()), "of": len(path_ic),
                              "passes": bool((path_ic["mean_ic"] > 0).sum() >= g["paths_ic_positive"])},
        "paths_beat_null": {"count": int(path_ic["beats_null"].sum()), "of": len(path_ic),
                            "passes": bool(path_ic["beats_null"].sum() >= g["paths_beat_null"])},
    }
    keys = ["stage1_ic", "paths_ic_positive", "paths_beat_null"]
    out["passes"] = bool(all(out[k]["passes"] for k in keys) and out["permuted"] is not False)
    if sharpes is not None and "stage2" in sharpes:
        gain = float(sharpes["stage2"].median() - sharpes["stage1"].median())
        out["stage2"] = {"median_sharpe_stage1": float(sharpes["stage1"].median()),
                         "median_sharpe_stage2": float(sharpes["stage2"].median()), "gain": gain,
                         "keep": bool(gain >= g["stage2_sharpe_gain"])}
    out["bar"] = g
    return out


def run(ds, cfg: Config | None = None, *, rows=None, events=None, cost=None, stage2: bool = True,
        permuted: bool = True, capital: float = 1e7, shuffles: int = SHUFFLES) -> dict:
    """The whole study on one dataset. Without `rows` (simulator input), no Sharpe is computed."""
    cfg = cfg or Config()
    cv = make_cv(cfg)
    splits = cv.splits(ds.meta["date"], ds.meta["t1"], ds.sessions)
    res = stage1_cpcv(ds, cfg, splits)
    path_ic, by_date = stage1_report(ds, res)
    perm = leakage.permuted_label_test(ds, stage1_factory(cfg), cv, seeds=range(shuffles), splits=splits) if permuted else None
    sizes = stage2_cpcv(ds, cfg, res) if stage2 and "z" in ds.meta else None
    sharpes, returns = None, {}
    if rows is not None:
        top = cfg.portfolio.get("top", 20)
        recs = []
        for p in res.paths.columns:
            s = res.paths[p].to_numpy()
            a = net_sharpe(rows, targets(ds.meta, s, top=top), events=events, cost=cost, capital=capital)
            rec = {"path": p, "stage1": a["sharpe"], "stage1_costs": a["costs"]}
            returns[("stage1", p)] = a["returns"]
            if sizes is not None:
                b = net_sharpe(rows, targets(ds.meta, s, sizes[p].to_numpy(), top=top,
                                             cand_top=cfg.stage2.get("top", meta_mod.TOP)),
                               events=events, cost=cost, capital=capital)
                rec.update({"stage2": b["sharpe"], "stage2_costs": b["costs"]})
                returns[("stage2", p)] = b["returns"]
            recs.append(rec)
        sharpes = pd.DataFrame(recs)
    scores = ds.meta[["date", "sid", "y"]].copy()
    for p in res.paths.columns:
        scores[f"s{p}"] = res.paths[p].to_numpy()
        if sizes is not None:
            scores[f"m{p}"] = sizes[p].to_numpy()
    return {"config": cfg, "path_ic": path_ic, "ic_by_date": by_date, "permuted": perm, "sizes": sizes,
            "sharpes": sharpes, "returns": returns, "scores": scores, "gate": gate(path_ic, perm, sharpes)}


def median_path_returns(result: dict, stage: str) -> pd.Series | None:
    """The daily net returns of the path with the median Sharpe (what the registry stores)."""
    sh = result["sharpes"]
    if sh is None or stage not in sh:
        return None
    p = int(sh.sort_values(stage)["path"].iloc[len(sh) // 2])
    return result["returns"][(stage, p)]


def record(result: dict, registry, *, code: str = "", data: str = "") -> list[str]:
    """One registry row per configuration evaluated: Stage 1, and Stage 2 if it ran."""
    from .stats import sharpe as sr
    cfg, g = result["config"], result["gate"]
    ids = []
    r1 = median_path_returns(result, "stage1")
    ids.append(registry.record("p4_stage1", cfg.stage1_trial(), {"gate": g, "path_ic": result["path_ic"].to_dict("list")},
                               phase="P4", sharpe=None if r1 is None else sr(r1),
                               periods=None if r1 is None else len(r1), code=code, data=data))
    if result["sizes"] is not None:
        r2 = median_path_returns(result, "stage2")
        ids.append(registry.record("p4_stage2", cfg.stage2_trial(), {"stage2": g.get("stage2")}, phase="P4",
                                   sharpe=None if r2 is None else sr(r2), periods=None if r2 is None else len(r2),
                                   code=code, data=data))
    return ids


def write(result: dict, out: str | Path, manifest: dict) -> list[Path]:
    from .. import manifest as manifest_mod
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, df in (("path_ic.csv", result["path_ic"]), ("ic_by_date.csv", result["ic_by_date"]),
                     ("path_sharpe.csv", result["sharpes"])):
        if df is not None:
            df.to_csv(out / name, index=False, float_format="%.10g", lineterminator="\n")
            paths.append(out / name)
    result["scores"].to_csv(out / "scores.csv.gz", index=False, float_format="%.6g")
    paths.append(out / "scores.csv.gz")
    for name, obj in (("permuted.json", result["permuted"]), ("gate.json", result["gate"])):
        if obj is not None:
            (out / name).write_text(json.dumps(obj, indent=1, default=str) + "\n")
            paths.append(out / name)
    paths.append(manifest_mod.write(manifest, out / "run_manifest.json"))
    return paths


def load_config(path: str | None) -> Config:
    if path is None:
        return Config()
    raw = json.loads(Path(path).read_text())
    return Config(**{**asdict(Config()), **raw})


def prepare(bronze_dir, ledger, data: dict, *, market: str = "NIFTY 500", sectors=None, filings=None, fundamentals=None):
    """(dataset, simulator rows with locks and frictions, events, price-adjusted panel, the market's name), all
    cut at `data["end"]`."""
    from .. import sim, universe
    from ..features import inputs as inputs_mod
    from ..labels import triple_barrier
    from ..models import dataset
    from ..store import asof, bronze, corp_actions

    end = data["end"]
    panel = asof.Panel(bronze.read(bronze_dir), corp_actions.load(ledger))
    index = vix = None
    if (Path(bronze_dir) / bronze.INDICES).exists():
        idx = bronze.read_indices(bronze_dir)
        index = inputs_mod.market_from_indices(idx, market)
        vix = inputs_mod.vix_from_indices(idx)
    smap = pd.read_csv(sectors) if sectors else None
    filed = pd.read_parquet(filings) if filings else None
    fund = pd.read_parquet(fundamentals) if fundamentals else None
    inp = inputs_mod.build(panel, end=end, market=index, vix=vix, sector_map=smap, filings=filed, fundamentals=fund)
    raw = panel.get(end=end, asof=end, adjust="none")
    lk = universe.locks(raw, panel.events)
    el = universe.eligible(raw, lk, min_value=data["min_value"])
    mask = el.pivot(index="date", columns="sid", values="eligible").reindex(
        index=inp.dates, columns=inp.sids).fillna(False).astype(bool)
    adj = panel.get(end=end, asof=end, adjust="price")
    fr = sim.frictions(adj)
    spread = fr.pivot(index="date", columns="sid", values="half_spread").reindex(index=inp.dates, columns=inp.sids)
    tb_cost = triple_barrier.ROUND_TRIP + 2 * spread.fillna(spread.stack().median())
    tb = triple_barrier.label(inp, mask, cost=tb_cost)
    ds = dataset.build(inp, mask, start=data["start"], end=end, triple_barrier=tb)
    rows = raw.merge(lk[["sid", "date", "upper_lock", "lower_lock"]], on=["sid", "date"], how="left").merge(
        fr, on=["sid", "date"], how="left")
    return ds, rows, panel.events if len(panel.events) else None, adj, inp.market_name


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m nsequant.validate.study", description=__doc__.split("\n\n")[0])
    ap.add_argument("bronze")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--config", help="JSON with any of stage1, stage2, cv, portfolio, data (default: the blueprint)")
    ap.add_argument("--start", default=None, help=f"first decision date (default {DEV_START})")
    ap.add_argument("--end", default=None, help=f"the panel is cut here (default {DEV_END}; the lockbox is refused)")
    ap.add_argument("--market", default="NIFTY 500")
    ap.add_argument("--sectors", help="sector map CSV from `nsq sectors` (sid, valid_from, sector); without it labels are market-neutral")
    ap.add_argument("--filings", help="results publications from `nsq filings` (parquet); without it the events features are skipped")
    ap.add_argument("--fundamentals", help="results figures from `nsq fundamentals` (parquet); without it those features are skipped")
    ap.add_argument("--costs", default="config/nse_costs.toml")
    ap.add_argument("--capital", type=float, default=1e7)
    ap.add_argument("--no-stage2", action="store_true")
    ap.add_argument("--no-permuted", action="store_true")
    ap.add_argument("--registry", default=None, help="append the trials to this registry CSV (runs/registry.csv)")
    ap.add_argument("--out", default="runs/p4_cpcv")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
    cfg.data["start"] = a.start or cfg.data["start"]
    cfg.data["end"] = a.end or cfg.data["end"]
    if pd.Timestamp(cfg.data["end"]) >= pd.Timestamp(LOCKBOX_START):
        ap.error(f"--end {cfg.data['end']} reaches the lockbox (from {LOCKBOX_START}); it is opened once, in P6")

    from .. import manifest, sim
    from ..portfolio.costs import CostModel
    from .registry import Registry

    cfg.data["neutral"] = "sector" if a.sectors else "market"
    # part of the trial's id: the same models on other features are another trial
    cfg.data["inputs"] = [n for n in ("sectors", "filings", "fundamentals") if getattr(a, n)]
    cfg.data["funds"] = False                # universe.eligible leaves exchange-traded funds out
    ds, rows, events, _, market_name = prepare(a.bronze, a.ledger, cfg.data, market=a.market, sectors=a.sectors,
                                               filings=a.filings, fundamentals=a.fundamentals)

    result = run(ds, cfg, rows=rows, events=events, cost=sim.nse(CostModel.load(a.costs)), capital=a.capital,
                 stage2=not a.no_stage2, permuted=not a.no_permuted)
    from ..features import registry as feat_registry
    data = {"bronze": a.bronze, "ledger": manifest.file_hash(a.ledger)}
    if a.sectors:
        data["sectors"] = manifest.file_hash(a.sectors)
    if a.filings:
        data["filings"] = manifest.file_hash(a.filings)
    if a.fundamentals:
        data["fundamentals"] = manifest.file_hash(a.fundamentals)
    man = manifest.build(configs=[a.costs], data=data,
                         params=asdict(cfg), root=Path(__file__).resolve().parents[3])
    man.update({"feature_version": feat_registry.version(), "market": market_name, "rows": len(ds),
                "decision_dates": int(ds.meta["date"].nunique()), "features": ds.cs + ds.context})
    if a.registry:
        reg = Registry(a.registry)
        man["trials"] = record(result, reg, code=(man.get("git") or {}).get("commit", ""), data=man["run_id"])
        man["registry_n"] = reg.n_trials()
    write(result, a.out, man)
    print(json.dumps(result["gate"], indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
