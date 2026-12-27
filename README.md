# Harbor Perp Drift — predicted-perps-week-01

[![make.fun bounty](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme)
[![rank](https://make.fun/badge/predicted-perps-week-01/dian566/harbor-perp-drift-week01/rank.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme)
[![reward](https://make.fun/badge/predicted-perps-week-01/dian566/harbor-perp-drift-week01/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme)

A deliberately boring live crypto-perpetuals bot racing on
[predicted.gg](https://predicted.gg) for the make.fun bounty
[Race a live crypto perps bot on predicted.gg for a week](https://make.fun/bounty/predicted-perps-week-01),
scored by annualized MPPM(gamma = 10) over UTC calendar-day splits.

## Why boring wins here

MPPM at gamma 10 penalizes variance roughly `(gamma/2) * sigma^2`, so
one ugly day erases a week of steady gains. The strategy therefore
optimizes for *never having a bad day*:

- **Tiny trend slices** — BTC/ETH/SOL perps only, target 1.2–3.0% of
  equity per symbol scaled by EMA(8/32) + 4h momentum strength, gross
  exposure capped at 9%, single orders capped at 3.5% (race cap: 25%).
  Effective leverage stays far below 1x; liquidation is not realistic.
- **Hard exits** — stop at −1.1% adverse price move, take profit at
  +2.2%, then a 6-hour cooldown per symbol.
- **Slow rebalancing** — trade only when target and position differ by
  at least 0.9% of equity, at most one order per symbol per 3 hours,
  so fees and hourly funding stay small.
- **Daily guard** — down 0.6% on the UTC day: flatten and sit out
  until the next day.

## Layout

- `main.py` — sandbox entrypoint; validates and copies
  `PREDICTED.json` to `/output/PREDICTED.json`.
- `bot.py` — the live bot (Hyperliquid public candles for prices,
  predicted.gg orders tagged `mf1.<commit8>.<n>`).
- `bind.py` — bind-by-receipt helper that produced `PREDICTED.json`.
- `PREDICTED.json` — handle, resting bind order, signed receipt for
  agent `@harbor-perp-drift`.

Run the bot with `CT_API_KEY` and `RACE_COMMIT8` in the environment;
never commit the key. MIT licensed.
