# Survivorship-free M6 on nsequant: plan written before looking at results

**Written 13 Dec 2026, before the run. Window and pass bar chosen by Harsha on 13 Dec 2026.**

Rebuilt from the 14 Nov 2026 plan (removed 4 Dec 2026, in git history at
`fedc1df^:docs/research/survivorship-free-m6-prereg.md`). That plan was never run: the bulk NSE
history it needed was declined on 14 Nov. Since then the nsequant store holds NSE's own daily
files for 2014–2026, including stocks that later stopped trading (the nightly gate checks HDFC,
MINDTREE and GRUH through their last sessions), and `nsq backtest m6` (PR #146) runs M6 on it.

This study re-tests an existing rule, so it **adds no rules** (N unchanged).

## Data

- **Panel:** the nsequant bronze store (`data/bronze`), every EQ/BE/BZ/SM/ST row NSE published,
  2014 onward, adjusted by the corporate-action ledger (`data/raw/ca_ledger.csv`). It passes the
  P1 reconciliation gate nightly.
- **Who may be picked:** EQ-series rows only, as eod2_data held. A held stock keeps its real
  prices in any series.
- **Comparison data:** survivors-only eod2_data (`data/raw/eod2_data/daily`) through the legacy
  code, and the Nifty Midcap150 Momentum 50 TRI from `data/bronze/indices.parquet`.
- **Coverage check before any result is read:** the run manifest's data hashes are recorded, the
  nightly gate's last report shows passed, and `summary.json` lists the delistings the run realised.

## Rule (unchanged)

`baselines.m6`, the legacy rule: at each month-end, ranks 101–250 by 60-session median traded
value (≥ ₹5 crore, ≥ 260 sessions of history), top 20 by the 6-1 month return, equal weight.

Run through `nsq backtest m6` with its defaults:

| Series | Fills and costs |
|---|---|
| `m6` (judged) | Next-session VWAP, NSE cost model, slippage, circuit locks, 10% participation, dividends in cash; a held stock with no row for 20 sessions is sold at its last close × 0.7; ₹10 lakh, whole shares |
| `m6_close` | Same picks, legacy fills: same close, 0.20% a side, price only, a vanished stock carried at its last close |
| `legacy_m6` | The legacy study on eod2_data |

The old plan's "for information" worst case (a vanished stock counted at −100%) is replaced by the
simulator's 30% haircut, which `m6` already applies.

## Window (chosen 13 Dec 2026: A, last 5 years)

- **Months judged:** Dec 2021 – Nov 2026 (60), picks from the 30 Nov 2021 month-end.
- **Command:** `nsq backtest m6 data/bronze --ledger data/raw/ca_ledger.csv --start 2021-11-30 --end 2026-11-30 --legacy-eod2 data/raw/eod2_data/daily --out runs/m6-survivorship-free`
- **Why:** the 16 Nov 2026 trials-ledger rule for new NSE studies.
- **Given up:** delistings before Dec 2021 and the 2018–20 mid-cap fall; one regime, the 2021–26 boom.

## Pass bar (chosen 13 Dec 2026: beat the Momentum 50 index)

- **Test:** over the 60 months Dec 2021 – Nov 2026, `m6` minus the Nifty Midcap150 Momentum 50 TRI
  (`tri_nifty_midcap150_momentum_50` in `monthly.csv`), month by month.
- **Pass:** the average monthly difference is above 0 **and** its t (mean / (sd / √n)) is at least 1.5.
  Anything else is a fail. `m6` is already net of the NSE cost model; the index is taken as is,
  with no fund expense ratio, which is the harder comparison for M6.
- **Where the number comes from:** `summary.json` → `common_window.m6_vs.tri_nifty_midcap150_momentum_50`,
  provided `common_window.months` is 60. If it is fewer (a series missing a month), the same
  calculation is done on the two columns of `monthly.csv` over the full 60 months, and that is judged.
- **Why this bar:** buying the index is M6's realistic alternative, and it runs on the runner as built.
- **Caveat, stated now:** the index launched on 17 Aug 2022, so Dec 2021 – Aug 2022 (9 of the 60
  months) is the index provider's back-calculation. The live 51 months are reported alongside,
  for information; they do not change the verdict.

**If it fails:** as the old plan said, the real-money plan for M6 is dropped, and G30 (whose
equity sleeve is M6) with it. The paper trial carries on to October 2027 as a test of the process.

**If it passes:** nothing is approved. The October 2027 gates in `momentum-paper-trial.md` and the
passive-twin rule still decide.

## Reported for information (not judged)

- `m6_close` minus `legacy_m6`, mean monthly and t: mostly the survivorship effect (the adjustment
  method also differs: ledger factors against `adjust_jumps`).
- `m6` minus `m6_close`: execution costs and dividends.
- `m6` minus the index over the live months only (Sep 2022 – Nov 2026).
- Calendar-year returns of every series, and each delisting the run realised.

## Results

Run on Harsha's Mac on 15 Dec 2026, run_id `3735fc257566058d` (`runs/m6-survivorship-free/`).
Figures as the Mac session reported them from `summary.json`; check them against that file before merging.

**Verdict: fail.** `m6` beat the Momentum 50 TRI by +0.45% a month on average, but t = 0.79, below
the pre-registered 1.5. As set out above, the real-money plan for M6 is dropped, and G30 with it.
The paper trial carries on to October 2027 as a test of the process.

| Series, Dec 2021 – Nov 2026 (60 months) | CAGR | Max drawdown |
|---|---|---|
| `m6` (realistic fills, NSE costs) | 20.4% | -30.1% |
| `m6_close` (legacy fills) | 23.2% | -27.3% |
| `legacy_m6` (eod2_data) | 24.2% | -25.4% |
| Momentum 50 TRI | 15.0% | -24.1% |

Note, 25 Dec 2026: the index series in this run ends on 30 Oct 2026, so its row and every monthly difference
and t value here cover 59 months, not 60. Over the same 59 months `m6` made 19.7% a year against the index's
15.0%. The verdict does not change.

`m6` volatility 25.2%; 1,765 fills, ₹1.63L in costs, final NAV ₹25.28L from ₹10L.

For information (not judged):
- `m6` minus `legacy_m6`: -0.28% a month, t = -1.19.
- `m6_close` minus `legacy_m6` (mostly survivorship): -0.08% a month, t = -0.36.
- Delistings realised in the window: 0, so the survivorship effect on these 60 months is small.
- The live-months-only gap to the index (Sep 2022 – Nov 2026) was not reported; still to be read
  from `monthly.csv`.
