# ZL Breakout Strategy

## Overview
This strategy targets CBOT Soybean Oil futures (`ZL`) using daily breakout signals derived from the previous 3 trading days.

Execution mode:
- **Max Breakout Unlimited**: allows new breakout trades even while prior trades remain active.

All timestamps are treated as UTC and trade entry/exit times are resolved using 1-minute data within each UTC calendar day.

## Signal Logic
- Calculate the prior 3-day range from the previous 3 trading days.
- `long_trigger` = highest high of the prior 3 days.
- `short_trigger` = lowest low of the prior 3 days.
- `long_sl` = lowest low of the prior 3 days.
- `short_sl` = highest high of the prior 3 days.

### Entry rules (two-step)
1. **Signal** — generated when the live price breaches the breakout trigger on the signal day:
   - Long signal when a 1-minute bar's high rises above `long_trigger` (with non-zero risk, `long_sl < long_trigger`).
   - Short signal when a 1-minute bar's low falls below `short_trigger` (with non-zero risk, `short_sl > short_trigger`).
   - A signal, once generated, stays active for the rest of the trading day.
2. **Entry** — taken only *after* the signal, when the live price breaches the 1-minute VWAP:
   - Enter a **Long** when a 1-minute bar's high rises above VWAP (`high > vwap`).
   - Enter a **Short** when a 1-minute bar's low falls below VWAP (`low < vwap`).
   - Entry fills at the VWAP breach level.
   - If a bar straddles VWAP with both signals active, the side with the larger breach beyond VWAP is taken.

### Exit rules
- Stop-loss-only exit logic.
- If a long is open, exit when 1-minute low reaches or breaches the current stop-loss level.
- If a short is open, exit when 1-minute high reaches or breaches the current stop-loss level.
- There is no take-profit level; trades close only on stop-loss.

## Max Breakout Unlimited Mode
- Allows multiple concurrent trades.
- Active trades are only closed when their own stop-loss conditions are hit.
- New breakout entries are still taken on signal days even if other trades remain active.
- Stop-loss levels for each trade continue to update with the prior 3-day rolling level.

## Data Processing
- Daily bars are built from 1-minute QuestDB data.
- 1-minute VWAP is anchored per UTC calendar day: `typical_price = (high + low + close) / 3`, then cumulative `sum(typical_price * volume) / sum(volume)` within the day.
- UTC calendar days are used for both bar aggregation and trade timestamp mapping.
- `entry_time` and `exit_time` are stored as ISO UTC strings.

## Performance Summary
### ZL.c.0
- Max Breakout Unlimited
  - Total Trades: 862
  - Total Net PnL: $288,909.51
  - Win Rate: 43.62%
  - Average Win: $1,602.60
  - Average Loss: $-645.41
  - Profit Factor: 1.92
  - Max Drawdown: $24,280.08
  - Average Duration: 7.93 days

### ZL.c.1
- Max Breakout Unlimited
  - Total Trades: 969
  - Total Net PnL: $225,794.51
  - Win Rate: 40.25%
  - Average Win: $1,517.29
  - Average Loss: $-632.04
  - Profit Factor: 1.62
  - Max Drawdown: $53,852.99
  - Average Duration: 7.66 days

## Notes
- Performance is measured in USD assuming $600 per point.
