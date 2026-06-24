import pandas as pd
import numpy as np
import urllib.parse
import requests
import time
import os
from datetime import datetime

import asset_config
import qdb_config

# Default QuestDB endpoint, resolved from the QUESTDB_URL env var (default
# http://localhost:9000) so backtests run against hosted QuestDB on a PaaS host.
_DEFAULT_QUESTDB_URL = qdb_config.QUESTDB_URL

# Per-symbol cache of the full 1-minute history, pre-grouped by UTC calendar
# day. The backtest resolves entries/exits day-by-day; without this it would
# issue one QuestDB query per trading day (~2.3s each, thousands of times). We
# instead fetch the whole series once (~13s) and slice per day from memory.
_FULL_1M_CACHE = {}


def _load_full_1m(symbol, questdb_url=None):
    """Fetch a symbol's entire 1m history once, grouped by UTC calendar day.

    Returns a dict {date -> per-day DataFrame sorted by ts}. Cached per symbol.
    """
    if symbol in _FULL_1M_CACHE:
        return _FULL_1M_CACHE[symbol]

    query = f"select ts, open, high, low, close, volume from futures_1m where symbol = '{symbol}'"
    try:
        # Auth-aware fetch (works against secured / QuestDB Cloud nodes). The
        # questdb_url arg is accepted for back-compat but qdb_config is the
        # source of truth for URL + credentials.
        df = qdb_config.exp_csv(query)
    except Exception as e:
        print(f"Error fetching 1m data for {symbol}: {e}")
        _FULL_1M_CACHE[symbol] = {}
        return {}

    if df.empty:
        _FULL_1M_CACHE[symbol] = {}
        return {}

    df['ts'] = pd.to_datetime(df['ts'])
    if df['ts'].dt.tz is None:
        df['ts'] = df['ts'].dt.tz_localize('UTC')
    df = df.sort_values('ts')
    # Map trading day as the UTC date of the timestamp, then bucket by it.
    df['trading_day_mapped'] = df['ts'].dt.date
    # Pre-compute intraday VWAP once per UTC day (anchored: cumulative
    # typical*volume / cumulative volume, in ts order) so the per-trade resolvers
    # read it straight from the slice instead of recomputing on every call.
    tp = (df['high'] + df['low'] + df['close']) / 3.0
    pv = tp * df['volume']
    df['vwap'] = (pv.groupby(df['trading_day_mapped']).cumsum()
                  / df['volume'].groupby(df['trading_day_mapped']).cumsum())
    by_day = {day: g for day, g in df.groupby('trading_day_mapped')}
    _FULL_1M_CACHE[symbol] = by_day
    return by_day


def fetch_1m_data_for_trading_day(symbol, trading_day, questdb_url=None):
    # Use UTC calendar days. Serve the requested day's 1m bars from the cached
    # full-history slice (identical to the prior per-day QuestDB query, but
    # without the per-call network round-trip).
    t_day = pd.to_datetime(str(trading_day))
    by_day = _load_full_1m(symbol, questdb_url)
    df_day = by_day.get(t_day.date())
    if df_day is None or df_day.empty:
        return pd.DataFrame()
    # Already globally ts-sorted before grouping, so the slice is in order.
    return df_day

def compute_vwap(df_1m):
    if df_1m is None or df_1m.empty:
        return df_1m
    if 'vwap' in df_1m.columns:   # already precomputed in the cached slice
        return df_1m
    df = df_1m.copy()
    df['typical_price'] = (df['high'] + df['low'] + df['close']) / 3.0
    df['price_volume'] = df['typical_price'] * df['volume']
    df['cum_price_volume'] = df['price_volume'].cumsum()
    df['cum_volume'] = df['volume'].cumsum()
    df['vwap'] = df['cum_price_volume'] / df['cum_volume']
    return df


