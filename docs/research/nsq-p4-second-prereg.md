# nsequant P4, second attempt: Stage 1 with sector, events and fundamentals data

**Status: agreed and run 2026-12-23. Pass, by a small margin over the price-only null; see [Results](#results).**
Harsha settled the seven choices at the end the same day
("Agree to all seven"). Everything above Results was written before the run. The first attempt
([nsq-p4-models-prereg.md](nsq-p4-models-prereg.md)) failed: IC-IR 0.19 against a bar of 0.25, and 0
of 9 paths beat the null composite. Its rule: "Any new config, such as one with the missing sector,
events and fundamentals data, is a new trial and a new prereg note." This is that note. No rank IC and
no model has been computed with the new data; only coverage and the as-of check have.

## The question

Does the same model, given the data the blueprint always asked for, rank stocks better than a simple
average of two to four well-known features?

**What to expect.** The first attempt trailed the null by 0.008 to 0.025 of IC, on every path. The company
figures are empty before 2018 and thin until 2020, so they can help in at most half the period. A
second fail is a likely outcome, and the rules below are written for both.

## What changes from the first attempt

| | First attempt | This one |
|---|---|---|
| Label | Market-neutral | **Sector-neutral** (blueprint eq. 3) |
| Features | 26 cross-sectional, 7 context | The same, plus the nine below |
| Universe | §3.2 rules, which let in exchange-traded funds | The same rules, **funds left out** (ISIN starting INF; 12 funds, about 1% of rows) |
| Null composite | resmom_12_1 and high_52w | Stage 1 must beat **two**: those two alone, and all four blueprint features |
| Permuted-label test | 1 shuffle (t 1.89, close to the limit) | **5 shuffles** (seeds 0–4), averaged |
| Stage 2 | Run, cut the Sharpe by 0.27, dropped | **Not run** |

Everything else is as before: weekly decisions, 2015-07-01 to 2023-12-31, the panel cut at
2023-12-31, ₹10 crore median value, Stage 1 at the blueprint's fixed settings (LightGBM lambdarank
and ridge, 0.6 / 0.4), CPCV with 10 groups, 2 test groups, purge 20, embargo 10 (45 fits, 9 paths).
No setting was tuned on the first result.

## New features and their signs

Signs are used only by the IC table; the model learns its own directions. Changing a sign after the
run is a new trial.

| Feature | Theme | Sign | Why |
|---|---|---|---|
| ind_mom_126 | Momentum | +1 | Fixed in the P3 prereg; skipped then for want of the sector map |
| ear_3 | Events | +1 | Prices drift on after a good or bad results announcement |
| sue | Events | +1 | The same drift, measured on the profit figure |
| results_age | Events | 0 | No settled direction |
| gross_prof | Fundamentals | +1 | Profitable companies earn more (over book equity here; total assets are not in the files before Sep 2022) |
| roe | Fundamentals | +1 | Profitability |
| earn_yield | Fundamentals | +1 | Value |
| book_price | Fundamentals | +1 | Value |
| sales_growth | Fundamentals | 0 | No settled direction |

**Missing values** stay as they are in the code: the middle rank for the trees, 0 for the ridge and the
null composite. The dev period is not shortened to the years with figures: that would drop half the
data after seeing the first result.

## Why two null composites

ind_mom_126 is one number per sector. Against a sector-neutral label it cannot tell two stocks of a
sector apart, so it adds only noise, and the four-feature null could be *weaker* than the one the first
attempt lost to. A path therefore counts as beating the null only if its mean IC is above both.

## Two runs, in this order, on one commit

**A. The P3 IC table again**, on the new label and all six themes (momentum, reversal, risk,
liquidity, events, fundamentals), by the rules of [nsq-p3-ic-prereg.md](nsq-p3-ic-prereg.md): a theme
passes if its signed composite has a mean IC above 0 and Newey–West t > 2.

```bash
.venv/bin/python -m nsequant.features.ic data/bronze --ledger data/raw/ca_ledger.csv \
    --sectors data/raw/sector_map.csv --filings data/bronze/filings.parquet \
    --fundamentals data/bronze/fundamentals.parquet \
    --start 2015-07-01 --end 2023-12-31 --out runs/p3_ic_second
```

