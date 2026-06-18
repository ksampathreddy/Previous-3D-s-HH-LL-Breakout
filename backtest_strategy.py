import pandas as pd
import numpy as np
import urllib.parse
import requests
import time
import os

def fetch_1m_data_for_trading_day(symbol, trading_day, questdb_url="http://localhost:9000"):
    # Use UTC calendar days. Fetch 1m bars where ts in [YYYY-MM-DDT00:00:00Z, next day 00:00:00Z)
    date_str = str(trading_day)
    t_day = pd.to_datetime(date_str)
    start_utc = t_day.strftime('%Y-%m-%dT00:00:00.000000Z')
    end_utc = (t_day + pd.Timedelta(days=1)).strftime('%Y-%m-%dT00:00:00.000000Z')

    query = f"select ts, open, high, low, close, volume from futures_1m where symbol = '{symbol}' and ts >= '{start_utc}' and ts < '{end_utc}'"
    url = f"{questdb_url}/exp?query={urllib.parse.quote(query)}"
    
    try:
        df = pd.read_csv(url)
    except Exception as e:
        print(f"Error fetching 1m data for {symbol} on {trading_day}: {e}")
        return pd.DataFrame()
        
    if df.empty:
        return pd.DataFrame()
        
    df['ts'] = pd.to_datetime(df['ts'])
    if df['ts'].dt.tz is None:
        df['ts'] = df['ts'].dt.tz_localize('UTC')

    # Map trading day as the UTC date of the timestamp
    df['trading_day_mapped'] = df['ts'].dt.date
    df_filtered = df[df['trading_day_mapped'] == t_day.date()].sort_values('ts')
    return df_filtered

def resolve_same_day_trade(symbol, trading_day, long_trigger=None, short_trigger=None, long_sl=None, short_sl=None, df_1m=None):
    if df_1m is None or df_1m.empty:
        df_1m = fetch_1m_data_for_trading_day(symbol, trading_day)
        
    if df_1m.empty:
        return None
        
    position = None
    entry_price = None
    entry_time = None
    exit_price = None
    exit_time = None
    exit_reason = None
    
    for idx, row in df_1m.iterrows():
        m_open = row['open']
        m_high = row['high']
        m_low = row['low']
        m_close = row['close']
        m_ts = row['ts']
        
        if position is None:
            long_broken = long_trigger is not None and m_high > long_trigger
            short_broken = short_trigger is not None and m_low < short_trigger
            
            if long_broken and short_broken:
                if long_trigger is not None and short_trigger is not None and abs(m_open - long_trigger) < abs(m_open - short_trigger):
                    position = 'Long'
                    entry_price = max(m_open, long_trigger)
                    entry_time = m_ts
                else:
                    position = 'Short'
                    entry_price = min(m_open, short_trigger)
                    entry_time = m_ts
            elif long_broken:
                position = 'Long'
                entry_price = max(m_open, long_trigger)
                entry_time = m_ts
            elif short_broken:
                position = 'Short'
                entry_price = min(m_open, short_trigger)
                entry_time = m_ts
                
            # If we just entered, check if the same minute bar hits SL
            if position == 'Long':
                sl_hit = m_low <= long_sl
                if sl_hit:
                    exit_price = long_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
            elif position == 'Short':
                sl_hit = m_high >= short_sl
                if sl_hit:
                    exit_price = short_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
        else:
            # We are already in a position, checking for exit
            if position == 'Long':
                # Ongoing position: exit only when stop-loss is hit (no TP)
                sl_hit = m_low <= long_sl
                if sl_hit:
                    exit_price = long_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
            elif position == 'Short':
                # Ongoing position: exit only when stop-loss is hit (no TP)
                sl_hit = m_high >= short_sl
                if sl_hit:
                    exit_price = short_sl
                    exit_time = m_ts
                    exit_reason = 'SL'
                    break
                    
    if position is not None:
        # Return UTC ISO strings for times
        return {
            'position': position,
            'entry_price': entry_price,
            'entry_time': entry_time.isoformat() if entry_time is not None else None,
            'exit_price': exit_price,
            'exit_time': exit_time.isoformat() if exit_time is not None else None,
            'exit_reason': exit_reason
        }
    return None

