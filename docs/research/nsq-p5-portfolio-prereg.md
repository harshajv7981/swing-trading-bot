# nsequant P5: does the Stage 1 ranking make a portfolio worth holding?

**Status: fail.** Run B was run on 2026-12-25 and misses 6 of its 8 marks (see [Run B](#run-b-the-full-portfolio-1)). P5 had
been stopped on 2026-12-24, before run B, and reopened by Harsha the next day to build it as agreed ([Notes](#notes-made-after-the-agreement)). Agreed on 2026-12-23; run A, the stop check, passed the
same day, but its best case already misses three of run B's marks (see [Results](#results)). Harsha settled the seven choices near the end the same day
("Agree to all seven"). Everything above Results was written before any run. P5 is open because the
[second P4 attempt](nsq-p4-second-prereg.md) passed; the design is the
[blueprint](../nsequant-blueprint.md)'s §3.4, §4.3 (M7 to M9) and §4.5.

## The question

After costs and tax, does a portfolio built on the Stage 1 scores beat simply holding the Nifty
Midcap150 Momentum 50 index, and does the model beat two plain momentum features put through the same
portfolio rules?

## What is known before the run

No P5 portfolio has been computed. These figures come from the P4 run and from index data. Same 2,102
sessions, July 2015 to December 2023:

| | Return a year | Volatility | Sharpe | Sharpe over the risk-free rate | Worst fall |
|---|---|---|---|---|---|
| Momentum 50 TRI | 23.5% | 18.1% | 1.26 | 0.95 | −38.6% |
| Nifty 500 TRI | 14.3% | 16.6% | 0.89 | 0.55 | −38.1% |
| Stage 1, top 20, after costs, before tax (median path, P4) | not recorded | not recorded | **0.61** | not recorded | not recorded |

**Expect a fail.** The plain top-20 portfolio has about half the Sharpe of the index it must beat, and
less than the Nifty 500's, before any tax. The blueprint's 0.9 is not the hard part; these are:

- **DSR ≥ 0.95** needs a yearly Sharpe of about 1.4 at N = 107 (normal returns assumed). The index
  itself would not pass.
- **SPA p ≤ 0.10** needs a lead over the index of roughly 4 to 5 points a year, after tax, if the
  portfolio strays from it by 10 to 12% a year.
- **4-factor alpha t ≥ 3** needs roughly 10 to 12 points a year of alpha at the same spread. The index
  has 4.7 points, t 1.9.

**The index has a head start.** It was [launched on 16 August 2022](https://www.niftyindices.com/Factsheet/Factsheet_NiftyMidcap150Momentum50.pdf);
everything before is NSE's back-calculation of a rule chosen with those years in view. It stays the
benchmark, because it is what the money would otherwise buy.

## Two runs, the cheap one first

Both use the scores saved by the P4 run (`runs/p4_second/scores.csv.gz`, run_id `9b5c5aa6d9783e17`), so
no path's model is retrained or changed.

### Run A: the stop check

The best case, on code that mostly exists: top 20 by score, equal weight, weekly, **no costs, no spread or
impact, no tax**, with the two exposure rules below (volatility target and bear brake).

```bash
.venv/bin/python -m nsequant.validate.stopcheck data/bronze --ledger data/raw/ca_ledger.csv \
    --scores runs/p4_second --factors data/raw/indices/iima_4f_monthly_sba.csv \
    --out runs/p5_stop --registry runs/registry.csv
```

- The volatility target needs the strategy's returns at full exposure (Eq. 9), so each path is first run at
  E = 1 and that run's past returns set E. Locks and the 10% participation cap still apply.
- The last decision is on 24 November 2023, because P4's labels need the 20 sessions after it. The
  holdings then run to the year's end. P4's Sharpe was measured the same way.
- Checked before the run, with costs on: the runner's prices, locks and events give P4's saved Sharpe and costs
  exactly on paths 0, 3 and 5.
- **Go on to run B** only if the Sharpe over the risk-free rate is above the index's on at least 7 of 9
  paths.
- **Otherwise P5 fails here** and the optimiser, risk model and tax engine are not built.

Why this is fair: the optimiser can cut costs, tax and risk, but it cannot add information to the
scores. With a 6% cap it holds at least 17 stocks when fully invested, much like the top 20. It is not a
strict ceiling: better spreading of risk could still help a little. That chance is given up knowingly.

### Run B: the full portfolio

Weekly, decided at the week's last close, filled at the next session's VWAP by the existing simulator (locks,
10% participation, spread, impact, dated NSE charges, delisting at 70%). ₹1 crore to start.

| Part | Rule |
|---|---|
| Expected return | α = κ·(s − 0.5)·σ, with σ the stock's 60-day daily volatility and **κ fixed at 0.465** (an IC of 0.03, P4's bar, over 20 sessions: 0.03 × √12 × √20). Held stocks without a score get α = 0 |
| Risk model | Blueprint M7: market factor, 8 PCA factors over 252 sessions, EWMA specific variance (half-life 63), Ledoit–Wolf |
| Optimiser | Blueprint Eq. 7, solved with cvxpy and CLARABEL: maximise α less costs and tax. Instead of a risk-aversion γ, forecast volatility is capped at 16% × E |
| Limits | Long only; a stock ≤ 6% and ≤ 2% of its median daily value; a sector ≤ 25%; no new entry unless eligible; no buying at an upper lock or selling at a lower one |
| Afterwards | Drop weights under 1.5%, rescale within the limits, whole shares; cash earns the risk-free rate |
| Exposure E | Eq. 9: 15% ÷ the strategy's own volatility (EWMA, half-life 42 sessions, daily return ÷ exposure held), between 0.3 and 1; E = 1 for the first 42 sessions |
| Bear brake | E ≤ 0.5 when the Nifty 500 is down over 252 sessions and its 20-day volatility is above its 80th percentile of the last 5 years. Index data starts in 2014, so the window grows from 252 sessions until 2019. It would have been on for 195 of 2,098 sessions, 84 of them in 2020 |
| Forced exits | Two sessions running at a lower lock, or a move out of the EQ series. ASM stages, suspension notices and auditor resignations are not in the data |
| Tax | A FIFO ledger by lot at **today's rates for the whole period**: 20.8% under 12 months, 13% above, ₹1.25 lakh a year exempt, losses set off and carried forward 8 years, dividends at 31.2%. Booked daily as it falls due, paid each 31 March; what is left is taxed as if sold on the last day |

**Compared through the same rules:** the price-only null (resmom_12_1 and high_52w), the harder of P4's two.

## Pass bar for run B

All eight. Sharpe is yearly, on daily returns over the risk-free rate (IIMA's monthly series). "Median
path" is the one of the 9 with the middle Sharpe. Everything is after costs and tax.

1. Median path Sharpe ≥ 0.9.
2. Sharpe above the Momentum 50 TRI's on at least 7 of 9 paths.
3. Median path's worst fall no deeper than the TRI's.
4. Median path DSR ≥ 0.95, N and V[SR] from the registry.
5. Hansen SPA p ≤ 0.10, median path's daily returns against the TRI's (block 20).
6. IIMA four-factor alpha t ≥ 3, monthly, Newey–West with 6 lags, median path.
7. Median path's Sharpe still above the TRI's with every cost doubled.
8. **Added:** Sharpe above the price-only null's on at least 7 of 9 paths.

**PBO is not judged.** It measures the harm of picking the best of many settings; here one is run and none is
picked.

**Reported, never judged:** return, volatility and worst fall of every path; results by year and for
2015–2018 and 2019–2023; turnover, holding period, costs and tax; ₹5 crore instead of ₹1 crore; the Nifty 500 TRI;
the index fund after a 0.4% fee and 13% tax at the end; and a **walk-forward** run, retrained monthly on past data
only. The 9 paths also learn from later years, which nobody could have done.

**Built and tested before run B, on synthetic data:** the optimiser's limits always hold and its solution
satisfies the KKT conditions; the tax ledger matches a worked financial-year example by hand; a one-session delay of
all signals does not raise the Sharpe on synthetic data with a planted signal.

## Departures from the blueprint, and why

- **κ is fixed, not fitted.** The blueprint fits it on the dev period, which would use the answers.
- **A volatility cap instead of γ.** It is the same trade-off, with the blueprint's own 16% and nothing to tune.
- **The tax term (Eq. 8) charges only what waiting would save.** As written, it charges the whole tax on
  a sale. Selling a stock up 30% would cost about 5% of its value, against at most about 0.6% of expected return over
  20 sessions, so winners could hardly be sold inside a year. Here a lot is charged only if it turns 12 months
  old within the next 20 sessions: gain × (20.8% − 13%). The full tax is still paid in the simulator.
- **Sharpe over the risk-free rate.** The P4 figures did not subtract it. With cash in the portfolio, leaving it in
  would reward holding cash.

## Trials

4 new trials: run A; and in run B the model, the price-only null and the walk-forward. **N 107 → 111** if
both run, 108 if run A stops it. Double costs and ₹5 crore are stress tests of the same setting. This is the
fourth read of the dev period.

## What happens next

- **Pass:** the trade sheet is built, then P6 (its own prereg, the lockbox once, 26 shadow weeks).
- **Fail, at A or B:** recorded here and in the ledger. The trade sheet gives the benchmark
  allocation (Momentum 50 or Nifty 500 index fund). No portfolio rule is reworked on 2015–2023, and
  the lockbox stays closed.

## Known limits

- Today's sectors are used for the whole history, as in P4.
- Dividend tax at 31.2% assumes the 30% slab, without surcharge.
- Spread and impact are modelled, not measured.

## Choices made (Harsha, 2026-12-23)

1. **Run the stop check first**, not the full portfolio whatever it would show.
2. **Stop bar:** above the index's Sharpe on 7 of 9 paths, free of costs and tax. A lower
   bar, such as 0.9, would let through a portfolio already behind the index before costs.
3. **Keep the blueprint's bars**, though together they are very hard to pass. Lowering them now
   would follow from seeing the P4 result.
4. **Add gate 8**, the model must beat the price-only null. P4 left that open.
5. **Tax:** today's rates throughout, dividends at the 30% slab, and the index untaxed as in the blueprint.
   Judging against the index fund after fee and tax would be about 2 points a year easier.
6. **The three rule changes** above: fixed κ, volatility cap, narrower tax term.
7. **No rework on 2015–2023 if it fails.**

## Notes made after the agreement

- **2026-12-23, before any result:** the first start of run A crashed while setting the first path's exposure. It
  computed no Sharpe, saved nothing and added no trial. NSE has no index file for 11 sessions of 2014–2016, two of them
  decision dates (4 September and 16 October 2015), so the bear brake had no Nifty 500 close. **Fix:** the last
  close before the gap is carried forward. Checked on index data alone: the brake is off on both dates, and against
  leaving the gaps out it differs in 1 of 439 weeks (28 December 2018). No rule or bar changed.

- **2026-12-25, before any run B code or result: P5 is reopened.** Harsha reversed the 24 December decision and asked for
  run B as agreed. It was made knowing run A's result and the table of missed marks below, and against the advice to
  leave P5 stopped. No rule, limit or pass mark changes, the lockbox stays closed, and there is one run.
- **2026-12-25, before any run B result: details the plan left open**, settled while writing the code:
  - *Costs in the optimiser:* the statutory charges and brokerage of an order of 1.5% of NAV, as a fraction of its value,
    plus half the spread; impact as in the simulator. Spread, volatility and traded value are the simulator's own
    20-session figures, known at the decision's close.
  - *Tax term:* a lot counts if it turns 12 months old within the next 28 calendar days (20 weekdays). The charge is spread
    evenly over the holding, which keeps the problem convex.
  - *Exposure held* is the invested share of NAV at the previous close; days with under 5% invested are left out.
  - *Risk model:* the factors are estimated on the stocks scored that week; a held stock without a score gets its loadings by
    regression on them. A session without a price counts as no move.
  - *Locked stocks:* one at a lower lock, or with no price that day, keeps its weight. If that alone breaks a limit, the limit is
    raised just enough to allow it.
  - *Forced exits* are checked at every close, not only weekly. "Held but not scored" means no buying.
  - *Rescaling* after small weights are dropped goes back up to the total before, in proportion, while each limit has room.
    A change under 0.01% of NAV is not traded.
  - *"Unclassified"* counts as a sector.
  - *Tax ledger:* long-term means sold after the first anniversary of purchase. Losses are set off as the law allows (short-term
    against both kinds, long-term against long-term only) before the exemption. Trading charges are not deducted, a
    little against the strategy. A split, bonus, rights issue or demerger keeps the lots' total cost and purchase dates.
    NAV is after the tax owed so far.
  - *Doubled costs* means charges, spread and impact, in the simulator and in what the optimiser expects. That run and the
    ₹5 crore run are made on the median path only.
  - *DSR:* N and V[SR] count run B's own three trials, so N = 111.
  - *Walk-forward:* retrained at the first decision of each month once 52 weekly dates have finished labels, so it starts about a
    year later than the paths. It reads today's company figures, corrected for late filings on 24 December; the paths' scores
    used the table before that.

## Results

### Run A: the stop check

Run on Harsha's Mac on 23 Dec 2026, run_id `a6153d52929016c7` (`runs/p5_stop/`), commit `8d0872d` (clean),
registry trial `a61577e86cea68f1`, N = 108. 2,102 sessions.

**Verdict: pass, 9 of 9 paths** (needed: 7). No costs, spread, impact or tax; Sharpe over the risk-free rate.

| | Sharpe | Return a year | Volatility | Worst fall |
|---|---|---|---|---|
| Median path | 1.14 | 23.1% | 14.2% | −30.2% |
| Range of the 9 paths | 1.03 to 1.35 | 21.9% to 26.9% | 13.4% to 14.9% | −27.0% to −40.6% |
| Momentum 50 TRI | 0.95 | 23.5% | 18.1% | −38.6% |

- **2015–2018:** median 0.87 against 0.51. **2019–2023:** 1.29 against 1.21. All 9 paths are ahead in both.
- Average exposure is 83% to 91%.

**Checked after the run.** A separate rebuild, without the project's simulator or exposure code, gives Sharpes within
0.05 and daily returns correlated at 0.998 or more on every path. Trading one session later lowers the Sharpe on
the three paths tried (0, 3, 5), by 0.09 to 0.22, so nothing suggests the fills use later information.

### What the pass does not show

The check compared Sharpe only. **The lead is a smoother ride, not a higher return**, and three of run B's marks
ask for more. The same cost-free, tax-free returns against those marks:

| Run B mark | Needed | Median path | Best path | Paths that reach it |
|---|---|---|---|---|
| 4. DSR | ≥ 0.95 | 0.34 | 0.57 | 0 of 9 |
| 5. SPA p against the TRI | ≤ 0.10 | 1.00 | 0.31 | 0 of 9 |
| 6. Four-factor alpha t | ≥ 3 | 2.3 | 3.5 | 3 of 9 |

- Run A's own Sharpe raises V[SR] and so the DSR's hurdle. With the P4 trials' variance alone, the median DSR is
  0.82 and the best 0.93: still 0 of 9.
- The median path's average return is about 1 point a year **below** the index's, before any cost or tax. The SPA
  mark needs a lead of about 4 points after both.
- Costs matter a great deal: in P4, the same scores with costs and without the exposure rules had a median Sharpe
  of 0.61, on the definition that gives 1.53 here (risk-free rate not subtracted).
- The exposure rules lowered the Sharpe on 8 of 9 paths in the rebuild (median 1.23 without them, 1.16 with).

This table was not planned; it was made after the result and changes no rule. It says run B can pass only if
the optimiser adds several points of return a year on top of paying all costs and tax. The stop check should have used run B's return marks as well as the Sharpe.

### Stopped before run B, 24 December (reversed the next day)

**Harsha stopped P5 on 24 Dec 2026.** Under the rules above, run A's pass led to run B, so this is a new
decision, made after seeing run A and the table above. P5 is stopped, not failed: the full portfolio was never
built or judged.

It is treated like a fail from here on:

- The trade sheet gives the benchmark allocation (Momentum 50 or Nifty 500 index fund).
- No portfolio rule is reworked on 2015–2023, and none of run B's marks is loosened.
- The lockbox (2024-01 on) stays closed and P6 does not start.
- A later attempt needs data nobody has looked at yet, collected forward from its own prereg.
- **Trials:** 1 of the planned 4 was used, N = 108.

### Run B: the full portfolio

Run on Harsha's Mac on 25 Dec 2026, once, run_id `2cddea248c58e54c` (`runs/p5_run_b/`), commit `10bab0a` (clean), registry trials
`afb316393e0f673f`, `41ffbe3091575859` and `2f49e78c2c0a827c`, N = 111. 2,102 sessions, 439 weekly decisions.

**Verdict: fail, 2 of 8 marks met.** After costs and tax the portfolio has a lower Sharpe than the Momentum 50 TRI on
all 9 paths.

| Mark (median path unless stated) | Needed | Result | |
|---|---|---|---|
| 1. Sharpe | ≥ 0.9 | 0.64 | fail |
| 2. Paths above the TRI's Sharpe (0.95) | ≥ 7 of 9 | 0 of 9 | fail |
| 3. Worst fall | no deeper than −38.6% | −27.9% | pass |
| 4. DSR | ≥ 0.95 | 0.21 | fail |
| 5. SPA p against the TRI | ≤ 0.10 | 1.00 | fail |
| 6. Four-factor alpha t | ≥ 3 | 0.08 | fail |
| 7. Sharpe with costs doubled | above 0.95 | 0.54 | fail |
| 8. Paths above the price-only null's Sharpe (0.58) | ≥ 7 of 9 | 8 of 9 | pass |

It is not close: the best path reaches a Sharpe of 0.70, a DSR of 0.27 and an alpha t of 0.6.

| After costs and tax, except the two indices | Sharpe | Return a year | Volatility | Worst fall |
|---|---|---|---|---|
| Median path | 0.64 | 14.5% | 14.1% | −27.9% |
| Range of the 9 paths | 0.54 to 0.70 | 13.2% to 15.7% | 14.1% to 14.5% | −24.4% to −30.7% |
| Price-only null | 0.58 | 13.8% | 14.4% | −24.3% |
| Median path, ₹5 crore | 0.57 | 13.4% | 14.1% | −27.6% |
| Momentum 50 TRI | 0.95 | 23.5% | 18.1% | −38.6% |
| Momentum 50 index fund, after a 0.4% fee and tax | 0.84 | 21.4% | 18.5% | −39.2% |
| Nifty 500 TRI | 0.55 | 14.3% | 16.6% | −38.1% |

- **Where the return went** (median path, a year, as a share of average NAV): tax 4.0 points, spread and impact 1.3,
  charges 0.9. Holdings last about 2.3 months, so most gains are taxed at the short-term rate. Adding all of it back gives
  roughly 21%, still less than the index.
- **Exposure:** 76% invested on average, 17 stocks. That is where the lower volatility and the shallower fall come from.
- **Walk-forward** (from August 2016, models that saw only the past): Sharpe 0.55, 13.0% a year. Over the same sessions the
  median path has 0.69, the price-only null 0.65 and the TRI 1.01. Trained the only way it could have been used, the model is behind the null.
- **2015–2018:** median path 0.22 against the TRI's 0.51. **2019–2023:** 0.96 against 1.21.

**Checked after the run.** A separate rebuild of the median path from its 7,195 fills (cash, dividends, interest and first-in-first-out
tax, sharing no code with the study) gives the same daily returns to 4e-11 and the same tax. No order filled against a circuit
lock, above 10% of the day's value, or as a buy outside the EQ series. The solver reached full accuracy in 438 of the
439 weeks and its looser tolerance in the other. Before the run, the code for the marks reproduced run A's published figures.

**What follows,** as set out above: the trade sheet gives the benchmark allocation (Momentum 50 or Nifty 500 index fund), no
portfolio rule is reworked on 2015–2023, the lockbox stays closed and P6 does not start.
