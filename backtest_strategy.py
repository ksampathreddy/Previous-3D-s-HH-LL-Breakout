import pandas as pd
import numpy as np
import urllib.parse
import requests
import time
import os
import re
import json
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


def resolve_same_day_trade(symbol, trading_day, long_trigger=None, short_trigger=None, long_sl=None, short_sl=None, df_1m=None, not_before=None, vwap_breach='high'):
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
    #            the 1-minute VWAP. The breach test depends on vwap_breach:
    #              'high'  -> intrabar breach (long: high>VWAP, short: low<VWAP);
    #                         fills on the SAME minute bar.
    #              'close' -> breach confirmed by the bar CLOSE (long: close>VWAP,
    #                         short: close<VWAP); the entry then fills on the NEXT bar.
    # A signal, once generated, stays active for the rest of the trading day.
    long_signal = False
    short_signal = False
    # In 'close' mode, holds the side ('Long'/'Short') confirmed on the prior bar
    # and waiting to fill on the next minute.
    pending_entry = None

    # Iterate over NumPy arrays rather than DataFrame.iterrows(): iterrows builds
    # a fresh pandas Series per bar and dominated runtime. Timestamps stay as
    # pandas Timestamps so .isoformat()/comparisons behave exactly as before.
    opens = df_1m['open'].to_numpy()
    highs = df_1m['high'].to_numpy()
    lows = df_1m['low'].to_numpy()
    closes = df_1m['close'].to_numpy()
    vwaps = df_1m['vwap'].to_numpy()
    ts_list = df_1m['ts'].tolist()

    for i in range(len(ts_list)):
        m_open = opens[i]
        m_high = highs[i]
        m_low = lows[i]
        m_close = closes[i]
        m_vwap = vwaps[i]
        m_ts = ts_list[i]

        # Single-position mode: ignore bars before the prior position closed, so a
        # same-day re-entry cannot start before the previous trade's exit.
        if not_before is not None and position is None and m_ts < not_before:
            continue

        if position is None:
            # 'close' mode: a breach confirmed on the PRIOR bar fills on THIS bar
            # (the next minute), using the same gap-aware open-vs-VWAP rule below.
            if pending_entry is not None:
                position = pending_entry
                pending_entry = None
                entry_time = m_ts
            else:
                # Step 1: signal generation - live price breaches the breakout trigger.
                if long_trigger is not None and m_high > long_trigger:
                    long_signal = True
                if short_trigger is not None and m_low < short_trigger:
                    short_signal = True

                # Step 2: entry confirmation against the 1-minute VWAP.
                if vwap_breach == 'close':
                    # Confirm on the bar CLOSE; arm the entry for the NEXT bar.
                    # (close is a single value, so it can't straddle VWAP.)
                    if long_signal and m_close > m_vwap:
                        pending_entry = 'Long'
                    elif short_signal and m_close < m_vwap:
                        pending_entry = 'Short'
                    # Nothing fills on the confirming bar itself.
                    continue
                else:
                    # 'high' mode: intrabar breach, fills on the SAME bar.
                    long_broken = long_signal and m_high > m_vwap
                    short_broken = short_signal and m_low < m_vwap
                    if long_broken and short_broken:
                        # A bar can straddle VWAP; take the side with the larger breach.
                        position = 'Long' if (m_high - m_vwap) >= (m_vwap - m_low) else 'Short'
                        entry_time = m_ts
                    elif long_broken:
                        position = 'Long'
                        entry_time = m_ts
                    elif short_broken:
                        position = 'Short'
                        entry_time = m_ts
                    if position is None:
                        continue   # no entry on this bar

            # Fill price (shared by both modes): fill at VWAP, unless the bar gaps
            # open beyond it, in which case fill pessimistically at the bar open.
            if position == 'Long':
                entry_level = m_vwap
                entry_price = m_open if m_open > m_vwap else m_vwap
            else:  # Short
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

