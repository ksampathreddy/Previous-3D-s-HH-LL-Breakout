"""
Contract-roll calendar + per-contract data sourcing for the breakout backtest.

Each bar in `futures_1m` carries `expiry_symbol` — the real underlying contract
it represents (e.g. 'ZLH4' = ZL, H=Mar, 2024; 'KC  FMH0025!' = Coffee H; or
'FDAX SI 20250321 CS' with the expiry date embedded). Two continuous series
exist per product, `<ROOT>.c.0` (front) and `<ROOT>.c.1` (next), but coverage is
uneven — for ICE coffee/cocoa the `.c.0` series is nearly empty and the history
lives in `.c.1`. So a contract's bars are recovered by filtering `.c.0 ∪ .c.1`
on its `expiry_symbol`, and the roll SCHEDULE is built from each contract's
delivery month (parsed from `expiry_symbol`) + exchange rules — NOT from the
(sometimes empty) `.c.0` windows.

Per product the strategy must be flat by a STOP date:
  * physically-delivered (CME) → First Notice Day (FND)
  * cash / FX / energy / ICE / livestock → Last Trade Day (LTD)
The exact rule per product is in STOP_RULES, evaluated against the product's
observed trading-day calendar (the UTC dates present in its data), so the math
is exchange-correct without an external holiday list.
"""
import os
import re
import bisect
from datetime import date, timedelta

import pandas as pd

import questdb_api
import qdb_config

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MONTH_CODE = {'F': 1, 'G': 2, 'H': 3, 'J': 4, 'K': 5, 'M': 6,
              'N': 7, 'Q': 8, 'U': 9, 'V': 10, 'X': 11, 'Z': 12}

# Per-root stop rule = (kind, n). The STOP date is when the strategy force-closes
# and rolls; entries stop `blackout_days` before it.
#   'fnd'                -> First Notice Day = last trading day before the 1st of
#                           the delivery month (CME physicals + ICE sugar).
#   '3rd_fri'            -> 3rd Friday of the delivery month (cash index).
#   'fdax'               -> the expiry date embedded in the symbol (Eurex DAX).
#   'fx'                 -> n trading days before the 3rd Wednesday (FX).
#   'cl'                 -> 3 td before the 25th of the month preceding delivery.
#   'ng'                 -> n td before the 1st of the delivery month.
#   'last_bd'            -> last trading day of the delivery month (Live Cattle).
#   'last_thu'           -> last Thursday of the delivery month (Feeder Cattle).
#   'nth_bd'             -> n-th trading day of the delivery month (Lean Hogs).
#   'nbd_before_lastbd'  -> n td before the last trading day of the delivery
#                           month (ICE coffee/cocoa LTD).
STOP_RULES = {
    'GC': ('fnd', 0), 'SI': ('fnd', 0), 'HG': ('fnd', 0),
    'ZN': ('fnd', 0), 'ZB': ('fnd', 0),
    'ZC': ('fnd', 0), 'ZW': ('fnd', 0), 'KE': ('fnd', 0), 'ZL': ('fnd', 0),
    'SB': ('fnd', 0),
    'ES': ('3rd_fri', 0), 'NQ': ('3rd_fri', 0), 'YM': ('3rd_fri', 0), 'RTY': ('3rd_fri', 0),
    'FDAX': ('fdax', 0),
    # FX: terminates 2 business days before the 3rd Wednesday (per expiry.md, all
    # currencies including 6C/6M).
    '6E': ('fx', 2), '6B': ('fx', 2), '6J': ('fx', 2), '6A': ('fx', 2), '6S': ('fx', 2), '6N': ('fx', 2),
    '6C': ('fx', 2), '6M': ('fx', 2),
    'CL': ('cl', 3), 'NG': ('ng', 3),
    # Live Cattle FND = first business day following the first Friday of the
    # contract month (CME Rule 10104.A) — physical, so exit before it.
    'LE': ('fbd_after_fri', 0), 'GF': ('last_thu', 0), 'HE': ('nth_bd', 10),
    'KC': ('nbd_before_lastbd', 8), 'CC': ('nbd_before_lastbd', 11),
}

