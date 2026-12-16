import json
import os
import socket
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from activity import NZ, Activity, session_rows
from quotas import bucket, parse_agy, parse_claude, parse_codex, parse_zai, reset_time, zai
from server import Handler, MeterServer, Snapshot


class Quotas(unittest.TestCase):
    def test_codex_can_have_only_one_window(self):
        data = {"rateLimits": {"primary": {"usedPercent": 4, "windowDurationMins": 10080}}}
        self.assertEqual(parse_codex(data), [{"name": "Weekly", "reset": None, "left": 96}])

    def test_agy_already_reports_remaining(self):
        data = {
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"window": "5h", "remaining_fraction": 0.81, "reset_time": ""},
                                {
                                    "window": "weekly",
                                    "remaining_fraction": 0.4,
                                    "reset_time": "2026-12-22T13:00:00+13:00",
                                },
                            ],
                        }
                    ]
                }
            }
        }
        first, second = parse_agy(data)
        self.assertEqual((first["left"], first["reset"]), (81, None))
        self.assertEqual(second["left"], 40)
        self.assertEqual(datetime.fromtimestamp(second["reset"], NZ).hour, 13)

    def test_zai_keeps_each_window(self):
        data = {
            "code": 200,
            "data": {
                "limits": [
                    {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": 12},
                    {
                        "type": "TOKENS_LIMIT",
                        "unit": 6,
                        "percentage": 100,
                        "nextResetTime": 1800000000000,
                    },
                    {
                        "type": "TIME_LIMIT",
                        "unit": 5,
                        "percentage": 0,
                        "remaining": 50,
                        "usage": 50,
                    },
                ]
            },
        }
        result = parse_zai(data)
        self.assertEqual([r["left"] for r in result], [88, 0, 100])
        self.assertEqual(result[1]["reset"], 1800000000)
        self.assertEqual(result[2]["total"], 50)

    def test_zai_uses_only_the_active_plan(self):
        with (
            patch.dict("os.environ", {"ZAI_API_KEY": ""}),
            patch("quotas.command") as command,
            patch("quotas.HTTPSConnection") as conn,
        ):
            command.return_value = json.dumps(
                [{"active": False, "integrationID": "zai-coding-plan"}]
            )
            with self.assertRaises(ValueError):
                zai()
            command.assert_called_once_with("opencode", "auth", "export", "zai-coding-plan")
            conn.assert_not_called()

    def test_claude_with_year_boundary(self):
        screen = """Current session
        ███ 25% used
        Resets 12:30am (Pacific/Auckland)
        Current week (all models)
        ██ 10.5% used
        Resets Jan 2, 8am (Pacific/Auckland) · day 2
        Current week (Fable)
        0% used
        """
        now = datetime(2026, 12, 31, 23, 45, tzinfo=NZ)
        quotas = parse_claude(screen, now)
        self.assertEqual([r["left"] for r in quotas], [75, 89.5, 100])
        self.assertEqual(
            datetime.fromtimestamp(quotas[0]["reset"], NZ), datetime(2027, 1, 1, 0, 30, tzinfo=NZ)
        )
        self.assertEqual(
            datetime.fromtimestamp(quotas[1]["reset"], NZ), datetime(2027, 1, 2, 8, tzinfo=NZ)
        )
        self.assertIsNone(reset_time("unknown", now))
        self.assertEqual(parse_claude("No usage here", now), [])

    def test_reject_non_finite(self):
        with self.assertRaises(ValueError):
            bucket("Weekly", float("nan"))


class Usage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.now = datetime(2026, 12, 16, 0, 45, tzinfo=NZ)
        self.stamp = "2026-12-16T00:20:00+13:00"
        self.parser = Activity(self.home)

    def save(self, sub, items):
        p = self.home / sub
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(json.dumps(item) for item in items) + "\n")
        os.utime(p, (self.now.timestamp(), self.now.timestamp()))
        return p

    def test_codex_deltas_midnight_forks_and_cache(self):
        def event(ts, totals):
            data = dict(zip(("input_tokens", "cached_input_tokens", "output_tokens"), totals))
            return {
                "type": "event_msg",
                "timestamp": ts,
                "payload": {"type": "token_count", "info": {"total_token_usage": data}},
            }

        old = event("2026-12-15T23:58:00+13:00", (100, 70, 50))
        new = event(self.stamp, (108, 75, 57))
        path = self.save(".codex/sessions/sample.jsonl", [old, new, new])
        self.save(".codex/archived_sessions/fork.jsonl", [old])
        with path.open("a") as f:
            f.write('{"payload": "token_count"')
        os.utime(path, (self.now.timestamp(), self.now.timestamp()))
        results = self.parser.collect(self.now)["daily"]["codex"]
        self.assertEqual(results[-2]["calls"], 1)
        self.assertEqual(results[-1], {"input": 3, "cache": 5, "output": 7, "calls": 1, "steps": 0})

    def test_claude_deduplication_and_no_text(self):
        def event(out):
            return {
                "type": "assistant",
                "requestId": "req",
                "timestamp": self.stamp,
                "message": {
                    "id": "id",
                    "model": "claude-x",
                    "content": "MUST NOT APPEAR",
                    "usage": {
                        "input_tokens": 12,
                        "cache_creation_input_tokens": 5,
                        "cache_read_input_tokens": 7,
                        "output_tokens": out,
                    },
                },
            }

        path = self.save(".claude/projects/sample.jsonl", [event(2), event(9)])
        self.assertEqual(len(session_rows(path, "claude")), 1)
        data = self.parser.collect(self.now)
        self.assertEqual(
            data["daily"]["claude"][-1],
            {"input": 17, "cache": 7, "output": 9, "calls": 1, "steps": 0},
        )
        self.assertNotIn("MUST NOT APPEAR", json.dumps(data))
        self.save(".claude/projects/sample.jsonl", [event(11)])
        self.assertEqual(self.parser.collect(self.now)["daily"]["claude"][-1]["output"], 11)

    def test_opencode_aliases_and_unsupported_providers(self):
        path = self.home / ".local/share/opencode/opencode.db"
        path.parent.mkdir(parents=True)
        db = sqlite3.connect(path)
        with db:
            db.execute("CREATE TABLE session_message (type TEXT,time_created INTEGER,data TEXT)")
            for route in [
                "alibaba-token-plan",
                "firmstead-token-plan",
                "zai-coding-plan",
                "bifrost",
            ]:
                data = {
                    "model": {"providerID": route},
                    "tokens": {
                        "input": 5,
                        "output": 7,
                        "reasoning": 4,
                        "cache": {"read": 21, "write": 3},
                    },
                }
                db.execute(
                    "INSERT INTO session_message VALUES (?,?,?)",
                    ("assistant", self.now.timestamp() * 1000, json.dumps(data)),
                )
        db.close()
        data = self.parser.collect(self.now)
        self.assertEqual(
            data["daily"]["alibaba"][-1],
            {"input": 16, "cache": 42, "output": 22, "calls": 2, "steps": 0},
        )
        self.assertEqual(data["daily"]["zai"][-1]["calls"], 1)
        self.assertEqual(set(data["errors"]), {"codex", "claude", "agy"})

    def test_no_data_is_marked_unavailable(self):
        data = self.parser.collect(self.now)
        self.assertEqual(len(data["dates"]), 30)
        self.assertEqual(len(data["errors"]), 5)
        self.assertFalse(list(self.home.iterdir()))