def run_backtest(df_daily, symbol, breakout_type='max_unlimited', lookback=3, max_positions=None, vwap_breach='high'):
    """Dispatch by strategy variant.

    - 'max_unlimited': allow unlimited concurrent positions (pyramiding).
    - 'max_one'      : at most one position open at a time; no new entry is
                       taken while a position is still open.
    - 'max_n'        : at most `max_positions` concurrent positions; a new entry
                       is taken on a signal day only while fewer than N are open.
    """
    if breakout_type == 'max_unlimited':
        return run_backtest_positions(df_daily, symbol, lookback=lookback, max_positions=None, vwap_breach=vwap_breach)
    elif breakout_type == 'max_one':
        return run_backtest_positions(df_daily, symbol, lookback=lookback, max_positions=1, vwap_breach=vwap_breach)
    elif breakout_type == 'max_n':
        n = int(max_positions) if max_positions else 0
        if n < 1:
            raise ValueError("max_n requires max_positions >= 1")
        return run_backtest_positions(df_daily, symbol, lookback=lookback, max_positions=n, vwap_breach=vwap_breach)
    else:
        raise ValueError(f"Unsupported breakout_type: {breakout_type}")


def run_backtest_positions(df_daily, symbol, lookback=3, max_positions=None, vwap_breach='high',
                           roll_entry_from=None, roll_no_entry_from=None, roll_force_close_on=None,
                           seed_positions=None):
    """Run the position-based breakout backtest over a daily series.

    Roll-aware params (used when driving the backtest per contract; all are
    'YYYY-MM-DD' strings or None):
      roll_entry_from     - take no NEW entry before this date (contract not yet active)
      roll_no_entry_from  - take no NEW entry on/after this date (pre-roll blackout)
      roll_force_close_on - on this date, force-close every open position at the
                            day's OPEN (reason 'ROLL') and stop processing further days
      seed_positions      - list of biases ('Long'/'Short') carried in from the
                            previous contract at the roll. They are OPENED on this
                            contract's first active day at that day's OPEN, with the
                            stop-loss computed on THIS contract's prev-`lookback`
                            levels (so the SL belongs to the contract the position
                            is now in). Used for position-carry rollover.
    """
    # max_positions: None = unlimited concurrent positions; N = cap at N (1 = single).
    single_position = (max_positions == 1)
    # Per-symbol dollar-per-point for the trades' USD pnl column.
    mult = asset_config.point_value_for_dataset_symbol(symbol)
    trades = []
    active_trades = []
    # Carry-over positions still need to be opened on the first active day.
    seed_pending = list(seed_positions) if seed_positions else []

    for i in range(lookback, len(df_daily)):
        row = df_daily.iloc[i]
        date = row['trading_day']
        d_open = row['open']
        d_high = row['high']
        d_low = row['low']
        d_close = row['close']

        # Roll force-close: liquidate every open position at this day's OPEN and
        # end the contract (no trading past its stop date).
        if roll_force_close_on is not None and date >= roll_force_close_on:
            for active in active_trades:
                pos = active['position']
                ep = active['entry_price']
                entry_dt = pd.to_datetime(active['entry_time'])
                profit = (d_open - ep) if pos == 'Long' else (ep - d_open)
                trades.append({
                    'symbol': symbol, 'position': pos,
                    'entry_time': active['entry_time'], 'entry_price': ep,
                    'entry_level': active.get('entry_level'),
                    'exit_time': f'{date}T00:00:00+00:00', 'exit_price': d_open,
                    'exit_reason': 'ROLL', 'sl_price': active['sl'],
                    'profit': profit, 'pnl': profit * mult,
                    'duration_days': (pd.to_datetime(date).date() - entry_dt.date()).days,
                })
            active_trades = []
            break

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

        # Position-carry rollover: open the positions carried in from the previous
        # contract on this contract's first active day, at today's OPEN, with the
        # stop-loss taken from THIS contract's prev-`lookback` levels. They are
        # then managed (trailing SL / next roll) exactly like normal positions.
        if seed_pending and (roll_entry_from is None or date >= roll_entry_from):
            for bias in seed_pending:
                active_trades.append({
                    'symbol': symbol, 'position': bias,
                    'entry_time': f'{date}T00:00:00+00:00',
                    'entry_price': d_open, 'entry_level': d_open,
                    'sl': (long_sl if bias == 'Long' else short_sl),
                })
            seed_pending = []

        # Roll entry window: no NEW entry before the contract is active or once
        # the pre-roll blackout has started (open positions keep being managed
        # above; only new entries are gated).
        if roll_entry_from is not None and date < roll_entry_from:
            continue
        if roll_no_entry_from is not None and date >= roll_no_entry_from:
            continue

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
                not_before=entry_not_before,
                vwap_breach=vwap_breach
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
                not_before=entry_not_before,
                vwap_breach=vwap_breach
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
                not_before=entry_not_before,
                vwap_breach=vwap_breach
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


