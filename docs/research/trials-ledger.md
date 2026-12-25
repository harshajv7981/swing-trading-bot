# Every study tried: the trials ledger

One row per pre-registered study, pass or fail, so the number of things tried
is always known. A "pass" after many tries is weaker than one after few: read
any new result against the count here. (Idea from RD-Agent's hypothesis log.)

`tests/test_trials_ledger.py` fails if a `*-prereg.md` in this folder is
missing from the table. Add the row when the prereg is written, and fill in the
outcome when it is judged.

**Method change, 2026-11-16 (Harsha's decision).** New NSE studies and skill
replays use **the last 5 years only**, not 2010 onward.
- The forward record is the out-of-sample test: 6 shadow months for a new
  skill, and the paper gate's 6 months for the adviser list.
- What this gives up: 2010–19, a decade when mid-caps were flat and momentum
  barely beat them, is no longer checked. Every past result rests on one
  regime, the 2021–26 boom.
- Rows written before this date keep the windows they were judged on.

| Written | Study | Outcome |
|---|---|---|
| 2026-10-28 | [Price rules](price-rules-prereg.md) | No rule passes |
| 2026-10-29 | [Multi-month momentum](momentum-prereg.md) | See doc |
| 2026-10-29 | [Momentum beyond the Nifty 100](momentum-broad-prereg.md) | M6 passes |
| 2026-10-29 | [Mid-cap momentum drawdown control](momentum-drawdown-prereg.md) | See doc |
| 2026-10-29 | [Mid-cap momentum plus gold](momentum-gold-prereg.md) | G30 passes |
| 2026-10-29 | [Mid-cap momentum plus low volatility](momentum-lowvol-prereg.md) | Neither fix passes |
| 2026-10-29 | [Smooth mid-cap momentum](momentum-smooth-prereg.md) | Fail |
| 2026-10-30 | [Index rotation](index-rotation-prereg.md) | See doc |
| 2026-10-30 | [Kronos forecasting model](kronos-prereg.md) | Fail |
| 2026-10-30 | [Lead-lag (market seesaw)](lead-lag-prereg.md) | See doc |
| 2026-10-30 | [Machine-learning ranker](ml-model-prereg.md) | Fail (both models) |
| 2026-10-30 | [Weekly stock-pick rules](weekly-rules-prereg.md) | See doc |
| 2026-11-05 | [Is mid-cap M6 overfit?](momentum-overfit-prereg.md) | Real but overstated |
| 2026-11-05 | [TradingAgents, large-cap](trading-agents-prereg.md) | Running; judged after 31 May 2027 |
| 2026-11-07 | [US large-cap momentum trial](us-momentum-prereg.md) | Running |
| 2026-11-07 | [US history study](us-research-prereg.md) | See doc |
| 2026-11-13 | [151 Trading Strategies: untested price rules](book-rules-prereg.md) | No rule passes |
| 2026-11-11 | [Open-to-close (intraday) rules](intraday-open-close-prereg.md) | G-down passes the bar, not trusted; needs minute bars |
| 2026-11-14 | [Smart-money market structure](smc-structure-prereg.md) | No rule passes |
| 2026-11-14 | [M6 and G30 against their passive twins, after tax](passive-twin-prereg.md) | Twin wins both by the rule (M6 -8.0 pts full, +10.7 live; full window rests on back-calculated index) (adds 0 rules) |
| 2026-11-14 | [Rank-buffer M6 (R40)](rank-buffer-prereg.md) | Fail (2010–19 after tax -0.6 pt vs M6, t 1.6); adds 1 momentum trial, N 87 → 88 |
| 2026-11-16 | [Momentum across the whole NSE market](momentum-whole-market-prereg.md) | Fail (W1 and W2 M6 discovery t 1.1 and 1.2); mid M6 reference t slipped to 1.7 on revised data; adds 4 momentum trials, N 88 → 92 |
| 2026-11-17 | [Stop-losses on M6 (2× and 3× ATR)](m6-stop-loss-prereg.md) | Fail (S2 and S3 deepen the drawdown and cost 11–13 pts a year after tax); adds 2 momentum trials, N 92 → 94 |
| 2026-11-14 | Survivorship-free M6 (plan removed 2026-12-04, in git history) | Judged test not run (NSE bulk data declined); IIMA cross-check: momentum survives survivorship, weak link to M6 (adds 0 rules) |
| 2026-12-03 | [The October 2027 list: which method goes to the adviser](oct-2027-race-prereg.md) | Pending: judged at the October 2027 booking; each entrant keeps its own row |
| 2026-12-03 | [Q20: mid-cap quality screen, forward only](quality-screen-prereg.md) | Pending: forward-only entrant in the October 2027 race; no backtest |
| 2026-12-12 | [nsequant P3: rank IC by theme, dev period 2015-07 – 2023-12](nsq-p3-ic-prereg.md) | Fail (2 of 4 themes have t > 2, bar 3: momentum 3.73, reversal 2.26, liquidity 1.90, risk 0.51); P4 goes ahead on its own gates; adds 4 trials, N 94 → 98 |
| 2026-12-13 | [Survivorship-free M6 on nsequant, Dec 2021 – Nov 2026](m6-survivorship-free-prereg.md) | Fail (m6 vs Momentum 50 TRI +0.45%/month, t 0.79 vs bar 1.5; CAGR 20.4% vs 15.0%); M6 and G30 real-money plan dropped (adds 0 rules) |
| 2026-12-15 | [nsequant P4: Stage 1 and Stage 2 through CPCV, dev period 2015-07 – 2023-12](nsq-p4-models-prereg.md) | Fail (median path IC 0.030 but IC-IR 0.19 below 0.25; beats the null composite on 0 of 9 paths; Stage 2 cuts the median Sharpe by 0.27 and is dropped); adds 2 trials, N 98 → 100 |
| 2026-12-23 | [nsequant P4, second attempt: Stage 1 with sector, events and fundamentals data](nsq-p4-second-prereg.md) | Pass on all four gates (median path IC 0.045, IC-IR 0.35; beats both nulls on 8 of 9 paths), but the lead over the price-only null is within noise (0.002, t 0.5) and gone from 2019 on (2 of 9 paths). IC table: 3 of 6 themes, no leak. Adds 7 trials (6 theme composites, 1 Stage 1 config), N 100 → 107 |
| 2026-12-23 | [nsequant P5: a portfolio on Stage 1 against the Momentum 50 index, stop check first](nsq-p5-portfolio-prereg.md) | **Fail** (run B, 25 Dec 2026, after costs and tax: 2 of 8 marks; median path Sharpe 0.64 against the index's 0.95, above it on 0 of 9 paths; 14.5% against 23.5% a year; DSR 0.21, SPA p 1.00, alpha t 0.08). Run A, the stop check without costs or tax, had passed on 9 of 9 paths; P5 was stopped on 24 Dec and reopened the next day by Harsha. Adds 4 trials, N 107 → 111 |

Running paper tests with their own rules docs, not counted above:
[mid-cap momentum trial](momentum-paper-trial.md),
[TradingAgents mid-cap](tradingagents-paper-test.md),
[parallel trials](parallel-trials.md).
