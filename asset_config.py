"""
Asset configuration — point values (dollars per 1 full point move) for all
supported futures symbols.  Single source of truth used by every strategy.
"""

ASSET_POINT_VALUES: dict[str, float] = {
    # ── Equity Index Futures ──────────────────────────────────────────
    "CME_MINI_NQ1!":       20.0,
    "CME_MINI_ES1!":       50.0,
    "CME_MINI_RTY1!":      50.0,
    "CBOT_MINI_YM1!":       5.0,

    # ── Energy ────────────────────────────────────────────────────────
    "NYMEX_CL1!":        1000.0,     # Crude Oil
    "NYMEX_NG1!":       10000.0,     # Natural Gas

    # ── Metals ────────────────────────────────────────────────────────
    "COMEX_GC1!":         100.0,     # Gold
    "COMEX_SI1!":        5000.0,     # Silver
    "COMEX_HG1!":       25000.0,     # Copper

    # ── Grains & Softs ────────────────────────────────────────────────
    "CBOT_ZC1!":           50.0,     # Corn
    "CBOT_ZW1!":           50.0,     # Wheat
    "CBOT_ZS1!":           50.0,     # Soybeans
    "CBOT_ZL1!":          600.0,     # Soybean Oil
    "CBOT_ZM1!":          100.0,     # Soybean Meal
    "CBOT_KE1!":           50.0,     # KC Wheat

    # ── FX Futures ────────────────────────────────────────────────────
    "CME_6E1!":        125000.0,     # Euro FX
    "CME_6B1!":         62500.0,     # British Pound
    "CME_6J1!":      12500000.0,     # Japanese Yen
    "CME_6A1!":        100000.0,     # Australian Dollar
    "CME_6C1!":        100000.0,     # Canadian Dollar
    "CME_6S1!":        125000.0,     # Swiss Franc
    "CME_6N1!":        100000.0,     # NZD
    "CME_6M1!":        500000.0,     # MXN

    # ── Bonds ─────────────────────────────────────────────────────────
    "CBOT_ZB1!":         1000.0,     # 30Y Bond
    "CBOT_ZN1!":         1000.0,     # 10Y Note
    "CBOT_MINI_10Y1!":   1000.0,     # Mini 10Y

    # ── Crypto ────────────────────────────────────────────────────────
    "CME_BTC1!":            5.0,     # Bitcoin (CME)
    "CME_ETH1!":           50.0,     # Ether (CME)
    "BINANCE_BTCUSDT.P":    1.0,     # Bitcoin Perp (Binance)
    "BINANCE_ETHUSDT.P":    1.0,     # Ether Perp (Binance)
    "BINANCE_SOLUSDT.P":    1.0,     # Solana Perp (Binance)
    "BINANCE_XRPUSDT.P":    1.0,     # XRP Perp (Binance)
    "BINANCE_BNBUSDT.P":    1.0,     # BNB Perp (Binance)
    "BINANCE_DOGEUSDT.P":   1.0,     # DOGE Perp (Binance)
    "BINANCE_LTCUSDT.P":    1.0,     # LTC Perp (Binance)
    "BINANCE_TRXUSDT.P":    1.0,     # TRX Perp (Binance)
    "BINANCE_ENAUSDT.P":    1.0,     # ENA Perp (Binance)
    "BINANCE_1000PEPEUSDT.P": 1.0,   # 1000PEPE Perp (Binance)

    # ── Livestock ─────────────────────────────────────────────────────
    "CME_GF1!":           500.0,     # Feeder Cattle
    "CME_HE1!":           400.0,     # Lean Hogs
    "CME_LE1!":           400.0,     # Live Cattle

    # ── European / Other ─────────────────────────────────────────────
    "EUREX_FDAX1!":        25.0,     # DAX
    "EUREX_DLY_FDAX1!":    25.0,     # DAX (DLY_ variant in data files)
    "ICEUS_DLY_CC1!":      10.0,     # Cocoa
    "ICEUS_DLY_KC1!":     375.0,     # Coffee
    "ICEUS_DLY_SB1!":    1120.0,     # Sugar
    "ICEUS_DLY_RS1!":    1000.0,     # Canola
    "EURONEXT_DLY_EBM1!":   1.0,     # Milling Wheat (placeholder)
    "EURONEXT_DLY_ECO1!":   1.0,     # Rapeseed (placeholder)
    "MYX_DLY_FCPO1!":       1.0,     # Palm Oil (placeholder)
}


