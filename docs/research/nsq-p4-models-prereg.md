# nsequant P4: Stage 1 and Stage 2 through combinatorial purged CV, dev period

**Status: agreed 2026-12-15; run 2026-12-21/22: fails (gates 2 and 4); Stage 2 dropped.** Written with the P4 code (models, CPCV harness,
statistics, registry), before any real-data run. Harsha settled the six choices at the end on
2026-12-15 ("Use all six suggestions"). Everything above Results was written before the run.

This is the verification step of blueprint §5, phase P4
([nsequant-blueprint.md](../nsequant-blueprint.md), [phase plan](../nsequant-phases.md)).
It runs after the P3 IC table, which decides the feature set.

## What is measured

- **Rows:** one per (decision date, eligible security). Decision dates are the last session of
  each week, 2015-07-01 to 2023-12-31. The panel is cut at 2023-12-31, so no label reads a 2024
  price; the runner refuses an `--end` in the lockbox (2024-01 onward).
- **Universe:** `universe.eligible` with the §3.2 rules (₹10 crore median value).
- **Features:** every cross-sectional and context feature in the registry at the commit run (its
  `feature_version` goes in the manifest). Trees get within-date ranks; ridge gets within-date
  z-scores (winsorised 1/99%).
- **Labels:** Stage 1 y (eq. 3, market-neutral: no sector map yet) with five within-date grades
  for the ranker; Stage 2 z, the triple-barrier label (±1.5·σ̂·√20, 20 sessions). Rows are
  weighted by average label uniqueness.
- **Stage 1:** LightGBM lambdarank (eq. 4 settings, 600 rounds, 5 seeds averaged) blended
  0.6 / 0.4 by within-date rank with ridge (penalty chosen by purged 5-fold CV inside each
  training set, grid 1 to 10⁵).
- **Stage 2:** on each date the top 40 by Stage 1 score are candidates. A LightGBM classifier on
  the features, the score and its week-on-week change predicts z; its out-of-fold probabilities
  are calibrated isotonically; bet size m = max(0, 2Φ(z) − 1). Stage 2 learns from Stage 1
  scores that are out of sample (a purged 3-fold refit inside each training set).
- **CV:** CPCV with 10 groups of decision dates, 2 test groups, purge 20 sessions (by each row's
  own label end), embargo 10: 45 fits, 9 paths. Each path scores every row once, out of sample.
- **Per path:** the weekly Spearman IC of the Stage 1 score against y, its mean, IC-IR and
  Newey–West t (4 lags); the null composite's IC on the same dates (mean z of resmom_12_1,
  high_52w, and ind_mom_126 and gross_prof once they exist).
- **Net Sharpe per path:** the daily simulator (next-session VWAP, NSE costs, spread and impact,
  circuit locks), ₹1 crore paper capital. Until the P5 optimiser exists the portfolio is a
  placeholder (choice 4): each week the top 20 by Stage 1 score at equal weight; with
  Stage 2, the top 20 by α among the candidates with m > 0, weighted by m.
- **Permuted-label test:** the same Stage 1 and CV on y shuffled within each date (seed 0).

Command (on the Mac, after the P3 IC table, which fixes the feature set):

```bash
.venv/bin/python -m nsequant.validate.study data/bronze --ledger data/raw/ca_ledger.csv \
    --start 2015-07-01 --end 2023-12-31 --out runs/p4_cpcv --registry runs/registry.csv
```

## Pass bar (blueprint §5, P4 gate)

1. Permuted-label IC within ±2 standard errors of 0.
2. Stage 1 out-of-sample rank IC ≥ 0.03 and IC-IR ≥ 0.25, weekly, read on the median of the 9
   paths' mean IC and IC-IR (choice 3).
3. Mean IC > 0 in at least 8 of the 9 paths.
4. Stage 1's mean IC above the null composite's in at least 7 of the 9 paths.
5. Stage 2 is kept only if it raises the median path net Sharpe by at least 0.1. It is not part
   of the pass: P4 passes on 1–4, with or without Stage 2.

The run prints and writes `gate.json`, with `path_ic.csv`, `ic_by_date.csv`, `path_sharpe.csv`,
`permuted.json`, `scores.csv.gz` and `run_manifest.json`.

## Trials

Each configuration evaluated is one row in the registry (`runs/registry.csv` on the Mac). The DSR
count is registry trials + 98 (94 from the trials ledger, 4 from the P3 IC prereg). This study
adds 2 trials (Stage 1, Stage 2): N 98 → 100. A config can be promoted
only if it has a registry row (`Registry.require`).