def resolve_same_day_trade(symbol, trading_day, long_trigger=None, short_trigger=None, long_sl=None, short_sl=None, df_1m=None, not_before=None):
    if df_1m is None or df_1m.empty:
        df_1m = fetch_1m_data_for_trading_day(symbol, trading_day)
        
    if df_1m.empty:
        return None
        
    df_1m = compute_vwap(df_1m)
    position = None
    entry_price = None
    entry_level = None
    entry_time = None
    exit_price = None
    exit_time = None
    exit_reason = None

    # Two-step entry:
    #   Step 1 - Signal: the live price breaches the daily breakout trigger level.
    #   Step 2 - Entry : AFTER the signal is generated, the current live price breaches
    #            the 1-minute VWAP (long -> price crosses above VWAP, short -> below).
    # A signal, once generated, stays active for the rest of the trading day.
    long_signal = False
    short_signal = False

    # Iterate over NumPy arrays rather than DataFrame.iterrows(): iterrows builds
    # a fresh pandas Series per bar and dominated runtime. Timestamps stay as
    # pandas Timestamps so .isoformat()/comparisons behave exactly as before.
    opens = df_1m['open'].to_numpy()
    highs = df_1m['high'].to_numpy()
    lows = df_1m['low'].to_numpy()
    vwaps = df_1m['vwap'].to_numpy()
    ts_list = df_1m['ts'].tolist()

    for i in range(len(ts_list)):
        m_open = opens[i]
        m_high = highs[i]
        m_low = lows[i]
        m_vwap = vwaps[i]
        m_ts = ts_list[i]

        # Single-position mode: ignore bars before the prior position closed, so a
        # same-day re-entry cannot start before the previous trade's exit.
        if not_before is not None and position is None and m_ts < not_before:
            continue

        if position is None:
            # Step 1: signal generation - live price breaches the breakout trigger.
            if long_trigger is not None and m_high > long_trigger:
                long_signal = True
            if short_trigger is not None and m_low < short_trigger:
                short_signal = True

            # Step 2: entry taken only after the signal, when the live price breaches
            # the 1-minute VWAP (long -> high crosses above VWAP, short -> low crosses
            # below VWAP). Entry fills at the VWAP breach level, unless the bar gaps
            # through VWAP (opens beyond it), in which case it fills pessimistically
            # at the bar open.
            long_broken = long_signal and m_high > m_vwap
            short_broken = short_signal and m_low < m_vwap

            if long_broken and short_broken:
                # A bar can straddle VWAP; take the side with the larger breach.
                if (m_high - m_vwap) >= (m_vwap - m_low):
                    position = 'Long'
                else:
                    position = 'Short'
                entry_time = m_ts
            elif long_broken:
                position = 'Long'
                entry_time = m_ts
            elif short_broken:
                position = 'Short'
                entry_time = m_ts

            if position == 'Long':
                # Gap-up (bar opens above VWAP): the VWAP level is unreachable,
                # so take a pessimistic fill at the bar open.
                entry_level = m_vwap
                entry_price = m_open if m_open > m_vwap else m_vwap
            elif position == 'Short':
                # Gap-down (bar opens below VWAP): pessimistic fill at the bar open.
                entry_level = m_vwap
                entry_price = m_open if m_open < m_vwap else m_vwap
                
            # If we just entered, check if the same minute bar hits SL
            if position == 'Long':
                sl_hit = m_low <= long_sl
                if sl_hit:
                    # Normal: fill at the SL level. Gap-down (bar opens below the
                    # stop): the stop price is unreachable, so take a pessimistic
                    # fill at the bar open.
                    exit_price = m_open if m_open < long_sl else long_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
            elif position == 'Short':
                sl_hit = m_high >= short_sl
                if sl_hit:
                    # Normal: fill at the SL level. Gap-up (bar opens above the
                    # stop): the stop price is unreachable, so take a pessimistic
                    # fill at the bar open.
                    exit_price = m_open if m_open > short_sl else short_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
        else:
            # We are already in a position, checking for exit
            if position == 'Long':
                # Ongoing position: exit only when stop-loss is hit (no TP)
                sl_hit = m_low <= long_sl
                if sl_hit:
                    # Normal: fill at the SL level. Gap-down (bar opens below the
                    # stop): pessimistic fill at the bar open.
                    exit_price = m_open if m_open < long_sl else long_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
            elif position == 'Short':
                # Ongoing position: exit only when stop-loss is hit (no TP)
                sl_hit = m_high >= short_sl
                if sl_hit:
                    # Normal: fill at the SL level. Gap-up (bar opens above the
                    # stop): pessimistic fill at the bar open.
                    exit_price = m_open if m_open > short_sl else short_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
                    
    if position is not None:
        # Return UTC ISO strings for times
        return {
            'position': position,
            'entry_price': entry_price,
            # The intended VWAP entry level (distinct from the realized fill, which
            # can gap past it). Lets the visualizer flag pessimistic entry fills.
            'entry_level': entry_level,
            'entry_time': entry_time.isoformat() if entry_time is not None else None,
            'exit_price': exit_price,
            'exit_time': exit_time.isoformat() if exit_time is not None else None,
            'exit_reason': exit_reason,
            # The actual SL trigger level (distinct from the realized fill price)
            'sl_price': long_sl if position == 'Long' else short_sl
        }
    return None