def run_backtest_rolled(root, breakout_type='max_unlimited', lookback=3, max_positions=None,
                        vwap_breach='high', blackout_days=3, exit_days_before=0, roll_carry=False):
    """Roll-aware backtest: drive the strategy contract-by-contract.

    For each contract in the product's roll schedule, trade only within its
    active window, force-close `exit_days_before` business days before its
    official close (FND for physically-delivered products, else LTD) to avoid
    delivery, and compute breakout levels + VWAP on that contract's own bars
    (sourced from .c.0/.c.1 via `expiry_symbol`).

    roll_carry=False: positions do NOT carry across a roll — each contract starts
    flat and trades its own signals (the position is simply closed at the roll).
    roll_carry=True : when a position is force-closed at the roll, an equivalent
    SAME-bias position is opened in the NEXT contract (at its open on the roll
    date), with the stop-loss computed on that next contract. The carry chains
    through successive contracts. Returns the concatenated trades.
    """
    import contract_roll
    if breakout_type == 'max_unlimited':
        cap = None
    elif breakout_type == 'max_one':
        cap = 1
    elif breakout_type == 'max_n':
        cap = int(max_positions) if max_positions else 0
        if cap < 1:
            raise ValueError("max_n requires max_positions >= 1")
    else:
        raise ValueError(f"Unsupported breakout_type: {breakout_type}")

    symbol = f'{root}.c.0'
    schedule = contract_roll.build_schedule(root, blackout_days=blackout_days,
                                            exit_days_before=exit_days_before)
    parts = []
    seed = None   # biases carried into the next contract (position-carry rollover)
    try:
        for seg in schedule:
            by_day = contract_roll.load_contract_1m(root, seg['contract'])
            if not by_day:
                continue
            daily = contract_roll.daily_from_1m(by_day)
            if len(daily) <= lookback:
                continue
            # Hijack the per-symbol 1m cache so the resolvers (which fetch by
            # `symbol`) read THIS contract's bars instead of the continuous feed.
            _FULL_1M_CACHE[symbol] = by_day
            t = run_backtest_positions(
                daily, symbol, lookback=lookback, max_positions=cap, vwap_breach=vwap_breach,
                roll_entry_from=seg['activation'].strftime('%Y-%m-%d'),
                roll_no_entry_from=seg['blackout'].strftime('%Y-%m-%d'),
                roll_force_close_on=seg['stop'].strftime('%Y-%m-%d'),
                seed_positions=(seed if roll_carry else None),
            )
            if not t.empty:
                t = t.copy()
                t['contract'] = seg['contract']
                parts.append(t)
                # Carry the positions force-closed at THIS roll into the next
                # contract (they include any seeds that survived to the roll).
                if roll_carry:
                    rolled = t[t['exit_reason'] == 'ROLL']
                    seed = rolled['position'].tolist() if not rolled.empty else None
            elif roll_carry:
                seed = None
    finally:
        # Drop only the hijack entry; the per-contract cache is kept so the other
        # configs of this product reuse it (caller clears it per product).
        _FULL_1M_CACHE.pop(symbol, None)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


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
                 results_dir=RESULTS_DIR, run_id=None, lookback=3, max_positions=None,
                 vwap_breach='high', roll=False, blackout_days=3, exit_days_before=0):
    """Run the backtest for one symbol/strategy and save outputs to results_dir.

    When roll=True, the backtest is driven contract-by-contract with the roll
    calendar. Every open position is force-closed `exit_days_before` business
    days before each contract's official close (FND for physical products, else
    LTD) to avoid delivery; new entries stop `blackout_days` before that
    force-close; levels/VWAP are computed on each contract's own bars. The date
    window is ignored in roll mode — it always runs full history.

    Otherwise the continuous-series path runs, optionally limited by
    start_date/end_date ('YYYY-MM-DD') with a `lookback`-day lead-in.

    Output CSVs are named after the inputs, so the filename itself describes the
    run. Re-running identical inputs replaces the same files. Returns a summary
    dict including run_id and bare filenames.
    """
    os.makedirs(results_dir, exist_ok=True)

    # Normalize the VWAP-breach mode and tag it into the slug only for the
    # non-default 'close' variant, so existing 'high' run files keep their names.
    vwap_breach = 'close' if str(vwap_breach).lower() == 'close' else 'high'
    vw_tag = '_vwclose' if vwap_breach == 'close' else ''
    # Roll early-exit buffer (business days before FND/LTD). Tag it into the slug
    # only when non-zero, so existing run filenames are unchanged.
    exit_days_before = max(0, int(exit_days_before or 0))
    ex_tag = f'_x{exit_days_before}' if (roll and exit_days_before) else ''

    if breakout_type == 'max_n':
        n = int(max_positions) if max_positions else 0
        if n < 1:
            raise ValueError("breakout_type 'max_n' requires max_positions >= 1")
        bo_tag = f"max_n{n}"
    else:
        n = 1 if breakout_type == 'max_one' else None
        bo_tag = breakout_type

    if roll:
        # Roll-aware path: drive per contract over full history.
        root = str(symbol).split('.')[0]
        t0 = time.time()
        df_trades = run_backtest_rolled(root, breakout_type=breakout_type, lookback=lookback,
                                        max_positions=max_positions, vwap_breach=vwap_breach,
                                        blackout_days=blackout_days, exit_days_before=exit_days_before)
        duration = time.time() - t0
        if not df_trades.empty:
            et = pd.to_datetime(df_trades['entry_time'])
            win_start, win_end = et.min().strftime('%Y-%m-%d'), et.max().strftime('%Y-%m-%d')
        else:
            win_start = win_end = ''
        if run_id is None:
            run_id = f"{bo_tag}_lb{lookback}{vw_tag}{ex_tag}_roll_{win_start}_to_{win_end}"
    else:
        daily_file = os.path.join(BASE_DIR, f"{symbol}_daily.csv")
        if not os.path.exists(daily_file):
            raise FileNotFoundError(f"{daily_file} not found. Run aggregate_zl_data.py first.")

        df_daily = pd.read_csv(daily_file).sort_values('trading_day').reset_index(drop=True)

        # Apply the date window, keeping `lookback` prior days as lead-in.
        if start_date:
            idx = df_daily.index[df_daily['trading_day'] >= str(start_date)]
            if len(idx):
                df_daily = df_daily.iloc[max(0, idx[0] - lookback):].reset_index(drop=True)
        if end_date:
            df_daily = df_daily[df_daily['trading_day'] <= str(end_date)].reset_index(drop=True)

        win_start = df_daily['trading_day'].min()
        win_end = df_daily['trading_day'].max()

        if run_id is None:
            run_id = f"{bo_tag}_lb{lookback}{vw_tag}_{win_start}_to_{win_end}"

        t0 = time.time()
        df_trades = run_backtest(df_daily, symbol, breakout_type=breakout_type,
                                 lookback=lookback, max_positions=max_positions,
                                 vwap_breach=vwap_breach)
        duration = time.time() - t0

    base = f"{symbol}_{run_id}"
    trades_name = f"{base}_trades.csv"
    perf_name = f"{base}_performance.csv"
    excel_name = f"{base}.xlsx"
    df_metrics = calculate_metrics(df_trades, win_start or '2000-01-01', win_end or '2000-01-02')
    # CSV remains the canonical format the webpage reads (trades chart + table).
    df_trades.to_csv(os.path.join(results_dir, trades_name), index=False)
    df_metrics.to_csv(os.path.join(results_dir, perf_name), index=False)
    # Also store one Excel workbook per run (Trades + Performance sheets) for
    # offline use/download. Never let an Excel hiccup fail the run — the CSVs
    # (which drive the visualization) are already on disk.
    try:
        with pd.ExcelWriter(os.path.join(results_dir, excel_name), engine='openpyxl') as xl:
            (df_trades if not df_trades.empty else pd.DataFrame([{'note': 'no trades'}])
             ).to_excel(xl, sheet_name='Trades', index=False)
            df_metrics.to_excel(xl, sheet_name='Performance', index=False)
    except Exception as e:
        print(f"Excel export skipped for {base}: {e}")
        excel_name = None

    return {
        'run_id': run_id,
        'symbol': symbol, 'breakout_type': breakout_type, 'lookback': int(lookback),
        'max_positions': n, 'vwap_breach': vwap_breach, 'roll': bool(roll),
        'exit_days_before': exit_days_before,
        'trades': int(len(df_trades)),
        'start_date': str(win_start), 'end_date': str(win_end),
        'duration_sec': round(duration, 1),
        'trades_file': trades_name, 'metrics_file': perf_name,
        'excel_file': excel_name,
    }


