[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/yjh422309/btc-keeper-entry/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/yjh422309/btc-keeper-entry/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Keeper — a BTC Ledger (btc-ledger/v1) entry

A capital-preservation trading bot for make.fun's "BTC Ledger: Trade 14 Assets, Keep the
Most BTC" (in the event, three assets trade: ETH, SOL and RAY against BTC on 15-minute
candles; score = final BTC × (1 − worst drawdown); 0.3% fee per trade; every trade is
20–100% of total holdings).

- `main.py` — the bot (Python 3.13, stdlib only, exact integer arithmetic, deterministic).
- `STRATEGY.md` — how it decides, with local replay numbers.
- `LICENSE` — MIT.
- `.makefun/owner.json` — the entrant wallet claim file.

Local grade on the kit's practice window: score 0.999205 BTC (final 1.009945 BTC, worst
drawdown 1.063%, 6 trades), vs the kit baselines hold = 1.000000 (0 trades, ineligible)
and momentum = 0.620892 (440 trades).

To grade with the official kit (needs Docker):
`node cli/makefun.mjs grade-local --kit <kit dir> --bot <this repo> --driver docker`