def resolve_exit_day(position, entry_price, sl, date, symbol):
    df_1m = fetch_1m_data_for_trading_day(symbol, date)
    if df_1m.empty:
        return sl, None, 'SL'
        
    for idx, row in df_1m.iterrows():
        m_open = row['open']
        m_high = row['high']
        m_low = row['low']
        m_close = row['close']
        m_ts = row['ts']
        
        if position == 'Long':
            sl_hit = m_low <= sl
            if sl_hit:
                return sl, m_ts.isoformat(), 'SL'
        elif position == 'Short':
            sl_hit = m_high >= sl
            if sl_hit:
                return sl, m_ts.isoformat(), 'SL'
                
    return sl, None, 'SL'

def run_backtest(df_daily, symbol, breakout_type='max'):
    if breakout_type == 'max':
        return run_backtest_single_position(df_daily, symbol)
    elif breakout_type == 'max_unlimited':
        return run_backtest_unlimited_positions(df_daily, symbol)
    else:
        raise ValueError(f"Unsupported breakout_type: {breakout_type}")


def run_backtest_single_position(df_daily, symbol):
    trades = []
    current_trade = None
    
    for i in range(3, len(df_daily)):
        row = df_daily.iloc[i]
        date = row['trading_day']
        d_open = row['open']
        d_high = row['high']
        d_low = row['low']
        d_close = row['close']
        
        prev_rows = df_daily.iloc[i-3:i]
        
        long_trigger = prev_rows['high'].max()
        short_trigger = prev_rows['low'].min()
        long_sl = prev_rows['low'].min()
        short_sl = prev_rows['high'].max()
        
        if current_trade is None:
            # Check for entries
            # Ensure we have non-zero risk: long_sl < long_trigger and short_sl > short_trigger
            long_triggered = d_high > long_trigger and long_sl < long_trigger
            short_triggered = d_low < short_trigger and short_sl > short_trigger
            
            if long_triggered and short_triggered:
                res = resolve_same_day_trade(
                    symbol=symbol,
                    trading_day=date,
                    long_trigger=long_trigger,
                    short_trigger=short_trigger,
                    long_sl=long_sl,
                    short_sl=short_sl
                )
                if res is not None:
                    if res['exit_price'] is not None:
                        profit = (res['exit_price'] - res['entry_price']) if res['position'] == 'Long' else (res['entry_price'] - res['exit_price'])
                        trades.append({
                            'symbol': symbol,
                            'position': res['position'],
                            'entry_time': res['entry_time'],
                            'entry_price': res['entry_price'],
                            'exit_time': res['exit_time'],
                            'exit_price': res['exit_price'],
                            'exit_reason': res['exit_reason'],
                            'profit': profit,
                            'pnl': profit * 600.0,
                            'duration_days': 0
                        })
                    else:
                        current_trade = {
                            'symbol': symbol,
                            'position': res['position'],
                            'entry_time': res['entry_time'],
                            'entry_price': res['entry_price'],
                            'sl': long_sl if res['position'] == 'Long' else short_sl
                        }
            elif long_triggered:
                res = resolve_same_day_trade(
                    symbol=symbol,
                    trading_day=date,
                    long_trigger=long_trigger,
                    short_trigger=None,
                    long_sl=long_sl,
                    short_sl=None
                )
                if res is not None:
                    if res['exit_price'] is not None:
                        profit = res['exit_price'] - res['entry_price']
                        trades.append({
                            'symbol': symbol,
                            'position': 'Long',
                            'entry_time': res['entry_time'],
                            'entry_price': res['entry_price'],
                            'exit_time': res['exit_time'],
                            'exit_price': res['exit_price'],
                            'exit_reason': res['exit_reason'],
                            'profit': profit,
                            'pnl': profit * 600.0,
                            'duration_days': 0
                        })
                    else:
                        current_trade = {
                            'symbol': symbol,
                            'position': 'Long',
                            'entry_time': res['entry_time'],
                            'entry_price': res['entry_price'],
                            'sl': long_sl
                        }
            elif short_triggered:
                res = resolve_same_day_trade(
                    symbol=symbol,
                    trading_day=date,
                    long_trigger=None,
                    short_trigger=short_trigger,
                    long_sl=None,
                    short_sl=short_sl
                )
                if res is not None:
                    if res['exit_price'] is not None:
                        profit = res['entry_price'] - res['exit_price']
                        trades.append({
                            'symbol': symbol,
                            'position': 'Short',
                            'entry_time': res['entry_time'],
                            'entry_price': res['entry_price'],
                            'exit_time': res['exit_time'],
                            'exit_price': res['exit_price'],
                            'exit_reason': res['exit_reason'],
                            'profit': profit,
                            'pnl': profit * 600.0,
                            'duration_days': 0
                        })
                    else:
                        current_trade = {
                            'symbol': symbol,
                            'position': 'Short',
                            'entry_time': res['entry_time'],
                            'entry_price': res['entry_price'],
                            'sl': short_sl
                        }
        else:
            # Checking for exits on active trade
            pos = current_trade['position']
            entry_price = current_trade['entry_price']
            sl = current_trade['sl']
            
            if pos == 'Long':
                rolling_sl = prev_rows['low'].min()
                sl = max(sl, rolling_sl)
                current_trade['sl'] = sl
                sl_hit = d_low <= sl
                if sl_hit:
                    exit_p, exit_t, reason = resolve_exit_day(pos, entry_price, sl, date, symbol)
                    entry_dt = pd.to_datetime(current_trade['entry_time'])
                    exit_dt = pd.to_datetime(exit_t) if exit_t is not None else pd.to_datetime(date)
                    profit = exit_p - entry_price
                    trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': current_trade['entry_time'],
                        'entry_price': entry_price,
                        'exit_time': exit_t if exit_t is not None else None,
                        'exit_price': exit_p,
                        'exit_reason': reason,
                        'profit': profit,
                        'pnl': profit * 600.0,
                        'duration_days': (exit_dt.date() - entry_dt.date()).days
                    })
                    current_trade = None
            elif pos == 'Short':
                rolling_sl = prev_rows['high'].max()
                sl = min(sl, rolling_sl)
                current_trade['sl'] = sl
                sl_hit = d_high >= sl
                if sl_hit:
                    exit_p, exit_t, reason = resolve_exit_day(pos, entry_price, sl, date, symbol)
                    entry_dt = pd.to_datetime(current_trade['entry_time'])
                    exit_dt = pd.to_datetime(exit_t) if exit_t is not None else pd.to_datetime(date)
                    profit = entry_price - exit_p
                    trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': current_trade['entry_time'],
                        'entry_price': entry_price,
                        'exit_time': exit_t if exit_t is not None else None,
                        'exit_price': exit_p,
                        'exit_reason': reason,
                        'profit': profit,
                        'pnl': profit * 600.0,
                        'duration_days': (exit_dt.date() - entry_dt.date()).days
                    })
                    current_trade = None
                    
    return pd.DataFrame(trades)


