# The October 2027 list: which method's stocks go to the adviser

Written 2026-12-03, Harsha's decision, before any challenger has a forward
result. Only M6's October and November 2026 bookings exist. Nothing below
changes once a challenger's first month settles.

## Why

Harsha wants a monthly stock list to take to a SEBI-registered adviser by
October 2027. Until now only M6 could make that list. From today several
methods run side by side on paper, and a rule fixed now picks whose list the
brief shows. The race needs forward months, not more backtests: 24 studies
and 94 momentum versions are already in the [trials ledger](trials-ledger.md).

## Who is in it

- **M6**, the running [paper trial](momentum-paper-trial.md), unchanged.
- **G30**, M6 as 70% plus GOLDBEES as 30%: the shadow ledger the trial
  already keeps.
- **Learning-loop skills** that reach shadow through their own gates
  ([parallel-markets-learning-plan.md](../parallel-markets-learning-plan.md),
  step 8).
- **At most 2 new methods that are not momentum versions** (for example a
  quality screen, or momentum outside the mid-cap bucket). Each needs its own
  pre-registration and pass on the last 5 years first, and a row in the
  trials ledger.
  **Amended 2026-12-03 (Harsha's decision), before any challenger month
  settled:** a method built on company figures that have no point-in-time
  history here (only today's values exist) may enter on its written
  pre-registration alone, without the 5-year test, because a backtest on
  today's figures would use what nobody knew at the time. Its figures are
  recorded at each month-end and only those are used, so its forward record
  is clean. The brief marks it "no backtest". It clears the same bar as
  everyone else.
- **TradingAgents** only if it passes its own bar
  ([tradingagents-paper-test.md](tradingagents-paper-test.md)) and is then
  turned into a monthly 20-stock list.

**Entry closes at the 30 Apr 2027 booking.** A method's forward record starts
at the first month-end after it enters, so a later entrant can't reach 6
months by October.

## How each is scored

The same way for all, on forward months only (a backtest never counts here):
equal weight across the method's list, month-end close to month-end close,
less 0.20% a side on the part of the list that changed. This is how the
learning loop scores shadow picks (costs added 2026-12-03, before any NSE
shadow month settled). M6 is scored this way too, beside its own paper ledger.

## The rule, applied at the October 2027 booking

1. **Eligible** if all of these hold over its own forward months:
   - at least 6 settled months;
   - up since its start, after costs;
   - ahead of mid-cap equal weight over the same months;
   - ahead of the Nifty Midcap150 Momentum 50 index over the same months;
   - every month booked from the data, with no hand changes to its picks.
     A data-source deviation logged in writing, like M6's November 2026
     bhavcopy booking, does not disqualify a month.
2. **Winner:** among eligible methods, the highest return over the Momentum 50
   index per month, averaged over its forward months. A tie goes to the one
   with fewer changes to its list per month.
3. **No eligible method:** the brief says the Momentum 50 index fund, as the
   [passive twin](passive-twin-prereg.md) already decided.

## What the adviser sees

The winner's list with BUY / HOLD / SELL and sizes, as the brief already
gives, and next to it every entrant's forward record, pass or fail, and how
many were tried. A winner picked from several will look better than it is;
the adviser should see what it beat and what it was picked from.

## What doesn't change

The paper gate in the trial doc, the real-money limits (start no earlier
than the October 2027 review, ₹2.5 lakh cap, review at -25%), and the
adviser's final say. A change to this rule after a challenger's first month
settles would be a new pre-registration, counted in the ledger.

## Still to build

- Built 2026-12-26: the brief's side-by-side table of entrants (`race` in
  `src/swingbot/adviser_brief.py`). The rule above is unchanged. Two readings it
  needed, written before any challenger month settled: G30 is scored from the
  gold ledger the trial already keeps, and mid-cap equal weight pays 0.20% to buy
  its first list, as every method does and as the trial's own report has it.
- Built 2026-12-26: from the October 2027 booking the brief lists the winner's
  stocks, or says "index fund" if no method qualified. The rule above is
  unchanged. How the brief applies it, also written before any challenger month
  settled:
  - The October 2027 winner stays the method in later months.
  - BUY / HOLD / SELL and sizes show only while the winner meets the paper
    gate's four conditions on its own record. For M6 that is its paper account,
    as before.
  - A method rejected before October 2027 can't win. Approving one doesn't end
    its record or its lists (until this change it did).
  - A winner with no list that month gets no list, never another method's.
