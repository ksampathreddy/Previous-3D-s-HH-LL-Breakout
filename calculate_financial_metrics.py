import pandas as pd
import numpy as np
import os

def calculate_financial_performance(trades_file, symbol, strategy_name, start_date, end_date):
    if not os.path.exists(trades_file):
        return None
        
    df = pd.read_csv(trades_file)
    if df.empty:
        return None
        
    # Standard CBOT Soybean Oil contract details:
    # 1 point (1.00 in price) = 100 ticks = $600 USD.
    multiplier = 600.0
    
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

def main():
    configs = [
        {'file': 'ZL.c.0_trades_max.csv', 'symbol': 'ZL.c.0', 'strategy': 'Max Breakout', 'daily_file': 'ZL.c.0_daily.csv'},
        {'file': 'ZL.c.0_trades_max_unlimited.csv', 'symbol': 'ZL.c.0', 'strategy': 'Max Breakout Unlimited', 'daily_file': 'ZL.c.0_daily.csv'},
        {'file': 'ZL.c.1_trades_max.csv', 'symbol': 'ZL.c.1', 'strategy': 'Max Breakout', 'daily_file': 'ZL.c.1_daily.csv'},
        {'file': 'ZL.c.1_trades_max_unlimited.csv', 'symbol': 'ZL.c.1', 'strategy': 'Max Breakout Unlimited', 'daily_file': 'ZL.c.1_daily.csv'},
    ]
    
    results = []
    for conf in configs:
        if os.path.exists(conf['daily_file']):
            df_daily = pd.read_csv(conf['daily_file'])
            start_date = df_daily['trading_day'].min()
            end_date = df_daily['trading_day'].max()
            res = calculate_financial_performance(conf['file'], conf['symbol'], conf['strategy'], start_date, end_date)
            if res is not None:
                results.append(res)
                
    df_results = pd.DataFrame(results)
    output_file = 'ZL_financial_performance.csv'
    df_results.to_csv(output_file, index=False)
    print(f"Saved financial performance metrics to: {output_file}")
    print("\n--- Financial Performance Table ---")
    print(df_results.to_string(index=False))

if __name__ == '__main__':
    main()
