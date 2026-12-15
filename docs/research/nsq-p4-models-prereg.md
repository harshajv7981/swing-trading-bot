# nsequant P4: Stage 1 and Stage 2 through combinatorial purged CV, dev period

**Status: draft, 2026-12-15. Choices open, not run.** Written with the P4 code (models, CPCV
harness, statistics, registry), before any real-data run. The open choices at the end are
Harsha's; nothing here is run on NSE data until they are settled and this file says "agreed".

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
  placeholder (open choice 4): each week the top 20 by Stage 1 score at equal weight; with
  Stage 2, the top 20 by α among the candidates with m > 0, weighted by m.
- **Permuted-label test:** the same Stage 1 and CV on y shuffled within each date (seed 0).

Command (on the Mac, once this is agreed and LightGBM is in the lock):

```bash
.venv/bin/python -m nsequant.validate.study data/bronze --ledger data/raw/ca_ledger.csv \
    --start 2015-07-01 --end 2023-12-31 --out runs/p4_cpcv --registry runs/registry.csv
```

## Pass bar (blueprint §5, P4 gate)

1. Permuted-label IC within ±2 standard errors of 0.
2. Stage 1 out-of-sample rank IC ≥ 0.03 and IC-IR ≥ 0.25, weekly (read on the median path:
   open choice 3).
3. Mean IC > 0 in at least 8 of the 9 paths.
4. Stage 1's mean IC above the null composite's in at least 7 of the 9 paths.
5. Stage 2 is kept only if it raises the median path net Sharpe by at least 0.1. It is not part
   of the pass: P4 passes on 1–4, with or without Stage 2.

The run prints and writes `gate.json`, with `path_ic.csv`, `ic_by_date.csv`, `path_sharpe.csv`,
`permuted.json`, `scores.csv.gz` and `run_manifest.json`.

## Trials

Each configuration evaluated is one row in the registry (`runs/registry.csv` on the Mac). The DSR
count is registry trials + 98 (94 from the trials ledger, 4 from the P3 IC prereg). With the
leans below this study adds 2 trials (Stage 1, Stage 2): N 98 → 100. A config can be promoted
only if it has a registry row (`Registry.require`).

## Shortcuts in the code (written down so nothing is hidden)

- The CPCV split and the statistics (PSR, DSR, PBO, SPA, StepM, stationary bootstrap) are written
  in numpy rather than taken from skfolio and arch, so the harness adds no dependency. The tests
  check them on planted data.
- The Stage 2 comparison uses a placeholder portfolio, not the P5 optimiser (open choice 4).
- The monitor (52-week IC switch to the null composite) is built and tested but is not part of
  this gate; it runs in the P5/P6 walk-forward backtest.
- Labels are market-neutral, not sector-neutral, until the sector map is ingested.

## Open choices (Harsha's)

1. **LightGBM in the lock.** The blueprint's Stage 1 and Stage 2 both use it; the lock doesn't
   have it, so CI tests the harness with ridge and logistic models, and the study cannot run the
   blueprint config until it is added. Lean: add it (`uv add lightgbm`).
2. **Hyperparameters: fixed or a grid.** Lean: fixed at the blueprint's eq. 4 settings, so this
   is 2 trials. A grid would make every point a trial (a 3×3 grid on learning rate and leaves
   would be 9 Stage 1 trials and raise the DSR bar).
3. **Which number the IC bars read.** Lean: the median of the 9 paths' mean IC and IC-IR.
   The alternative is the IC series averaged across paths, which is smoother and reads higher.
4. **Stage 2's yardstick before P5.** Lean: the placeholder portfolio above, so Stage 2 is decided
   now. The alternative is to defer the keep-or-drop decision to P5, once the optimiser exists
   (Stage 2 would then be one more trial there).
5. **Triple-barrier cost.** Lean: statutory 0.222% plus twice each name's estimated half-spread
   (Abdi–Ranaldo), as the runner does now; the alternative is the flat 0.222%.
6. **Permuted-label seeds.** Lean: one seed (the bar is ±2 s.e. on one shuffle); the alternative
   is 5 seeds, all within ±2 s.e.

## What happens next

- **Pass:** P5 (risk model, optimiser, vol target, bear brake) builds on the Stage 1 config, and
  on Stage 2 if it was kept.
- **Fail:** the result is recorded here and in the trials ledger. A failed Stage 1 is not tuned
  until it passes; a changed config is a new trial and a new prereg note.