def resolve_exit_day(position, entry_price, sl, date, symbol):
    df_1m = fetch_1m_data_for_trading_day(symbol, date)
    if df_1m.empty:
        return sl, None, 'SL'

    # NumPy iteration (see resolve_same_day_trade) — avoids iterrows() overhead.
    opens = df_1m['open'].to_numpy()
    highs = df_1m['high'].to_numpy()
    lows = df_1m['low'].to_numpy()
    ts_list = df_1m['ts'].tolist()

    for i in range(len(ts_list)):
        m_open = opens[i]
        m_high = highs[i]
        m_low = lows[i]
        m_ts = ts_list[i]

        if position == 'Long':
            sl_hit = m_low <= sl
            if sl_hit:
                # Normal: fill at the SL level. Gap-down (bar opens below the
                # stop, e.g. an overnight gap): pessimistic fill at the bar open.
                fill = m_open if m_open < sl else sl
                return fill, m_ts.isoformat(), 'SL'
        elif position == 'Short':
            sl_hit = m_high >= sl
            if sl_hit:
                # Normal: fill at the SL level. Gap-up (bar opens above the
                # stop, e.g. an overnight gap): pessimistic fill at the bar open.
                fill = m_open if m_open > sl else sl
                return fill, m_ts.isoformat(), 'SL'
                
    return sl, None, 'SL'

def run_backtest(df_daily, symbol, breakout_type='max_unlimited', lookback=3, max_positions=None):
    """Dispatch by strategy variant.

    - 'max_unlimited': allow unlimited concurrent positions (pyramiding).
    - 'max_one'      : at most one position open at a time; no new entry is
                       taken while a position is still open.
    - 'max_n'        : at most `max_positions` concurrent positions; a new entry
                       is taken on a signal day only while fewer than N are open.
    """
    if breakout_type == 'max_unlimited':
        return run_backtest_positions(df_daily, symbol, lookback=lookback, max_positions=None)
    elif breakout_type == 'max_one':
        return run_backtest_positions(df_daily, symbol, lookback=lookback, max_positions=1)
    elif breakout_type == 'max_n':
        n = int(max_positions) if max_positions else 0
        if n < 1:
            raise ValueError("max_n requires max_positions >= 1")
        return run_backtest_positions(df_daily, symbol, lookback=lookback, max_positions=n)
    else:
        raise ValueError(f"Unsupported breakout_type: {breakout_type}")


