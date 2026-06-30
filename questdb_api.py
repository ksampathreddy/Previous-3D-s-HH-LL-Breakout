"""
Backend data API for the strategy visualizer.

Queries QuestDB for 1-minute futures data, aggregates it to the requested
timeframe, and computes per-candle indicators used by the strategy:
  - VWAP (intraday, resets each UTC day)
  - Breakout trigger levels (prev 3-day high/low) and stop-loss levels
  - Signal state (long/short breakout signal active within the day)
  - OHLCV

It is consumed by visualize.py's /api/candles endpoint and returned as JSON.
"""
import os
import urllib.parse
import requests
import pandas as pd
import numpy as np

import qdb_config

# Resolved from QUESTDB_URL env var (default http://localhost:9000) so the same
# code points at hosted QuestDB on a PaaS deploy. See qdb_config.py.
QUESTDB_URL = qdb_config.QUESTDB_URL
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Timeframe key -> (QuestDB SAMPLE BY unit or None for native 1m, approx bucket
# seconds used only for default-window sizing). Month buckets vary in length, so
# their seconds are approximate; the frontend snaps markers via candle search.
TIMEFRAMES = {
    '1m':  (None,   60),
    '2m':  ('2m',   120),
    '3m':  ('3m',   180),
    '5m':  ('5m',   300),
    '7m':  ('7m',   420),
    '10m': ('10m',  600),
    '15m': ('15m',  900),
    '20m': ('20m',  1200),
    '30m': ('30m',  1800),
    '45m': ('45m',  2700),
    '1h':  ('1h',   3600),
    '2h':  ('2h',   7200),
    '3h':  ('3h',   10800),
    '4h':  ('4h',   14400),
    '24h': ('24h',  86400),
    '1d':  ('1d',   86400),
    '1w':  ('7d',   604800),
    '1M':  ('1M',   2629800),
    '3M':  ('3M',   7889400),
    '6M':  ('6M',   15778800),
    '12M': ('12M',  31557600),
}

# Number of bars to return by default when no explicit window is requested.
DEFAULT_BARS = 500
# At/above this bucket size (daily+), default to the full available history.
FULL_HISTORY_BUCKET = 86400

# Upper bound on candles returned to the frontend. Sized to hold ~15 trading
# days of 1m bars (~21.6k) plus headroom, so the 1m "15-day from selected date"
# and "max recent" views aren't truncated.
MAX_CANDLES = 30000


def _qexec(sql):
    url = f"{QUESTDB_URL}/exec?query={urllib.parse.quote(sql)}"
    r = requests.get(url, auth=qdb_config.auth(), timeout=qdb_config.QUESTDB_TIMEOUT)
    r.raise_for_status()
    payload = r.json()
    if 'error' in payload:
        raise RuntimeError(f"QuestDB error: {payload['error']} | {sql}")
    cols = [c['name'] for c in payload['columns']]
    return pd.DataFrame(payload['dataset'], columns=cols)


def get_c0_symbols():
    """Distinct '.c.0' continuous-contract symbols available in futures_1m."""
    df = _qexec("select distinct symbol from futures_1m order by symbol")
    if df.empty:
        return []
    return [s for s in df['symbol'].tolist() if str(s).endswith('.c.0')]


def _source_where(symbol, contract=None):
    """SQL predicate selecting the rows for a symbol, or — when `contract`
    (an expiry_symbol) is given — that one underlying contract's bars, which
    live across the product's .c.0 ∪ .c.1 continuous series."""
    if contract:
        root = str(symbol).split('.')[0]
        return (f"symbol in ('{root}.c.0', '{root}.c.1') "
                f"and expiry_symbol = '{contract}'")
    return f"symbol = '{symbol}'"


def get_data_range(symbol, contract=None):
    """Return (min_ts, max_ts) ISO strings for a symbol's (or contract's) data."""
    df = _qexec(f"select min(ts) mn, max(ts) mx from futures_1m "
                f"where {_source_where(symbol, contract)}")
    if df.empty:
        return None, None
    return df.iloc[0]['mn'], df.iloc[0]['mx']


def get_contracts(symbol):
    """Ordered list of the product's underlying contracts (expiry_symbols) with
    their data spans — used to render the TradingView-style contract selector."""
    root = str(symbol).split('.')[0]
    sql = (f"select expiry_symbol c, min(ts) f, max(ts) l, count() n from futures_1m "
           f"where symbol in ('{root}.c.0', '{root}.c.1') and expiry_symbol is not null "
           f"group by expiry_symbol order by f")
    df = _qexec(sql)
    if df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        out.append({'contract': str(r['c']).strip(),
                    'first': str(r['f']), 'last': str(r['l']),
                    'bars': int(r['n'])})
    return out


def _fetch_candles(symbol, tf, start_iso, end_iso, contract=None):
    unit, _ = TIMEFRAMES[tf]
    where = f"{_source_where(symbol, contract)} and ts >= '{start_iso}' and ts < '{end_iso}'"
    base = f"select * from futures_1m where {where}"
    if unit is None:
        sql = (f"select ts, first(open) open, max(high) high, min(low) low, "
               f"last(close) close, sum(volume) volume "
               f"from ({base}) timestamp(ts) sample by 1m align to calendar"
               if contract else
               f"select ts, open, high, low, close, volume from futures_1m "
               f"where {where} order by ts")
    else:
        sql = (f"select ts, first(open) open, max(high) high, min(low) low, "
               f"last(close) close, sum(volume) volume "
               f"from ({base}) timestamp(ts) sample by {unit} align to calendar")
    df = _qexec(sql)
    if df.empty:
        return df
    df['ts'] = pd.to_datetime(df['ts'], utc=True)
    for c in ['open', 'high', 'low', 'close', 'volume']:
        df[c] = pd.to_numeric(df[c], errors='coerce')
    df = df.dropna(subset=['open', 'high', 'low', 'close']).sort_values('ts').reset_index(drop=True)
    return df


def _daily_levels(symbol, lookback=3):
    """Per trading-day breakout trigger & stop-loss levels from the daily CSV.

    Mirrors the backtest: levels for day i come from the previous `lookback`
    daily bars. Returns a dict keyed by 'YYYY-MM-DD'.
    """
    daily_file = os.path.join(BASE_DIR, f"{symbol}_daily.csv")
    if not os.path.exists(daily_file):
        return {}
    d = pd.read_csv(daily_file)
    levels = {}
    for i in range(lookback, len(d)):
        prev = d.iloc[i - lookback:i]
        day = str(d.iloc[i]['trading_day'])
        levels[day] = {
            'long_trigger': float(prev['high'].max()),
            'short_trigger': float(prev['low'].min()),
            'long_sl': float(prev['low'].min()),
            'short_sl': float(prev['high'].max()),
        }
    return levels


def _add_indicators(df, levels):
    """Attach VWAP, breakout levels and signal state to each candle."""
    df = df.copy()
    df['day'] = df['ts'].dt.strftime('%Y-%m-%d')

    # VWAP — cumulative typical*volume / cumulative volume, reset each UTC day.
    tp = (df['high'] + df['low'] + df['close']) / 3.0
    pv = tp * df['volume']
    grp = df.groupby('day')
    df['vwap'] = pv.groupby(df['day']).cumsum() / df['volume'].groupby(df['day']).cumsum()

    # Breakout / SL levels mapped from the candle's trading day. Coerce to numeric
    # so missing days (e.g. holidays at a month/year bucket start) become NaN, not
    # Python None — otherwise the comparisons below raise on float-vs-None.
    for key in ['long_trigger', 'short_trigger', 'long_sl', 'short_sl']:
        df[key] = pd.to_numeric(df['day'].map(lambda x: levels.get(x, {}).get(key)), errors='coerce')

    # Signal state — active once the breakout trigger is breached intraday,
    # latched for the rest of the day (cumulative max of the breach flag).
    long_breach = (df['high'] > df['long_trigger']).fillna(False)
    short_breach = (df['low'] < df['short_trigger']).fillna(False)
    df['long_signal'] = long_breach.groupby(df['day']).cummax().astype(bool)
    df['short_signal'] = short_breach.groupby(df['day']).cummax().astype(bool)
    return df


def _contract_rolls(symbol, start_iso, end_iso):
    """Contract-shift points within [start, end): each distinct underlying
    contract (`expiry_symbol`) and the first timestamp it appears at. Used to
    draw TradingView-style roll markers on the continuous-series chart."""
    sql = (f"select expiry_symbol, min(ts) f from futures_1m "
           f"where symbol = '{symbol}' and ts >= '{start_iso}' and ts < '{end_iso}' "
           f"and expiry_symbol is not null group by expiry_symbol order by f")
    df = _qexec(sql)
    if df.empty:
        return []
    df['f'] = pd.to_datetime(df['f'], utc=True)
    return [(row['f'], str(row['expiry_symbol']).strip()) for _, row in df.iterrows()]


def get_candles(symbol, tf='1d', start=None, end=None, lookback=3, contract=None):
    if tf not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {tf}")

    mn, mx = get_data_range(symbol, contract)
    if mn is None:
        return {'symbol': symbol, 'tf': tf, 'contract': contract, 'candles': []}

    # Resolve the time window. Default: full history for daily+ timeframes,
    # otherwise the most recent DEFAULT_BARS worth of time.
    bucket_seconds = TIMEFRAMES[tf][1]
    end_ts = pd.to_datetime(end, utc=True) if end else pd.to_datetime(mx, utc=True)
    if start:
        start_ts = pd.to_datetime(start, utc=True)
    elif bucket_seconds >= FULL_HISTORY_BUCKET:
        start_ts = pd.to_datetime(mn, utc=True)
    else:
        start_ts = end_ts - pd.Timedelta(seconds=bucket_seconds * DEFAULT_BARS)

    # Expand the fetch back to the start of the day so VWAP/signals are computed
    # with full intraday context, not truncated at the window edge.
    fetch_start = start_ts.normalize()
    fetch_end = end_ts + pd.Timedelta(days=1) if bucket_seconds >= FULL_HISTORY_BUCKET else end_ts

    df = _fetch_candles(symbol, tf,
                        fetch_start.strftime('%Y-%m-%dT%H:%M:%S.000000Z'),
                        fetch_end.strftime('%Y-%m-%dT%H:%M:%S.000000Z'), contract)
    if df.empty:
        return {'symbol': symbol, 'tf': tf, 'contract': contract, 'candles': []}

    levels = _daily_levels(symbol, lookback=lookback)
    df = _add_indicators(df, levels)

    # Trim to the requested window (keep VWAP lead-in out of the returned set).
    df = df[df['ts'] >= start_ts]
    if len(df) > MAX_CANDLES:
        df = df.iloc[-MAX_CANDLES:]

    def num(v):
        return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)

    candles = []
    for _, r in df.iterrows():
        candles.append({
            'time': int(r['ts'].timestamp()),
            'open': num(r['open']), 'high': num(r['high']),
            'low': num(r['low']), 'close': num(r['close']),
            'volume': num(r['volume']),
            'vwap': num(r['vwap']),
            'long_trigger': num(r['long_trigger']),
            'short_trigger': num(r['short_trigger']),
            'long_sl': num(r['long_sl']),
            'short_sl': num(r['short_sl']),
            'long_signal': bool(r['long_signal']),
            'short_signal': bool(r['short_signal']),
        })

    # Contract-shift markers over the displayed window. The first contract at the
    # window start isn't a roll, so flag only the subsequent boundaries. When a
    # single contract is selected there are no internal rolls to draw.
    rolls = []
    if candles and not contract:
        win_start = df['ts'].min().strftime('%Y-%m-%dT%H:%M:%S.000000Z')
        win_end = (df['ts'].max() + pd.Timedelta(seconds=1)).strftime('%Y-%m-%dT%H:%M:%S.000000Z')
        boundaries = _contract_rolls(symbol, win_start, win_end)
        for i, (ts, cname) in enumerate(boundaries):
            rolls.append({'time': int(ts.timestamp()), 'contract': cname,
                          'is_first': i == 0})

    return {
        'symbol': symbol, 'tf': tf, 'contract': contract,
        'data_min': str(mn), 'data_max': str(mx),
        'bucket_seconds': TIMEFRAMES[tf][1],
        'rolls': rolls,
        'candles': candles,
    }
