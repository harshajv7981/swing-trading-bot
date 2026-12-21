# nsequant P3: rank IC by theme in the dev period

**Status: agreed 2026-12-14; run 2026-12-20: fails gate 2 (2 of 4 themes, 3 needed).** Written 2026-12-12 with the P3 code (labels, features,
registry), before any real-data run. Harsha chose the window, the pass rule and the trial count
on 2026-12-14; the feature signs below are part of this plan and are confirmed with the PR review.
Everything above Results was written before the run.

This is the verification step of blueprint §5, phase P3
([nsequant-blueprint.md](../nsequant-blueprint.md), [phase plan](../nsequant-phases.md)).

## What is measured

- **Features:** every cross-sectional feature in `nsequant.features.registry` at the commit that
  is run (its `feature_version` hash goes in the run manifest). Context features (one value per
  date) have no cross-sectional IC and are left out.
- **Label:** the Stage 1 label y (blueprint eq. 3): the 20-session total return from next-session
  VWAP to VWAP, risk-scaled by σ̂_60 and gaussianised by rank. Sector map not ingested, so the
  label is **market-neutral, not sector-neutral** (see the phase plan's data gaps).
- **Universe:** `universe.eligible` with the blueprint's §3.2 rules (₹10 crore median value).
- **Dates:** the last session of each week, 2015-07-01 to 2023-12-31. The panel is cut at
  2023-12-31, so no label reads a 2024 price and the lockbox is not touched.
- **Statistic:** per theme, the mean weekly Spearman IC of the theme's signed composite (below)
  and its Newey–West t (4 lags, since 20-session labels overlap about four weeks). The same is
  reported per feature, for information only.
- **Theme composite:** on each date, each feature in the theme is ranked across the eligible
  names (0 to 1), centred, and multiplied by its sign from the table below. The composite is
  the mean over the features a name has. Features with sign 0 are reported but left out.

## Signs, fixed before the run

The expected direction of each feature, from the published effect (code: `SIGNS` in
`src/nsequant/features/ic.py`; a test fails if a feature has none). Changing a sign after the run
is a new trial.

| Theme | +1 (higher earns more) | −1 (lower earns more) | 0 (left out) |
|---|---|---|---|
| Momentum | mom_63, mom_126, mom_12_1, mom_12_7, resmom_12_1, ind_mom_126 (skipped until the sector map), high_52w | frog_in_pan (negative = smooth momentum) | — |
| Reversal | — | ret_5, ret_21, max_5_21, vwap_dist_20 | — |
| Risk (the low-risk effect) | — | vol_20, vol_60, ivol_60, beta_252, downside_beta_252, skew_60 | — |
| Liquidity | amihud_60, ar_spread_20 (illiquidity premium); vsurge_5_60 (high-volume premium); deliv_20, deliv_chg_5_60 (delivery % as informed buying) | log_medval_60 (size and liquidity) | trades_per_cr_20, lock_count_20, not_eq (no settled direction) |

Two signs are judgement calls worth a look: downside_beta_252 (Ang, Chen and Xing 2006 find a
*positive* downside-beta premium; −1 here keeps the risk theme one low-risk bet), and the
delivery-% pair (Indian evidence, thinner than the rest).

Context features (one value per date) have no cross-sectional IC and are left out.

Command (on the Mac):

```bash
.venv/bin/python -m nsequant.features.ic data/bronze --ledger data/raw/ca_ledger.csv \
    --start 2015-07-01 --end 2023-12-31 --out runs/p3_ic
```

## Pass bar (blueprint §5, P3 gate)

1. As-of invariance 100% on real data (`python -m nsequant.features.check`, 200 dates).
2. At least 3 themes pass: the theme composite has a mean IC above 0 with Newey–West t > 2
   (one-sided, since the signs are fixed). Only 4 themes can be tested now (momentum, reversal,
   risk, liquidity; events and fundamentals have no data), so this means 3 of those 4.
3. No feature with a dev |IC| above 0.15 (a leakage tripwire: any such feature is checked by
   hand before anything else).

The run prints the composite table and writes `ic_composites.csv`; `run_manifest.json` records
the signs, `themes_passing` and any leak flags.

## Choices made (Harsha, 2026-12-14)

- **Pass rule: signed composites.** One feature with |t| > 2 in a theme of 4–9 features is likely
  by chance; one pre-signed composite per theme is a single test.
- **Window: the blueprint's dev period, 2015-07 to 2023-12.** This departs from the 2026-11-16
  last-5-years rule in the [trials ledger](trials-ledger.md) on purpose: a 2021–26 window would
  read most of the lockbox (2024-01 to 2026-11), which the blueprint opens once, at P6. The
  survivorship-free M6 run keeps its 5-year window; it judges the old strategy, not a model.
- **Trial count: 4 trials,** one per theme composite. They go in the nsequant registry, so the
  DSR count (registry rows + 94, blueprint §4.4) goes from 94 to 98.

## What happens next

- **Pass:** P4 (models and CPCV) starts with the full feature set.
- **Fail on gate 2:** no feature is dropped or tuned on this table. The result is recorded and
  P4 is judged by its own gates, or P3 waits for the events and fundamentals themes.
- **A leak flag (gate 3):** the feature is fixed or removed, the invariance test is re-run, and
  the change is a new row in this file.

## Results

Run on Harsha's Mac on 20 Dec 2026, run_id `ac1b9c6a22ff96df` (`runs/p3_ic/`), commit `d248dab`,
`feature_version` `9e1a72820c755ab1`. 439 weekly dates.

**Verdict: fail.** Two of the four testable themes pass; the bar was three.

| Theme (signed composite) | Mean IC | Newey–West t | Weeks with IC > 0 | t > 2 |
|---|---|---|---|---|
| Momentum | 0.052 | 3.73 | 66% | Pass |
| Reversal | 0.018 | 2.26 | 56% | Pass |
| Liquidity | 0.013 | 1.90 | 58% | Fail |
| Risk | 0.010 | 0.51 | 47% | Fail |

| Gate | Result |
|---|---|
| 1. As-of invariance on real data | Pass: 247 dates, 13,159,781 values, 0 mismatches |
| 2. At least 3 themes with t > 2 | **Fail: 2** |
| 3. No feature with \|IC\| above 0.15 | Pass: the largest is 0.050 (mom_12_1) |

- **Changed before the run:** the first invariance check failed, and the fixes (PR #149) changed
  three feature definitions: lock_count_20, frog_in_pan and breadth_200. The table above was
  computed after those fixes. No sign, window or bar changed.
- `not_eq` has no IC, and `ind_mom_126` was skipped for want of the sector map.
- **Trials:** 4, as planned (N 94 → 98).

**What was decided** (Harsha, 21 Dec 2026): of the two routes above, P4 goes ahead and is judged by
its own gates. No feature, sign or theme is dropped or tuned on this table; P4 takes every
registered feature.