class ServerTest(unittest.TestCase):
    def test_preserve_last_good_on_failure_and_do_not_send_errors(self):
        snap = Snapshot({})
        snap.read_one("agy", lambda: [bucket("weekly", 5)])
        snap.read_one("agy", lambda: (_ for _ in ()).throw(ValueError("do not return")))
        state = snap.snapshot()
        self.assertTrue(state["sources"]["agy"]["failed"])
        self.assertEqual(state["sources"]["agy"]["value"][0]["left"], 95)
        self.assertNotIn("do not return", json.dumps(state))

    def test_quota_view_is_read_only_and_marks_stale_snapshots(self):
        snap = Snapshot({})
        with patch("server.time.time", return_value=1000):
            snap.read_one("alibaba", lambda: [bucket("Monthly", 86.2)])
            snap.read_one("activity", lambda: {"daily": {}})
            snap.running.update({"activity", "codex"})
            data = snap.quotas()
            self.assertEqual(data["pending"], ["codex"])
            self.assertEqual(list(data["sources"]), ["alibaba"])
            self.assertFalse(data["sources"]["alibaba"]["stale"])
            self.assertIn("activity", snap.snapshot()["sources"])
            self.assertNotIn("stale", snap.snapshot()["sources"]["alibaba"])
        with patch("server.time.time", return_value=1899):
            self.assertFalse(snap.quotas()["sources"]["alibaba"]["stale"])
        with patch("server.time.time", return_value=1900):
            self.assertTrue(snap.quotas()["sources"]["alibaba"]["stale"])

    def test_automatic_refresh_on_start_and_every_fifteen_minutes_without_a_browser(self):
        snap = Snapshot({"codex": list})
        with patch("server.threading.Thread") as thread, patch("server.time.time") as clock:
            clock.return_value = 1000
            snap.refresh_if_due()
            thread.assert_called_once()
            snap.read_one("codex", lambda: [bucket("Weekly", 12)])
            clock.return_value = 1899
            snap.refresh_if_due()
            thread.assert_called_once()
            clock.return_value = 1900
            snap.refresh_if_due()
            self.assertEqual(thread.call_count, 2)
            clock.return_value = 2800
            snap.refresh_if_due()
            self.assertEqual(thread.call_count, 2)
            self.assertEqual(snap.snapshot()["pending"], ["codex"])

    def test_idle_server_refreshes_without_any_http_request(self):
        collected = threading.Event()

        def usage():
            collected.set()
            return [bucket("Weekly", 12)]

        with MeterServer(("127.0.0.1", 0), Handler) as server, patch("server.time") as clock:
            clock.time.return_value = 1899
            server.snapshot = Snapshot({"codex": usage})
            server.snapshot.started = 1000
            server.service_actions()
            self.assertFalse(collected.is_set())
            clock.time.return_value = 1900
            worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            worker.start()
            try:
                self.assertTrue(collected.wait(2))
                self.assertEqual(server.snapshot.snapshot()["started"], 1900)
            finally:
                server.shutdown()
                worker.join(2)

    def test_refreshes_are_coalesced_and_throttled(self):
        snap = Snapshot({"codex": list})
        with patch("server.threading.Thread") as thread, patch("server.time.time") as clock:
            clock.return_value = 100
            self.assertEqual(snap.snapshot(True)["pending"], ["codex"])
            clock.return_value = 110
            snap.snapshot(True)
            thread.assert_called_once()
            snap.read_one("codex", lambda: [bucket("Weekly", 12)])
            clock.return_value = 120
            self.assertEqual(snap.snapshot(True)["pending"], [])
            thread.assert_called_once()
            clock.return_value = 150
            self.assertEqual(snap.snapshot(True)["pending"], ["codex"])
            self.assertEqual(thread.call_count, 2)

    def test_network_listener_accepts_machine_name_and_rejects_unrelated_hosts(self):
        server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.addCleanup(server.server_close)
        server.snapshot = Snapshot({})
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.server_port

        def status(name, origin):
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request(
                "GET",
                "/api/state",
                headers={
                    "Host": f"{name}:{port}",
                    "Origin": f"http://{origin}:{port}",
                },
            )
            response = conn.getresponse()
            response.read()
            conn.close()
            return response.status

        local = socket.gethostname()
        self.assertEqual(status(local, local), 200)
        self.assertEqual(status("0.0.0.0", "0.0.0.0"), 200)
        self.assertEqual(status("127.0.0.1", "127.0.0.1"), 200)
        self.assertEqual(status(local, "other.test"), 403)
        self.assertEqual(status("other.test", "other.test"), 403)

    def test_loopback_routes_and_origins(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.snapshot = Snapshot({})
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(path, method="GET", **headers):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            conn.request(method, path, headers=headers)
            r = conn.getresponse()
            r.read()
            conn.close()
            return r.status

        self.assertEqual(request("/"), 200)
        self.assertEqual(request("/../server.py"), 404)
        self.assertEqual(request("/", Host="other.test"), 403)
        self.assertEqual(request("/api/state"), 200)
        self.assertEqual(request("/api/quotas"), 200)
        self.assertEqual(request("/api/rank"), 200)
        self.assertEqual(request("/api/refresh", "POST"), 403)
        self.assertEqual(request("/api/state", "POST"), 404)
        self.assertEqual(request("/api/rank", "POST"), 404)
        self.assertEqual(request("/api/refresh"), 404)
        self.assertEqual(request("/api/quotas", Origin="https://elsewhere.test"), 403)
        self.assertEqual(request("/api/rank", Origin="https://elsewhere.test"), 403)
        self.assertEqual(request("/api/state", **{"Sec-Fetch-Site": "cross-site"}), 403)
        self.assertEqual(
            request(
                "/api/state",
                **{
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            ),
            200,
        )
        self.assertEqual(request("/api/refresh", "POST", **{"X-Meter": "local"}), 200)
        self.assertEqual(request("/api/state", **{"X-Meter": "local"}), 200)
        self.assertEqual(
            request(
                "/api/refresh", "POST", Origin="https://elsewhere.test", **{"X-Meter": "local"}
            ),
            403,
        )


if __name__ == "__main__":
    unittest.main()