def run_backtest_positions(df_daily, symbol, lookback=3, max_positions=None):
    # max_positions: None = unlimited concurrent positions; N = cap at N (1 = single).
    single_position = (max_positions == 1)
    # Per-symbol dollar-per-point for the trades' USD pnl column.
    mult = asset_config.point_value_for_dataset_symbol(symbol)
    trades = []
    active_trades = []

    for i in range(lookback, len(df_daily)):
        row = df_daily.iloc[i]
        date = row['trading_day']
        d_open = row['open']
        d_high = row['high']
        d_low = row['low']
        d_close = row['close']

        prev_rows = df_daily.iloc[i-lookback:i]
        
        long_trigger = prev_rows['high'].max()
        short_trigger = prev_rows['low'].min()
        long_sl = prev_rows['low'].min()
        short_sl = prev_rows['high'].max()

        # Close any active trades that hit their stop loss today
        const_pending = []
        closed_today_at = None   # latest intraday exit time among trades closed today
        for active in active_trades:
            pos = active['position']
            entry_price = active['entry_price']
            sl = active['sl']

            if pos == 'Long':
                rolling_sl = prev_rows['low'].min()
                sl = max(sl, rolling_sl)
                active['sl'] = sl
                if d_low <= sl:
                    exit_p, exit_t, reason = resolve_exit_day(pos, entry_price, sl, date, symbol)
                    if exit_t is not None:
                        et = pd.to_datetime(exit_t)
                        closed_today_at = et if closed_today_at is None else max(closed_today_at, et)
                    entry_dt = pd.to_datetime(active['entry_time'])
                    exit_dt = pd.to_datetime(exit_t) if exit_t is not None else pd.to_datetime(date)
                    trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': active['entry_time'],
                        'entry_price': entry_price,
                        'entry_level': active.get('entry_level'),
                        'exit_time': exit_t if exit_t is not None else None,
                        'exit_price': exit_p,
                        'exit_reason': reason,
                        'sl_price': sl,
                        'profit': exit_p - entry_price,
                        'pnl': (exit_p - entry_price) * mult,
                        'duration_days': (exit_dt.date() - entry_dt.date()).days
                    })
                else:
                    const_pending.append(active)
            else:
                rolling_sl = prev_rows['high'].max()
                sl = min(sl, rolling_sl)
                active['sl'] = sl
                if d_high >= sl:
                    exit_p, exit_t, reason = resolve_exit_day(pos, entry_price, sl, date, symbol)
                    if exit_t is not None:
                        et = pd.to_datetime(exit_t)
                        closed_today_at = et if closed_today_at is None else max(closed_today_at, et)
                    entry_dt = pd.to_datetime(active['entry_time'])
                    exit_dt = pd.to_datetime(exit_t) if exit_t is not None else pd.to_datetime(date)
                    trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': active['entry_time'],
                        'entry_price': entry_price,
                        'entry_level': active.get('entry_level'),
                        'exit_time': exit_t if exit_t is not None else None,
                        'exit_price': exit_p,
                        'exit_reason': reason,
                        'sl_price': sl,
                        'profit': entry_price - exit_p,
                        'pnl': (entry_price - exit_p) * mult,
                        'duration_days': (exit_dt.date() - entry_dt.date()).days
                    })
                else:
                    const_pending.append(active)

        active_trades = const_pending

        # Position cap: take no new entry once the number of concurrent open
        # positions reaches the limit (max_positions=None means unlimited).
        if max_positions is not None and len(active_trades) >= max_positions:
            continue

        # In single-position mode, a same-day re-entry may only start after the
        # prior position's exit time (prevents overlapping/concurrent trades).
        entry_not_before = closed_today_at if single_position else None

        # Otherwise allow a new entry on the signal day.
        long_triggered = d_high > long_trigger and long_sl < long_trigger
        short_triggered = d_low < short_trigger and short_sl > short_trigger

        if long_triggered and short_triggered:
            res = resolve_same_day_trade(
                symbol=symbol,
                trading_day=date,
                long_trigger=long_trigger,
                short_trigger=short_trigger,
                long_sl=long_sl,
                short_sl=short_sl,
                not_before=entry_not_before
            )
            if res is not None:
                if res['exit_price'] is not None:
                    profit = (res['exit_price'] - res['entry_price']) if res['position'] == 'Long' else (res['entry_price'] - res['exit_price'])
                    trades.append({
                        'symbol': symbol,
                        'position': res['position'],
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'entry_level': res['entry_level'],
                        'exit_time': res['exit_time'],
                        'exit_price': res['exit_price'],
                        'exit_reason': res['exit_reason'],
                        'sl_price': res['sl_price'],
                        'profit': profit,
                        'pnl': profit * mult,
                        'duration_days': 0
                    })
                else:
                    active_trades.append({
                        'symbol': symbol,
                        'position': res['position'],
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'entry_level': res['entry_level'],
                        'sl': long_sl if res['position'] == 'Long' else short_sl,
                    })
        elif long_triggered:
            res = resolve_same_day_trade(
                symbol=symbol,
                trading_day=date,
                long_trigger=long_trigger,
                short_trigger=None,
                long_sl=long_sl,
                short_sl=None,
                not_before=entry_not_before
            )
            if res is not None:
                if res['exit_price'] is not None:
                    profit = res['exit_price'] - res['entry_price']
                    trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'entry_level': res['entry_level'],
                        'exit_time': res['exit_time'],
                        'exit_price': res['exit_price'],
                        'exit_reason': res['exit_reason'],
                        'sl_price': res['sl_price'],
                        'profit': profit,
                        'pnl': profit * mult,
                        'duration_days': 0
                    })
                else:
                    active_trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'entry_level': res['entry_level'],
                        'sl': long_sl,
                    })
        elif short_triggered:
            res = resolve_same_day_trade(
                symbol=symbol,
                trading_day=date,
                long_trigger=long_trigger,
                short_trigger=short_trigger,
                long_sl=None,
                short_sl=short_sl,
                not_before=entry_not_before
            )
            if res is not None:
                if res['exit_price'] is not None:
                    profit = res['entry_price'] - res['exit_price']
                    trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'entry_level': res['entry_level'],
                        'exit_time': res['exit_time'],
                        'exit_price': res['exit_price'],
                        'exit_reason': res['exit_reason'],
                        'sl_price': res['sl_price'],
                        'profit': profit,
                        'pnl': profit * mult,
                        'duration_days': 0
                    })
                else:
                    active_trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'entry_level': res['entry_level'],
                        'sl': short_sl,
                    })
    return pd.DataFrame(trades)

