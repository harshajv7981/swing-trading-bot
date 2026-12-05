# NSE swing system rebuild: architecture blueprint

Target: `harshajv7981/swing-trading-bot` (audited at commit `5526240`, main, 3 Dec 2026).
Scope kept: NSE cash equities, full Indian friction model, survivorship-free 2015–2026 history, deterministic signal and trade-sheet output (no order-firing daemon). Everything else is redesigned.

Notation: `t` is a trading session; `i` is a security keyed by ISIN; `P` is price; `V` is traded value in ₹; `CS(x)` means cross-sectional over the universe on date t.

---

## 1. Repository audit and bottleneck diagnosis

### 1.1 What exists

About 30.6k lines of Python and Markdown, 55 test files, 5 GitHub Actions workflows.

| Area | Files | What it does |
|---|---|---|
| Data | `src/swingbot/data/{router,vendors,refresh,remote}.py`, `prices.py`, `bhavcopy.py`, `config/data_sources.toml` | A chain-of-sources router (saved CSV → Yahoo `.NS` → eod2_data → NSE bhavcopy) with an as-of guard. Stores one CSV per symbol. Parses both bhavcopy layouts: the pre-July-2024 `cmDDMONYYYYbhav.csv` and UDiFF. |
| Corporate actions | `corporate.py`, `momentum.adjust_jumps` | Splits and bonuses are *inferred* from close-to-close jumps (`MIN_RATIO = 1.1`, snapped to a simple fraction) and from Yahoo re-adjustments. There is no corporate-action master and no dividends (price return only). |
| Universe | `universe.py`, `data/universe/{nifty100,midcap150}.csv`, `momentum.select` | Today's index lists, plus a liquidity bucket of ranks 101–250 by 60-day median traded value (≥ ₹5 cr, ≥ 260 sessions). |
| Strategy | `momentum.py` (708 lines) | **M6**: monthly, top 20 by 6-1 month return, equal weight, 0.20% a side flat cost, filled at the **same month-end close it ranks on**. |
| Research | `scripts/research/*.py` (27 studies), `docs/research/*-prereg.md` (35 docs), `trials-ledger.md` | Pre-registered studies with discovery and holdout splits, PBO by CSCV, a deflated Sharpe ratio and a trial ledger (N = 94 momentum variants). |
| Risk / execution | `risk/{gate,signals,exits,ticket,timemachine}.py`, `broker/{dhan,alpaca,paper}.py`, `paper/ledger.py`, `realpos.py` | Swing-trade ticket gate, ATR exits, a paper broker, a Dhan sandbox, an Alpaca (US) paper adapter and a real-money position checker. |
| LLM / agent layer | `agents_trial.py`, `agent_calls.py`, `markets/*`, `news.py`, `events.py`, `.claude/skills/*` | TradingAgents forward tests, a "learning loop" skill system and GDELT news. |
| Ops | `scripts/mac_nightly.sh`, `.github/workflows/nse-momentum.yml` | Nightly bhavcopy fetch on the Mac (NSE terms accepted 2026-12-03); monthly booking on Actions via an `nse-state` branch. |

### 1.2 The pipeline as it stands

```
eod2_data git repo (survivors only) ──┐
Yahoo adjusted CSVs ──────────────────┼─> per-symbol CSV ─> adjust_jumps() ─> wide pandas frame (close, value)
nightly bhavcopy (close, volume) ─────┘                                         │
                                                                  select(): ranks 101–250 by 60d median value
                                                                                │
                                                       6-1 month return, top 20, equal weight, fill at same close
                                                                                │
                                                       ledger JSON ─> scorecard / adviser brief / race table
```

### 1.3 Bottlenecks, ranked by how much they limit the out-of-sample ceiling

