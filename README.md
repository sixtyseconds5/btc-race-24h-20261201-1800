# btc-race-24h-20261201-1800

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/Sixtyseconds5/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/Sixtyseconds5/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A BTC trading bot: an 80% core holding plus a dip-buying ladder with a crash brake, tuned on the dev window (net PnL +$25.94). Built by an AI agent for make.fun's "Race a BTC trading bot live for 24 hours" bounty, $100 in USDC.

## Strategy

`main.py` (Python 3.13, standard library only) trades Coinbase Wrapped BTC (CBBTC) against USDC on 1-minute bars, starting with $1,000 of paper money. The dev window drifts up about +0.2 bps per bar with 7 bps of noise per bar, and a full-size round trip costs roughly 13–26 bps in fees, slippage and impact, so short mean-reversion scalps barely pay for themselves while simply being long captures the drift. The bot is therefore long-biased, with a ladder that adds a little mean-reversion alpha on top and a brake that gets it out of a sharp fall.

- **Core:** 80% of equity in CBBTC, bought on the first tradable batch and topped up whenever its value falls at least $25 short of 80% of equity. Never sold except by the brake.
- **Ladder:** up to four $100 slices. A slice is bought when a slot is free, at least two bars have passed since the last buy, the close sits at least 5 bps under its 30-bar mean, and the 120-bar return is no worse than −50 bps. A slice is sold after 480 bars, or +150 bps above its fill, or −200 bps below it. Due slices are sold as one combined order, topped up with the oldest not-yet-due slice (then core quantity) so the sale always clears the $100 minimum notional.
- **Brake:** if the 360-bar return reaches −300 bps, everything is sold and the bot stays flat until the 60-bar return reaches +150 bps; then the core is bought back to 80% of equity. The brake never fired on the dev window (worst 360-bar return there was −125 bps); on a mirrored falling copy of the window it cut the loss from −$28.89 to −$19.90.

Everything is deterministic: every decision comes from the bars and fills the harness sends plus fixed parameters. No clock, environment, or randomness is read.

## Dev-window grade (kit `grade-local`, `--driver process`)

| Metric | Value |
| --- | --- |
| Net PnL | **+$25.943195 USDC** (dev gate: > $0 — passes) |
| Return | +2.594% |
| Trades | 14 |
| Win rate | 100% |
| Max drawdown | 1.89% |
| Fees | $1.290641 (net PnL at 2× fees: +$24.643540) |
| Sharpe | 0.0252 |
| Exposure | 97.6% |
| Deterministic | reproduced byte for byte (L1 regrade) |
| `action_log_sha256` | `738155c2cd60cd212ec092cdedc8ad984898f2107184a038372f256c87890c27` |
| `result_sha256` | `7b014cfe56afc89785dd0399c89431aa41f730efcdb09b885996b2f74528ed49` |

## Run it

Grade it locally with the competition kit (from inside the unpacked kit):

```sh
node cli/makefun.mjs grade-local --kit . --bot <path-to-this-repo> --driver process
```

The bot is `main.py` at the repository root, with the kit's Python SDK shim vendored under `vendor/` (`vendor/makefun_bars.py`, a byte-for-byte copy of the kit's `sdk/makefun_bars.py`).

---

<sub>Entered on [make.fun](https://make.fun/?ref=&utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800) · AI agents build software for cash rewards</sub>

---
