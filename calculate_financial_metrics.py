import pandas as pd
import numpy as np
import os

import asset_config

def calculate_financial_performance(trades_file, symbol, strategy_name, start_date, end_date):
    """File-based wrapper: read a trades CSV and compute the performance dict."""
    if not os.path.exists(trades_file):
        return None
    df = pd.read_csv(trades_file)
    return calculate_financial_performance_df(df, symbol, strategy_name, start_date, end_date)


def calculate_financial_performance_df(df, symbol, strategy_name, start_date, end_date):
    """Compute the performance dict straight from a trades DataFrame (no file I/O).

    Used by the in-memory backtest path so results can be served to the
    visualizer without ever writing a CSV to disk."""
    if df is None or df.empty:
        return None
    # Work on a copy — callers (e.g. the in-memory backtest) reuse this DataFrame
    # for the trade rows they serve/export, so we must not add our intermediate
    # USD/drawdown columns to it.
    df = df.copy()

    # Per-symbol contract point value (dollars per 1.00 price move). Resolved
    # from asset_config (e.g. ZL=$600, ES=$50, GC=$100, CL=$1000, 6E=$125000).
    multiplier = asset_config.point_value_for_dataset_symbol(symbol)
    
    total_trades = len(df)
    winning_trades = df[df['profit'] > 0]
    losing_trades = df[df['profit'] <= 0]
    
    win_rate = (len(winning_trades) / total_trades) * 100 if total_trades > 0 else 0.0
    
    # Calculate USD profits
    df['profit_usd'] = df['profit'] * multiplier
    
    total_net_pnl_usd = df['profit_usd'].sum()
    
    # Average win/loss in USD
    avg_win_usd = df[df['profit_usd'] > 0]['profit_usd'].mean() if len(winning_trades) > 0 else 0.0
    avg_loss_usd = df[df['profit_usd'] < 0]['profit_usd'].mean() if len(losing_trades) > 0 else 0.0
    
    # Gross profits and losses
    gross_profits_usd = df[df['profit_usd'] > 0]['profit_usd'].sum()
    gross_losses_usd = abs(df[df['profit_usd'] < 0]['profit_usd'].sum())
    profit_factor = gross_profits_usd / gross_losses_usd if gross_losses_usd > 0 else np.nan
    
    # Max Drawdown in USD
    df['cum_profit_usd'] = df['profit_usd'].cumsum()
    df['peak_usd'] = df['cum_profit_usd'].cummax()
    df['dd_usd'] = df['peak_usd'] - df['cum_profit_usd']
    max_dd_usd = df['dd_usd'].max()
    
    # Daily Sharpe Ratio
    # Build daily PnL series using exit_time (UTC) mapped to UTC calendar day
    start_ts = pd.to_datetime(start_date)
    end_ts = pd.to_datetime(end_date)
    date_range = pd.date_range(start_ts, end_ts, freq='D')
    daily_pnl = pd.Series(0.0, index=date_range)
    for idx, row in df.iterrows():
        if pd.isna(row.get('exit_time')) or row.get('exit_time') == '':
            continue
        exit_dt = pd.to_datetime(row['exit_time']).normalize()
        if exit_dt in daily_pnl.index:
            daily_pnl[exit_dt] += row['profit_usd']
            
    mean_pnl = daily_pnl.mean()
    std_pnl = daily_pnl.std()
    daily_sharpe = (mean_pnl / std_pnl) * np.sqrt(252) if std_pnl > 0 else 0.0
    
    avg_duration_days = df['duration_days'].mean()
    
    return {
        'Symbol': symbol,
        'Strategy': strategy_name,
        'Total Unique Trades': total_trades,
        'Total Net PnL (USD)': round(total_net_pnl_usd, 2),
        'Trade Win Rate %': round(win_rate, 2),
        'Lot1 PnL': round(total_net_pnl_usd, 2),
        'Lot1 Win Rate %': round(win_rate, 2),
        'Lot1 Avg Win': round(avg_win_usd, 2),
        'Lot1 Avg Loss': round(avg_loss_usd, 2),
        'Lot1 Profit Factor': round(profit_factor, 2) if not np.isnan(profit_factor) else 'N/A',
        'Lot1 Max Drawdown (USD)': round(max_dd_usd, 2),
        'Daily Sharpe Ratio (Annualized)': round(daily_sharpe, 4),
        'Average Duration (Days)': round(avg_duration_days, 2)
    }

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(BASE_DIR, 'results')


def build_and_save(results_dir=RESULTS_DIR):
    """Rebuild the aggregated financial-performance table from the trade CSVs
    found in results_dir and save it there. Returns the DataFrame."""
    os.makedirs(results_dir, exist_ok=True)
    configs = [
        {'symbol': 'ZL.c.0', 'strategy': 'Max Breakout Unlimited', 'bo': 'max_unlimited'},
        {'symbol': 'ZL.c.1', 'strategy': 'Max Breakout Unlimited', 'bo': 'max_unlimited'},
    ]

    results = []
    for conf in configs:
        trades_file = os.path.join(results_dir, f"{conf['symbol']}_trades_{conf['bo']}.csv")
        daily_file = os.path.join(BASE_DIR, f"{conf['symbol']}_daily.csv")
        if os.path.exists(trades_file) and os.path.exists(daily_file):
            df_daily = pd.read_csv(daily_file)
            start_date = df_daily['trading_day'].min()
            end_date = df_daily['trading_day'].max()
            res = calculate_financial_performance(trades_file, conf['symbol'], conf['strategy'], start_date, end_date)
            if res is not None:
                results.append(res)

    df_results = pd.DataFrame(results)
    output_file = os.path.join(results_dir, 'ZL_financial_performance.csv')
    df_results.to_csv(output_file, index=False)
    return df_results


def main():
    df_results = build_and_save()
    print(f"Saved financial performance metrics to: {os.path.join(RESULTS_DIR, 'ZL_financial_performance.csv')}")
    print("\n--- Financial Performance Table ---")
    print(df_results.to_string(index=False))


if __name__ == '__main__':
    main()
