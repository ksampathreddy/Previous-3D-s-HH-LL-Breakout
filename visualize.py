import os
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


def _run_backtest_job(symbol, strategy, start, end, lookback, max_positions=None):
    """Run a backtest for one symbol/strategy, compute its financial metrics,
    and register it in the run manifest. Executed on a background thread."""
    try:
        RUN_STATE.update(status='running', message=f'Running backtest for {symbol}…', detail=None)
        res = backtest_strategy.run_and_save(symbol, breakout_type=strategy,
                                             start_date=start, end_date=end, lookback=lookback,
                                             max_positions=max_positions)
        RUN_STATE.update(message=f'Computing performance metrics for {symbol}…')
        metrics = calculate_financial_metrics.calculate_financial_performance(
            os.path.join(RESULTS_DIR, res['trades_file']), symbol,
            'Max Breakout Unlimited', res['start_date'], res['end_date']) or {}
        record = {
            **res,
            'strategy': strategy,
            'requested_start': start, 'requested_end': end,
            'created': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'metrics': metrics,
        }
        _append_run(record)
        RUN_STATE.update(status='done',
                         message=f"Done: {res['trades']} trades "
                                 f"({res['start_date']} -> {res['end_date']}, {res['duration_sec']}s)",
                         detail=record)
    except Exception as e:
        RUN_STATE.update(status='error', message=f'Error: {e}', detail=None)
    finally:
        RUN_LOCK.release()


def _run_all_job(strategy, start, end, lookback, max_positions):
    """Run the same backtest (current inputs) across every '.c.0' product and
    register each in the manifest. Executed on a background thread; progress is
    reported through RUN_STATE so the existing poller shows it."""
    try:
        symbols = questdb_api.get_c0_symbols()
        total = len(symbols)
        done = 0
        for i, sym in enumerate(symbols, 1):
            RUN_STATE.update(status='running',
                             message=f'[{i}/{total}] {sym} …', detail=None)
            try:
                res = backtest_strategy.run_and_save(
                    sym, breakout_type=strategy, start_date=start, end_date=end,
                    lookback=lookback, max_positions=max_positions)
                metrics = calculate_financial_metrics.calculate_financial_performance(
                    os.path.join(RESULTS_DIR, res['trades_file']), sym,
                    strategy, res['start_date'], res['end_date']) or {}
                _append_run({
                    **res, 'strategy': strategy,
                    'requested_start': start, 'requested_end': end,
                    'created': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    'metrics': metrics,
                })
                done += 1
            except Exception as e:
                RUN_STATE.update(message=f'[{i}/{total}] {sym} skipped: {e}')
            finally:
                # Free the per-symbol 1m cache so memory stays bounded.
                backtest_strategy._FULL_1M_CACHE.pop(sym, None)
        RUN_STATE.update(status='done',
                         message=f'Done: ran {done}/{total} products ({strategy})',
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

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == '/api/symbols':
            try:
                self._send_json({'symbols': questdb_api.get_c0_symbols()})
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
                )
                self._send_json(data)
            except Exception as e:
                self._send_json({'error': str(e)}, status=500)
            return

        if parsed.path == '/api/run':
            # Kick off a backtest run on a background thread (one at a time).
            if not RUN_LOCK.acquire(blocking=False):
                self._send_json({'status': 'busy', 'message': RUN_STATE['message']})
                return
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
            threading.Thread(target=_run_backtest_job,
                             args=(symbol, strategy, start, end, lookback, max_positions), daemon=True).start()
            self._send_json({'status': 'running', 'message': f'Started backtest for {symbol}'})
            return

        if parsed.path == '/api/run_all':
            # Run the current inputs across every '.c.0' product (one job at a time).
            if not RUN_LOCK.acquire(blocking=False):
                self._send_json({'status': 'busy', 'message': RUN_STATE['message']})
                return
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
            threading.Thread(target=_run_all_job,
                             args=(strategy, start, end, lookback, max_positions), daemon=True).start()
            self._send_json({'status': 'running', 'message': 'Started backtest for ALL products'})
            return

        if parsed.path == '/api/run_status':
            self._send_json(RUN_STATE)
            return

        if parsed.path == '/api/runs':
            runs = _load_runs()
            symbol = qs.get('symbol', [None])[0]
            strategy = qs.get('strategy', [None])[0]
            if symbol:
                runs = [r for r in runs if r.get('symbol') == symbol]
            if strategy:
                runs = [r for r in runs if r.get('strategy') == strategy]
            self._send_json({'runs': runs})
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
