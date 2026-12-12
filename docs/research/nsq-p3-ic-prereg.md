# nsequant P3: single-feature rank IC in the dev period (draft plan)

**Status: draft, not yet agreed.** Written 2026-12-12 with the P3 code (labels, features,
registry), before any real-data run. Nothing below has been run on NSE data. Harsha sets the
pass bar and the open choices marked **Harsha to decide**; the run waits until he has.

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
- **Statistic:** per feature, the mean weekly Spearman IC and its Newey–West t (4 lags, since
  20-session labels overlap about four weeks).

Command (on the Mac):

```bash
.venv/bin/python -m nsequant.features.ic data/bronze --ledger data/raw/ca_ledger.csv \
    --start 2015-07-01 --end 2023-12-31 --out runs/p3_ic
```

## Pass bar (blueprint §5, P3 gate)

1. As-of invariance 100% on real data (`python -m nsequant.features.check`, 200 dates).
2. At least 3 themes with dev rank IC t > 2.
3. No feature with a dev |IC| above 0.15 (a leakage tripwire: any such feature is checked by
   hand before anything else).

**Harsha to decide before the run:**

- **How a theme passes gate 2.** Options: (a) at least one feature in the theme with |t| > 2;
  (b) an equal-weight composite of the theme's ranked features, each signed in advance, with
  t > 2. (a) is looser: with 4–8 features per theme, one |t| > 2 by chance is likely. The code
  reports both the count of features above the bar and the strongest one per theme, so either
  can be read off.
- **Which signs count.** |t| is reported because some features earn when low (volatility,
  illiquidity). If a sign is to be fixed per feature in advance, list it here.
- **The window.** The 2026-11-16 method change in the [trials ledger](trials-ledger.md) says new
  NSE studies use the last 5 years only. The blueprint's dev period is 2015-07 to 2023-12. Say
  which applies to nsequant.
- **Trial count.** Whether this screen adds to N (the DSR count). It selects which features the
  P4 models get, so the blueprint would count it.

## What happens next

- **Pass:** P4 (models and CPCV) starts with the full feature set.
- **Fail on gate 2:** no feature is dropped or tuned on this table. The result is recorded and
  P4 is judged by its own gates, or P3 waits for the events and fundamentals themes.
- **A leak flag (gate 3):** the feature is fixed or removed, the invariance test is re-run, and
  the change is a new row in this file.

## Results

Not run.