def calculate_metrics(df_trades, start_date, end_date):
    if df_trades is None or df_trades.empty:
        return pd.DataFrame([{
            'Metric': 'No trades executed',
            'Value': 0
        }])
        
    total_trades = len(df_trades)
    win_trades = len(df_trades[df_trades['profit'] > 0])
    loss_trades = len(df_trades[df_trades['profit'] <= 0])
    
    win_rate = (win_trades / total_trades) * 100 if total_trades > 0 else 0
    total_profit = df_trades['profit'].sum()
    avg_profit = df_trades['profit'].mean()
    
    gross_profits = df_trades[df_trades['profit'] > 0]['profit'].sum()
    gross_losses = abs(df_trades[df_trades['profit'] < 0]['profit'].sum())
    
    profit_factor = gross_profits / gross_losses if gross_losses > 0 else np.nan if gross_profits == 0 else np.inf
    
    df_trades['cum_profit'] = df_trades['profit'].cumsum()
    df_trades['peak'] = df_trades['cum_profit'].cummax()
    df_trades['dd'] = df_trades['peak'] - df_trades['cum_profit']
    max_dd = df_trades['dd'].max()
    
    # Sharpe Ratio based on daily returns aggregated by UTC exit_time
    start_ts = pd.to_datetime(start_date)
    end_ts = pd.to_datetime(end_date)
    date_range = pd.date_range(start_ts, end_ts, freq='D')
    daily_pnl = pd.Series(0.0, index=date_range)
    for idx, row in df_trades.iterrows():
        if pd.isna(row.get('exit_time')) or row.get('exit_time') == '':
            continue
        exit_dt = pd.to_datetime(row['exit_time']).normalize()
        if exit_dt in daily_pnl.index:
            daily_pnl[exit_dt] += row['profit']
            
    mean_pnl = daily_pnl.mean()
    std_pnl = daily_pnl.std()
    daily_sharpe = (mean_pnl / std_pnl) * np.sqrt(252) if std_pnl > 0 else 0.0
    
    avg_duration = df_trades['duration_days'].mean()
    
    metrics = [
        {'Metric': 'Total Trades', 'Value': total_trades},
        {'Metric': 'Winning Trades', 'Value': win_trades},
        {'Metric': 'Losing Trades', 'Value': loss_trades},
        {'Metric': 'Win Rate (%)', 'Value': round(win_rate, 2)},
        {'Metric': 'Total Profit/Loss (Points)', 'Value': round(total_profit, 4)},
        {'Metric': 'Average Profit per Trade (Points)', 'Value': round(avg_profit, 4)},
        {'Metric': 'Profit Factor', 'Value': round(profit_factor, 2) if not np.isinf(profit_factor) and not np.isnan(profit_factor) else str(profit_factor)},
        {'Metric': 'Max Drawdown (Points)', 'Value': round(max_dd, 4)},
        {'Metric': 'Daily Sharpe Ratio (Annualized)', 'Value': round(daily_sharpe, 4)},
        {'Metric': 'Average Duration (Days)', 'Value': round(avg_duration, 2)}
    ]
    return pd.DataFrame(metrics)

