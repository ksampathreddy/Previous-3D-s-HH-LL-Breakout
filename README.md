# Futures Breakout Backtester + Visualizer

A roll-aware backtesting engine and interactive web dashboard for a previous‑N‑day
high/low **breakout** strategy on futures, across 30 products (metals, grains,
energy, FX, index, softs, livestock). It trades **contract‑by‑contract**, closes
positions **before each contract's First Notice Day** to avoid physical delivery,
and serves everything through a TradingView‑style chart.

---

## What it does

- **Strategy:** on each trading day, the breakout trigger/stop levels come from the
  previous `lookback` days' highs/lows. Entry is a two‑step signal: price breaches
  the breakout trigger, then breaches the 1‑minute VWAP (intrabar `high` mode or
  next‑bar `close` mode). Exit is a trailing stop‑loss (no take‑profit).
- **Roll‑aware:** each underlying contract (`expiry_symbol`, e.g. `KEH6`) is traded
  on its **own bars**, with breakout levels/VWAP computed per contract. Positions
  are **force‑closed N business days before** that contract's official close, then
  the strategy rolls to the next contract.
- **Delivery avoidance:** the "official close" is each product's rule from
  [`expiry.md`](expiry.md) — **First Notice Day (FND)** for physically‑delivered
  products, **Last Trade Day (LTD)** for cash/FX/index. The N‑days buffer is set
  from the webpage ("Exit before close").
- **Position‑carry rollover (optional):** when a position is force‑closed at the
  roll, an equivalent **same‑bias** position is re‑opened in the next contract,
  with the stop‑loss computed on that next contract.
- **Visualizer:** candles + VWAP + breakout levels, trade markers, per‑contract
  FND/Close lines, equity curve, metrics, and a 30‑product comparison table.

---

## Architecture

| File | Role |
|---|---|
| `visualize.py` | HTTP server + JSON API; runs backtests in memory, serves the dashboard |
| `visualizer.html` | Single‑page dashboard (lightweight‑charts) |
| `backtest_strategy.py` | Core backtest: per‑day breakout, VWAP entry, trailing SL, roll driver, position‑carry |
| `contract_roll.py` | Roll schedule per product: parses delivery month, applies `STOP_RULES` (expiry.md), computes activation/blackout/force‑close per contract; 1m data cache |
| `questdb_api.py` | Candle/indicator queries from QuestDB (`futures_1m`), per‑contract candles, contract list |
| `calculate_financial_metrics.py` | USD P&L, win rate, profit factor, drawdown, Sharpe |
| `asset_config.py` | Per‑product point values + exchange labels (`COMEX_GC`, `CME_ES`, …) |
| `expiry.md` | Reference table of FND/LTD/roll rules per product (source of `STOP_RULES`) |

### Data model
QuestDB table `futures_1m` holds 1‑minute bars. Each product has two continuous
series, `<ROOT>.c.0` (front) and `<ROOT>.c.1` (next); a real contract's bars are
recovered by filtering `.c.0 ∪ .c.1` on `expiry_symbol`. The roll schedule is built
from each contract's delivery month + exchange rules, **not** from the (sometimes
empty) `.c.0` windows.

---

## Setup

Requires Python 3.9+ and a reachable QuestDB with the `futures_1m` table.

```bash
pip install pandas numpy requests openpyxl
```

Environment variables (defaults shown):

| Var | Default | Purpose |
|---|---|---|
| `QUESTDB_URL` | `http://localhost:9000` | QuestDB REST endpoint |
| `QUESTDB_USER` / `QUESTDB_PASSWORD` | — | Basic auth (QuestDB Cloud / secured) |
| `PORT` | `8000` | Dashboard port |
| `HEADLESS` | — | Set to skip auto‑opening a browser (PaaS) |
| `RESULTS_DIR` | `./results` | Where per‑contract trade CSVs are written |
| `BSPL_1M_CACHE` | `./.cache_1m` | On‑disk cache of processed 1m data |

---

## Run

```bash
# Windows
set HEADLESS=1 && set PORT=8000 && python visualize.py
# then open http://localhost:8000/visualizer.html
```

### Dashboard controls
- **Symbol** — product, shown as `Exchange_Product` (e.g. `COMEX_SI`). "All products"
  opens the comparison table.
- **Entries** — max concurrent positions (`Unlimited` = pyramiding; `N` = cap).
- **Prev days** — breakout lookback.
- **VWAP breach** — `Min High/Low` (intrabar) or `Min Close` (next‑bar fill).
- **Roll‑aware** — trade contract‑by‑contract with delivery avoidance (vs the old
  continuous‑series backtest).
- **Exit before close** — force‑close N business days before each contract's FND/LTD.
- **Carry position on roll** — re‑open same‑bias position in the next contract.
- **▶ Run Strategy** — compute (single product = a few seconds; "All products" = sweep).

On the chart, the orange **contract codes are clickable** (open that contract's own
bars); red **FND** and green **Close** lines mark each contract's delivery dates.

---

## Outputs

Per run, trades are written to `results/<PRODUCT>/<expiry_symbol>/<PRODUCT>_<expiry>_trades.csv`
(e.g. `results/KE/KEH6/KE_KEH6_trades.csv`). The dashboard reads stored trades
instantly and recomputes on demand. Excel/CSV of the current view can be downloaded
from the Trades panel (generated in memory).

Trade columns: `symbol, position, entry_time, entry_price, entry_level, exit_time,
exit_price, exit_reason (SL/ROLL), sl_price, profit, pnl, duration_days, contract`.

---

## API (served by `visualize.py`)

| Endpoint | Purpose |
|---|---|
| `/api/symbols` | products + `Exchange_Product` labels |
| `/api/candles?symbol&tf&contract` | OHLCV + indicators (optionally a single contract's bars) |
| `/api/contracts?symbol` | a product's contracts |
| `/api/schedule?symbol&exit_days` | per‑contract FND + force‑close dates |
| `/api/run` / `/api/run_all` | start a single / all‑products backtest |
| `/api/run_status` | progress of the current run |
| `/api/result` / `/api/result_all` | last single / all‑products result |
| `/api/result_files?symbol` | a product's stored trades from disk |
| `/api/export?fmt=csv\|xlsx` | download the current result |

---

## Performance

The 1‑minute data load (millions of bars per product) is the bottleneck, so the
processed per‑product data is cached on disk (pickle) in `.cache_1m/`. This cuts a
typical product's data load from ~40–90 s to ~3–7 s (≈8–12× faster re‑runs). Delete
`.cache_1m/` to force a fresh pull from QuestDB.

---

## Notes

- Items in `expiry.md` marked *"verify"* / *"per official calendar"* should be
  confirmed against current exchange specs before production use.
- `run_roll_sweep.py` is a CLI batch runner (writes the legacy flat result files);
  the dashboard uses the in‑memory + per‑contract‑folder path instead.