def _contract_slug(name):
    """Filesystem-safe slug for an expiry_symbol (may contain spaces / '!')."""
    return re.sub(r'[^A-Za-z0-9._-]+', '_', str(name)).strip('_') or 'unknown'


def write_contract_trades(df_trades, symbol, results_dir=RESULTS_DIR):
    """Persist trades split per contract under
    results/<PRODUCT>/<expiry_symbol>/<PRODUCT>_<expiry_symbol>_trades.csv.

    In roll mode each trade carries its `contract` (expiry_symbol); otherwise the
    whole set is filed under the symbol. Returns the list of relative paths
    written (used by the API so the webpage can link/expose them)."""
    if df_trades is None or df_trades.empty:
        return []
    root = str(symbol).split('.')[0]
    if 'contract' in df_trades.columns:
        groups = list(df_trades.groupby('contract'))
    else:
        groups = [(symbol, df_trades)]
    written = []
    for contract, g in groups:
        slug = _contract_slug(contract)
        d = os.path.join(results_dir, root, slug)
        os.makedirs(d, exist_ok=True)
        fname = f"{root}_{slug}_trades.csv"
        g.to_csv(os.path.join(d, fname), index=False)
        written.append(f"{root}/{slug}/{fname}")
    return written


def read_product_result(symbol, results_dir=RESULTS_DIR):
    """Load a product's STORED trades from results/<PRODUCT>/<contract>/*.csv and
    return the same shape as run_backtest_inmemory (trades + metrics) so the
    webpage can display them instantly without recomputing or waiting on a run
    lock. Returns None when nothing is stored for the product yet."""
    import glob
    import calculate_financial_metrics
    root = str(symbol).split('.')[0]
    files = sorted(glob.glob(os.path.join(results_dir, root, '*', '*_trades.csv')))
    parts = []
    for f in files:
        try:
            d = pd.read_csv(f)
            if not d.empty:
                parts.append(d)
        except Exception:
            continue
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    if 'entry_time' in df.columns:
        df = df.sort_values('entry_time').reset_index(drop=True)
        et = pd.to_datetime(df['entry_time'], errors='coerce')
        win_start = et.min().strftime('%Y-%m-%d') if et.notna().any() else ''
        win_end = et.max().strftime('%Y-%m-%d') if et.notna().any() else ''
    else:
        win_start = win_end = ''
    metrics = calculate_financial_metrics.calculate_financial_performance_df(
        df, symbol, 'stored', win_start or '2000-01-01', win_end or '2000-01-02') or {}
    trade_rows = json.loads(df.fillna('').to_json(orient='records'))
    return {
        'symbol': symbol, 'breakout_type': 'stored', 'strategy': 'stored',
        'stored': True, 'trades': int(len(trade_rows)),
        'start_date': str(win_start), 'end_date': str(win_end),
        'metrics': metrics, 'trade_rows': trade_rows,
    }