# Resolve data/output paths relative to this file, not the process cwd.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# All backtest outputs (trades + performance) are written here.
RESULTS_DIR = os.path.join(BASE_DIR, 'results')


def run_and_save(symbol, breakout_type='max_unlimited', start_date=None, end_date=None,
                 results_dir=RESULTS_DIR, run_id=None, lookback=3, max_positions=None):
    """Run the backtest for one symbol/strategy and save outputs to results_dir.

    Optional start_date/end_date ('YYYY-MM-DD') limit the backtest window. A
    3-day lead-in before start_date is retained so the breakout triggers/stops
    are valid from the first in-range day.

    Output CSVs are named after the inputs (symbol, strategy, lookback, and the
    resolved date range), so the filename itself describes the run. Re-running
    identical inputs replaces the same files (the result is deterministic);
    different inputs produce different files that are kept side by side.
    Returns a summary dict including run_id and bare filenames.
    """
    os.makedirs(results_dir, exist_ok=True)

    daily_file = os.path.join(BASE_DIR, f"{symbol}_daily.csv")
    if not os.path.exists(daily_file):
        raise FileNotFoundError(f"{daily_file} not found. Run aggregate_zl_data.py first.")

    df_daily = pd.read_csv(daily_file).sort_values('trading_day').reset_index(drop=True)

    # Apply the date window, keeping `lookback` prior days as lead-in for the triggers.
    if start_date:
        idx = df_daily.index[df_daily['trading_day'] >= str(start_date)]
        if len(idx):
            df_daily = df_daily.iloc[max(0, idx[0] - lookback):].reset_index(drop=True)
    if end_date:
        df_daily = df_daily[df_daily['trading_day'] <= str(end_date)].reset_index(drop=True)

    win_start = df_daily['trading_day'].min()
    win_end = df_daily['trading_day'].max()

    # For max_n the cap N is part of the identity, so it appears in the slug, e.g.
    #   ZL.c.0_max_n5_lb3_2020-05-04_to_2026-04-29
    if breakout_type == 'max_n':
        n = int(max_positions) if max_positions else 0
        if n < 1:
            raise ValueError("breakout_type 'max_n' requires max_positions >= 1")
        bo_tag = f"max_n{n}"
    else:
        n = 1 if breakout_type == 'max_one' else None
        bo_tag = breakout_type

    # Build an input-based slug for the run id + filenames, e.g.
    #   ZL.c.0_max_one_lb3_2020-05-04_to_2026-04-29
    if run_id is None:
        run_id = f"{bo_tag}_lb{lookback}_{win_start}_to_{win_end}"
    base = f"{symbol}_{run_id}"

    t0 = time.time()
    df_trades = run_backtest(df_daily, symbol, breakout_type=breakout_type,
                             lookback=lookback, max_positions=max_positions)
    duration = time.time() - t0

    trades_name = f"{base}_trades.csv"
    perf_name = f"{base}_performance.csv"
    df_trades.to_csv(os.path.join(results_dir, trades_name), index=False)
    df_metrics = calculate_metrics(df_trades, win_start, win_end)
    df_metrics.to_csv(os.path.join(results_dir, perf_name), index=False)

    return {
        'run_id': run_id,
        'symbol': symbol, 'breakout_type': breakout_type, 'lookback': int(lookback),
        'max_positions': n,
        'trades': int(len(df_trades)),
        'start_date': str(win_start), 'end_date': str(win_end),
        'duration_sec': round(duration, 1),
        'trades_file': trades_name, 'metrics_file': perf_name,
    }


def main():
    symbols = ['ZL.c.0', 'ZL.c.1']
    breakout_types = ['max_unlimited']

    for sym in symbols:
        for bo_type in breakout_types:
            print(f"\nRunning backtest for {sym} using '{bo_type}' breakout strategy...")
            try:
                res = run_and_save(sym, breakout_type=bo_type)
            except FileNotFoundError as e:
                print(f"Error: {e}")
                continue
            print(f"Backtest completed in {res['duration_sec']}s.")
            print(f"Saved trades log to: {res['trades_file']} ({res['trades']} trades)")
            print(f"Saved performance metrics to: {res['metrics_file']}")
            print("-" * 50)


if __name__ == '__main__':
    main()
