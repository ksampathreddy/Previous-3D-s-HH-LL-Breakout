"""Backtest every '.c.0' continuous-contract symbol in the futures_1m table.

For each symbol it:
  1. Loads the full 1m history once (cached in backtest_strategy), builds the
     daily bar CSV the same way aggregate_zl_data.py does, then frees the cache.
  2. Runs the backtest (default: max_unlimited, lookback=3).
  3. Records point-based performance (multiplier-independent, comparable across
     products) and also the engine's USD metrics, and upserts the run manifest.

NOTE: the engine's USD figures assume $600/point (ZL). They are NOT correct for
other products; compare products using the *points* columns printed here.
"""
import os, json, glob, time
import urllib.parse
import requests
import pandas as pd

import backtest_strategy as bt
import calculate_financial_metrics as cfm

RESULTS_DIR = bt.RESULTS_DIR
BASE_DIR = bt.BASE_DIR
MANIFEST = os.path.join(RESULTS_DIR, 'runs.json')
QUESTDB_URL = "http://localhost:9000"

STRATEGIES = ['max_unlimited']   # add 'max_one' here to also run single-position
LOOKBACK = 3


def list_c0_symbols():
    q = "select distinct symbol from futures_1m order by symbol"
    r = requests.get(f"{QUESTDB_URL}/exec?query={urllib.parse.quote(q)}", timeout=60).json()
    return [row[0] for row in r['dataset'] if str(row[0]).endswith('.c.0')]


def build_daily_csv(symbol):
    """Aggregate the cached 1m slices into a daily-bar CSV (open=first, high=max,
    low=min, close=last, volume=sum per UTC day) — matches aggregate_zl_data.py."""
    by_day = bt._load_full_1m(symbol, QUESTDB_URL)
    if not by_day:
        return None
    rows = []
    for day, g in by_day.items():
        rows.append({
            'trading_day': day,
            'open': float(g['open'].iloc[0]),
            'high': float(g['high'].max()),
            'low': float(g['low'].min()),
            'close': float(g['close'].iloc[-1]),
            'volume': float(g['volume'].sum()),
        })
    daily = pd.DataFrame(rows).sort_values('trading_day').reset_index(drop=True)
    daily.to_csv(os.path.join(BASE_DIR, f"{symbol}_daily.csv"), index=False)
    return daily


def point_metrics(trades_path):
    """Multiplier-independent metrics straight from the trades file (points)."""
    df = pd.read_csv(trades_path)
    if df.empty:
        return {'trades': 0, 'win_rate': 0.0, 'pnl_pts': 0.0, 'pf': None, 'maxdd_pts': 0.0, 'avg_dur': 0.0}
    wins = df[df['profit'] > 0]
    gp = df[df['profit'] > 0]['profit'].sum()
    gl = abs(df[df['profit'] <= 0]['profit'].sum())
    cum = df['profit'].cumsum()
    maxdd = (cum.cummax() - cum).max()
    return {
        'trades': len(df),
        'win_rate': round(len(wins) / len(df) * 100, 2),
        'pnl_pts': round(df['profit'].sum(), 4),
        'pf': round(gp / gl, 2) if gl > 0 else None,
        'maxdd_pts': round(maxdd, 4),
        'avg_dur': round(df['duration_days'].mean(), 2),
    }


def load_manifest():
    if not os.path.exists(MANIFEST):
        return []
    try:
        return json.load(open(MANIFEST, encoding='utf-8'))
    except Exception:
        return []


def main():
    os.makedirs(RESULTS_DIR, exist_ok=True)
    symbols = list_c0_symbols()
    print(f"Found {len(symbols)} '.c.0' symbols. Strategies={STRATEGIES}, lookback={LOOKBACK}\n")

    manifest = load_manifest()
    summary = []
    t_all = time.time()

    for n, sym in enumerate(symbols, 1):
        t0 = time.time()
        print(f"[{n}/{len(symbols)}] {sym} ...", flush=True)
        try:
            daily = build_daily_csv(sym)
        except Exception as e:
            print(f"    fetch/aggregate failed: {e}")
            bt._FULL_1M_CACHE.pop(sym, None)
            continue
        if daily is None or len(daily) <= LOOKBACK:
            print("    no usable data, skipped.")
            bt._FULL_1M_CACHE.pop(sym, None)
            continue

        for strat in STRATEGIES:
            res = bt.run_and_save(sym, breakout_type=strat, lookback=LOOKBACK)
            trades_path = os.path.join(RESULTS_DIR, res['trades_file'])
            pm = point_metrics(trades_path)
            usd = cfm.calculate_financial_performance(
                trades_path, sym, 'Max Breakout Unlimited',
                res['start_date'], res['end_date']) or {}
            record = {**res, 'strategy': strat, 'requested_start': None,
                      'requested_end': None, 'created': 'all_c0', 'metrics': usd}
            # upsert by (symbol, run_id)
            manifest = [r for r in manifest
                        if not (r.get('symbol') == sym and r.get('run_id') == res['run_id'])]
            manifest.insert(0, record)
            summary.append({'symbol': sym, 'strategy': strat,
                            'days': len(daily), 'start': res['start_date'],
                            'end': res['end_date'], **pm})
            print(f"    {strat}: {pm['trades']} trades | {pm['pnl_pts']:+} pts | "
                  f"win {pm['win_rate']}% | PF {pm['pf']} | {time.time()-t0:.1f}s")

        bt._FULL_1M_CACHE.pop(sym, None)   # free memory; one symbol at a time

    json.dump(manifest, open(MANIFEST, 'w', encoding='utf-8'), indent=2)

    sdf = pd.DataFrame(summary).sort_values('pnl_pts', ascending=False).reset_index(drop=True)
    out = os.path.join(RESULTS_DIR, 'all_c0_summary.csv')
    sdf.to_csv(out, index=False)

    print(f"\n=== ALL .c.0 BACKTESTS — points-based (comparable across products) ===")
    print(sdf.to_string(index=False))
    print(f"\nSaved summary -> {out}")
    print(f"Manifest updated -> {MANIFEST}  ({len(manifest)} total runs)")
    print(f"Total wall-clock: {time.time()-t_all:.1f}s")


if __name__ == '__main__':
    main()
