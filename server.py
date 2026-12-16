"""Meter, a private local usage dashboard. Run with python3 server.py."""

import json
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from activity import NZ, Activity
from quotas import READERS, LoginRequired
from ranking import DEFAULT_MIN_LEFT, parse_rank_query, rank_quotas

REFRESH_SECONDS = 15 * 60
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
        except Exception as exc:  # noqa: BLE001 - isolate each provider at this boundary
            # Authentication failures and stderr may include private details.
            with self.lock:
                self.results[name] = {
                    **self.results.get(name, {}),
                    "failed": True,
                    "loginRequired": isinstance(exc, LoginRequired),
                }
        else:
            with self.lock:
                self.results[name] = {"value": value, "at": int(time.time()), "failed": False}
        finally:
            with self.lock:
                self.running.discard(name)

    def update(self):
        with ThreadPoolExecutor(max_workers=len(self.readers) or 1) as pool:
            for key, fn in self.readers.items():
                pool.submit(self.read_one, key, fn)

    def refresh_if_due(self, interval=REFRESH_SECONDS):
        with self.lock:
            now = int(time.time())
            if not self.running and (not self.started or now - self.started >= interval):
                self.started = now
                self.running = set(self.readers)
                threading.Thread(target=self.update, daemon=True).start()

    def snapshot(self, refresh=False):
        if refresh:
            self.refresh_if_due(interval=30)
        with self.lock:
            return {
                "started": self.started,
                "pending": sorted(self.running),
                "sources": self.results.copy(),
            }

    def quotas(self, now=None):
        """A compact view for reviewers, with no activity history or provider calls."""
        data = self.snapshot()
        data["pending"] = [name for name in data["pending"] if name != "activity"]
        now = int(time.time()) if now is None else now
        sources = data["sources"]
        sources.pop("activity", None)
        for name, source in sources.items():
            stale = source["failed"] or now - source.get("at", 0) >= REFRESH_SECONDS
            sources[name] = {**source, "stale": stale}
        return data

    def rank(self, *, by="quota", min_left=DEFAULT_MIN_LEFT, catalog=None):
        """Return a flat ranked list of eligible CLI + model combinations."""
        now = int(time.time())
        return rank_quotas(self.quotas(now=now), catalog=catalog, by=by, min_left=min_left, now=now)


class MeterServer(ThreadingHTTPServer):
    def service_actions(self):
        # serve_forever runs this even when there are no HTTP clients.
        self.snapshot.refresh_if_due()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        host = self.headers.get("Host", "").lower()
        # A wildcard listener still knows which local address accepted the request.
        address = self.connection.getsockname()[0]
        names = {address}
        if address == "127.0.0.1":
            names.add("localhost")
        if self.server.server_address[0] == "0.0.0.0":
            machine = socket.gethostname().lower()
            names.update({"0.0.0.0", machine, machine.split(".")[0] + ".local"})
        if host not in {f"{name}:{self.server.server_port}" for name in names}:
            return False
        if self.headers.get("Origin") not in (None, "http://" + host):
            return False
        # A link may open a read-only page from a different site. Keep cross-site
        # subrequests and all cross-site refreshes blocked.
        return self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none") or (
            self.command == "GET"
            and self.headers.get("Sec-Fetch-Mode") == "navigate"
            and self.headers.get("Sec-Fetch-Dest") == "document"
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
        parts = urlsplit(self.path)
        path = parts.path
        indent = 2 if "text/html" in self.headers.get("Accept", "") else None
        if post:
            if path != "/api/refresh":
                return self.reply(404)
            if self.headers.get("X-Meter") != "local":
                return self.reply(403)
            data = self.server.snapshot.snapshot(refresh=True)
        elif path == "/api/state":
            data = self.server.snapshot.snapshot()
        elif path == "/api/quotas":
            data = self.server.snapshot.quotas()
        elif path == "/api/rank":
            try:
                by, min_left = parse_rank_query(parts.query)
            except ValueError as exc:
                return self.reply(
                    400,
                    json.dumps({"error": str(exc)}, allow_nan=False, indent=indent).encode(),
                    "application/json",
                )
            data = self.server.snapshot.rank(by=by, min_left=min_left)
        elif path in ASSETS:
            mime, file = ASSETS[path]
            return self.reply(200, file.read_bytes(), mime)
        else:
            return self.reply(404)
        return self.reply(
            200, json.dumps(data, allow_nan=False, indent=indent).encode(), "application/json"
        )

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)


def serve(port, host="127.0.0.1"):
    if host not in ("127.0.0.1", "0.0.0.0"):
        raise ValueError("METER_HOST must be 127.0.0.1 or 0.0.0.0")
    with MeterServer((host, port), Handler) as http:
        http.snapshot = Snapshot()
        http.snapshot.refresh_if_due()
        print(f"Meter · http://{host}:{http.server_port}/", flush=True)
        http.serve_forever()


if __name__ == "__main__":
    serve(int(os.environ.get("METER_PORT", "8765")), os.environ.get("METER_HOST", "127.0.0.1"))