def read_all_summaries(results_dir=RESULTS_DIR):
    """Per-product summary rows (symbol, trades, metrics) read from the stored
    per-contract CSVs — for the all-products comparison table when nothing is in
    memory (e.g. after a server restart)."""
    rows = []
    if not os.path.isdir(results_dir):
        return rows
    for root in sorted(os.listdir(results_dir)):
        if not os.path.isdir(os.path.join(results_dir, root)):
            continue
        res = read_product_result(f'{root}.c.0', results_dir)
        if not res:
            continue
        rows.append({'symbol': f'{root}.c.0', 'strategy': 'stored',
                     'trades': res['trades'], 'start_date': res['start_date'],
                     'end_date': res['end_date'], 'metrics': res['metrics']})
    return rows


def run_backtest_inmemory(symbol, breakout_type='max_unlimited', start_date=None, end_date=None,
                          lookback=3, max_positions=None, vwap_breach='high',
                          roll=False, blackout_days=3, exit_days_before=0, roll_carry=False,
                          save_dir=RESULTS_DIR):
    """Run a backtest and return the full result in memory — NOTHING is written
    to disk. Returns a JSON-serializable dict:

        {symbol, strategy, lookback, max_positions, vwap_breach, roll,
         exit_days_before, trades (count), start_date, end_date, duration_sec,
         metrics (financial-performance dict), trade_rows (list of trade dicts)}

    This is the data path the visualizer uses: compute on demand, serve as JSON,
    store no files. Mirrors run_and_save's logic without the CSV/Excel/manifest.
    """
    import calculate_financial_metrics

    vwap_breach = 'close' if str(vwap_breach).lower() == 'close' else 'high'
    exit_days_before = max(0, int(exit_days_before or 0))

    if breakout_type == 'max_n':
        npos = int(max_positions) if max_positions else 0
        if npos < 1:
            raise ValueError("breakout_type 'max_n' requires max_positions >= 1")
    else:
        npos = 1 if breakout_type == 'max_one' else None

    t0 = time.time()
    if roll:
        root = str(symbol).split('.')[0]
        df_trades = run_backtest_rolled(root, breakout_type=breakout_type, lookback=lookback,
                                        max_positions=max_positions, vwap_breach=vwap_breach,
                                        blackout_days=blackout_days, exit_days_before=exit_days_before,
                                        roll_carry=roll_carry)
        if not df_trades.empty:
            et = pd.to_datetime(df_trades['entry_time'])
            win_start, win_end = et.min().strftime('%Y-%m-%d'), et.max().strftime('%Y-%m-%d')
        else:
            win_start = win_end = ''
    else:
        daily_file = os.path.join(BASE_DIR, f"{symbol}_daily.csv")
        if not os.path.exists(daily_file):
            raise FileNotFoundError(f"{daily_file} not found. Run aggregate_zl_data.py first.")
        df_daily = pd.read_csv(daily_file).sort_values('trading_day').reset_index(drop=True)
        if start_date:
            idx = df_daily.index[df_daily['trading_day'] >= str(start_date)]
            if len(idx):
                df_daily = df_daily.iloc[max(0, idx[0] - lookback):].reset_index(drop=True)
        if end_date:
            df_daily = df_daily[df_daily['trading_day'] <= str(end_date)].reset_index(drop=True)
        win_start = df_daily['trading_day'].min() if not df_daily.empty else ''
        win_end = df_daily['trading_day'].max() if not df_daily.empty else ''
        df_trades = run_backtest(df_daily, symbol, breakout_type=breakout_type,
                                 lookback=lookback, max_positions=max_positions, vwap_breach=vwap_breach)
    duration = time.time() - t0

    metrics = calculate_financial_metrics.calculate_financial_performance_df(
        df_trades, symbol, breakout_type, win_start or '2000-01-01', win_end or '2000-01-02') or {}

    # Persist trades split per product/contract (results/<PRODUCT>/<expiry>/...csv)
    # while still returning everything in memory for the live display.
    files = write_contract_trades(df_trades, symbol, save_dir) if save_dir else []

    # JSON-safe trade rows: blanks for missing values (mirrors the old CSV the
    # webpage used to parse), and numpy types coerced to plain Python via to_json.
    if df_trades.empty:
        trade_rows = []
    else:
        trade_rows = json.loads(df_trades.fillna('').to_json(orient='records'))

    return {
        'symbol': symbol, 'breakout_type': breakout_type, 'strategy': breakout_type,
        'lookback': int(lookback), 'max_positions': npos, 'vwap_breach': vwap_breach,
        'roll': bool(roll), 'exit_days_before': exit_days_before,
        'roll_carry': bool(roll_carry),
        'trades': int(len(trade_rows)),
        'start_date': str(win_start), 'end_date': str(win_end),
        'duration_sec': round(duration, 1),
        'metrics': metrics, 'trade_rows': trade_rows, 'files': files,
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