# Human-readable stop description per kind (for docs).
STOP_DESC = {
    'fnd': 'FND — last trading day before the 1st of the delivery month',
    '3rd_fri': 'LTD — 3rd Friday of the delivery month',
    'fdax': 'LTD — embedded expiry date (3rd Friday, Xetra)',
    'fx': 'LTD — {n} business day(s) before the 3rd Wednesday',
    'cl': 'LTD — 3 business days before the 25th of the month preceding delivery',
    'ng': 'LTD — {n} business days before the 1st of the delivery month',
    'last_bd': 'LTD — last business day of the delivery month',
    'fbd_after_fri': 'FND — first business day following the first Friday of the delivery month',
    'last_thu': 'LTD — last Thursday of the delivery month',
    'nth_bd': 'LTD — {n}th business day of the delivery month',
    'nbd_before_lastbd': 'LTD — {n} business days before the last business day of the delivery month',
}

# Caches (cleared per product by callers so memory stays bounded).
_CONTRACT_1M_CACHE = {}      # (root, contract) -> {date: per-day DataFrame w/ vwap}
_PRODUCT = {}                # root -> {'calendar': [date], 'spans': {contract: (first_ts, last_ts)}}


# --------------------------------------------------------------------------
# Data loading (one query per product) — also yields the calendar + spans.
# --------------------------------------------------------------------------
# On-disk cache of the fully-processed per-product 1m data (pickle). The QuestDB
# fetch + parse + VWAP of millions of bars is the dominant cost, so re-runs read
# this instead. Delete this folder to force a fresh pull from QuestDB.
CACHE_DIR = os.environ.get('BSPL_1M_CACHE') or os.path.join(BASE_DIR, '.cache_1m')


def _processed_1m(root):
    """Fully-processed 1m DataFrame for a product (ts, OHLCV, expiry_symbol,
    trading_day_mapped, vwap), cached on disk so re-runs skip the QuestDB
    fetch/parse/VWAP. Returns an empty DataFrame when the product has no data."""
    cf = os.path.join(CACHE_DIR, f'{root}.pkl')
    if os.path.exists(cf):
        try:
            return pd.read_pickle(cf)
        except Exception:
            pass   # corrupt/old cache -> fall through and rebuild
    q = (f"select ts, open, high, low, close, volume, expiry_symbol from futures_1m "
         f"where symbol in ('{root}.c.0', '{root}.c.1') order by ts")
    df = qdb_config.exp_csv(q)
    if df.empty:
        return df
    df['ts'] = pd.to_datetime(df['ts'], utc=True)
    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    df = df.dropna(subset=['open', 'high', 'low', 'close', 'expiry_symbol'])
    # Drop zero/negative-price bars (data glitches in some ICE softs series) —
    # they otherwise corrupt the contract's daily lows and cause fake ~0 fills.
    df = df[(df[['open', 'high', 'low', 'close']] > 0).all(axis=1)]
    df['expiry_symbol'] = df['expiry_symbol'].astype(str)
    df = df.drop_duplicates(subset=['ts', 'expiry_symbol']).sort_values('ts')
    df['trading_day_mapped'] = df['ts'].dt.date
    # Intraday anchored VWAP, reset per (contract, UTC day).
    tp = (df['high'] + df['low'] + df['close']) / 3.0
    pv = tp * df['volume']
    keys = [df['expiry_symbol'], df['trading_day_mapped']]
    df['vwap'] = pv.groupby(keys).cumsum() / df['volume'].groupby(keys).cumsum()
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        df.to_pickle(cf)
    except Exception:
        pass   # caching is best-effort; never fail the run over it
    return df


def _load_product(root):
    if root in _PRODUCT:
        return
    df = _processed_1m(root)
    if df is None or df.empty:
        _PRODUCT[root] = {'calendar': [], 'spans': {}}
        return

    spans = {}
    for contract, cdf in df.groupby('expiry_symbol'):
        _CONTRACT_1M_CACHE[(root, str(contract))] = {d: g for d, g in cdf.groupby('trading_day_mapped')}
        spans[str(contract)] = (cdf['ts'].iloc[0], cdf['ts'].iloc[-1])
    calendar = sorted(df['trading_day_mapped'].unique())
    _PRODUCT[root] = {'calendar': calendar, 'spans': spans}


def load_contract_1m(root, contract):
    key = (root, contract)
    if key not in _CONTRACT_1M_CACHE:
        _load_product(root)
    return _CONTRACT_1M_CACHE.get(key, {})