## Shortcuts in the code (written down so nothing is hidden)

- The CPCV split and the statistics (PSR, DSR, PBO, SPA, StepM, stationary bootstrap) are written
  in numpy rather than taken from skfolio and arch, so the harness adds no dependency. The tests
  check them on planted data.
- The Stage 2 comparison uses a placeholder portfolio, not the P5 optimiser (choice 4).
- The monitor (52-week IC switch to the null composite) is built and tested but is not part of
  this gate; it runs in the P5/P6 walk-forward backtest.
- Labels are market-neutral, not sector-neutral, until the sector map is ingested.

## Choices made (Harsha, 2026-12-15)

1. **LightGBM is in the lock** (`lightgbm>=4`, locked at 4.7.0), so CI runs the LightGBM tests
   and the study runs the blueprint's Stage 1 and Stage 2.
2. **Hyperparameters fixed** at the blueprint's eq. 4 settings (Stage 2: the classifier settings
   in `models/meta.py`). No grid, so this is 2 trials: N 98 → 100.
3. **The IC bars read the median path:** the median of the 9 paths' mean IC and of their IC-IR.
   Averaging the IC series across paths first would read smoother and higher.
4. **Stage 2 is decided now,** on the placeholder portfolio above (top 20 by score, equal weight;
   with Stage 2, top 20 by α weighted by bet size), not deferred to the P5 optimiser.
5. **Triple-barrier cost:** statutory 0.222% plus twice each name's estimated half-spread
   (Abdi–Ranaldo), as the runner does; not the flat 0.222%.
6. **Permuted-label test: one shuffle** (seed 0), within ±2 standard errors of 0.

## What happens next

- **Pass:** P5 (risk model, optimiser, vol target, bear brake) builds on the Stage 1 config, and
  on Stage 2 if it was kept.
- **Fail:** the result is recorded here and in the trials ledger. A failed Stage 1 is not tuned
  until it passes; a changed config is a new trial and a new prereg note.

## Results

Run on Harsha's Mac, 21–22 Dec 2026, run_id `eb0d6b363605e983` (`runs/p4_cpcv/`), commit `cc92a93`
(clean), `feature_version` `9e1a72820c755ab1`, the same as the P3 table. 127,336 rows on 439 weekly
dates. Registry trials `0d39fe6a39d33493` (Stage 1) and `ee9f7585feeaa283` (Stage 2); N = 100.

**Verdict: fail.** Stage 1 has a real but small signal, and it is weaker than the null composite on
every path.

| Gate | Result | Bar | |
|---|---|---|---|
| 1. Permuted-label IC | 0.0051, t 1.89 | within ±2 s.e. | Pass |
| 2. Median path mean IC; median path IC-IR | 0.0301; **0.194** | ≥ 0.03; ≥ 0.25 | **Fail** (IC-IR) |
| 3. Paths with mean IC > 0 | 9 of 9 | ≥ 8 | Pass |
| 4. Paths beating the null composite | **0 of 9** | ≥ 7 | **Fail** |
| 5. Stage 2: median path net Sharpe gain | −0.27 (0.245 → −0.023) | ≥ +0.1 | Dropped |

- Path mean IC ranges from 0.020 to 0.037. The null composite (resmom_12_1 and high_52w; the
  other two terms need data not yet ingested) has a mean IC of 0.045 on the same dates.
- Stage 1's median path net Sharpe is 0.245 on the placeholder portfolio (top 20, equal weight,
  weekly), with ₹37–44 lakh of costs per path on ₹1 crore of paper capital.
- Mean IC by year, model (average of 9 paths) against the null, for information only:

| | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|---|---|---|---|---|
| Stage 1 | 0.044 | −0.007 | 0.038 | 0.090 | 0.097 | 0.013 | 0.013 | 0.004 | −0.021 |
| Null | 0.031 | −0.012 | 0.027 | 0.090 | 0.119 | 0.016 | 0.048 | 0.040 | 0.036 |

- The permuted-label t of 1.89 is close to the 2.0 limit. It passes, but if this config is ever
  rerun, more than one shuffle would be worth it.

**What this means, under the rules above:** Stage 1 is not tuned on this result. P5 does not build on
this Stage 1. Blueprint §5's fail branch applies: the trade sheet gives the benchmark allocation
(Momentum 50 or Nifty 500 index fund). Any new config, such as one with the missing sector,
events and fundamentals data, is a new trial and a new prereg note.
