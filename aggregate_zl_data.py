import requests
import urllib.parse
import pandas as pd
import numpy as np
import time

def fetch_and_aggregate(symbol, questdb_url="http://localhost:9000"):
    print(f"Fetching 1-minute data for {symbol} from QuestDB...")
    start_time = time.time()
    
    # We only select the columns we need for aggregation to save memory and network bandwidth
    query = f"select ts, open, high, low, close, volume from futures_1m where symbol = '{symbol}'"
    url = f"{questdb_url}/exp?query={urllib.parse.quote(query)}"
    
    try:
        df = pd.read_csv(url)
    except Exception as e:
        print(f"Error fetching data for {symbol}: {e}")
        return None
        
    fetch_duration = time.time() - start_time
    print(f"Fetched {len(df):,} rows in {fetch_duration:.2f} seconds.")
    
    if df.empty:
        print(f"No data returned for {symbol}.")
        return None
        
    print("Processing timestamps (UTC) and mapping to UTC calendar day...")
    # Convert ts to datetime and ensure UTC tz
    df['ts'] = pd.to_datetime(df['ts'])
    if df['ts'].dt.tz is None:
        df['ts'] = df['ts'].dt.tz_localize('UTC')

    # Map trading day as the UTC calendar date of the timestamp
    df['trading_day'] = df['ts'].dt.date
    
    print("Sorting and aggregating 1-minute bars into daily bars...")
    # Sort by ts to guarantee chronological ordering for open and close
    df = df.sort_values('ts')
    
    # Aggregate OHLCV values
    daily_df = df.groupby('trading_day').agg(
        open=('open', 'first'),
        high=('high', 'max'),
        low=('low', 'min'),
        close=('close', 'last'),
        volume=('volume', 'sum')
    ).reset_index()
    
    aggregate_duration = time.time() - start_time - fetch_duration
    print(f"Aggregation complete. Processed into {len(daily_df):,} daily bars in {aggregate_duration:.2f} seconds.")
    
    return daily_df

def verify_aggregated_data(df, symbol):
    if df is None or df.empty:
        print(f"Verification failed: No data for {symbol}.")
        return False
        
    print(f"\n--- Verification Summary for {symbol} ---")
    print(f"Total trading days: {len(df)}")
    print(f"Date range: {df['trading_day'].min()} to {df['trading_day'].max()}")
    
    # Check for any weekend dates in trading_day
    trading_dates = pd.to_datetime(df['trading_day'])
    weekend_mask = trading_dates.dt.dayofweek.isin([5, 6]) # 5 = Saturday, 6 = Sunday
    weekends = df[weekend_mask]
    
    if not weekends.empty:
        print(f"WARNING: Found {len(weekends)} weekend dates in trading days:")
        print(weekends.head())
        has_weekends = True
    else:
        print("Success: No weekend trading days found (all are Monday-Friday).")
        has_weekends = False
        
    # Check for NaNs or invalid values
    nans = df.isna().sum()
    print("NaN counts:")
    for col, count in nans.items():
        print(f"  {col}: {count}")
        
    # Check high >= low, high >= open, high >= close, low <= open, low <= close
    invalid_ohlc = df[
        (df['high'] < df['low']) | 
        (df['high'] < df['open']) | 
        (df['high'] < df['close']) | 
        (df['low'] > df['open']) | 
        (df['low'] > df['close'])
    ]
    if not invalid_ohlc.empty:
        print(f"WARNING: Found {len(invalid_ohlc)} rows with invalid OHLC relationships.")
        print(invalid_ohlc.head())
        has_invalid_ohlc = True
    else:
        print("Success: All OHLC relationships are logically valid (High >= Open/Low/Close, Low <= Open/Close).")
        has_invalid_ohlc = False
        
    # Print preview
    print("\nData Preview (First 5 rows):")
    print(df.head().to_string(index=False))
    print("\nData Preview (Last 5 rows):")
    print(df.tail().to_string(index=False))
    
    return not has_weekends and not has_invalid_ohlc

def main():
    symbols = ['ZL.c.0', 'ZL.c.1']
    for sym in symbols:
        daily_df = fetch_and_aggregate(sym)
        if daily_df is not None:
            is_valid = verify_aggregated_data(daily_df, sym)
            output_file = f"{sym}_daily.csv"
            daily_df.to_csv(output_file, index=False)
            print(f"Saved aggregated daily bars to: {output_file}")
            print("-" * 50)
            
if __name__ == '__main__':
    main()
