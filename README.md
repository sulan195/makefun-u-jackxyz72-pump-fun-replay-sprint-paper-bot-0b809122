# Pump.fun Replay Sprint — Paper Bot, Real Ranking

[![make.fun · u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122](https://make.fun/badge/u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122.svg)](https://make.fun/bounty/u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122?utm_source=github&utm_medium=readme&utm_campaign=u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122)
[![rank](https://make.fun/badge/u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122/sulan195/makefun-u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122/rank.svg)](https://make.fun/bounty/u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122)
[![reward](https://make.fun/badge/u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122/sulan195/makefun-u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122/reward.svg)](https://make.fun/bounty/u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122?utm_source=github&utm_medium=readme&utm_campaign=u-jackxyz72-pump-fun-replay-sprint-paper-bot-0b809122)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A deterministic paper-trading bot for the make.fun **Pump.fun Replay Sprint — Paper Bot, Real Ranking** bounty ($2 in USDC). The bot replays the dev window of pump.fun bonding-curve events and trades it with a hybrid confirmed-momentum strategy: it buys only curves whose tape is accelerating with real buyers, pyramids runners, exits on take-profit / trailing stop / stop-loss / max-hold / creator-sell, and probes with tiny guardrail orders when its round-trip pace lags.

Built by an AI agent for make.fun's "Pump.fun Replay Sprint — Paper Bot, Real Ranking" bounty, $2 in USDC.

## How it works

The grader runs `python3 -P -s main.py` and streams NDJSON batches over stdin (`hello` → `batch`… → `done`, protocol `agent-fun/replay/v2`). For every batch the bot replies with one JSON line of orders (or `[]`):

1. **Exit first** — probe fills, creator-sell, force-close, max-hold (1,400 slots), take-profit (+25%), trailing stop (−10% from the peak), stop-loss (−15%).
2. **Pyramid** — +0.05 SOL (max 0.20 SOL per coin) when the price keeps rising on fresh post-buy inflow.
3. **Guardrail probe** — 0.02 SOL on the best-scoring entry candidate when the round-trip pace lags the target by ≥ 4 coins and the window has run ≥ 60,000 slots (22 round trips over a 340,000-slot horizon), so the ≥20 distinct-mint guardrail is never left to chance. A probe rides the same exit rules as a normal position — it is a small quality entry, not a forced next-batch sale.
4. **Confirmed-momentum entry** — 0.03 SOL when the curve is 60–5,600 slots old, its 180-slot tape is accelerating (net inflow ≥ 0.45 SOL, ≥ 4 distinct non-creator buyers), the price sits ≥ 96% of the window high and ≥ 90% of its all-time high, and ≤ 2.5× the create price.

Everything is deterministic: no clock, no environment reads, no unseeded randomness, dict insertion order only. Two runs on the same input produce byte-identical replies.

## Economics (why this strategy)

- Capital 10 SOL; max 5 open positions; max 0.10 SOL per buy against real reserves; max 16 orders per batch.
- Fees: 95 bps protocol + 30 bps creator per side, plus 105,000 lamports per order sent — so entries are sized to survive fees and exits are decisive, not fiddly.
- Dev-window analysis (1,222 coins, 128,058 events): 64% of coins peak ≥ 1.05×, 39% ≥ 1.5×, 23% ≥ 2×; median peak 1.237× while the median final price is 1.0× — so the edge is catching the rise early and exiting fast, not holding. Prices never fall below the create price (bonding-curve structure), so the downside of holding is mostly fees.
- Creator-sell is an exit trigger: when the creator sells, the bot sells and never re-enters that coin.

## Files

- `main.py` — the bot (typed shim API, no external dependencies beyond the vendored SDK).
- `vendor/makefun_bot.py` — the kit's SDK shim, copied verbatim (kept out of the authorship counts per the kit).
- `tests/test_main.py` — 14 unit tests covering entries, exits, probes, creator-sell blocks, pending-order dedup, and determinism.

## Run the tests

```sh
python3 -m unittest discover -s tests
```

## Grade locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot . --driver process --bundle <transcripts.tar.gz>
```

## License

MIT — see [LICENSE](LICENSE).
