# Q20: a mid-cap quality screen, forward only

Written 2026-12-03, before any figure for it was recorded. An entrant in the
[October 2027 race](oct-2027-race-prereg.md) under its forward-only entry: the
repo has today's company figures (Yahoo) but no history of them, so there is
no backtest. Counted in the [trials ledger](trials-ledger.md).

## Why this one

Every price-only idea tried so far has failed except M6. Profitability and
debt are a different source of information from price, so if this works it
is not a copy of M6. It is not known to work here: this is a forward test.

## The rule

At each month-end the trial books:
1. **Universe:** the trial's own mid-cap bucket that month (ranks 101-250 by
   60-session median traded value, at least 260 sessions of history), the
   same stocks M6 picks from.
2. **Figures:** Yahoo's return on equity, debt-to-equity and sector for each
   of them, fetched once by the Mac's nightly job after the month is booked,
   at most 3 days after the month-end, and saved with the time they were
   taken (`python -m swingbot.quality`). Nothing fetched later is used.
3. **Keep** stocks with both figures present, debt-to-equity at most 100
   (Yahoo's percent units: debt no larger than equity), and a sector other
   than Financial Services (debt-to-equity doesn't compare for lenders).
4. **Pick** the 20 with the highest return on equity, ties by symbol. Fewer
   than 20 kept: hold those.
5. Equal weight, held to the next month-end. Scored as every race entrant is:
   close to close, less 0.20% a side on the part of the list that changed.

A month whose figures weren't taken in those 3 days has no Q20 list: it is left
out of the record, not filled in later, and the report says so.

## How it is judged

Only by the race rule: 6+ settled months by the October 2027 booking, up
since its start after costs, ahead of mid-cap equal weight and the Nifty
Midcap150 Momentum 50 index over the same months. It is in shadow (no
orders) until then. First list: the first month-end after it is registered
in shadow; the first entrant month that can count is December 2026.

## What could make it look better than it is

- **Yahoo's figures lag.** Return on equity is trailing and updates after
  results; it is what was knowable that night, not what was true.
- **Figures taken after the close, up to 3 days later.** A company reporting results
  in between could change its figure before the snapshot. Small, and noted.
- **Yahoo may change or drop fields.** A month with no figures is left out,
  as above.
