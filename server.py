"""Meter, a private local usage dashboard. Run with python3 server.py."""

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from activity import NZ, Activity
from quotas import READERS

STATIC = Path(__file__).resolve().parent / "static"
TYPES = {
    ".js": "text/javascript",
    ".html": "text/html",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".txt": "text/plain",
}
ASSETS = {"/" + p.name: (TYPES[p.suffix], p) for p in STATIC.iterdir() if p.suffix in TYPES}
ASSETS["/"] = ASSETS["/index.html"]


class Snapshot:
    def __init__(self, readers=None):
        activity = Activity()
        self.readers = (
            readers
            if readers is not None
            else {**READERS, "activity": lambda: activity.collect(datetime.now(NZ))}
        )
        self.lock = threading.Lock()
        self.results = {}
        self.running = set()
        self.started = 0

    def read_one(self, name, fn):
        try:
            value = fn()
            if not value:
                raise ValueError("unavailable")
        except Exception:  # noqa: BLE001 - isolate each provider at this boundary
            # Authentication failures and stderr may include private details.
            with self.lock:
                self.results[name] = {**self.results.get(name, {}), "failed": True}
        else:
            with self.lock:
                self.results[name] = {"value": value, "at": int(time.time()), "failed": False}
        finally:
            with self.lock:
                self.running.discard(name)

    def update(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            for key, fn in self.readers.items():
                pool.submit(self.read_one, key, fn)

    def snapshot(self, refresh=False):
        with self.lock:
            now = int(time.time())
            if refresh and not self.running and now - self.started >= 30:
                self.started = now
                self.running = set(self.readers)
                threading.Thread(target=self.update, daemon=True).start()
            return {
                "started": self.started,
                "pending": sorted(self.running),
                "sources": self.results.copy(),
            }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        host = self.headers.get("Host", "")
        return host in {
            f"localhost:{self.server.server_port}",
            f"127.0.0.1:{self.server.server_port}",
        } and (
            self.headers.get("Origin") in (None, "http://" + host)
            and self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")
        )

    def reply(self, status, data=b"", mime="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def route(self, post):
        if not self.allowed():
            return self.reply(403)
        path = urlsplit(self.path).path
        if path == ("/api/refresh" if post else "/api/state"):
            if self.headers.get("X-Meter") != "local":
                return self.reply(403)
            data = self.server.snapshot.snapshot(refresh=post)
            return self.reply(200, json.dumps(data, allow_nan=False).encode(), "application/json")
        if post or path not in ASSETS:
            return self.reply(404)
        mime, file = ASSETS[path]
        return self.reply(200, file.read_bytes(), mime)

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)


def serve(port):
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as http:
        http.snapshot = Snapshot()
        print(f"Meter · http://127.0.0.1:{http.server_port}/", flush=True)
        http.serve_forever()


if __name__ == "__main__":
    serve(int(os.environ.get("METER_PORT", "8765")))
