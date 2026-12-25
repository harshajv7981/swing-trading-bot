# swing-trading-bot

A personal research and paper-trading system for Indian stocks (NSE).
**It never places a real order.**

## The end goal

**A regular list of NSE stocks to buy, hold and sell, with exact share counts, for investing my own money.**

- The list must beat the Nifty Midcap150 Momentum 50 index fund, after all costs and tax.
- It goes to a SEBI-registered adviser, never to a broker. I invest only if the adviser agrees.
- Real money starts no earlier than 31 October 2027, capped at ₹2.5 lakh
  ([limits](config/real_money.toml)).
- If nothing beats the fund, the answer is "hold the index fund".

## Where it stands (25 December 2026)

**Nothing has earned real money yet, so the answer today is the index fund.**

| Part | Status |
|---|---|
| **M6**: 20 mid-cap stocks with the strongest 6-month momentum | On paper since 30 Oct 2026. It failed its test on data that includes delisted stocks, so it has to prove itself on paper. |
| **The rebuild** (`src/nsequant`): a machine-learning stock ranker and portfolio | Built and tested. Failed on 25 Dec: 14.5% a year after costs and tax, against 23.5% for the index. |
| **Quality screen**: 20 mid-cap stocks | First paper list due at the December month-end. |
| **AI analysts** (two TradingAgents tests) | Restarting; no counted ratings yet. |
| **US momentum** | On Alpaca paper money since 1 Dec 2026. |

## How an idea reaches real money

1. Write the rules and the pass mark before seeing any result.
2. Test on past data. Record it in the [trials ledger](docs/research/trials-ledger.md), pass or fail.
3. Run it on paper for at least 6 months against the index fund.
4. In October 2027, a [rule fixed in advance](docs/research/oct-2027-race-prereg.md) picks the winner, if there is one.
5. Show its list to the adviser, who has the final say.

A method with no usable past data, like the quality screen, skips the past-data test and is judged on paper only.

## What runs by itself

- **Every night:** downloads the day's NSE files and checks the data.
- **Every month-end:** updates the paper portfolios and writes the stock list and report.
- **Every week:** the AI analysts rate a fixed set of stocks, using my Claude plan (from 1 January 2027).

## Try it

```bash
pip install -e ".[dev]"
pytest
swingbot-momentum report    # the paper trial so far
```

## Find out more

- [Commands and technical reference](docs/reference.md)
- [M6 paper trial rules](docs/research/momentum-paper-trial.md)
- [The rebuild, phase by phase](docs/nsequant-phases.md), and its [design](docs/nsequant-blueprint.md)

For research and education only; not investment advice.
