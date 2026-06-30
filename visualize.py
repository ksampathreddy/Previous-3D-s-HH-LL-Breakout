import os
import io
import sys
import json
import webbrowser
import http.server
import socketserver
import threading
import time
import urllib.parse
from datetime import datetime

import questdb_api
import backtest_strategy
import calculate_financial_metrics
import asset_config
import contract_roll

# PORT is injected by most PaaS hosts (Render/Railway/Fly) via $PORT.
PORT = int(os.environ.get('PORT', '8000'))
DIRECTORY = os.path.dirname(os.path.abspath(__file__))
# RESULTS_DIR can point at a mounted persistent disk so saved runs survive
# redeploys (PaaS container filesystems are otherwise ephemeral).
RESULTS_DIR = os.environ.get('RESULTS_DIR') or os.path.join(DIRECTORY, 'results')
MANIFEST = os.path.join(RESULTS_DIR, 'runs.json')

# ---- Background backtest job state ----
RUN_STATE = {'status': 'idle', 'message': 'Ready', 'detail': None}
RUN_LOCK = threading.Lock()
MANIFEST_LOCK = threading.Lock()

# In-memory results (NO files are written to disk). Each computed backtest is
# held here only until it's served to the webpage / overwritten by the next run
# — compute-on-demand, not a persistent cache. `single` holds the full last
# single-product result (trades + metrics); `all` holds the last all-products
# summary rows. Guarded by RESULT_LOCK.
RESULT_LOCK = threading.Lock()
LAST = {'single': None, 'all': None}


