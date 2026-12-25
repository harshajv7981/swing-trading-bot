# nsequant: phase plan and status

The working plan for the rebuild. The full spec, with the reasons and the equations, is
[nsequant-blueprint.md](nsequant-blueprint.md); §5 has the phase table and §4.3 the modules.
This file says where each phase stands and what to do next, so any session can pick up the work.
Update it whenever a phase moves.

Last updated: 25 Dec 2026.

## Where the work can happen

| Work | Where | Why |
|---|---|---|
| Code, tests, docs for any phase | Anywhere (a cloud session, a laptop, GitHub) | The tests run on the synthetic panel (`nsequant.synth`) |
| Anything that reads real NSE data: gate runs, backtests, IC tables, the M6 result | The Mac only | NSE data lives in the git-ignored `data/` there and never goes into git or GitHub Actions |

So a session away from the Mac builds and tests a module on synthetic data. It then leaves the
real-data run as a command for the Mac, written in the PR description.

## Ground rules

- No NSE data, or numbers copied from it, in git, tests or Actions. Tests use synthetic data or made-up figures.
- Every study is pre-registered (rules and pass bar written first) and counted in
  [research/trials-ledger.md](research/trials-ledger.md), pass or fail.
- Nothing places real orders. The end product is a trade sheet for the adviser.
- The nightly job (`scripts/mac_nightly.sh`) changes only with the owner's OK.
- One branch and PR per change. The owner approves each PR and each merge.

## Phases