- Its job is the **leak tripwire**: a feature with a mean |IC| above 0.15 stops everything until it is
  checked by hand. A fix is a dated note here before run B.
- The P3 gate (at least 3 themes pass) is recorded, but does not decide whether run B happens.
- Nothing else seen in the table may change run B: no feature, sign, setting or bar.

**B. The P4 study**, Stage 1 only.

```bash
.venv/bin/python -m nsequant.validate.study data/bronze --ledger data/raw/ca_ledger.csv \
    --sectors data/raw/sector_map.csv --filings data/bronze/filings.parquet \
    --fundamentals data/bronze/fundamentals.parquet --no-stage2 \
    --start 2015-07-01 --end 2023-12-31 --out runs/p4_second --registry runs/registry.csv
```

A run that crashes is restarted on the same commit. A code fix after that is a dated note here.

## Pass bar for run B

All four, the blueprint's P4 gate with the two stricter readings above:

1. Permuted-label IC, averaged over the 5 shuffles, within ±2 standard errors of 0.
2. Median of the 9 paths' mean IC ≥ 0.03, and of their IC-IR ≥ 0.25.
3. Mean IC > 0 in at least 8 of 9 paths.
4. Mean IC above **both** null composites in at least 7 of 9 paths.

**Reported, never judged:** mean IC by year for the model and both nulls; the same for 2015–2018 and
2019–2023, before and after the company figures begin; the IC of single features; net Sharpe per path
on the placeholder portfolio (top 20, equal weight, weekly). A good later half does not rescue a fail.

## Trials

7 new trials: 6 theme composites and 1 Stage 1 config. **N 100 → 107** (94 from the trials ledger,
10 from the two IC tables, 3 in the registry). This is the third read of the dev period. The gate above
does not correct for that; the deflated Sharpe ratio in P5 and P6 does, through N, and the lockbox
(2024-01 on) stays closed until P6.

## What happens next

- **Pass:** P5 (risk model, optimiser, vol target, bear brake) builds on this Stage 1, without Stage 2.
- **Fail:** recorded here and in the trials ledger. The trade sheet keeps giving the benchmark
  allocation (Momentum 50 or Nifty 500 index fund). **There is no third attempt on 2015–2023**: after
  three reads, another pass there would say little. The lockbox is not opened to look for one. A later
  attempt would need data nobody has looked at yet, collected forward from its own prereg.

## Known limits

- **Sectors are today's.** Each company keeps its latest sector for its whole history, because too few
  dated lists exist. The blueprint asks for the sector as of the date.
- Three sectors usually have one eligible stock. Its sector-neutral return is 0, so its label sits in
  the middle.
- Results dates have a gap in August–November 2022; company figures cover about 68–95% of
  stock-days from 2021, less before ([phase plan](../nsequant-phases.md), section 5).
- Residual momentum still removes the market only, not the sector.

## Choices made (Harsha, 2026-12-23)

1. **Sector-neutral label**, as the blueprint asks. Keeping the market-neutral one would compare more
   directly with the first attempt, but would leave the sector map mostly unused.
2. **Beat both nulls**, not only the four-feature one.
3. **Run the IC table first**, for the leak tripwire. It costs 6 trials.
4. **No Stage 2.** It lost 0.27 of Sharpe last time. This saves a trial and much of the computing time.
5. **Five shuffles** in the permuted-label test.
6. **The pass bars stay at the blueprint's levels**, neither lowered nor raised.
7. **No third attempt on 2015–2023** if this fails.

## Results

Run on Harsha's Mac on 23 Dec 2026, both on commit `ea6a81f` (clean), `feature_version`
`126b835a643aff03`, 439 weekly dates. No code, feature, sign, setting or bar changed between the two.

### Run A: the IC table

run_id `99fc9528f9ade7b3` (`runs/p3_ic_second/`). **No leak flag:** the largest |IC| is 0.039
(mom_12_1), against a limit of 0.15. **The P3 gate passes, 3 of 6 themes.**

