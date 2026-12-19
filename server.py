"""Local HTTP server for the AI Usage Dashboard.

Serves index.html, /data/usage.json, and /data/history.json on 127.0.0.1:8080
by default and runs the collector loop in a background daemon thread.
Python 3.11+ standard library only.
"""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import signal
import sys
import threading
from urllib.parse import urlparse

import collector

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
BASE_DIR = Path(__file__).resolve().parent
INDEX_FILE = BASE_DIR / "index.html"
USAGE_FILE = collector.USAGE_FILE
HISTORY_FILE = collector.HISTORY_FILE


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        route = urlparse(self.path).path
        if route in {"/", "/index.html"}:
            self._serve_file(INDEX_FILE, "text/html; charset=utf-8", cache_control="no-cache")
            return
        if route == "/data/usage.json":
            if not USAGE_FILE.is_file():
                self._send_bytes(
                    b'{"status":"initializing"}',
                    "application/json; charset=utf-8",
                    status=HTTPStatus.SERVICE_UNAVAILABLE,
                    cache_control="no-store",
                )
                return
            self._serve_file(USAGE_FILE, "application/json; charset=utf-8", cache_control="no-store")
            return
        if route == "/data/history.json":
            if not HISTORY_FILE.is_file():
                self._send_bytes(
                    b'{"points":[],"weekly":{}}',
                    "application/json; charset=utf-8",
                    status=HTTPStatus.OK,
                    cache_control="no-store",
                )
                return
            self._serve_file(HISTORY_FILE, "application/json; charset=utf-8", cache_control="no-store")
            return

        self._send_bytes(b"Not found\n", "text/plain; charset=utf-8", status=HTTPStatus.NOT_FOUND)

    def _serve_file(
        self,
        path: Path,
        content_type: str,
        cache_control: str = "no-store",
    ) -> None:
        try:
            body = path.read_bytes()
        except FileNotFoundError:
            self._send_bytes(b"Not found\n", "text/plain; charset=utf-8", status=HTTPStatus.NOT_FOUND)
            return
        except OSError:
            self._send_bytes(
                b"Unable to read file\n",
                "text/plain; charset=utf-8",
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return
        self._send_bytes(body, content_type, status=HTTPStatus.OK, cache_control=cache_control)

    def _send_bytes(
        self,
        body: bytes,
        content_type: str,
        status: HTTPStatus = HTTPStatus.OK,
        cache_control: str = "no-store",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        if sys.stderr is None:
            return
        super().log_message(format, *args)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local AI Usage Dashboard server.")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind address (default: {DEFAULT_HOST}).")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default: {DEFAULT_PORT}).")
    parser.add_argument(
        "--interval",
        type=int,
        default=collector.INTERVAL_SECONDS,
        help=f"Collector interval in seconds (default: {collector.INTERVAL_SECONDS}).",
    )
    parser.add_argument("--config", type=Path, default=None, help="Optional path to config.json.")
    args = parser.parse_args()

    stop_event = threading.Event()
    collector_thread = threading.Thread(
        target=collector.run_loop,
        kwargs={
            "interval_seconds": max(10, args.interval),
            "stop_event": stop_event,
            "config_path": args.config,
        },
        name="usage-collector",
        daemon=True,
    )
    collector_thread.start()

    server = ReusableThreadingHTTPServer((args.host, args.port), DashboardHandler)

    def _handle_shutdown(_signum: int, _frame: object) -> None:
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _handle_shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_shutdown)

    if sys.stdout is not None:
        print(f"AI Usage Dashboard listening on http://{args.host}:{args.port}", flush=True)

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