| Phase | Builds | Status | Exit gate (blueprint §5) |
|---|---|---|---|
| P0 Scaffold | Package, uv lock, CI on synthetic data, run manifest, cost schedule, calendar | **Done** (PR #125) | Met |
| P1 Data layer | Real 2014–2026 history, nightly fetch, security master, CA ledger, reconciliation gate, `asof` panel, index closes and TRI, raw-file manifest | **Done** (PRs #126, #128–#142) | Met on 3,199 sessions; the gate runs nightly |
| P2 Simulator and baseline | Universe filter, NSE cost model, daily T+1 VWAP simulator, M6 and the null composite | **Built** (PR #127); fee check done (PR #135); M6 runner `nsq backtest m6` built | Golden test passed; cost model matches a Groww contract note. Survivorship-free M6 run 15 Dec 2026: **fails** its bar against the Momentum 50 TRI (t 0.79) |
| P3 Features and labels | `labels/`, `features/` (7 themes), feature registry | **Built** (PR #147, later themes in section 5): labels, 7 themes (events in part), registry, invariance test. Invariance 100% on synthetic and real data (PR #149). Dev IC table run 20 Dec: **misses its gate**, 2 of 4 themes with t > 2 (momentum, reversal). Rerun 23 Dec with the sector map, events and fundamentals (section 5): **passes**, 3 of 6 (momentum, reversal, events) | As-of invariance 100%; ≥ 3 themes with dev rank IC t > 2; no feature with dev IC above 0.15 |
| P4 Models and CPCV | Stage 1 ranker, Stage 2 meta-labeler, ensemble, monitor, CPCV harness, registry, stats | **Built** (PR #148); prereg [agreed 15 Dec](research/nsq-p4-models-prereg.md). Run 21–22 Dec: **fails** gates 2 and 4. Stage 1 IC 0.030, but IC-IR 0.19, and it beats the null composite on 0 of 9 paths. Stage 2 dropped. [Second attempt](research/nsq-p4-second-prereg.md) 23 Dec, Stage 1 only: **passes** all its gates (IC 0.045, IC-IR 0.35, beats both nulls on 8 of 9 paths), by a small margin (section 5) | Permuted IC within ±2 s.e. of 0; Stage 1 OOS rank IC ≥ 0.03 and IC-IR ≥ 0.25 (weekly); IC > 0 in ≥ 8 of 9 paths; beats the null in ≥ 7 of 9; Stage 2 kept only if median path net Sharpe +0.1 |
| P5 Portfolio and risk | Factor risk model, optimiser, vol target, bear brake, tax lots, rounding, trade sheet | **Fails**, 25 Dec. [Prereg](research/nsq-p5-portfolio-prereg.md) agreed 23 Dec; stop check passed that day (9 of 9 paths). Stopped 24 Dec, reopened 25 Dec by Harsha to build the full portfolio as agreed: after costs and tax it meets 2 of 8 marks (median Sharpe 0.64 against the index's 0.95, above it on 0 of 9 paths) | See blueprint §5 |
| P6 Lockbox and shadow | Pre-registration, one lockbox run (2024-01 → 2026-11), 26 weekly shadow trade sheets, legacy removed | Does not start: P5 failed, lockbox closed | See blueprint §5 |

## Next steps, in order

### 1. Close P2: the survivorship-free M6 result

- **Done:** the runner, `nsq backtest m6` (`src/nsequant/backtest.py`), tested on the synthetic panel
  (`tests/nsequant/test_nsq_backtest.py`). It builds the panel from `data/bronze` and the ledger, runs
  `baselines.m6` through `sim.simulate` with the NSE cost model, and writes `monthly.csv`, `fills.csv`,
  `targets.csv`, `summary.json` and `run_manifest.json`. Its monthly series:
  - `m6`: next-session VWAP, NSE costs, slippage, circuit locks, delistings at a 30% haircut, dividends
    paid in cash, from ₹10 lakh;
  - `m6_close`: the same picks with the legacy fill rules (same close, 0.20% a side, price only), so that
    against `legacy_m6` it shows mostly the survivorship effect (the corporate-action adjustment differs too);
  - `legacy_m6` (with `--legacy-eod2`): the legacy study on survivors-only eod2_data;
  - `tri_nifty_midcap150_momentum_50`: the benchmark TRI from `indices.parquet`.
- **Pre-registered** 13 Dec 2026 in [research/m6-survivorship-free-prereg.md](research/m6-survivorship-free-prereg.md):
  Dec 2021 – Nov 2026, pass if `m6` beats the Momentum 50 TRI (mean monthly difference > 0, t ≥ 1.5).
- **Run on the Mac, 15 Dec 2026** (run_id `3735fc257566058d`): **fails**. `m6` beat the TRI by 0.45% a month,
  but t = 0.79 against the bar of 1.5. The real-money plan for M6 and G30 is dropped; see
  [the prereg's results](research/m6-survivorship-free-prereg.md#results).

### 2. P3 labels (`src/nsequant/labels/`): built

- `forward.stage1`: 20-session total return from next-session VWAP to VWAP, neutralised, risk-scaled by
  σ̂_60 and gaussianised by rank, with five lambdarank grades (blueprint eq. 3). Each label carries its
  exit session `t1` for the P4 purge, and `stale_exit` where the security had no row at t+21.
- `triple_barrier.label`: +2σ̂·√20 / −1.5σ̂·√20 / 20 sessions from entry at VWAP_{t+1}; a vertical exit
  wins only if it beats the universe's equal-weight return by more than the round-trip cost. The
  default cost is the statutory 0.222%; P4 should pass a per-name cost (spread and impact).
- `weights.uniqueness`: AFML ch. 4 average uniqueness, overlaps counted per security.
- **Sector map (Dec 2026):** `nsq sectors` builds one from NSE's index constituent lists
  (`scripts/fetch_sector_lists.py`; past copies from the Internet Archive). There are too few dated
  lists to follow reclassifications, so each security keeps its latest sector for its whole history,
  and one no list names is "Unclassified" (see `nsequant.sectors`). Pass the map with `--sectors` to
  `features.ic`, `features.check` and `validate.study`; without it the label is market-neutral.

### 3. P3 features (`src/nsequant/features/`): five themes built

Each feature is a pure function of `Inputs` built from `asof.panel(…, asof=t)`, registered with its
theme and lookback. `registry.rank_cs` ranks each date to [0, 1]; `registry.winsorise` clips at 1/99%;
`registry.version()` hashes the feature code for the stored `feature_version`.

| Theme | Built | Still missing (data) |
|---|---|---|
| Momentum | 3- and 6-month, 12-1, 12-7, residual 12-1 (market only), 52-week high, frog-in-pan | Industry momentum (needs the sector map; coded, skipped without one); sector term in residual momentum |
| Reversal and lottery | 1-week, 1-month, MAX, distance from VWAP 20 | — |
| Risk | σ20, σ60, idiosyncratic σ60, Dimson β252, downside β252, skew 60 | — |
| Liquidity | log median value 60, Amihud, volume surge, delivery % and its change, trades per ₹ cr, Abdi–Ranaldo spread, lock count 20, non-EQ series flag | Turnover (needs shares outstanding) |
| Context | Market return 21/126, market σ20, breadth above 200-day average, dispersion; India VIX and its change when the index file has it | FII/DII flows (file not ingested) |
| Events | Announcement return over three sessions, sessions since results (with `--filings`); `sue` (with `--fundamentals`, from 2020) | Promoter holding and pledge, bulk/block deals |
| Fundamentals | `gross_prof`, `roe`, `sales_growth`, `earn_yield`, `book_price` (from 2018–2019) | Accruals, debt to equity: not in the XBRL files before 2021–2022 |

The market is the Nifty 500 from `indices.parquet` on the Mac; without it (the synthetic tests) an
equal-weight proxy is used and named in the inputs.

**As-of invariance test** (`features/check.py`, `tests/nsequant/test_nsq_features.py`): every feature is
computed from the full history and again from inputs built as of t alone (rows, corporate actions and
`max_lookback` sessions of history up to t). On the synthetic panel it passes on every planted event
date and the session before it plus random dates (over 2,000 values per feature), and it catches three
planted leaks (reading t+1, a price level a later split rescales, more history than the lookback).
The Hypothesis property tests in the same file are skipped until `hypothesis` is in the test group
(`uv add --group test hypothesis`; the blueprint names it, the lock doesn't have it yet).

**Done on the Mac:**

1. The invariance test on real data, 100% after the fixes in PR #149:
   `.venv/bin/python -m nsequant.features.check data/bronze --ledger data/raw/ca_ledger.csv --samples 200`
2. The dev-period rank-IC table, run 20 Dec 2026: 2 of 4 themes pass, so the gate is missed. Pre-registered 14 Dec 2026 in
   [research/nsq-p3-ic-prereg.md](research/nsq-p3-ic-prereg.md): a theme passes if its signed
   composite has t > 2; 3 of the 4 testable themes must pass; 4 trials, N 94 → 98.
   `.venv/bin/python -m nsequant.features.ic data/bronze --ledger data/raw/ca_ledger.csv --start 2015-07-01 --end 2023-12-31 --out runs/p3_ic`
   P4 goes ahead on its own gates (decided 21 Dec 2026); no feature is dropped or tuned on this table.

### 4. P4 models and CPCV (`src/nsequant/models/`, `src/nsequant/validate/`): built

- `models/dataset.py`: the weekly training table (one row per decision date and eligible name):
  Stage 1 label and grades, triple-barrier z, σ̂_60, uniqueness weights, `t1` for the purge.
- `models/ranker.py` (LightGBM lambdarank, eq. 4, 5 seeds), `models/ridge.py` (closed-form,
  penalty by inner purged CV), `models/ensemble.py` (Stage 1 = 0.6 / 0.4 rank blend; the null
  composite), `models/meta.py` (Stage 2: top-40 candidates, classifier, isotonic calibration,
  bet size, α), `models/monitor.py` (52-week IC switch to the null, back when the 26-week IC > 0;
  an IC is used only once its labels have ended).
- `validate/cpcv.py` (10 groups, 2 test, purge 20, embargo 10: 45 splits, 9 paths; purged
  k-fold; monthly walk-forward), `validate/stats.py` (IC, Newey–West, PSR, DSR, PBO by CSCV,
  stationary bootstrap, Hansen SPA, Romano–Wolf StepM, all numpy), `validate/registry.py`
  (append-only trial registry; N = registry trials + 104), `validate/leakage.py` (permuted-label
  test), `validate/study.py` (the P4 study and its gate; refuses an `--end` in the lockbox).
- LightGBM (in the lock since 15 Dec) is imported only when a model uses it. The prereg,
  [agreed 15 Dec](research/nsq-p4-models-prereg.md), fixes the blueprint settings: 2 trials, N 98 → 100.
- On synthetic data the permuted-label test passes an honest model and fails a planted leak.

**Run on the Mac, 21–22 Dec 2026** (run_id `eb0d6b363605e983`):
`.venv/bin/python -m nsequant.validate.study data/bronze --ledger data/raw/ca_ledger.csv --start 2015-07-01 --end 2023-12-31 --out runs/p4_cpcv --registry runs/registry.csv`
**Fails:** see [the prereg's results](research/nsq-p4-models-prereg.md#results). Stage 1 is not tuned on it.

### 5. A second P4 attempt (started 22 Dec 2026)

The first P4 run failed. A second needs new inputs, a new prereg and its own registry trials. In order:

1. **Sector map** (built, see section 2): sector-neutral labels, industry momentum, and the null
   composite's industry term. On real data (22 Dec 2026, 23 dated lists from 2006 to 2026): 98.4% of
   eligible stock-days in 2015–2023 have a sector (97.3% to 99.5% a year).
   **Found while checking:** the eligible universe includes ETFs (ISINs starting INF: LIQUIDBEES,
   NIFTYBEES, GOLDBEES…); LIQUIDBEES alone is eligible on 2,105 days. The P3 and P4 runs ranked them
   with the stocks. The new prereg should exclude them; P3 and P4 stay as run.
2. **Events** (built 22 Dec 2026): two features, `ear_3` (return over the market in the three sessions
   around the last results) and `results_age` (sessions since). `scripts/fetch_results.py` downloads two
   NSE lists, `nsq filings` turns them into `<bronze>/filings.parquet` (company, period, first
   publication time), and `--filings` on `features.ic`, `features.check` and `validate.study` uses it.
   A notice after 15:30 IST counts from the next session. Checked on real data, 2014 to Nov 2026:
   - **The results-filings list alone is not enough.** Its time is that of the structured filing, a
     median of up to four weeks after the news (March 2018 quarter). The "Financial Result Updates"
     announcements carry the real time, so the earliest notice of a period counts.
   - **Those two lists ran dry in March 2025** (found 2026-12-24), when NSE moved results to its "Integrated
     Filing" page and to "Outcome of Board Meeting" announcements. `fetch_results.py` reads both, and refuses
     a results month with hardly any entry. Results dates before 2025 are unchanged by it.
   - **Collected every month since 2026-12-24**: `scripts/monthly_filings.sh`, called by `mac_nightly.sh`, takes the
     two current lists, the XBRL files of the last three months and today's sector lists. The XBRL files
     published from January 2024 to August 2026 were added the same day (no study has read them: the lockbox
     stays closed). Total-return indices are still by hand.
   - NSE lists filings under a company's old ISIN; one replaced by a split before 2014 is matched by
     issuer code. Without that, about 15% of the eligible stocks had no results.
   - Coverage of eligible stocks (ETFs left out), quarters Dec 2014 to Sep 2023, 75 days after the
     quarter: about 98% in most. March 2020 and 2021 reach 96–98% later (extended deadlines).
   - **Known gap:** NSE did not use the announcement subject from August to November 2022, and its
     filings list is short there: June 2022 has 81% and September 2022 94%. The stocks missed keep
     their previous results' value until it goes stale (126 sessions).
   - Left out: bulk and block deals (NSE's historical endpoint returned 503 on 22 Dec), promoter
     holding and pledge.
3. **Fundamentals** (built 23 Dec 2026, XBRL files only, the owner's choice): `sales_growth`, `roe`,
   `gross_prof` (over book equity), `earn_yield`, `book_price`, and `sue` in the events theme.
   `scripts/fetch_xbrl.py` downloads the files the filings list names, `nsq fundamentals` turns them into
   `<bronze>/fundamentals.parquet`, and `--fundamentals` on `features.ic`, `features.check` and
   `validate.study` uses it. Checked on 17,792 files of 835 companies:
   - **Coverage of eligible stocks (ETFs left out), % of stock-days:**

     | Year | sales_growth | earn_yield | book_price | roe | gross_prof | sue |
     |---|---|---|---|---|---|---|
     | 2018 | 0 | 0 | 24 | 0 | 0 | 0 |
     | 2019 | 36 | 50 | 58 | 38 | 37 | 0 |
     | 2020 | 78 | 73 | 70 | 60 | 57 | 41 |
     | 2021 | 93 | 92 | 75 | 73 | 68 | 72 |
     | 2022 | 93 | 86 | 78 | 71 | 68 | 86 |
     | 2023 | 87 | 81 | 95 | 80 | 77 | 81 |

     Nothing before 2018, so these features are empty for the first half of the dev period. The models see
     a missing value as the middle rank.
   - **Late filings (fixed 24 Dec 2026):** a file that came days to years late used to postpone or replace its
     quarter's row. A row now holds only what was out within a day of the quarter's first filing. About 1% of
     rows changed; most of them now appear earlier. The P4 runs used the old table and are not rerun: figures
     in it could come too late, never before they were published.
   - `roe`, `gross_prof` and `book_price` need the year-end reserves, which many companies filed as zero before 2023.
   - **About 1% of the files (141) contradict their own earnings per share**, many exactly 100 times too
     small; their figures are left out. Wrong share counts are replaced by the count before. A few wrong
     balance sheets remain (two companies, 10 and 19 days).
   - Not in NSE's lists: most listed insurers, Abbott India, MCX and a few more (13 of 805 companies eligible
     in 2019–2023). NSE no longer serves about 160 files, mostly smaller private banks'.
   - As-of check on real data with the sector map, events and fundamentals: 100% (247 dates, 15.1 million values).
   - Not built: accruals and debt to equity (cash flow only from Sep 2021, borrowings from Sep 2022).
4. **The prereg**, [agreed 23 Dec 2026](research/nsq-p4-second-prereg.md):
   sector-neutral labels, funds left out (`universe.eligible`), Stage 1 only, and it must beat two null
   composites. Industry momentum is one value per sector, so it adds only noise against a
   sector-neutral label; the four-feature null alone could have been an easier bar.
5. **The runs** (23 Dec 2026): the IC table shows no leak and 3 of 6 themes pass; the P4 study passes all
   four gates. The lead over the price-only null is within noise (0.002 of IC, t 0.5), and from 2019 on
   Stage 1 trails it. Fundamentals show no signal of their own. Full tables in the prereg.

The dev period (2015-07 → 2023-12) has now been read four times: P3, P4, the second attempt and P5.
The registry counts them (N = 111), which is how the DSR pays for it.

### 6. P5 onward

**P5 failed on 25 Dec 2026** ([results](research/nsq-p5-portfolio-prereg.md#results)). With costs and tax, the full portfolio makes
14.5% a year on the median path against the Momentum 50 index's 23.5%, with a Sharpe of 0.64 against 0.95. Tax on holdings of
about two months is the largest cost. The trade sheet gives the benchmark allocation, blueprint §5's fail branch.
Nothing is reworked on 2015–2023 and the lockbox (2024-01 → 2026-11) stays closed. A new attempt needs data collected
forward from its own prereg; every model configuration is still a registry trial.

Built for it, tested on synthetic data and reusable: `portfolio/risk.py` (factor risk model), `portfolio/optimise.py` (weekly
optimiser), `portfolio/tax.py` (lot-level tax), `portfolio/weekly.py` (the decision), hooks in `sim.simulate` for a portfolio that
depends on its own past, and `validate/portfolio_study.py` (the study and its marks). The trade sheet itself is not built.

## Open items outside the code

- NSE's research-data approval: read the terms before publishing or sharing anything built on this data.
- Corporate actions up to 22 Dec 2026 are hand exports. From 23 Dec `scripts/fetch_corp_actions.py` fetches
  them every night (`scripts/mac_nightly.sh`), one file per month, again until 30 days after the month ends.
- A new "Scheme of Arrangement" row in an export still needs a hand check against its ex-date open
  (blueprint §3.1).

## Commands (on the Mac)

```bash
.venv/bin/python -m pytest -q tests/nsequant
.venv/bin/nsq check data/bronze --ledger data/raw/ca_ledger.csv --allow config/reconcile_allow.csv --canary RELIANCE
.venv/bin/nsq manifest data/raw/nse_archive data/raw/indices data/raw/corp_actions --verify
# the survivorship-free M6 result (outputs in runs/, which git ignores); --end is the last complete month's last session
.venv/bin/nsq backtest m6 data/bronze --ledger data/raw/ca_ledger.csv --start 2021-11-30 --end 2026-11-30 \
    --legacy-eod2 data/raw/eod2_data/daily --out runs/m6-survivorship-free
# P3: as-of invariance on real data, then (once the prereg is agreed) the dev-period rank-IC table
.venv/bin/python -m nsequant.features.check data/bronze --ledger data/raw/ca_ledger.csv --samples 200
.venv/bin/python -m nsequant.features.ic data/bronze --ledger data/raw/ca_ledger.csv --start 2015-07-01 --end 2023-12-31 --out runs/p3_ic
# P4 (after the P3 IC table). Once: install the new LightGBM dependency (macOS wheels need libomp)
brew install libomp && .venv/bin/pip install -e .
.venv/bin/python -m nsequant.validate.study data/bronze --ledger data/raw/ca_ledger.csv --start 2015-07-01 --end 2023-12-31 \
    --out runs/p4_cpcv --registry runs/registry.csv
# P5 run B (done 25 Dec 2026; the same configuration is not a new trial, a changed one is)
.venv/bin/python -m nsequant.validate.portfolio_study data/bronze --ledger data/raw/ca_ledger.csv --sectors data/raw/sector_map.csv \
    --filings data/bronze/filings.parquet --fundamentals data/bronze/fundamentals.parquet --scores runs/p4_second \
    --factors data/raw/indices/iima_4f_monthly_sba.csv --out runs/p5_run_b --registry runs/registry.csv
```