ASSET_TICK_SIZES: dict[str, float] = {
    # ── Equity Index Futures ──────────────────────────────────────────
    "CME_MINI_NQ1!":          0.25,
    "CME_MINI_ES1!":          0.25,
    "CME_MINI_RTY1!":         0.10,
    "CBOT_MINI_YM1!":         1.0,

    # ── Energy ────────────────────────────────────────────────────────
    "NYMEX_CL1!":             0.01,
    "NYMEX_NG1!":             0.001,

    # ── Metals ────────────────────────────────────────────────────────
    "COMEX_GC1!":             0.10,
    "COMEX_SI1!":             0.005,
    "COMEX_HG1!":             0.0005,

    # ── Grains & Softs ────────────────────────────────────────────────
    "CBOT_ZC1!":              0.25,
    "CBOT_ZW1!":              0.25,
    "CBOT_ZS1!":              0.25,
    "CBOT_ZL1!":              0.01,
    "CBOT_ZM1!":              0.10,
    "CBOT_KE1!":              0.25,

    # ── FX Futures ────────────────────────────────────────────────────
    "CME_6E1!":               0.00005,
    "CME_6B1!":               0.0001,
    "CME_6J1!":               0.0000005,
    "CME_6A1!":               0.00005,
    "CME_6C1!":               0.00005,
    "CME_6S1!":               0.0001,
    "CME_6N1!":               0.0001,
    "CME_6M1!":               0.000025,    # CME 6M real tick = $12.50

    # ── Bonds ─────────────────────────────────────────────────────────
    "CBOT_ZB1!":              0.03125,    # 1/32
    "CBOT_ZN1!":              0.015625,   # 1/64
    "CBOT_MINI_10Y1!":        0.015625,

    # ── Crypto (CME) ──────────────────────────────────────────────────
    "CME_BTC1!":              5.0,
    "CME_ETH1!":              0.50,

    # ── Crypto Perps (Binance) — small defaults ──────────────────────
    "BINANCE_BTCUSDT.P":      0.10,
    "BINANCE_ETHUSDT.P":      0.01,
    "BINANCE_SOLUSDT.P":      0.001,
    "BINANCE_XRPUSDT.P":      0.0001,
    "BINANCE_BNBUSDT.P":      0.01,
    "BINANCE_DOGEUSDT.P":     0.00001,
    "BINANCE_LTCUSDT.P":      0.01,
    "BINANCE_TRXUSDT.P":      0.00001,
    "BINANCE_ENAUSDT.P":      0.0001,
    "BINANCE_1000PEPEUSDT.P": 0.000001,

    # ── Livestock ─────────────────────────────────────────────────────
    "CME_GF1!":               0.025,
    "CME_HE1!":               0.025,
    "CME_LE1!":               0.025,

    # ── European / Other ─────────────────────────────────────────────
    "EUREX_FDAX1!":           0.5,
    "EUREX_DLY_FDAX1!":       0.5,
    "ICEUS_DLY_CC1!":         1.0,
    "ICEUS_DLY_KC1!":         0.05,
    "ICEUS_DLY_SB1!":         0.01,
    "ICEUS_DLY_RS1!":         0.10,
    "EURONEXT_DLY_EBM1!":     0.25,
    "EURONEXT_DLY_ECO1!":     0.25,
    "MYX_DLY_FCPO1!":         1.0,
}


def normalize_symbol(symbol: str) -> str:
    """Strip ``_DL_`` / ``_DLY_`` infixes from TradingView export names.

    The 60m and 1W CSV filenames use prefixes like ``CME_DL_6E1!`` or
    ``CBOT_MINI_DL_NQ1!`` while the canonical symbol is ``CME_6E1!`` /
    ``CME_MINI_NQ1!``.  This function returns the canonical form.

    Examples::

        CBOT_DL_ZB1!       → CBOT_ZB1!
        CME_MINI_DL_NQ1!   → CME_MINI_NQ1!
        EUREX_DLY_FDAX1!   → EUREX_FDAX1!   (but we store with DLY_)
        BINANCE_BTCUSDT.P  → BINANCE_BTCUSDT.P  (no change)
    """
    # Only strip _DL_ (not _DLY_ which is part of the canonical name
    # for ICEUS/EURONEXT/MYX symbols that are stored WITH _DLY_)
    if "_DL_" in symbol and "_DLY_" not in symbol:
        symbol = symbol.replace("_DL_", "_")
    return symbol