def _load_runs():
    if not os.path.exists(MANIFEST):
        return []
    try:
        with open(MANIFEST, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def _append_run(record):
    """Append a run record to the manifest (newest entries kept at the front)."""
    with MANIFEST_LOCK:
        runs = _load_runs()
        runs = [r for r in runs if r.get('run_id') != record.get('run_id') or r.get('symbol') != record.get('symbol')]
        runs.insert(0, record)
        os.makedirs(RESULTS_DIR, exist_ok=True)
        with open(MANIFEST, 'w', encoding='utf-8') as f:
            json.dump(runs, f, indent=2)


def _run_backtest_job(symbol, strategy, start, end, lookback, max_positions=None,
                      vwap_breach='high', roll=False, exit_days_before=0, roll_carry=False):
    """Compute a backtest for one symbol/strategy fully IN MEMORY (no files) and
    stash it in LAST['single'] so the webpage can fetch it as JSON. Executed on a
    background thread."""
    try:
        RUN_STATE.update(status='running', message=f'Running backtest for {symbol}…', detail=None)
        result = backtest_strategy.run_backtest_inmemory(
            symbol, breakout_type=strategy, start_date=start, end_date=end, lookback=lookback,
            max_positions=max_positions, vwap_breach=vwap_breach,
            roll=roll, exit_days_before=exit_days_before, roll_carry=roll_carry)
        with RESULT_LOCK:
            LAST['single'] = result
        # Keep the status payload small — the full result (incl. trade rows) is
        # served separately via /api/result.
        summary = {k: result[k] for k in (
            'symbol', 'strategy', 'lookback', 'max_positions', 'vwap_breach',
            'roll', 'exit_days_before', 'trades', 'start_date', 'end_date', 'duration_sec')}
        RUN_STATE.update(status='done',
                         message=f"Done: {result['trades']} trades "
                                 f"({result['start_date']} -> {result['end_date']}, {result['duration_sec']}s)",
                         detail=summary)
    except Exception as e:
        RUN_STATE.update(status='error', message=f'Error: {e}', detail=None)
    finally:
        contract_roll.clear_cache()
        RUN_LOCK.release()


def _run_all_job(strategy, start, end, lookback, max_positions, vwap_breach='high', roll=False,
                 exit_days_before=0, roll_carry=False):
    """Compute the same backtest (current inputs) across every '.c.0' product IN
    MEMORY (no files) and stash the per-product summary rows in LAST['all'] for
    the comparison table. Executed on a background thread; progress is reported
    through RUN_STATE so the existing poller shows it."""
    try:
        symbols = questdb_api.get_c0_symbols()
        total = len(symbols)
        rows = []
        for i, sym in enumerate(symbols, 1):
            RUN_STATE.update(status='running',
                             message=f'[{i}/{total}] {sym} …', detail=None)
            try:
                result = backtest_strategy.run_backtest_inmemory(
                    sym, breakout_type=strategy, start_date=start, end_date=end,
                    lookback=lookback, max_positions=max_positions, vwap_breach=vwap_breach,
                    roll=roll, exit_days_before=exit_days_before, roll_carry=roll_carry)
                # Summary only (no trade rows) — keeps the comparison table light.
                row = {k: result[k] for k in (
                    'symbol', 'strategy', 'lookback', 'max_positions', 'vwap_breach',
                    'roll', 'exit_days_before', 'trades', 'start_date', 'end_date')}
                row['metrics'] = result['metrics']
                rows.append(row)
            except Exception as e:
                RUN_STATE.update(message=f'[{i}/{total}] {sym} skipped: {e}')
            finally:
                # Free per-symbol 1m caches so memory stays bounded.
                backtest_strategy._FULL_1M_CACHE.pop(sym, None)
                contract_roll.clear_cache()
        with RESULT_LOCK:
            LAST['all'] = rows
        RUN_STATE.update(status='done',
                         message=f'Done: ran {len(rows)}/{total} products ({strategy})',
                         detail=None)
    except Exception as e:
        RUN_STATE.update(status='error', message=f'Error: {e}', detail=None)
    finally:
        RUN_LOCK.release()


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serves static files (no-cache) plus a /api/candles JSON endpoint."""
    def log_message(self, format, *args):
        # Suppress logging to avoid cluttering the terminal
        pass

    def end_headers(self):
        # Never cache: always serve the freshly regenerated HTML/CSV files
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        super().end_headers()

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body, content_type, filename, status=200):
        """Stream an in-memory file (CSV/XLSX) as a download — nothing is written
        to disk; the bytes are generated on the fly and sent straight to the
        browser."""
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == '/api/symbols':
            try:
                syms = questdb_api.get_c0_symbols()
                items = [{'symbol': s, 'label': asset_config.label_for_dataset_symbol(s)}
                         for s in syms]
                items.sort(key=lambda x: x['label'])   # group by exchange
                self._send_json({'symbols': syms, 'items': items})
            except Exception as e:
                self._send_json({'error': str(e)}, status=500)
            return

        if parsed.path == '/api/point_value':
            sym = qs.get('symbol', ['ZL.c.0'])[0]
            self._send_json({'symbol': sym,
                             'point_value': asset_config.point_value_for_dataset_symbol(sym)})
            return

        if parsed.path == '/api/candles':
            try:
                data = questdb_api.get_candles(
                    symbol=qs.get('symbol', ['ZL.c.0'])[0],
                    tf=qs.get('tf', ['1d'])[0],
                    start=qs.get('start', [None])[0],
                    end=qs.get('end', [None])[0],
                    lookback=int(qs.get('lookback', ['3'])[0]),
                    contract=(qs.get('contract', [None])[0] or None),
                )
                self._send_json(data)
            except Exception as e:
                self._send_json({'error': str(e)}, status=500)
            return

        if parsed.path == '/api/contracts':
            # Ordered list of a product's underlying contracts (for the selector).
            try:
                self._send_json({'contracts': questdb_api.get_contracts(
                    qs.get('symbol', ['ZL.c.0'])[0])})
            except Exception as e:
                self._send_json({'error': str(e)}, status=500)
            return

        if parsed.path == '/api/schedule':
            # Per-contract roll schedule (FND/official close + force-close date) so
            # the chart can draw the delivery-avoidance lines. force_close depends
            # on the early-exit buffer (days before close).
            try:
                sym = qs.get('symbol', ['ZL.c.0'])[0]
                try:
                    exit_days = max(0, int(qs.get('exit_days', ['1'])[0]))
                except ValueError:
                    exit_days = 1
                root = str(sym).split('.')[0]
                segs = contract_roll.build_schedule(root, exit_days_before=exit_days)
                rows = [{'contract': s['contract'],
                         'activation': s['activation'].isoformat(),
                         'blackout': s['blackout'].isoformat(),
                         'force_close': s['stop'].isoformat(),
                         'fnd': s['official_stop'].isoformat()} for s in segs]
                self._send_json({'symbol': sym, 'exit_days': exit_days,
                                 'rule': contract_roll.stop_rule_text(root), 'schedule': rows})
            except Exception as e:
                self._send_json({'error': str(e)}, status=500)
            return

        if parsed.path == '/api/run':
            # Kick off a backtest run on a background thread (one at a time).
            if not RUN_LOCK.acquire(blocking=False):
                self._send_json({'status': 'busy', 'message': RUN_STATE['message']})
                return
            # Flip to 'running' SYNCHRONOUSLY (before the thread starts) so a client
            # poll can't see the previous run's stale 'done' and adopt its result.
            RUN_STATE.update(status='running', message='Starting…', detail=None)
            symbol = qs.get('symbol', ['ZL.c.0'])[0]
            strategy = qs.get('strategy', ['max_unlimited'])[0]
            start = qs.get('start', [None])[0]
            end = qs.get('end', [None])[0]
            try:
                lookback = max(1, int(qs.get('lookback', ['3'])[0]))
            except ValueError:
                lookback = 3
            # max_positions: only meaningful for the 'max_n' strategy (cap N >= 1).
            max_positions = None
            if strategy == 'max_n':
                try:
                    max_positions = max(1, int(qs.get('max_positions', ['5'])[0]))
                except ValueError:
                    max_positions = 5
            # VWAP-breach entry mode: 'high' (intrabar) or 'close' (next-bar fill).
            vwap_breach = 'close' if qs.get('vwap_breach', ['high'])[0] == 'close' else 'high'
            # Roll-aware: drive the backtest per contract (FND/expiry rolls).
            roll = qs.get('roll', ['0'])[0] in ('1', 'true', 'True')
            # Early-exit buffer: force-close all positions this many business days
            # before each contract's official close (FND/LTD) to avoid delivery.
            try:
                exit_days_before = max(0, int(qs.get('exit_days', ['0'])[0]))
            except ValueError:
                exit_days_before = 0
            # Position-carry rollover: re-open the same-bias position in the next
            # contract when a position is force-closed at the roll.
            roll_carry = qs.get('roll_carry', ['0'])[0] in ('1', 'true', 'True')
            threading.Thread(target=_run_backtest_job,
                             args=(symbol, strategy, start, end, lookback, max_positions, vwap_breach, roll, exit_days_before, roll_carry), daemon=True).start()
            self._send_json({'status': 'running', 'message': f'Started backtest for {symbol}'})
            return

        if parsed.path == '/api/run_all':
            # Run the current inputs across every '.c.0' product (one job at a time).
            if not RUN_LOCK.acquire(blocking=False):
                self._send_json({'status': 'busy', 'message': RUN_STATE['message']})
                return
            RUN_STATE.update(status='running', message='Starting all-products run…', detail=None)
            strategy = qs.get('strategy', ['max_unlimited'])[0]
            start = qs.get('start', [None])[0]
            end = qs.get('end', [None])[0]
            try:
                lookback = max(1, int(qs.get('lookback', ['3'])[0]))
            except ValueError:
                lookback = 3
            max_positions = None
            if strategy == 'max_n':
                try:
                    max_positions = max(1, int(qs.get('max_positions', ['5'])[0]))
                except ValueError:
                    max_positions = 5
            vwap_breach = 'close' if qs.get('vwap_breach', ['high'])[0] == 'close' else 'high'
            roll = qs.get('roll', ['0'])[0] in ('1', 'true', 'True')
            try:
                exit_days_before = max(0, int(qs.get('exit_days', ['0'])[0]))
            except ValueError:
                exit_days_before = 0
            roll_carry = qs.get('roll_carry', ['0'])[0] in ('1', 'true', 'True')
            threading.Thread(target=_run_all_job,
                             args=(strategy, start, end, lookback, max_positions, vwap_breach, roll, exit_days_before, roll_carry), daemon=True).start()
            self._send_json({'status': 'running', 'message': 'Started backtest for ALL products'})
            return

        if parsed.path == '/api/run_status':
            self._send_json(RUN_STATE)
            return

        if parsed.path == '/api/result':
            # The full last single-product result (trades + metrics), in memory.
            with RESULT_LOCK:
                self._send_json(LAST['single'] or {})
            return

        if parsed.path == '/api/result_files':
            # A product's STORED trades read from results/<PRODUCT>/<contract>/*.csv
            # — instant display, never blocked by a running backtest.
            try:
                sym = qs.get('symbol', ['ZL.c.0'])[0]
                self._send_json(backtest_strategy.read_product_result(sym) or {})
            except Exception as e:
                self._send_json({'error': str(e)}, status=500)
            return

        if parsed.path == '/api/result_all':
            # The last all-products summary rows (no trade rows), in memory; falls
            # back to reading the stored per-contract CSVs so the comparison table
            # survives a server restart.
            with RESULT_LOCK:
                rows = LAST['all']
            if not rows:
                try:
                    rows = backtest_strategy.read_all_summaries()
                except Exception:
                    rows = []
            self._send_json({'rows': rows or []})
            return

        if parsed.path == '/api/export':
            # Build a CSV/XLSX from the in-memory result and stream it — no file
            # is ever written to the project folder.
            fmt = (qs.get('fmt', ['csv'])[0] or 'csv').lower()
            with RESULT_LOCK:
                result = LAST['single']
            if not result or not result.get('trade_rows'):
                self._send_json({'error': 'No computed result to export. Run a backtest first.'}, status=404)
                return
            import pandas as pd
            df = pd.DataFrame(result['trade_rows'])
            metrics = result.get('metrics') or {}
            df_metrics = pd.DataFrame(list(metrics.items()), columns=['Metric', 'Value'])
            base = (f"{result['symbol']}_{result['strategy']}_lb{result['lookback']}"
                    f"{'_roll' if result.get('roll') else ''}"
                    f"{('_x' + str(result['exit_days_before'])) if result.get('exit_days_before') else ''}")
            if fmt == 'xlsx':
                buf = io.BytesIO()
                with pd.ExcelWriter(buf, engine='openpyxl') as xl:
                    df.to_excel(xl, sheet_name='Trades', index=False)
                    df_metrics.to_excel(xl, sheet_name='Performance', index=False)
                self._send_bytes(buf.getvalue(),
                                 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                                 f'{base}.xlsx')
            else:
                self._send_bytes(df.to_csv(index=False).encode('utf-8'),
                                 'text/csv', f'{base}_trades.csv')
            return

        if parsed.path == '/api/runs':
            # Manifest removed (no files are stored). Kept as an empty stub so any
            # stale client poll degrades gracefully.
            self._send_json({'runs': []})
            return

        # Fall back to static file serving
        super().do_GET()

def run_server():
    # Change working directory to ensure we serve files from the correct folder
    os.chdir(DIRECTORY)
    
    Handler = QuietHTTPRequestHandler
    # Allow port reuse to avoid 'Address already in use' errors on quick restarts
    socketserver.ThreadingTCPServer.allow_reuse_address = True

    with socketserver.ThreadingTCPServer(("", PORT), Handler) as httpd:
        print(f"Serving dashboard files from: {DIRECTORY}")
        print(f"Local Server started at: http://localhost:{PORT}/visualizer.html")
        print("Press Ctrl+C to stop the server.")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down server...")
            httpd.shutdown()
            sys.exit(0)

def main():
    # Start the server in a separate daemon thread
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()
    
    # Wait a moment for server to bind and start
    time.sleep(1.0)

    # Open the browser — skipped on a headless host (set HEADLESS=1 on PaaS).
    url = f"http://localhost:{PORT}/visualizer.html"
    if not os.environ.get('HEADLESS'):
        print(f"Opening browser to {url}...")
        webbrowser.open(url)
    else:
        print(f"Headless mode — serving at port {PORT}; open /visualizer.html")
    
    # Keep main thread alive so the daemon server continues running
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down visualizer...")
        sys.exit(0)

if __name__ == '__main__':
    main()
