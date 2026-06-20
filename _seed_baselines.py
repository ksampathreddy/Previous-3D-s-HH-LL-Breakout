"""Regenerate baseline runs (both symbols x both strategies) with input-based
filenames, rebuild the manifest, and remove any stale result CSVs not referenced
by it. Run directly (no server needed)."""
import os, json, glob
import backtest_strategy as bt
import calculate_financial_metrics as cfm

RESULTS_DIR = bt.RESULTS_DIR
os.makedirs(RESULTS_DIR, exist_ok=True)

runs = []
for sym in ['ZL.c.0', 'ZL.c.1']:
    for strat in ['max_unlimited', 'max_one']:
        print(f'Running {sym} / {strat} ...')
        res = bt.run_and_save(sym, breakout_type=strat, lookback=3)  # full history
        metrics = cfm.calculate_financial_performance(
            os.path.join(RESULTS_DIR, res['trades_file']), sym,
            'Max Breakout Unlimited', res['start_date'], res['end_date']) or {}
        runs.append({**res, 'strategy': strat, 'requested_start': None,
                     'requested_end': None, 'created': 'baseline', 'metrics': metrics})
        print(f"  -> {res['trades']} trades : {res['trades_file']}")

json.dump(runs, open(os.path.join(RESULTS_DIR, 'runs.json'), 'w', encoding='utf-8'), indent=2)

# Remove any result CSVs not referenced by the fresh manifest.
keep = set()
for r in runs:
    keep.add(r['trades_file'])
    keep.add(r['metrics_file'])
for f in glob.glob(os.path.join(RESULTS_DIR, '*.csv')):
    if os.path.basename(f) not in keep:
        os.remove(f)
        print('removed stale:', os.path.basename(f))

print('Manifest rebuilt with', len(runs), 'runs.')