def daily_from_1m(by_day):
    """Per-contract daily OHLCV (for the breakout trigger/stop levels)."""
    rows = []
    for day in sorted(by_day.keys()):
        g = by_day[day]
        if g.empty:
            continue
        rows.append({
            'trading_day': day.strftime('%Y-%m-%d'),
            'open': float(g['open'].iloc[0]), 'high': float(g['high'].max()),
            'low': float(g['low'].min()), 'close': float(g['close'].iloc[-1]),
            'volume': float(g['volume'].sum()),
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# Expiry-symbol parsing -> (delivery_year, delivery_month) [+ explicit date].
# --------------------------------------------------------------------------
def _parse_month(contract):
    """Return (month_number, explicit_date_or_None) from an expiry symbol."""
    s = contract.strip()
    m = re.search(r'(\d{8})', s)                      # Eurex: ...20250321...
    if m:
        d = m.group(1)
        try:
            return int(d[4:6]), date(int(d[0:4]), int(d[4:6]), int(d[6:8]))
        except ValueError:
            pass
    m = re.search(r'FM([FGHJKMNQUVXZ])\d', s)          # ICE: 'KC  FMH0025!'
    if m:
        return MONTH_CODE[m.group(1)], None
    m = re.search(r'([FGHJKMNQUVXZ])(\d{1,2})!?$', s)  # standard: 'ESH4','GCF1'
    if m:
        return MONTH_CODE[m.group(1)], None
    return None, None


def _delivery(contract, last_ts):
    """(delivery_year, delivery_month) — month from the code, year chosen so the
    delivery month sits closest to the contract's last observed bar."""
    month, explicit = _parse_month(contract)
    if explicit is not None:
        return explicit.year, explicit.month
    if month is None:
        return None
    ld = last_ts.date()
    best = None
    for y in (ld.year - 1, ld.year, ld.year + 1):
        dist = abs((date(y, month, 15) - ld).days)
        if best is None or dist < best[0]:
            best = (dist, y)
    return best[1], month


# --------------------------------------------------------------------------
# Trading-calendar helpers (operate on a sorted list of date objects).
# --------------------------------------------------------------------------
def _on_or_before(d, cal):
    i = bisect.bisect_right(cal, d)
    return cal[i - 1] if i > 0 else cal[0]


def _last_td_before(d, cal):
    i = bisect.bisect_left(cal, d)
    return cal[i - 1] if i > 0 else cal[0]


def _nth_td_before(d, n, cal):
    """The n-th trading day strictly before d."""
    i = bisect.bisect_left(cal, d)
    return cal[max(0, i - n)]


def _first_td_after(d, cal):
    """The first trading day strictly after d."""
    i = bisect.bisect_right(cal, d)
    return cal[i] if i < len(cal) else cal[-1]


def _month_days(y, m, cal):
    return [d for d in cal if d.year == y and d.month == m]


def _last_td_in_month(y, m, cal):
    days = _month_days(y, m, cal)
    return days[-1] if days else None


def _nth_td_in_month(y, m, n, cal):
    days = _month_days(y, m, cal)
    return days[n - 1] if len(days) >= n else (days[-1] if days else None)


def _weekday_nth(y, m, weekday, nth):
    """Calendar date of the nth given weekday (0=Mon..6=Sun) in month."""
    d = date(y, m, 1)
    offset = (weekday - d.weekday()) % 7
    return d + timedelta(days=offset + 7 * (nth - 1))


def _weekday_last(y, m, weekday):
    if m == 12:
        nxt = date(y + 1, 1, 1)
    else:
        nxt = date(y, m + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _stop_date(root, contract, last_ts, cal):
    """Compute the stop (FND/LTD) date for a contract on the product's calendar."""
    deliv = _delivery(contract, last_ts)
    if deliv is None:
        return None
    dy, dm = deliv
    kind, n = STOP_RULES.get(root, ('fnd', 0))

    if kind == 'fdax':
        _, explicit = _parse_month(contract)
        return _on_or_before(explicit, cal) if explicit else _on_or_before(_weekday_nth(dy, dm, 4, 3), cal)
    if kind == 'fnd':
        return _last_td_before(date(dy, dm, 1), cal)
    if kind == '3rd_fri':
        return _on_or_before(_weekday_nth(dy, dm, 4, 3), cal)        # Friday=4
    if kind == 'fx':
        wed = _weekday_nth(dy, dm, 2, 3)                            # 3rd Wednesday
        return _nth_td_before(wed, n, cal)                         # n business days before it
    if kind == 'cl':
        pm_y, pm = (dy - 1, 12) if dm == 1 else (dy, dm - 1)        # month before delivery
        return _nth_td_before(date(pm_y, pm, 25), n, cal)          # n bd before the 25th
    if kind == 'ng':
        return _nth_td_before(date(dy, dm, 1), n, cal)
    if kind == 'last_bd':
        return _last_td_in_month(dy, dm, cal)
    if kind == 'fbd_after_fri':
        first_fri = _weekday_nth(dy, dm, 4, 1)              # 1st Friday (Friday=4)
        return _first_td_after(first_fri, cal)             # first business day after it
    if kind == 'last_thu':
        return _on_or_before(_weekday_last(dy, dm, 3), cal)         # Thursday=3
    if kind == 'nth_bd':
        return _nth_td_in_month(dy, dm, n, cal)
    if kind == 'nbd_before_lastbd':
        last_bd = _last_td_in_month(dy, dm, cal)
        return _nth_td_before(last_bd, n, cal) if last_bd else None
    return _last_td_before(date(dy, dm, 1), cal)


# --------------------------------------------------------------------------
# Roll schedule.
# --------------------------------------------------------------------------
def build_schedule(root, blackout_days=3, exit_days_before=0):
    """Ordered roll schedule: list of dicts (oldest first) with
    contract, activation, blackout, stop, official_stop.

    Entries are allowed on [activation, blackout); every open position is
    force-closed at `stop`. `stop` is `exit_days_before` business days before the
    contract's official close (`official_stop` = FND for physically-delivered
    products, else LTD) so positions are flat ahead of delivery. With
    exit_days_before=0, `stop` == `official_stop` (force-close on the official
    date). `blackout` is `blackout_days` business days before `stop`."""
    _load_product(root)
    info = _PRODUCT.get(root, {})
    cal = info.get('calendar') or []
    spans = info.get('spans') or {}
    if not cal or not spans:
        return []
    # Business-day calendar = weekdays present in the data. Excludes weekend
    # (Sunday-evening) sessions so "N business days before X" math is exchange-
    # correct, and excludes holidays (absent from the data) automatically.
    cal_bd = [d for d in cal if d.weekday() < 5]
    if not cal_bd:
        cal_bd = cal
    cal_set = set(cal_bd)

    items = []
    for contract, (first_ts, last_ts) in spans.items():
        official_stop = _stop_date(root, contract, last_ts, cal_bd)
        if official_stop is None:
            continue
        # Snap to a real business day within coverage.
        if official_stop not in cal_set:
            official_stop = _on_or_before(official_stop, cal_bd)
        items.append({'contract': contract, 'first': first_ts.date(),
                      'last': last_ts.date(), 'official_stop': official_stop})
    # Order by official stop (the roll sequence), then tile activation = prev
    # force-close so the next contract takes over exactly when we roll out.
    items.sort(key=lambda x: x['official_stop'])

    segs = []
    prev_stop = None
    for it in items:
        activation = prev_stop if prev_stop is not None else it['first']
        # Force-close `exit_days_before` business days before the official close
        # (FND/LTD) so positions are flat ahead of delivery; 0 == on the date.
        if exit_days_before > 0:
            stop = _nth_td_before(it['official_stop'], exit_days_before, cal_bd)
        else:
            stop = it['official_stop']
        # Skip contracts whose entire window is in the past relative to the
        # previous roll (degenerate/overlapping continuous labels).
        if stop <= activation:
            prev_stop = max(prev_stop, stop) if prev_stop else stop
            continue
        blackout = _nth_td_before(stop, blackout_days, cal_bd)
        segs.append({'contract': it['contract'], 'activation': activation,
                     'blackout': blackout, 'stop': stop,
                     'official_stop': it['official_stop']})
        prev_stop = stop
    return segs


def stop_rule_text(root):
    kind, n = STOP_RULES.get(root, ('fnd', 0))
    return STOP_DESC.get(kind, kind).format(n=n)


def clear_cache():
    _CONTRACT_1M_CACHE.clear()
    _PRODUCT.clear()