1. **The price panel has survivorship bias.** eod2_data lacks fully delisted names (DHFL, JETAIRWAYS, SATYAMCOMP). The repo's own survivorship study was never run; the nsequant rebuild measures it on NSE's own archive (`scripts/backfill_bhavcopy.py`). A March 2026 study built from bhavcopies ([Ranse, arXiv 2603.19380](https://arxiv.org/abs/2603.19380)) finds that survivor-only tests of the NIFTY Smallcap 250 significantly overstate returns and Sharpe. Every number in the trials ledger is therefore an upper bound.
2. **Adjustments are guessed from prices.** `adjust_jumps` cannot tell a 1:1 bonus from a genuine −50% day. It ignores rights issues, demergers and dividends, and it rewrites history whenever Yahoo re-adjusts. Total-return comparison against an index TRI is therefore biased toward the index.
3. **The fills cannot be achieved.** Ranking and filling at the same month-end close is a same-bar fill. `momentum.shortfall()` measures the gap only after the fact.
4. **The cost model is a flat 0.20% a side.** It has no square-root impact, no per-scrip DP charge, no circuit-lock blocking and no T2T/BE series handling at entry.
5. **There is no point-in-time security master.** Identity is the ticker string, so a rename breaks a series. Index membership comes from today's CSV.
6. **The features are too thin.** Only price and volume are used: no delivery %, no VWAP, no earnings events, no point-in-time fundamentals, no bulk/block deals and no shareholding data. The October 2026 LightGBM ranker (`ml-model-prereg.md`) was fed only those features and a raw next-period rank label. It mostly rediscovered momentum (t 0.9 in discovery). The failure came from the inputs and the label design, not from the model class.
7. **Monthly rebalancing with a one-factor signal.** Only one decision a month, a 20-name equal weight with no risk model, and turnover that is neither optimised nor tax-aware.
8. **Validation depends on the regime.** The 2026-11-16 decision limits studies to five years (2021–26, one mid-cap boom). There is CSCV and DSR, but no CPCV path distribution, no SPA or StepM, and no factor-model alpha test.
9. **The code has sprawled.** US/Alpaca, Dhan, LLM agents, a skills loop and the swing ticket gate are mixed with the research path. The momentum module alone mixes loading, selection, booking, reporting, notification and CLI.

### 1.4 What carries forward as code (on engineering merit, not legacy)

- `bhavcopy.parse` handles both NSE layouts, with tests.
- The NSE session calendar (`markets/calendar.py`, `config/nse_holidays.toml`).
- The pre-registration plus trials-ledger discipline, and `test_trials_ledger.py`. In the new harness these become the trial **registry** that feeds DSR.
- The IIMA WML cross-check script, which becomes the factor-alpha regression.
- `notify()` and the nightly LaunchAgent pattern.

Everything else is replaced.

---

## 2. Prior art and literature

### 2.1 Open-source frameworks: what to take from each

| Repo | Pattern adopted | Where it lands |
|---|---|---|
| [microsoft/qlib](https://github.com/microsoft/qlib) | Date-grouped cross-sectional datasets, Alpha158-style feature expressions, a `CSRankNorm` label processor, and an `exchange_kwargs` block of `limit_threshold`, `deal_price`, `open_cost`, `close_cost` and `min_cost`. Orders at a price limit are refused, and a minimum ticket cost is applied. | `features/`, `labels/`, `sim/fills.py`. The limit-threshold idea becomes the NSE circuit-band block; `min_cost` becomes the per-scrip DP charge. |
| [quantopian/zipline-reloaded](https://github.com/stefan-jansen/zipline-reloaded) | An asset DB with `start_date`/`end_date` per SID, and adjustments stored as **ratio tables applied on read** rather than baked into prices. | `store/master.py` (SID = ISIN) and `store/adjust.py`: raw prices are immutable and factors are applied at query time as of the query date. |
| [QuantConnect/Lean](https://github.com/QuantConnect/Lean) | Pluggable `FeeModel`, `SlippageModel` and `FillModel`; a universe-selection stage that runs before alpha; map files for ticker changes. | `sim/costs.py` and `sim/fills.py` as pure functions; `universe/` as its own stage; the symbol map as SCD2 in the master. |
| [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) | Determinism as a design rule: the same inputs give the same outputs bit for bit, every run carries a manifest, and the clock is injected so nothing reads wall time. | A `run_manifest.json` (git SHA, data snapshot hash, config hash, seeds); `asof` passed explicitly everywhere. |
| [skfolio](https://skfolio.org) ([paper](https://arxiv.org/abs/2507.04176)) | `CombinatorialPurgedCV(n_folds, n_test_folds, purged_size, embargo_size)` with path reconstruction; sklearn-compatible portfolio estimators. | `validate/cpcv.py` wraps it, so no CPCV is written by hand. |
| [bashtage/arch](https://github.com/bashtage/arch) | `arch.bootstrap.SPA` (Hansen), `StepM` (Romano–Wolf) and `MCS`, all with the stationary bootstrap. | `validate/stats.py`: multiple-testing tests against the benchmark. |
| [polakowo/vectorbt](https://github.com/polakowo/vectorbt) | Broadcasting parameter grids over a vectorised core. | The CSCV/PBO grid runner evaluates every registered configuration in one vectorised pass over the panel. |
| [IIMA Indian Fama–French–Momentum library](https://faculty.iima.ac.in/~iffm/Indian-Fama-French-Momentum/) | Survivorship-adjusted Indian MKT, SMB, HML and WML factors, monthly and daily, 1993–2025. | Factor-alpha regression and the benchmark-factor sanity check. |

**Engine decision:** build a purpose-built daily simulator, about 600 lines of Polars and NumPy, and borrow patterns from the projects above instead of adopting one as the runtime. Three reasons:

- No single engine natively models NSE friction: STT on both sides, stamp duty on buys only, a per-scrip DP charge on sells, 2/5/10/20% circuit bands, T2T series and integer shares.
- No single engine natively models ISIN-keyed as-of adjustments.
- Qlib's binary store and Nautilus's order-book focus both cost more to bend than the simulator costs to write.

### 2.2 Literature that sets the design

**Cross-sectional return predictors (classic)**
- Jegadeesh & Titman (1993), momentum; Novy-Marx (2012), intermediate-horizon (12-7) momentum; Moskowitz & Grinblatt (1999), industry momentum; George & Hwang (2004), 52-week-high proximity.
- Blitz, Huij & Martens (2011, *J. Empirical Finance* 18(3)), **residual momentum**: roughly double the risk-adjusted return of raw momentum and lower crash exposure. Huij & Lansdorp (2017) confirm it across markets.
- Da, Gurun & Warachka (2014), frog-in-the-pan: momentum built from continuous information persists longer.
- Bali, Cakici & Whitelaw (2011), MAX (lottery stocks underperform); Amihud (2002), illiquidity.
- Novy-Marx (2013), gross profitability; Asness, Frazzini & Pedersen (2019), quality minus junk.
- Brandt et al. (2008), the earnings-announcement return as a price-only PEAD proxy.
- Daniel & Moskowitz (2016), momentum crashes come in bear-market, high-volatility rebounds. Barroso & Santa-Clara (2015) and Moreira & Muir (2017): volatility-managed momentum roughly doubles Sharpe and removes most crash risk.

**India-specific**
- Agarwalla, Jacob & Varma (2014), the IIMA four-factor model; WML t > 3 over 2010–25 after survivorship adjustment (the repo's own check).
- Sehgal, Pandey & Sen (2024, IJOEM), enhanced (relative plus absolute) momentum beats plain momentum in India and points to an overreaction explanation.
- Sharma (2026, [SSRN 7339440](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7339440)), Gu–Kelly–Xiu replicated on 375 NSE stocks 2000–2024: size and 12-month momentum are the most stable predictors, and gradient-boosted trees give the highest long-short Sharpe (2.03 per the abstract) despite a middling R². Rank quality, not R², is the target metric.
- [Ranse (2026)](https://arxiv.org/abs/2603.19380): bhavcopies are the source that keeps delisted names; survivor-only small-cap tests overstate performance.

**ML architecture**
- Gu, Kelly & Xiu (2020, *RFS*): trees and neural nets beat linear models on large characteristic sets, and gains concentrate in hard-to-arbitrage stocks, which is the NSE mid/small-cap zone.
- Kelly, Malamud & Zhou (2024, *JF*), "virtue of complexity": over-parameterised ridge models keep improving out of sample with heavy shrinkage. This justifies a wide feature set under strong regularisation.
- Jensen, Kelly & Pedersen (2023, *JF*): most factors replicate once grouped into themes, so features are organised by theme and judged by theme-level importance.
- López de Prado (2018), *Advances in Financial ML*: triple-barrier labels, purging and embargo, sample uniqueness weights, bet sizing from probabilities.
- Joubert (2022, *JFDS* 4(3)), meta-labeling theory; Meyer, Barziy & Joubert (2023, *JFDS* 5(2)), calibration and position sizing for meta-labels.

**Validation statistics**
- Bailey & López de Prado (2012), the probabilistic Sharpe ratio; (2014), the deflated Sharpe ratio.
- Bailey, Borwein, López de Prado & Zhu (2017), PBO by CSCV.
- López de Prado (2018), combinatorial purged CV.
- White (2000), Reality Check; Hansen (2005), SPA; Romano & Wolf (2005), StepM.
- Harvey, Liu & Zhu (2016): t ≥ 3 for a new factor.

---

## 3. Architectural paradigm shift

### 3.1 Point-in-time, survivorship-free data and corporate actions

| Discarded | Replacement |
|---|---|
| eod2_data and Yahoo `.NS` adjusted CSVs | **Licensed NSE history, Jan 2014 to today** (one warm-up year before 2015): the full CM bhavcopy, `sec_bhavdata_full` (OHLC, `AVG_PRICE` = VWAP, `NO_OF_TRADES`, `DELIV_QTY`, `DELIV_PER`), corporate actions, the security master and daily index closes. Commercial route: the [NSE Data & Analytics EOD subscription](https://www.nseindia.com/static/market-data/eod-historical-data-subscription) (marketdata@nse.co.in), with written confirmation that suspended and delisted securities are included. Going forward: the nightly fetch the owner already authorised on 2026-12-03. |
| Ticker string as identity | **ISIN-keyed security master** (SCD2: `isin, symbol, series, valid_from, valid_to, listing_date, delisting_date, face_value`). Renames are rows; one ISIN is one series. |
| `adjust_jumps` inference | **A corporate-action ledger** (`isin, ex_date, type ∈ {split, bonus, rights, demerger, dividend, consolidation}, ratio_num, ratio_den, cash, source, recorded_at`). Price factor per Equation (1), applied **on read**. Dividends feed a total-return factor. |
| Price returns | **Total returns** (dividends reinvested at the ex-date close). Benchmarks are NSE TRI series. |
| One CSV per symbol | **A Parquet medallion store** queried through DuckDB and Polars (spec in §4.2). P1 ships it with pandas and pyarrow, already dependencies; Polars/DuckDB come in when a query is too slow. |

Adjustment factor for an event on ex-date `e`, applied to every bar before `e`:

```
(1)  split / bonus / consolidation:  f_e = shares_before / shares_after           (1:1 bonus → 1/2)
     rights at price R, ratio a:b:   f_e = (P_cum − TERP)/P_cum … use the standard TERP:
                                     TERP = (b·P_cum + a·R)/(a+b),   f_e = TERP / P_cum
     cash dividend D:                f_e^TR = 1 − D / P_{e−1}                       (total-return series only)
     cumulative as-of factor:        F_i(s | asof) = Π_{e : s < e ≤ asof} f_e
     adjusted price:                 P̃_i,s = P_i,s · F_i(s | asof)
```

**Reconciliation guard (amended in P1 after reading real files).** This section first assumed NSE re-bases the previous close on an ex-date. It does not: in the UDiFF files of 26 Oct–30 Nov 2026, `PrvsClsgPric` equals the unadjusted last close on every consecutive session, ex-dates included. What does change is the ISIN: a split or consolidation gives the stock a new one (GNRL went from INE207H01018 to INE207H01026 on its 10:1 split, 5 Nov 2026). With no published factor to compare against, the gate (`store/reconcile.py`) checks:

1. **Coverage:** every equity (date, ISIN) in bronze is a panel row. Rights entitlements (symbols ending `-RE`, `-RE1`) are not shares and are left out of the panel.
2. **ISIN changes explained:** every share ISIN that takes over from another under the same symbol is named as `new_isin` by a ledger split or consolidation. A takeover with no ledger row is an exception. Fund units (ISINs starting `INF`) are left out.
3. **Ledger factors plausible:** on each ex-date the total-return-adjusted move from the last close is within ±25% (past the widest 20% band). A wrong ratio moves the series 50% or more. At least 99.9% of events pass.
4. **No unexplained jumps:** no adjusted daily move beyond ±35%, and no open more than 21% below the last close, on a day without a ledger event, except dates on a hand-reviewed, committed allow-list (`config/reconcile_allow.csv`). A jump also passes when NSE's own previous close shows the same move *and* it cannot be a missed bonus, split or demerger: a rise, a stock under ₹1 (one tick), or the first trade after a halt. The first trade after a halt longer than five sessions passes even when NSE's previous close does not confirm it (a relisting's previous close is a ₹1.00 placeholder). A confirmed *fall* in an ordinary stock stays flagged, because NSE's unadjusted previous close makes a missed action look exactly like that. Actions NSE's corporate-actions export misses, or lists only as "Scheme Of Arrangement" (demergers), go in a committed corrections file (`config/ca_corrections.csv`, read by `nsq ledger --corrections`). Each row gives a source and a note. A demerger's factor is market-based, the ex-date open (NSE's special pre-open price) over the last close, or a stated `factor` where there was no pre-open session. It is not the companies' book-value cost-of-acquisition split, which is for tax. The archive must include NSE's weekend special sessions (Muhurat trading, Budget-day and disaster-recovery sessions; `backfill_bhavcopy.py --days`), or the next session's move looks unconfirmed. On the 2014–2026 archive the gate passes once seven hand-reviewed crashes are on the allow-list (UNITECH 2015, DHFL and Infibeam 2018, Jet Airways 2019, YES Bank and Vodafone Idea 2020, PB Fintech 2026). Fund units are left out.
5. **Canaries:** each named symbol is present through its expected last session.

Opening falls (added after real data, Dec 2026): rule 4 also flags any open more than 21% below the last close on a day without a ledger action, unless the stock is under ₹5 or back from a halt of more than five sessions. That is past NSE's widest 20% band, so on an ordinary day only an unbanded stock can open there, while a missed bonus (1:2 is −33%) or demerger opens there however the day ends. On 2014–2026 it found six missed actions: four demergers listed only as a scheme (Pearl Global 2014, Max India 2016, Adani Enterprises Sep 2018, CESC 2018), TOUCHWOOD's "1.5:1" bonus (the parser now reads decimal ratios) and Nandani Creation's 3:2 bonus of 2019, which is missing from NSE's export. A demerger that opens less than 21% down still passes. So every scheme row the parser skips was checked once by hand against its ex-date open, and those that opened more than 5% down are now in the corrections file (Genus Power 2014, NTPC's bonus debentures 2015, Jindal Saw 2016, SMS Pharma, Grasim and Reliance Capital 2017, Sundaram Finance, Talwalkars, Adani Enterprises Apr 2018 and Nila Infra 2018, Radio City's bonus NCRPS 2023). A new scheme in a future export still needs that check by hand.

Deliverables come from NSE's daily delivery-position file `MTO_DDMMYYYY.DAT` (2014 onward). NSE keeps `sec_bhavdata_full` only for recent sessions; for those days the two files agree.

Index closes come from NSE's daily `ind_close_all_DDMMYYYY.csv` (every index's OHLC, P/E, P/B and dividend yield, 2014 onward; price indices only; `backfill_bhavcopy.py --indices`) and from niftyindices.com total-return exports (`*_tri.csv`). `nsq indices` merges both into `bronze/indices.parquet`, keyed (date, index, kind) with kind `price` or `tri`. On 2014–2026 that is 182 indices and 3,188 of 3,199 sessions (NSE has no file for 11 sessions in 2014–16). Quirks handled in `ingest/indices.py`: NSE renamed most indices on 9 Nov 2015 (CNX Nifty → Nifty 50) and a few later; the old names map to the new, each pair matched by close − points change on the first new day. The free-float Midcap 100 and Smallcap 100 ran as "Nifty Free Float …" from Apr 2016 to Mar 2018 and are joined to the plain names. Dates inside a file come as DD-MM-YYYY, DD/MM/YYYY or (6–11 Apr 2023) MM-DD-YYYY, so a file's date is taken from its name and every line must agree. Some old files were regenerated by NSE with back-calculated values for later indices (7 Jul 2016 has one Momentum 50 close, six years before the series starts in the daily files). TRI histories come from `scripts/fetch_tri.py`, which asks niftyindices.com's own historical-data endpoint for a year at a time (the Nifty 500 TRI, 2014–2026, covers all 3,199 sessions and runs 1.0–1.3% a year above the price index); the Midcap150 Momentum 50 TRI is the site's CSV export.

Canaries (Dec 2026): RELIANCE and INFY through today; HDFC to 12 Jul 2023 (merged into HDFC Bank), MINDTREE to 22 Nov 2022 (merged into LTIMindtree) and GRUH to 15 Oct 2019 (merged into Bandhan Bank), each last session confirmed from news or broker bulletins; DHFL and JETAIRWAYS present (their last sessions, 11 Jun 2021 and 7 Nov 2024 in the archive, are not externally confirmed, so no date is pinned). SATYAMCOMP stopped trading before the archive starts in 2014, and RCOM and YESBANK still trade, so the blueprint's first list could not be used as written.

### 3.2 Universe and liquidity

| Discarded | Replacement |
|---|---|
| Fixed rank bucket 101–250, today's index CSVs | A **point-in-time liquidity universe** rebuilt every session from the panel. No index-membership dependency, so there is no reconstitution look-ahead. |

Eligibility for **new entries** on date t, using data through t only:

```
series ∈ {EQ}                              (BE/BZ/T2T: hold-only, never enter)
sessions_listed ≥ 252
median_60(V) ≥ ₹10 cr     and     P_t ≥ ₹30
zero-volume days in last 60 ≤ 3
circuit-locked days in last 20 ≤ 2          (lock test, §4.3 M3)
not on the exchange's current ASM/GSM lists (live only; history proxied by band ≤ 5% and series change)
rank by median_60(V) ≤ 600
```

The capacity cap `w_i·NAV ≤ 2% · median_20(V_i)` is enforced in the optimiser, not by excluding names. Large caps stay in: size is a feature, and the model decides where the edge is.

### 3.3 Alpha model

| Discarded | Replacement |
|---|---|
| A single 6-1 momentum rank, monthly | **A two-stage learned cross-sectional model** with weekly decisions and a 20-session label horizon. |
| Price and volume features only, raw next-month rank label | A **~70-feature point-in-time set in 7 themes** (§4.3 M5) and a **sector-neutral, risk-scaled forward-return rank label**. |

- **Stage 1, primary ranker.** LightGBM `lambdarank`, with one date as one query group, ensembled over 5 seeds and rank-averaged with a heavily shrunk ridge model on the same features (the Kelly–Malamud–Zhou regime). Output: score `s_i,t ∈ [0,1]`.
- **Stage 2, meta-labeler.** A LightGBM binary classifier on the top-40 Stage-1 candidates. It predicts `P(triple-barrier outcome is a win after costs)`, is calibrated with isotonic regression, and turns that probability into a bet size (Equation 6).
- **Regime handling.** It is built in and not a separate switching model:
  - Regime context features (market trend, breadth, India VIX, dispersion, FII flow) enter Stage 1 and Stage 2, so the trees learn the interactions.
  - Portfolio exposure follows volatility targeting plus a Daniel–Moskowitz bear-state brake (Equation 9). This handles the documented failure mode (momentum crashes) with two closed-form parameters instead of a latent-state model fitted on few regime transitions.
- **Null model the ML must beat** (a gate, §4.5): a z-score composite of residual momentum 12-1, 52-week-high proximity, industry momentum 6-1 and gross profitability, with the same portfolio layer.

### 3.4 Portfolio construction, sizing and risk

| Discarded | Replacement |
|---|---|
| 20 names equal weight, monthly, every pick traded | A **convex optimiser** each week (cvxpy + CLARABEL). It maximises net expected alpha minus risk minus modelled costs, using a statistical factor risk model, capacity, sector and exposure constraints, then rounds to integer shares. |
| ATR stop-losses (tested and failed on M6) | Exits come from the optimiser (alpha decays, the name is sold) and from the triple-barrier time limit. **Forced-exit rules** apply only to: lower-circuit lock ≥ 2 days, a move to T2T/BE, ASM stage ≥ 2, delisting/suspension notice, or an auditor-resignation filing. |
| Flat after-tax haircut | **Lot-level FIFO tax engine.** STCG 20% plus 4% cess under 12 months; LTCG 12.5% above the ₹1.25 lakh yearly exemption. The optimiser sees a per-lot tax cost of selling (Equation 8). |

### 3.5 Validation and leakage prevention

| Discarded | Replacement |
|---|---|
| A 5-year window, a single discovery/holdout split | **Dev set 2015-07 → 2023-12** with CPCV (10 groups, 2 test groups → 45 splits, 9 backtest paths, purge = 20 sessions, embargo = 10 sessions). **One-shot lockbox 2024-01 → 2026-11**, opened once. |
| PBO + DSR only | PSR, **DSR (N = registry count + 94 prior trials)**, PBO by CSCV on the config grid, **Hansen SPA and Romano–Wolf StepM** against the benchmark, **IIMA 4-factor alpha with t ≥ 3** (Newey–West, 6 lags), cost and capacity stress, and three deterministic leakage tests (§4.4). |

---

## 4. Target system architecture

### 4.1 Topology

```mermaid
flowchart TD
  subgraph Ingest["L0 Ingest (immutable)"]
    A1[NSE CM bhavcopy<br/>old + UDiFF] --> R[(raw/ zip + SHA256 manifest)]
    A2[sec_bhavdata_full<br/>VWAP, deliverables] --> R
    A3[Corporate actions<br/>+ security master] --> R
    A4[Index closes + TRI] --> R
    A5[Filings: results XBRL,<br/>shareholding, bulk/block, ASM/GSM] --> R
  end
  R --> B[bronze/: parsed per-day Parquet<br/>schema-validated, store/bronze.validate]
  B --> M[silver/master: ISIN SCD2]
  B --> C[silver/corp_actions ledger]
  C --> REC{reconciliation gate<br/>ISIN changes, ex-date moves, jumps}
  REC -- pass --> P[silver/panel: raw OHLCV + VWAP + deliv<br/>keyed isin,date]
  P --> ADJ[asof adjust-on-read API<br/>DuckDB views + Polars]
  M --> ADJ
  ADJ --> U[universe/: PIT eligibility mask]
  ADJ --> F[gold/features: 7 themes, CS-ranked]
  ADJ --> L[gold/labels: 20d sector-neutral rank<br/>+ triple-barrier]
  U --> F
  F --> S1[Stage 1: LGBM lambdarank × 5 seeds<br/>+ ridge, rank-averaged]
  L --> S1
  S1 --> S2[Stage 2: meta-labeler<br/>isotonic-calibrated → bet size]
  L --> S2
  ADJ --> RISK[Risk model: 8-factor PCA<br/>+ specific variance, EWMA]
  S2 --> OPT[cvxpy optimiser: alpha − risk − cost − tax<br/>capacity, sector, exposure]
  RISK --> OPT
  VT[Vol target + DM bear brake] --> OPT
  OPT --> RND[Integer-share rounding<br/>min ticket, circuit block]
  RND --> SIM[Daily simulator: T+1 VWAP fills,<br/>NSE cost model, lot tax]
  RND --> TS[[Trade sheet CSV + MD<br/>+ run_manifest.json]]
  subgraph Validate["Validation harness"]
    CP[CPCV 45 splits / 9 paths] --> ST[PSR · DSR · PBO · SPA · StepM · 4F alpha]
    LK[Leakage tests: as-of invariance,<br/>permuted label, future shift]
  end
  SIM --> CP
  F --> LK
  ST --> GATE{Acceptance gates}
  GATE -- pass --> TS
  GATE -- fail --> FB[Trade sheet = benchmark ETF allocation]
```

### 4.2 Storage spec

| Layer | Format | Partition | Key | Notes |
|---|---|---|---|---|
| `raw/` | Original zip/csv/xml | `source/yyyy/` | filename | Never modified. `manifest.parquet` stores SHA256, size, fetched_at and source URL. **As built (P1):** one append-only `manifest.csv` per raw folder (`nsequant.ingest.raw`; a CSV append survives a crash, Parquet would be rewritten per file). `backfill_bhavcopy.py` and `fetch_tri.py` add a row per file saved; `nsq manifest FOLDER` records files fetched before (modification time, no URL; 9,591 on 5 Dec 2026); `nsq manifest FOLDER --verify` re-hashes everything and fails on a changed, vanished or unrecorded file. |
| `bronze/` | Parquet (zstd) | `source=…/year=…` | (date, symbol, series) | One row per file row, typed, validated with `pandera` (no nulls in keys, `low ≤ open,close ≤ high`, `volume ≥ 0`). **As built (P1):** one `bronze_YYYY.parquet` per year keyed (date, isin, series), plus `indices.parquet`. `store/bronze.validate` checks the rules in plain pandas instead of pandera (no new dependency): columns and types, no null keys, unique keys, well-formed ISINs (lines without one are dropped at ingest: one "DUMMY" line in 2021), prices > 0, high ≥ low, volume ≥ 0, deliverables ≥ 0. Every year is checked before any is written. `low ≤ open, close ≤ high` is dropped: NSE's T0 series print the normal-market close beside T0's own range (217 lines, 2024–26). |
| `silver/` | Parquet + DuckDB views | `year=` | (isin, date) | `master`, `corp_actions`, `panel`, `filings` (each with `published_at` to the second, IST). |
| `gold/` | Parquet | `date=` | (date, isin) | Features, labels and universe masks, each written with `feature_version` and `data_snapshot` hash. |
| `runs/` | JSON + Parquet | `run_id=` | — | Predictions, weights, fills, tearsheet and `run_manifest.json`. |

Libraries: Python 3.12, `uv` (locked), `polars`, `duckdb`, `pyarrow`, `pandera`, `lightgbm` (`deterministic=True`, `num_threads=4`, `force_row_wise=True`), `scikit-learn`, `skfolio`, `arch`, `cvxpy` + `clarabel`, `statsmodels`, `numpy`, `pytest` + `hypothesis`.

### 4.3 Module-by-module spec

**M1 `ingest/`.** One fetcher per source, idempotent per date, rate-limited, writing to `raw/` only. The historical backfill comes from the licensed delivery. Nightly fetches run on the Mac only: NSE data never goes into GitHub Actions or git (the repo's existing rule).

**M2 `store/`.** `master.py` (SCD2 build from the security master plus rename circulars), `corp_actions.py` (ledger plus the Equation (1) factors), `reconcile.py` (the §3.1 gate), and `asof.py`:

```python
panel(fields, start, end, asof, adjust="price"|"total"|"none") -> pl.LazyFrame   # factors use events with ex_date ≤ asof only
filings(kind, start, end, asof)  -> rows with published_at ≤ asof (IST, to the second)
```

**M3 `universe/`.** The §3.2 mask. Circuit-lock test per session:

```
     (PREVCLOSE is not re-based on an ex-date: there, use PREVCLOSE · f_e − D in its place)
(2)  band_i,t     = the smallest b ∈ {2,5,10,20}% with |CLOSE/PREVCLOSE − 1| ≤ b + 0.05%, carried as max over the last 20 sessions
     upper_lock   = (CLOSE = HIGH) ∧ (CLOSE/PREVCLOSE − 1 ≥ band − 0.05%)
     lower_lock   = (CLOSE = LOW)  ∧ (CLOSE/PREVCLOSE − 1 ≤ −band + 0.05%)
```

Live runs use NSE's published `sec_list` price band instead of the inferred band.

*As built in P2 (`universe.py`):* the inferred band is carried as the max over 250 sessions, not 20, and the ASM/GSM history proxy "band ≤ 5%" is left out. A band inferred from moves cannot tell a calm large cap from a 5%-band stock; both come back when NSE's band file is in the data. A session after listing with no row counts as a zero-volume day.

**M4 `labels/`.**

```
(3)  r_i,t→t+20   = total-return log(P̃_{t+21}^{VWAP} / P̃_{t+1}^{VWAP})          (entry and exit at next-session VWAP: achievable)
     e_i          = r_i − mean_{j ∈ sector(i)} r_j                                (sector-neutral, NSE industry classification as of t)
     y_i,t        = Φ⁻¹( rank_CS(e_i / σ̂_i,60) / (n+1) )                          (gaussianised, risk-scaled rank: Stage 1 label)
     relevance    = quantile bucket of y in 0..4                                  (lambdarank grades)

     triple barrier (Stage 2), from entry at VWAP_{t+1}:
       upper = +2.0·σ̂_i,20·√20,  lower = −1.5·σ̂_i,20·√20,  vertical = 20 sessions
       z = 1 if upper hit first, or vertical reached with excess return over the universe EW > round-trip cost; else 0
     sample weight = average uniqueness over overlapping label windows (AFML ch. 4)
```

**M5 `features/`.** Every feature is a pure function of `asof.panel(…, asof=t)`. Each is cross-sectionally ranked to [0,1] on date t; raw values are kept for the ridge model after winsorising at 1/99%.

| Theme | Features (lookbacks in sessions) |
|---|---|
| Momentum | ret 21, 63, 126, 252 skip 21 (12-1), 12-7 (Novy-Marx); **residual momentum** 12-1 = Σ ε / σ(ε) from a rolling 252-session regression on market + sector; industry momentum 126; 52-week-high proximity `P/max_252`; frog-in-pan `ID = sgn(r_252)·(%neg − %pos)` |
| Reversal and lottery | ret 5, ret 21; MAX = mean of top-5 daily returns over 21; distance from VWAP 20 |
| Risk | σ 20/60, idiosyncratic σ 60, β 252 (Dimson, 1 lag), downside β, skew 60 |
| Liquidity and microstructure | log median V 60, Amihud 60, turnover, volume surge V5/V60, **delivery %** and Δ(deliv% 5 vs 60), trades-per-value, Abdi–Ranaldo spread 20, circuit-lock count 20, series flag |
| Events | earnings-announcement 3-day abnormal return (filing `published_at` gives day 0), sessions since results, SUE from XBRL (seasonal random walk), net bulk/block buy 21 as % of float, promoter holding Δ and pledge % (filing dates) |
| Fundamentals (PIT by filing timestamp) | gross profitability, ROE, accruals, earnings yield, book-to-price, sales growth YoY, debt/equity |
| Context (same value for every stock on t) | Nifty 500 ret 21/126, % of universe above its 200-day average, India VIX level and Δ20, CS dispersion of ret 21, FII net cash flow 5/20 (NSE FII/DII file), market σ 20 |

**M6 `models/`.**

```
(4)  Stage 1:  LGBMRanker(objective="lambdarank", n_estimators=600, learning_rate=0.02, num_leaves=31,
                min_child_samples=500, feature_fraction=0.7, bagging_fraction=0.7, bagging_freq=1,
                lambda_l2=10, label_gain=[0,1,3,7,15])  × seeds {0..4}, group = date
               Ridge(alpha = chosen by inner purged CV on log grid 1e0..1e5) on winsorised z-features
               s_i,t = rank_CS( 0.6·mean_rank(LGBM seeds) + 0.4·rank(Ridge) )
(5)  Retraining: monthly on an expanding window, with labels purged 20 sessions before the cut and 10-session embargo after.
     Hyperparameters fixed per registry entry. Any change is a new registry trial.
(6)  Stage 2:  p_i = isotonic( LGBMClassifier(...)(x_i ⊕ s_i ⊕ rank stability ⊕ context) )
               z = (p − 0.5)/√(p(1−p)),   m_i = max(0, 2Φ(z) − 1)                       (AFML bet size, long-only)
               α_i = κ · (s_i − 0.5) · m_i · σ̂_i,60                                     (expected excess over 20 sessions; κ calibrated
                                                                                         so mean predicted α matches realised α in dev)
```

**M7 `risk/`.** A statistical factor model: 8 PCA factors on 252 sessions of standardised residual returns plus a market factor; specific variance from EWMA with a 63-session half-life; Ledoit–Wolf shrinkage on the factor covariance.
`Σ = B Ω Bᵀ + D`.

**M8 `portfolio/`.** Weekly, on the last session of the week, with fills the next session:

```
(7)  maximise   αᵀw − γ·wᵀΣw − Σ_i [ c_i·|w_i − w0_i| + η·σ_i·|w_i − w0_i|^{3/2}·√(NAV / ADV_i) ] − Σ_i τ_i·(w0_i − w_i)_+
     s.t.       w ≥ 0,   1ᵀw ≤ E_t,   w_i ≤ min(6%, 2%·median_20(V_i)/NAV)
                Σ_{i∈sector k} w_i ≤ 25%,   w_i = 0 if not eligible for entry and w0_i = 0,
                w_i ≤ w0_i if upper_lock (cannot buy),   w_i ≥ w0_i if lower_lock (cannot sell)
     γ set so ex-ante σ ≈ 16% at E_t = 1; post-process: drop w_i < 1.5%, renormalise, round to integer shares
     (cash remainder parked in LIQUIDBEES in the simulator)
```

Cost per side `c_i`, from the NSE schedule (all as a fraction of traded value; broker-specific brokerage set in `conf/costs.toml`):

| Item | Buy | Sell | Source |
|---|---|---|---|
| STT (delivery) | 0.100% | 0.100% | unchanged by Budget 2026; only F&O rose from 1 Apr 2026 ([Groww](https://groww.in/blog/what-is-stt), [Business Today](https://businesstoday.in/markets/story/bt-explainer-how-stt-charges-hike-from-april-1-will-impact-investors-fo-traders-old-vs-new-tax-522755-2026-03-27)) |
| NSE transaction charge | ~0.00307% | ~0.00307% | revised from 1 Mar 2026, [NSE/FA/73061](https://nsearchives.nseindia.com/content/circulars/FA73061.pdf) (≈ ₹307/cr per [this mirror](https://rhnvrm.github.io/stock-market-circulars/circulars/nse/2026/nse-2026-02-27-f0042baf6ef37ea8-revision-in-transaction-charges); confirm against the PDF table) |
| SEBI turnover fee | 0.0001% | 0.0001% | ₹10/cr ([FYERS](https://support.fyers.in/portal/en/kb/articles/what-are-the-statutory-charges-on-trades-at-fyers-stt-gst-sebi-turnover-fee-ipft-etc)) |
| Stamp duty | 0.015% | — | buy side only |
| GST | 18% × (brokerage + transaction charge [+ SEBI fee per broker]) | same | |
| DP charge | — | fixed ₹/scrip/day (broker, ~₹15–20 incl. GST) | modelled as `min_cost` per sell order |
| Spread + impact | ½·Abdi–Ranaldo spread + η·σ·√(Q/ADV), η = 0.8 | same | square-root law; η re-fitted from forward shadow fills |

Statutory round trip ≈ 0.222% plus spread, impact and DP. Historical periods use the rate schedule in force on each date: dated rows in `config/nse_costs.toml` from 1 Jan 2014, each with its NSE or SEBI circular. Stamp duty before July 2020 was set by each state and paid on both sides; the rows use Andhra Pradesh's 0.005%. The broker rows follow Groww's published tariff as archived by the Internet Archive: no delivery brokerage until late 2020, then ₹20 or 0.05%, then 0.1% with a minimum from late 2024. Before Groww's broking began (about 2019) its first tariff is used, which was also the discount brokers' norm. Shortcuts with their limits are marked in the file.

```
(8)  Tax term for selling lot l of i:  τ_i = Σ_l (gain_l / NAV)·rate(holding_days_l)·1[gain_l>0]
     rate = 0.208 (STCG 20% × 1.04 cess) under 365 days, 0.13 (LTCG 12.5% × 1.04) above the ₹1.25 L yearly exemption used so far.
     Losses offset gains per the set-off rules, in a yearly FIFO ledger.
(9)  Exposure:  E_t = clip( σ* / σ̂_strat,t , 0.3, 1.0 ),   σ* = 15%,   σ̂ = EWMA(42-session half-life) of the
                strategy's daily returns at E=1
                bear brake: if Nifty 500 ret_252 < 0 and market σ_20 > its 80th percentile over 5 years → E_t ← min(E_t, 0.5)
```

**M9 `sim/`.** A daily event loop: signals at close t, then orders, then fills at `VWAP_{t+1}` (`AVG_PRICE`) plus the cost model.

- Blocked if `upper_lock_{t+1}` (buy) or `lower_lock_{t+1}` (sell); the order rolls to the next session.
- Partial fill if order value > 10% of `V_{t+1}`.
- Delisting: if a stock has no bar for 20 sessions, mark at the last close × 0.7 and realise. If a corporate-action payout exists, use it.
- Corporate actions adjust share counts on ex-date from the ledger; dividends are credited on ex-date.

**M10 `validate/`.** See §4.4 and §4.5.

**M11 `report/`.** Writes `tradesheet_YYYY-MM-DD.csv` and `.md` with these columns:

`isin, symbol, action, current_shares, target_shares, target_weight, ref_price, max_buy_price (= ref × (1 + 0.5%)), est_cost_₹, stage1_score, meta_prob, bet_size, sector, flags (circuit/T2T/ASM/event), tax_lot_impact_₹, run_id, data_snapshot`

Plus a tearsheet and a `run_manifest.json`. A human or adviser places orders by hand.

### 4.4 Failure modes and deterministic mitigations

| Failure mode | Mitigation (code-enforced) |
|---|---|
| **Look-ahead in features** | **As-of invariance test** (`tests/test_asof_invariance.py`): for 200 random (isin, t), feature(t) computed from a panel truncated at t must equal feature(t) from the full panel, bit for bit. A Hypothesis property test also runs over random truncation dates. |
| **Look-ahead in adjustments** | Factors come from `ex_date ≤ asof`. A test confirms that a future split leaves past features unchanged. |
| **Filing-time leakage** | Every filing carries `published_at`. Anything published after 15:30 IST on t is available from t+1. Fundamentals are lagged by filing, never by period end. |
| **Label overlap leaking into training** | CPCV purge of 20 sessions plus a 10-session embargo, and uniqueness sample weights. **Permuted-label test:** on shuffled labels the model's OOS rank IC must lie within ±2 s.e. of 0. |
| **Same-bar fills** | Fills only at `VWAP_{t+1}`. **Future-shift test:** shifting all signals one extra session forward must not *raise* Sharpe by more than noise (a jump means fills are using signal-day information). |
| **Survivorship** | The universe is built from the panel, never from current lists. Coverage gate: every ISIN in any raw bhavcopy appears in the panel. A canary list must be present through its last trading day (as built: §3.1, HDFC, MINDTREE, GRUH with pinned dates, DHFL and JETAIRWAYS present). |
| **Split/bonus discontinuities** | The §3.1 gate: ISIN changes explained by the ledger, ex-date moves plausible. Also: no adjusted `|r| > 35%` without a ledger event or a filing on that date (a residual exception list, reviewed by hand and committed). |
| **Illiquid or circuit-locked names** | Entry filters; the lock-aware optimiser constraints; simulator roll-over; the capacity cap; partial fills. |
| **Regime decay** | Monthly retraining; a rolling 52-week OOS rank-IC monitor. If IC_52w < 0 **and** its t < −1, Stage-1 weight shifts to the null composite until IC_26w > 0. Volatility targeting and the bear brake bound drawdowns. |
| **Multiple testing / selection** | Every evaluated config is written to `validate/registry.parquet` (hash, timestamp, metrics). DSR uses N = registry rows + 94. Without a registry row, a config cannot be promoted (enforced in the CLI). |
| **Non-determinism** | Locked dependencies; fixed seeds and LightGBM deterministic flags; CPU thread count fixed; output Parquet hashed. CI asserts that two runs on the fixture panel produce identical hashes. |
| **Stale data on a decision day** | `freshness_check()`: the last panel date must equal the last NSE session per the calendar, or the trade sheet is not written and `notify()` fires. |

### 4.5 Validation protocol

1. **Dev (2015-07 → 2023-12).** Expanding walk-forward with monthly retrains produces the reference backtest. CPCV with `CombinatorialPurgedCV(n_folds=10, n_test_folds=2, purged_size=20, embargo_size=10)` produces 9 OOS paths.
2. **Statistics per candidate:**
   - Path Sharpe distribution and PSR.
   - DSR, with `N = registry + 94` and `V[SR]` from the registry.
   - PBO over the config grid (CSCV, S = 16).
   - `arch.bootstrap.SPA` and `StepM` against the benchmark, stationary bootstrap, block = 20 sessions.
   - IIMA four-factor regression on monthly excess returns (Newey–West, 6 lags).
   - Rank IC and IC-IR at a 20-session horizon.
   - Turnover; costs at 1× and 2×; capacity at 1× and 5× NAV.
3. **Benchmarks:** Nifty Midcap150 Momentum 50 TRI (the realistic alternative), Nifty 500 TRI, universe EW, and the **null composite** through the same portfolio layer.
4. **Lockbox (2024-01 → 2026-11).** Run once for the single promoted config. The run is logged; any rerun after a change is a new registry trial and the lockbox is burned.
5. **Forward shadow.** At least 26 weekly trade sheets scored at next-session VWAP before any capital. Realised slippage refits η.

---

## 5. Phased rebuild plan

Target layout: a new top-level package in the same repo. The legacy `src/swingbot` is frozen under `legacy/` until P6 passes, then removed.

```
swing-trading-bot/
├── pyproject.toml            # uv, Python 3.12, package "nsequant"
├── uv.lock
├── conf/
│   ├── costs.toml            # dated statutory schedule + broker brokerage/DP
│   ├── universe.toml
│   ├── model.yaml            # one registry entry = one file hash
│   └── calendar/nse_holidays.toml
├── src/nsequant/
│   ├── ingest/   {bhavcopy,secfull,corpact,master,indices,filings,xbrl,fiidii,surveillance}.py
│   ├── store/    {schema,master,corp_actions,reconcile,asof}.py
│   ├── universe/ build.py
│   ├── features/ {registry,momentum,reversal,risk,liquidity,events,fundamentals,context}.py
│   ├── labels/   {forward,triple_barrier,weights}.py
│   ├── models/   {ranker,ridge,meta,ensemble,monitor}.py
│   ├── risk/     {factor_model,voltarget}.py
│   ├── portfolio/{optimizer,costs,tax,rounding}.py
│   ├── sim/      {engine,fills}.py
│   ├── validate/ {cpcv,stats,leakage,registry}.py
│   ├── report/   {tradesheet,tearsheet}.py
│   └── cli.py                # nsq ingest|build|features|train|validate|backtest|tradesheet
├── tests/
│   ├── fixtures/             # synthetic 60-stock, 3-year panel with planted splits, bonus, rights, delisting, circuits
│   ├── unit/  property/  golden/
├── docs/prereg/              # one pre-registration per registry promotion
├── data/   (git-ignored: raw/ bronze/ silver/ gold/)
├── runs/   (git-ignored)
└── legacy/                   # frozen swingbot until P6
```

| Phase | Deliverables | Verification | Acceptance gate (all must hold) |
|---|---|---|---|
| **P0 Scaffold** | `nsequant` skeleton, uv lock, CI on synthetic fixtures only, `run_manifest`, cost schedule, calendar port | `pytest` green; two CI runs give identical output hashes | Determinism hash test passes; fixture generator plants ≥ 1 of each corporate-action type, a delisting and 5 circuit locks |
| **P1 Data layer** | Licensed 2014–2026 history ingested; nightly fetch; master (SCD2); CA ledger; reconciliation gate (§3.1, amended); `asof` API | Schema (plain pandas, §4.2); reconciliation report; canary list; coverage vs raw | 100% of raw ISIN-days in the panel; every ISIN change explained by a ledger split or consolidation; ≥ 99.9% of CA events with an adjusted ex-date move within ±25%; 0 unexplained adjusted `|r| > 35%` days; every canary present through its last session; as-of adjustment test passes |
| **P2 Simulator + costs + baseline** | Universe builder, cost/tax model, daily simulator, M6 and the null composite run through the engine | Golden test: engine fed eod2_data reproduces the repo's M6 monthly series (same-close fills mode) within 0.05%/month; hand-computed fee test against a real contract note | Golden test passes; **survivorship-free M6 result recorded**; cost model within ₹1 of the contract note |
| **P3 Features + labels** | 7 feature themes, labels, uniqueness weights, feature registry | As-of invariance (200 samples + Hypothesis); single-feature rank IC table by theme in dev | Invariance 100%; ≥ 3 themes with dev rank IC t > 2; no feature with a dev IC above 0.15 (a leakage tripwire, checked by hand) |
| **P4 Models + CPCV** | Stage 1, Stage 2, ensemble, monitor, CPCV harness, registry, stats | Permuted-label test; CPCV report with 9 paths | Permuted IC within ±2 s.e. of 0; Stage-1 OOS rank IC ≥ 0.03 and IC-IR ≥ 0.25 (weekly); IC > 0 in ≥ 8 of 9 paths; Stage 1 beats the null composite's IC in ≥ 7 of 9 paths; Stage 2 kept only if it raises the median path net Sharpe by ≥ 0.1 |
| **P5 Portfolio + risk** | Factor risk model, optimiser, vol target, bear brake, tax lots, rounding, trade sheet | Optimiser KKT/feasibility tests; constraint property tests; tax ledger vs a worked FY example | Net-of-cost, after-tax median CPCV path: Sharpe ≥ 0.9 and above the Momentum 50 TRI on ≥ 7 of 9 paths; max DD ≤ the TRI's over the same months; DSR ≥ 0.95; PBO ≤ 0.25; SPA p ≤ 0.10; 4F alpha t ≥ 3; still beats TRI at 2× costs |
| **P6 Lockbox + shadow** | Pre-registration in `docs/prereg/`, one lockbox run, weekly shadow trade sheets on the Mac LaunchAgent, legacy removed | Lockbox tearsheet; shadow slippage report | Lockbox Sharpe inside the CPCV path 10th–90th percentile band and above the TRI; 26 shadow weeks with realised cost ≤ 1.25× modelled; then the trade sheet goes to the adviser |

**Fail branch at any gate after P2:** the registry records the failure, and the trade-sheet generator emits the benchmark allocation (Momentum 50 index fund / Nifty 500 index fund). The pipeline still produces a deterministic weekly output either way.

**Calendar note:** the repo's October 2027 race closes entry at the 30 Apr 2027 booking. To compete, P0–P5 plus the pre-registration must be done before then. P1 is on the critical path because it waits on the licensed data delivery.

---

## Sources (checked 3 Dec 2026)

- Repo: [harshajv7981/swing-trading-bot](https://github.com/harshajv7981/swing-trading-bot) at `5526240`
- [NSE EOD historical data subscription](https://www.nseindia.com/static/market-data/eod-historical-data-subscription) · [NSE data for research](https://www.nseindia.com/static/research/initiatives-data-for-research) · [NSE research data list (Jul 2025)](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/Data%20list%20under%20NSE%20Data%20Sharing%20Policy%20for%20Research%20and%20Analysis_20250728.pdf)
- [NSE circular FA73061, transaction charges from 1 Mar 2026](https://nsearchives.nseindia.com/content/circulars/FA73061.pdf) · [circular mirror](https://rhnvrm.github.io/stock-market-circulars/circulars/nse/2026/nse-2026-02-27-f0042baf6ef37ea8-revision-in-transaction-charges) · [NSE levies page](https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies)
- [Groww, STT after Budget 2026](https://groww.in/blog/what-is-stt) · [Business Today, STT from 1 Apr 2026](https://businesstoday.in/markets/story/bt-explainer-how-stt-charges-hike-from-april-1-will-impact-investors-fo-traders-old-vs-new-tax-522755-2026-03-27) · [FYERS statutory charges](https://support.fyers.in/portal/en/kb/articles/what-are-the-statutory-charges-on-trades-at-fyers-stt-gst-sebi-turnover-fee-ipft-etc)
- [Ranse 2026, survivorship bias in NIFTY Smallcap 250](https://arxiv.org/abs/2603.19380) · [Sharma 2026, ML asset pricing in India](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7339440) · [Indian cross-section with ML](https://www.researchgate.net/publication/354819735_The_cross-section_of_Indian_stock_returns_evidence_using_machine_learning)
- [Blitz, Huij & Martens 2011](https://econpapers.repec.org/RePEc:eee:empfin:v:18:y:2011:i:3:p:506-521) · [Sehgal, Pandey & Sen 2024](https://www.emerald.com/insight/content/doi/10.1108/IJOEM-09-2023-1518/full/html)
- [skfolio CombinatorialPurgedCV](https://skfolio.org/generated/skfolio.model_selection.CombinatorialPurgedCV.html) · [skfolio paper](https://arxiv.org/pdf/2507.04176) · [Hudson & Thames meta-labeling code](https://github.com/hudson-and-thames/meta-labeling)
- [IIMA Indian Fama–French–Momentum library](https://faculty.iima.ac.in/~iffm/Indian-Fama-French-Momentum/)
- Classic papers are cited by author and year in §2.2 (JF, RFS, JFE, JEF, JFDS).
