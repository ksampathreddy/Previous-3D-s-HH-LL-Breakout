import os
import sys
import webbrowser
import http.server
import socketserver
import threading
import time

PORT = 8000
DIRECTORY = os.path.dirname(os.path.abspath(__file__))

class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Custom request handler that logs requests quietly."""
    def log_message(self, format, *args):
        # Suppress logging to avoid cluttering the terminal
        pass

def run_server():
    # Change working directory to ensure we serve files from the correct folder
    os.chdir(DIRECTORY)
    
    Handler = QuietHTTPRequestHandler
    # Allow port reuse to avoid 'Address already in use' errors on quick restarts
    socketserver.TCPServer.allow_reuse_address = True
    
    with socketserver.TCPServer(("", PORT), Handler) as httpd:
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
    
    # Open the browser
    url = f"http://localhost:{PORT}/visualizer.html"
    print(f"Opening browser to {url}...")
    webbrowser.open(url)
    
    # Keep main thread alive so the daemon server continues running
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down visualizer...")
        sys.exit(0)

if __name__ == '__main__':
    main()
