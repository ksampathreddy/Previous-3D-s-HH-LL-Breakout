"""
Roll-aware full sweep: run every product through the contract-roll backtest for
each requested config and register the results in the manifest so the visualizer
shows them.

Run matrix (per product):
  entries  ∈ { Unlimited (max_unlimited), 1 (max_n, cap=1) }
  vwap     ∈ { high, close }
=> 4 runs/product × 30 products = 120 backtests.

Usage:  python run_roll_sweep.py
Progress is printed per run; safe to re-run (manifest dedups by run_id+symbol).
"""
import os
import sys
import time
from datetime import datetime

import questdb_api
import backtest_strategy
import calculate_financial_metrics
import contract_roll
import visualize  # reuse its manifest paths + _append_run

LOOKBACK = 3
BLACKOUT_DAYS = 3
# Force-close every open position this many business days before each contract's
# official close (FND for physically-delivered products, else LTD) so we never
# carry into the delivery window. Matches the visualizer's "Exit before close".
EXIT_DAYS_BEFORE = 1
CONFIGS = [
    ('max_unlimited', None),
    ('max_n', 1),
]
VWAP_MODES = ['high', 'close']


def main():
    roots = [s.replace('.c.0', '') for s in questdb_api.get_c0_symbols()]
    total = len(roots) * len(CONFIGS) * len(VWAP_MODES)
    print(f"Roll sweep: {len(roots)} products × {len(CONFIGS)} entries × "
          f"{len(VWAP_MODES)} vwap = {total} runs", flush=True)

    done = 0
    t_start = time.time()
    for root in roots:
        symbol = f'{root}.c.0'
        for breakout_type, max_pos in CONFIGS:
            for vwap in VWAP_MODES:
                done += 1
                label = (f"[{done}/{total}] {symbol} {breakout_type}"
                         f"{'' if max_pos is None else f'(n={max_pos})'} vwap={vwap}")
                try:
                    res = backtest_strategy.run_and_save(
                        symbol, breakout_type=breakout_type, lookback=LOOKBACK,
                        max_positions=max_pos, vwap_breach=vwap,
                        roll=True, blackout_days=BLACKOUT_DAYS,
                        exit_days_before=EXIT_DAYS_BEFORE)
                    metrics = calculate_financial_metrics.calculate_financial_performance(
                        os.path.join(visualize.RESULTS_DIR, res['trades_file']), symbol,
                        breakout_type, res['start_date'], res['end_date']) or {}
                    visualize._append_run({
                        **res, 'strategy': breakout_type,
                        'requested_start': None, 'requested_end': None,
                        'created': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        'metrics': metrics,
                    })
                    print(f"{label} -> {res['trades']} trades, {res['duration_sec']}s", flush=True)
                except Exception as e:
                    print(f"{label} -> ERROR: {e}", flush=True)
        # Free per-product 1m caches so memory stays bounded across 30 products.
        backtest_strategy._FULL_1M_CACHE.pop(symbol, None)
        contract_roll.clear_cache()

    print(f"DONE: {done}/{total} runs in {round(time.time()-t_start)}s", flush=True)


if __name__ == '__main__':
    main()
