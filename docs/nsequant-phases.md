# nsequant: phase plan and status

The working plan for the rebuild. The full spec, with the reasons and the equations, is
[nsequant-blueprint.md](nsequant-blueprint.md); §5 has the phase table and §4.3 the modules.
This file says where each phase stands and what to do next, so any session can pick up the work.
Update it whenever a phase moves.

Last updated: 12 Dec 2026.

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
| P2 Simulator and baseline | Universe filter, NSE cost model, daily T+1 VWAP simulator, M6 and the null composite | **Built** (PR #127); fee check done (PR #135); M6 runner `nsq backtest m6` built | Golden test passed; cost model matches a Groww contract note. **Open: the survivorship-free M6 result (run on the Mac)** |
| P3 Features and labels | `labels/`, `features/` (7 themes), feature registry | Not started | As-of invariance 100%; ≥ 3 themes with dev rank IC t > 2; no feature with dev IC above 0.15 |
| P4 Models and CPCV | Stage 1 ranker, Stage 2 meta-labeler, ensemble, monitor, CPCV harness, registry, stats | Not started | See blueprint §5 |
| P5 Portfolio and risk | Factor risk model, optimiser, vol target, bear brake, tax lots, rounding, trade sheet | Not started | See blueprint §5 |
| P6 Lockbox and shadow | Pre-registration, one lockbox run (2024-01 → 2026-11), 26 weekly shadow trade sheets, legacy removed | Not started | See blueprint §5 |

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
- **Next:** run the command under "Commands" on the Mac, and record the result in
  the trials ledger whichever way it comes out.

### 2. P3 labels (`src/nsequant/labels/`)

- 20-session forward total return from next-session VWAP to VWAP. Then make it sector-neutral, risk-scale it and gaussianise its rank (blueprint eq. 3).
- Triple-barrier label and uniqueness weights (AFML ch. 4).
- **Data gap:** sector-neutral needs NSE's industry classification as of each date. It isn't ingested yet.

### 3. P3 features (`src/nsequant/features/`)

Seven themes (blueprint §4.3 M5). Each feature is a pure function of `asof` data at t, ranked cross-sectionally.

| Theme | Data on hand? |
|---|---|
| Momentum, reversal, risk | Yes: bronze prices and the ledger |
| Liquidity | Yes, including delivery % from the MTO files |
| Context | Partly: Nifty 500 and India VIX (from 14 May 2014) are in `indices.parquet`. FII/DII flows are not ingested. |
| Events, fundamentals | No: these need filings (results XBRL, shareholding, bulk/block deals) with publication timestamps |

Start with the themes whose data is on hand. Add a feature registry, then the as-of invariance
test (200 samples plus Hypothesis). Then the dev-period (2015-07 → 2023-12) rank-IC table by theme,
run on the Mac.

### 4. P4 onward

Follow blueprint §5. Every model configuration is a registry trial. The lockbox (2024-01 → 2026-11)
is touched once.

## Open items outside the code

- NSE's research-data approval: read the terms before publishing or sharing anything built on this data.
- Corporate-action exports in `data/raw/corp_actions` are downloaded by hand. After a new one, run
  `nsq manifest data/raw/corp_actions` and `nsq ledger …` (see `scripts/mac_nightly.sh`).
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
```
