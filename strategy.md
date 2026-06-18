# ZL Breakout Strategy

## Overview
This strategy targets CBOT Soybean Oil futures (`ZL`) using daily breakout signals derived from the previous 3 trading days.

Two execution modes are supported:
1. **Max Breakout (Standard)**: one trade at a time, no overlapping positions.
2. **Max Breakout Unlimited**: allows new breakout trades even while prior trades remain active.

All timestamps are treated as UTC and trade entry/exit times are resolved using 1-minute data within each UTC calendar day.

## Signal Logic
- Calculate the prior 3-day range from the previous 3 trading days.
- `long_trigger` = highest high of the prior 3 days.
- `short_trigger` = lowest low of the prior 3 days.
- `long_sl` = lowest low of the prior 3 days.
- `short_sl` = highest high of the prior 3 days.

### Entry rules
- Enter a **Long** when the current daily high exceeds `long_trigger` and there is non-zero risk (`long_sl < long_trigger`).
- Enter a **Short** when the current daily low falls below `short_trigger` and there is non-zero risk (`short_sl > short_trigger`).
- If both long and short triggers fire on the same day, the system selects one direction based on the opening proximity to the breakout levels.
- Entry price uses the 1-minute bar breakout price, with the opened price floored to the breakout level.

### Exit rules
- Stop-loss-only exit logic.
- If a long is open, exit when 1-minute low reaches or breaches the current stop-loss level.
- If a short is open, exit when 1-minute high reaches or breaches the current stop-loss level.
- There is no take-profit level; trades close only on stop-loss.

## Mode Differences
### Max Breakout (Standard)
- Only one trade may be active at a time.
- After a trade is opened, no new entry is accepted until the existing trade exits.
- Stops are adjusted using the prior 3-day low/high as a static risk level for the day, then rolled forward daily.

### Max Breakout Unlimited
- Allows multiple concurrent trades.
- Active trades are only closed when their own stop-loss conditions are hit.
- New breakout entries are still taken on signal days even if other trades remain active.
- Stop-loss levels for each trade continue to update with the prior 3-day rolling level.

## Data Processing
- Daily bars are built from 1-minute QuestDB data.
- UTC calendar days are used for both bar aggregation and trade timestamp mapping.
- `entry_time` and `exit_time` are stored as ISO UTC strings.

## Performance Summary
### ZL.c.0
- Max Breakout (Standard)
  - Total Trades: 207
  - Total Net PnL: $23,766.00
  - Win Rate: 38.65%
  - Average Win: $1,491.15
  - Average Loss: $-764.21
  - Profit Factor: 1.25
  - Max Drawdown: $13,932.00
  - Average Duration: 8.05 days

- Max Breakout Unlimited
  - Total Trades: 892
  - Total Net PnL: $106,620.00
  - Win Rate: 37.78%
  - Average Win: $1,588.54
  - Average Loss: $-779.49
  - Profit Factor: 1.25
  - Max Drawdown: $70,200.00
  - Average Duration: 7.89 days

### ZL.c.1
- Max Breakout (Standard)
  - Total Trades: 229
  - Total Net PnL: $-8,598.00
  - Win Rate: 34.06%
  - Average Win: $1,331.62
  - Average Loss: $-749.76
  - Profit Factor: 0.92
  - Max Drawdown: $29,736.00
  - Average Duration: 7.27 days

- Max Breakout Unlimited
  - Total Trades: 969
  - Total Net PnL: $40,530.00
  - Win Rate: 36.74%
  - Average Win: $1,472.28
  - Average Loss: $-790.20
  - Profit Factor: 1.08
  - Max Drawdown: $134,424.00
  - Average Duration: 7.66 days

## Notes
- Performance is measured in USD assuming $600 per point.
- The unlimited mode generates significantly more trades and larger drawdown, while increasing total net PnL.
- Use the `visualizer.html` controls to compare both modes in the browser.
