import requests
import urllib.parse
import pandas as pd
import time


def fetch_1m_with_vwap(symbol, questdb_url="http://localhost:9000"):
    """Fetch all 1-minute bars for `symbol` and attach a per-UTC-day VWAP.

    VWAP is anchored per UTC calendar day (resets each trading day):
        typical_price = (high + low + close) / 3
        vwap          = cumsum(typical_price * volume) / cumsum(volume)
    """
    print(f"Fetching 1-minute data for {symbol} from QuestDB...")
    start_time = time.time()

    query = f"select ts, open, high, low, close, volume from futures_1m where symbol = '{symbol}'"
    url = f"{questdb_url}/exp?query={urllib.parse.quote(query)}"

    try:
        df = pd.read_csv(url)
    except Exception as e:
        print(f"Error fetching data for {symbol}: {e}")
        return None

    if df.empty:
        print(f"No data returned for {symbol}.")
        return None

    print(f"Fetched {len(df):,} rows in {time.time() - start_time:.2f} seconds.")

    # Ensure UTC timestamps and chronological order
    df['ts'] = pd.to_datetime(df['ts'])
    if df['ts'].dt.tz is None:
        df['ts'] = df['ts'].dt.tz_localize('UTC')
    df = df.sort_values('ts').reset_index(drop=True)

    # Map each bar to its UTC calendar (trading) day
    df['trading_day'] = df['ts'].dt.date

    # Per-day-anchored VWAP
    df['typical_price'] = (df['high'] + df['low'] + df['close']) / 3.0
    df['price_volume'] = df['typical_price'] * df['volume']
    grp = df.groupby('trading_day')
    df['cum_price_volume'] = grp['price_volume'].cumsum()
    df['cum_volume'] = grp['volume'].cumsum()
    df['vwap'] = df['cum_price_volume'] / df['cum_volume']

    df['symbol'] = symbol
    cols = ['symbol', 'ts', 'trading_day', 'open', 'high', 'low', 'close', 'volume', 'vwap']
    return df[cols]


def main():
    symbols = ['ZL.c.0', 'ZL.c.1']
    for sym in symbols:
        out = fetch_1m_with_vwap(sym)
        if out is None:
            continue
        out['vwap'] = out['vwap'].round(6)
        output_file = f"{sym}_1m_vwap.csv"
        out.to_csv(output_file, index=False)
        print(f"Saved 1-minute candles with VWAP to: {output_file} ({len(out):,} rows)")
        print("Preview (first 5 rows):")
        print(out.head().to_string(index=False))
        print("-" * 60)


if __name__ == '__main__':
    main()
