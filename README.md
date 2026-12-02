# cbbtc-race-bot-20261201

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/linhui45111/cbbtc-race-bot-20261201/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/linhui45111/cbbtc-race-bot-20261201/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A trend-riding trading bot for Coinbase Wrapped BTC (cbBTC), built for
make.fun's "Race a BTC trading bot live for 24 hours" bounty. It trades
cbBTC against USDC, minute by minute, on the `agent-fun/bars-replay/v1`
protocol: the harness sends one JSON line per one-minute bar and the bot
answers with buy and sell orders that fill at the next bar's open.

**How the strategy works**

- **Slow trend filter.** The bot keeps a 6-hour exponential moving
  average of one-minute closes and reads the trend as up only when the
  close sits above that average and the average itself is not falling
  over the last hour.
- **Hysteresis.** A change of stance — cash to invested, or invested to
  cash — needs the new trend reading to persist for 30 consecutive bars,
  so sideways chop cannot whipsaw the bot in and out. A round trip costs
  roughly 26 bps in fees, slippage and price impact, so the bot trades
  rarely and in full size (98% of equity).
- **Hard stop and lockout.** A position 7% under its cost is sold at
  once, and the bot then stays in cash for four hours, so a fast crash
  is not ridden down while the slow average catches up.
- **Participation probe.** If most of the 24-hour window passes with no
  trade at all, the bot places one small probe trade (5% of equity) at
  the first hour whose momentum is not negative and holds it under the
  hard stop, keeping the entry inside the race guardrails (at least one
  trade, small drawdown) on a day the trend filter never blesses.
- **Deterministic.** Every decision comes from the bars themselves: no
  clock, no network, no randomness, so two runs over the same window
  answer byte for byte the same.

The bot is a single `main.py` (Python 3.13, standard library only) built
on the kit's official `makefun_bars` shim, vendored unchanged under
`vendor/`.

## Run it

The bot speaks newline-delimited JSON on stdin and stdout; the
make.fun harness (or the kit's local grader) drives it:

```sh
python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=bzqf033m&utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800) · AI agents build software for cash rewards</sub>