def get_point_value(symbol: str) -> float:
    """Return the dollar-per-point multiplier for *symbol*.

    Tries the raw symbol first, then the normalised form (without _DL_).
    Falls back to 1.0 with a warning if the symbol is unknown.
    """
    pv = ASSET_POINT_VALUES.get(symbol)
    if pv is not None:
        return pv
    # Try normalised form
    norm = normalize_symbol(symbol)
    pv = ASSET_POINT_VALUES.get(norm)
    if pv is not None:
        return pv
    print(f"  ⚠ {symbol} not in ASSET_POINT_VALUES — defaulting to $1/point")
    return 1.0


def get_tick_size(symbol: str) -> float:
    """Return the minimum price increment for *symbol*.

    Tries the raw symbol first, then the normalised form.  Returns 0.0
    (no tick offset) for unknown symbols.
    """
    ts = ASSET_TICK_SIZES.get(symbol)
    if ts is not None:
        return ts
    norm = normalize_symbol(symbol)
    ts = ASSET_TICK_SIZES.get(norm)
    if ts is not None:
        return ts
    return 0.0


# ─────────────────────────────────────────────────────────────────────────
# Adapter for this project's QuestDB `futures_1m` symbols, which use the
# continuous-contract form `<ROOT>.c.0` / `<ROOT>.c.1` (e.g. 'GC.c.0', 'ZL.c.1')
# rather than the TradingView names that key ASSET_POINT_VALUES above. We map
# by the ROOT ticker (the part of each TV key just before the trailing '1!').
# ─────────────────────────────────────────────────────────────────────────
_ROOT_POINT_VALUES = None


def _root_point_values() -> dict:
    """Build {root_ticker -> point_value} from ASSET_POINT_VALUES once."""
    global _ROOT_POINT_VALUES
    if _ROOT_POINT_VALUES is None:
        m = {}
        for key, val in ASSET_POINT_VALUES.items():
            if key.endswith("1!"):
                root = key[:-2].split("_")[-1]   # 'COMEX_GC1!' -> 'GC'
                m.setdefault(root, val)
        _ROOT_POINT_VALUES = m
    return _ROOT_POINT_VALUES


def point_value_for_dataset_symbol(symbol: str) -> float:
    """Dollar-per-point for a futures_1m symbol like 'GC.c.0' / 'ZL.c.1'.

    Resolves by the root ticker before '.c.'. Falls back to 1.0 (with a
    warning) for an unrecognised root.
    """
    root = str(symbol).split(".")[0]
    pv = _root_point_values().get(root)
    if pv is not None:
        return pv
    print(f"  ⚠ {symbol} (root '{root}') not in ASSET_POINT_VALUES — defaulting to $1/point")
    return 1.0


_ROOT_EXCHANGES = None


def _root_exchanges() -> dict:
    """Build {root_ticker -> exchange} from ASSET_POINT_VALUES keys once.
    e.g. 'COMEX_GC1!' -> {'GC': 'COMEX'}, 'CME_MINI_ES1!' -> {'ES': 'CME'}."""
    global _ROOT_EXCHANGES
    if _ROOT_EXCHANGES is None:
        m = {}
        for key in ASSET_POINT_VALUES:
            if key.endswith("1!"):
                root = key[:-2].split("_")[-1]   # 'CME_MINI_ES1!' -> 'ES'
                exch = key.split("_")[0]         # 'CME_MINI_ES1!' -> 'CME'
                m.setdefault(root, exch)
        _ROOT_EXCHANGES = m
    return _ROOT_EXCHANGES


def exchange_for_dataset_symbol(symbol: str) -> str:
    """Exchange code for a futures_1m symbol (e.g. 'GC.c.0' -> 'COMEX')."""
    root = str(symbol).split(".")[0]
    return _root_exchanges().get(root, "")


def label_for_dataset_symbol(symbol: str) -> str:
    """Display label '<EXCHANGE>_<ROOT>' for a futures_1m symbol, with the
    '.c.0' continuous suffix dropped (e.g. 'GC.c.0' -> 'COMEX_GC')."""
    root = str(symbol).split(".")[0]
    exch = _root_exchanges().get(root)
    return f"{exch}_{root}" if exch else root