def run_backtest_unlimited_positions(df_daily, symbol):
    trades = []
    active_trades = []
    
    for i in range(3, len(df_daily)):
        row = df_daily.iloc[i]
        date = row['trading_day']
        d_open = row['open']
        d_high = row['high']
        d_low = row['low']
        d_close = row['close']
        
        prev_rows = df_daily.iloc[i-3:i]
        
        long_trigger = prev_rows['high'].max()
        short_trigger = prev_rows['low'].min()
        long_sl = prev_rows['low'].min()
        short_sl = prev_rows['high'].max()

        # Close any active trades that hit their stop loss today
        const_pending = []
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
                    entry_dt = pd.to_datetime(active['entry_time'])
                    exit_dt = pd.to_datetime(exit_t) if exit_t is not None else pd.to_datetime(date)
                    trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': active['entry_time'],
                        'entry_price': entry_price,
                        'exit_time': exit_t if exit_t is not None else None,
                        'exit_price': exit_p,
                        'exit_reason': reason,
                        'profit': exit_p - entry_price,
                        'pnl': (exit_p - entry_price) * 600.0,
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
                    entry_dt = pd.to_datetime(active['entry_time'])
                    exit_dt = pd.to_datetime(exit_t) if exit_t is not None else pd.to_datetime(date)
                    trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': active['entry_time'],
                        'entry_price': entry_price,
                        'exit_time': exit_t if exit_t is not None else None,
                        'exit_price': exit_p,
                        'exit_reason': reason,
                        'profit': entry_price - exit_p,
                        'pnl': (entry_price - exit_p) * 600.0,
                        'duration_days': (exit_dt.date() - entry_dt.date()).days
                    })
                else:
                    const_pending.append(active)

        active_trades = const_pending

        # Always allow a new entry on the signal day, even if other trades are active
        long_triggered = d_high > long_trigger and long_sl < long_trigger
        short_triggered = d_low < short_trigger and short_sl > short_trigger

        if long_triggered and short_triggered:
            res = resolve_same_day_trade(
                symbol=symbol,
                trading_day=date,
                long_trigger=long_trigger,
                short_trigger=short_trigger,
                long_sl=long_sl,
                short_sl=short_sl
            )
            if res is not None:
                if res['exit_price'] is not None:
                    profit = (res['exit_price'] - res['entry_price']) if res['position'] == 'Long' else (res['entry_price'] - res['exit_price'])
                    trades.append({
                        'symbol': symbol,
                        'position': res['position'],
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'exit_time': res['exit_time'],
                        'exit_price': res['exit_price'],
                        'exit_reason': res['exit_reason'],
                        'profit': profit,
                        'pnl': profit * 600.0,
                        'duration_days': 0
                    })
                else:
                    active_trades.append({
                        'symbol': symbol,
                        'position': res['position'],
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'sl': long_sl if res['position'] == 'Long' else short_sl
                    })
        elif long_triggered:
            res = resolve_same_day_trade(
                symbol=symbol,
                trading_day=date,
                long_trigger=long_trigger,
                short_trigger=None,
                long_sl=long_sl,
                short_sl=None
            )
            if res is not None:
                if res['exit_price'] is not None:
                    profit = res['exit_price'] - res['entry_price']
                    trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'exit_time': res['exit_time'],
                        'exit_price': res['exit_price'],
                        'exit_reason': res['exit_reason'],
                        'profit': profit,
                        'pnl': profit * 600.0,
                        'duration_days': 0
                    })
                else:
                    active_trades.append({
                        'symbol': symbol,
                        'position': 'Long',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'sl': long_sl
                    })
        elif short_triggered:
            res = resolve_same_day_trade(
                symbol=symbol,
                trading_day=date,
                long_trigger=None,
                short_trigger=short_trigger,
                long_sl=None,
                short_sl=short_sl
            )
            if res is not None:
                if res['exit_price'] is not None:
                    profit = res['entry_price'] - res['exit_price']
                    trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'exit_time': res['exit_time'],
                        'exit_price': res['exit_price'],
                        'exit_reason': res['exit_reason'],
                        'profit': profit,
                        'pnl': profit * 600.0,
                        'duration_days': 0
                    })
                else:
                    active_trades.append({
                        'symbol': symbol,
                        'position': 'Short',
                        'entry_time': res['entry_time'],
                        'entry_price': res['entry_price'],
                        'sl': short_sl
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

def main():
    symbols = ['ZL.c.0', 'ZL.c.1']
    breakout_types = ['max', 'max_unlimited']
    
    for sym in symbols:
        daily_file = f"{sym}_daily.csv"
        if not os.path.exists(daily_file):
            print(f"Error: {daily_file} does not exist. Please run aggregate_zl_data.py first.")
            continue
            
        df_daily = pd.read_csv(daily_file)
        start_date = df_daily['trading_day'].min()
        end_date = df_daily['trading_day'].max()
        
        for bo_type in breakout_types:
            print(f"\nRunning backtest for {sym} using '{bo_type}' breakout strategy...")
            start_time = time.time()
            df_trades = run_backtest(df_daily, sym, breakout_type=bo_type)
            duration = time.time() - start_time
            print(f"Backtest completed in {duration:.2f} seconds.")
            
            # Save trades
            trades_file = f"{sym}_trades_{bo_type}.csv"
            df_trades.to_csv(trades_file, index=False)
            print(f"Saved trades log to: {trades_file} ({len(df_trades)} trades)")
            
            # Save metrics
            df_metrics = calculate_metrics(df_trades, start_date, end_date)
            metrics_file = f"{sym}_performance_{bo_type}.csv"
            df_metrics.to_csv(metrics_file, index=False)
            print(f"Saved performance metrics to: {metrics_file}")
            
            # Print metrics summary
            print(f"\n--- Metrics Summary ({sym} - {bo_type}) ---")
            print(df_metrics.to_string(index=False))
            print("-" * 50)

if __name__ == '__main__':
    main()