| Theme (signed composite) | Mean IC | Newey–West t | Weeks with IC > 0 | t > 2 |
|---|---|---|---|---|
| Reversal | 0.032 | 4.64 | 63% | Pass |
| Events | 0.025 | 3.70 | 62% | Pass |
| Momentum | 0.036 | 3.50 | 63% | Pass |
| Liquidity | 0.009 | 1.48 | 56% | Fail |
| Risk | 0.022 | 1.38 | 48% | Fail |
| Fundamentals (287 dates) | −0.007 | −0.74 | 49% | Fail |

Single features, for information: resmom_12_1 0.032 (t 5.3) and ear_3 0.028 (t 4.5) have the largest t
of the momentum and events themes. sue is 0.006 (t 0.6), ind_mom_126 0.002 (t 0.6), as expected against
a sector-neutral label. No fundamentals feature has |t| above 1.3. `not_eq` has no IC.

### Run B: the P4 study

run_id `9b5c5aa6d9783e17` (`runs/p4_second/`), 126,171 rows, registry trial `71f70349e3e6d0f7`, N = 107.

**Verdict: pass, on all four gates. The margin over the price-only null is small, and it all comes from
before 2019.**

| Gate | Result | Bar | |
|---|---|---|---|
| 1. Permuted-label IC, 5 shuffles | −0.0008, t −0.73 | within ±2 s.e. | Pass |
| 2. Median path mean IC; median path IC-IR | 0.0455; 0.348 | ≥ 0.03; ≥ 0.25 | Pass |
| 3. Paths with mean IC > 0 | 9 of 9 | ≥ 8 | Pass |
| 4. Paths beating both null composites | 8 of 9 | ≥ 7 | Pass |

- Path mean IC ranges from 0.036 to 0.047. The nulls: 0.031 (all four blueprint features) and 0.042
  (resmom_12_1 and high_52w alone). The second was the harder one, as expected.
- The path ICs were recomputed from the saved scores by a separate script and match.

**Reported, never judged.** Mean IC, the model as the average of the 9 paths:

| | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 |
|---|---|---|---|---|---|---|---|---|---|
| Stage 1 | 0.046 | 0.025 | 0.030 | 0.116 | 0.095 | 0.022 | 0.027 | 0.033 | −0.002 |
| Null, four features | 0.023 | 0.017 | 0.015 | 0.088 | 0.099 | −0.009 | 0.026 | 0.007 | 0.010 |
| Null, price only | 0.033 | 0.018 | 0.025 | 0.103 | 0.106 | 0.001 | 0.032 | 0.029 | 0.022 |

| | 2015–2018 | 2019–2023 |
|---|---|---|
| Stage 1 | 0.055 | 0.036 |
| Null, four features | 0.037 | 0.027 |
| Null, price only | 0.046 | 0.038 |
| Paths above both nulls | 8 of 9 | **2 of 9** |

- Median path net Sharpe is 0.61 (0.42 to 0.76) on the placeholder portfolio, with ₹48–58 lakh of costs
  per path on ₹1 crore of paper capital. The first attempt had 0.245.

**Read this before leaning on the pass:**

- **The lead over the price-only null is within noise.** The average path is ahead by 0.002 of IC,
  Newey–West t 0.5 (no single path is above 1.0). Against the four-feature null it is 0.013, t 2.4.
  This comparison was not pre-registered; it was made after the result and changes no gate. The 9 paths
  share their data, so 8 of 9 is not eight separate confirmations.
- **From 2019 on, Stage 1 trails the price-only null**, and in 2023 its IC is about zero. The company
  figures exist only in that half, so this run gives no sign that they help.
- **What caused the gain over the first attempt is not known.** The label, the features and the universe
  changed together. The nulls changed too, so the ICs of the two attempts are not like for like.

**What this means, under the rules above:** P5 may build on this Stage 1, without Stage 2, at these
settings. Nothing is tuned on this result. The lockbox stays closed until P6.
