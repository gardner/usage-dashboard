import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from quotas import bucket
from ranking import (
    TIER_RANK,
    load_catalog,
    parse_rank_query,
    parse_window_name,
    rank_quotas,
)
from server import Handler, Snapshot

DAY = 86400
HOUR = 3600


def sample_snapshot(now: int) -> dict:
    return {
        "started": now,
        "pending": [],
        "sources": {
            "claude": {
                "value": [
                    {"name": "5-hour", "left": 84.0, "reset": now + 4 * HOUR},
                    {"name": "Weekly", "left": 87.0, "reset": now + 2 * DAY},
                    {"name": "Weekly · Fable", "left": 100.0, "reset": now + 2 * DAY},
                ],
                "at": now,
                "failed": False,
                "stale": False,
            },
            "codex": {
                "value": [
                    {"name": "Weekly", "left": 91.0, "reset": now + 6 * DAY},
                ],
                "at": now,
                "failed": False,
                "stale": False,
            },
            "agy": {
                "value": [
                    {"name": "Gemini · Weekly", "left": 81.5, "reset": now + 6 * DAY},
                    {"name": "Gemini · 5-hour", "left": 92.7, "reset": now + 4 * HOUR},
                    {"name": "Claude + GPT · Weekly", "left": 100.0, "reset": None},
                    {"name": "Claude + GPT · 5-hour", "left": 100.0, "reset": None},
                ],
                "at": now,
                "failed": False,
                "stale": False,
            },
            "alibaba": {
                "value": [
                    {"name": "Monthly", "left": 13.8, "reset": now + 22 * DAY},
                ],
                "at": now,
                "failed": False,
                "stale": False,
            },
            "zai": {
                "value": [
                    {"name": "5-hour", "left": 100.0, "reset": None},
                    {"name": "Weekly", "left": 0.0, "reset": now + 3 * DAY},
                    {
                        "name": "Monthly · tools",
                        "left": 100.0,
                        "reset": now + 20 * DAY,
                        "total": 4000,
                        "remaining": 4000,
                    },
                ],
                "at": now,
                "failed": False,
                "stale": False,
            },
        },
    }


class RankingTests(unittest.TestCase):
    def test_default_catalog_covers_all_five_providers_and_tier_hierarchy(self):
        catalog = load_catalog()
        providers = {entry["provider"] for entry in catalog}
        self.assertEqual(providers, {"claude", "codex", "agy", "alibaba", "zai"})
        by_id = {entry["id"]: entry for entry in catalog}
        self.assertGreater(
            TIER_RANK[by_id["claude-fable"]["tier"]],
            TIER_RANK[by_id["claude-opus"]["tier"]],
        )
        self.assertGreater(
            TIER_RANK[by_id["claude-opus"]["tier"]],
            TIER_RANK[by_id["claude-sonnet"]["tier"]],
        )
        self.assertGreater(
            TIER_RANK[by_id["agy-neon"]["tier"]],
            TIER_RANK[by_id["agy-carbon"]["tier"]],
        )
        self.assertGreater(
            TIER_RANK[by_id["agy-carbon"]["tier"]],
            TIER_RANK[by_id["agy-hydrogen"]["tier"]],
        )

    def test_parse_window_names(self):
        self.assertEqual(parse_window_name("5-hour"), (5 * HOUR, None))
        self.assertEqual(parse_window_name("Weekly"), (7 * DAY, None))
        self.assertEqual(parse_window_name("Weekly · Fable"), (7 * DAY, "Fable"))
        self.assertEqual(parse_window_name("Gemini · 5-hour"), (5 * HOUR, "Gemini"))
        self.assertEqual(parse_window_name("Claude + GPT · Weekly"), (7 * DAY, "Claude + GPT"))
        self.assertEqual(parse_window_name("Monthly · tools"), (30 * DAY, "tools"))
        self.assertEqual(parse_window_name("90 min"), (90 * 60, None))
        self.assertEqual(parse_window_name("Primary"), (None, None))

    def test_rank_by_quota_excludes_exhausted_and_breaks_ties_by_tier(self):
        now = 1_800_000_000
        result = rank_quotas(sample_snapshot(now), by="quota", now=now)
        self.assertEqual(result["by"], "quota")
        self.assertEqual(result["minLeft"], 10)
        ids = [item["id"] for item in result["ranked"]]
        self.assertNotIn("opencode-glm-5.4", ids)
        self.assertEqual(
            ids[:6],
            [
                "agy-opus",
                "agy-sonnet",
                "codex-gpt-6.3-astra",
                "claude-fable",
                "claude-opus",
                "claude-sonnet",
            ],
        )
        self.assertEqual(ids[-1], "opencode-qwen4-max")
        self.assertEqual([item["rank"] for item in result["ranked"]], list(range(1, len(ids) + 1)))

    def test_rank_by_pace_prefers_use_it_or_lose_it_surplus(self):
        now = 1_800_000_000
        result = rank_quotas(sample_snapshot(now), by="pace", now=now)
        ids = [item["id"] for item in result["ranked"]]
        # Claude has 87% weekly left with only 2 days left (+58.4 surplus)
        # Codex has 91% weekly left with 6 days left (+5.3 surplus)
        # AGY Claude+GPT is untouched at 100% with no reset timer (0.0 surplus)
        # AGY Gemini has 81.5% weekly left with 6 days left (-4.2 surplus)
        # Alibaba has 13.8% monthly left with 22 days left (-59.5 surplus)
        self.assertEqual(ids[0], "claude-fable")
        self.assertEqual(ids[3], "codex-gpt-6.3-astra")
        self.assertEqual(ids[4], "agy-opus")
        self.assertEqual(ids[6], "agy-neon")
        self.assertEqual(ids[-1], "opencode-qwen4-max")
        by_id = {item["id"]: item for item in result["ranked"]}
        self.assertGreater(by_id["claude-fable"]["pace"], 50)
        self.assertLess(by_id["opencode-qwen4-max"]["pace"], -50)

    def test_rank_by_tier_orders_by_tier_then_remaining_quota(self):
        now = 1_800_000_000
        result = rank_quotas(sample_snapshot(now), by="tier", now=now)
        ids = [item["id"] for item in result["ranked"]]
        # Flagship models first, sorted by remaining quota: codex (91) > claude-fable (84) > agy-neon (81.5)
        self.assertEqual(ids[:3], ["codex-gpt-6.3-astra", "claude-fable", "agy-neon"])
        # High tier next: agy-opus (100) > claude-opus (84) > agy-carbon (81.5) > opencode-qwen4-max (13.8)
        self.assertEqual(
            ids[3:7],
            ["agy-opus", "claude-opus", "agy-carbon", "opencode-qwen4-max"],
        )

    def test_pool_isolation_for_claude_agy_and_zai_tools(self):
        now = 1_800_000_000
        snap = sample_snapshot(now)
        # Exhaust only Claude's Fable pool: claude-fable drops, opus & sonnet stay.
        snap["sources"]["claude"]["value"][2]["left"] = 0.0
        # Exhaust AGY Gemini pool: Gemini models drop, Claude + GPT stays.
        snap["sources"]["agy"]["value"][0]["left"] = 0.0
        # Give Z.AI healthy inference quota but 0% tools quota: glm-5.4 stays eligible.
        snap["sources"]["zai"]["value"][1]["left"] = 75.0
        snap["sources"]["zai"]["value"][2]["left"] = 0.0

        ids = {item["id"] for item in rank_quotas(snap, now=now)["ranked"]}
        self.assertNotIn("claude-fable", ids)
        self.assertIn("claude-opus", ids)
        self.assertIn("claude-sonnet", ids)
        self.assertNotIn("agy-neon", ids)
        self.assertNotIn("agy-carbon", ids)
        self.assertIn("agy-opus", ids)
        self.assertIn("opencode-glm-5.4", ids)

    def test_fail_closed_for_pending_stale_failed_expired_and_zero(self):
        now = 1_800_000_000
        snap = sample_snapshot(now)
        snap["pending"] = ["codex"]
        snap["sources"]["claude"]["stale"] = True
        snap["sources"]["agy"]["failed"] = True
        snap["sources"]["alibaba"]["value"][0]["reset"] = now  # expired
        # Z.AI Weekly is 0% — even with min_left=0 it must stay excluded.
        result = rank_quotas(snap, min_left=0, now=now)
        self.assertEqual(result["ranked"], [])
        self.assertEqual(result["pending"], ["codex"])

    def test_min_left_threshold_filters_low_quotas_but_allows_positive_when_zero(self):
        now = 1_800_000_000
        snap = sample_snapshot(now)
        snap["sources"]["alibaba"]["value"][0]["left"] = 4.0
        default_ids = {item["id"] for item in rank_quotas(snap, now=now)["ranked"]}
        self.assertNotIn("opencode-qwen4-max", default_ids)

        relaxed_ids = {item["id"] for item in rank_quotas(snap, min_left=0, now=now)["ranked"]}
        self.assertIn("opencode-qwen4-max", relaxed_ids)
        self.assertNotIn("opencode-glm-5.4", relaxed_ids)

    def test_catalog_reloads_when_file_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.json"
            entry = {
                "id": "codex-a",
                "cli": "codex",
                "provider": "codex",
                "model": "gpt-6.3-astra",
                "pool": None,
                "tier": "high",
            }
            path.write_text(json.dumps([entry]), encoding="utf-8")
            self.assertEqual(load_catalog(path)[0]["tier"], "high")
            entry["tier"] = "flagship"
            entry["id"] = "codex-flagship"
            path.write_text(json.dumps([entry]), encoding="utf-8")
            loaded = load_catalog(path)
            self.assertEqual(loaded[0]["id"], "codex-flagship")
            self.assertEqual(loaded[0]["tier"], "flagship")

    def test_parse_rank_query_validation(self):
        self.assertEqual(parse_rank_query(""), ("quota", 10))
        self.assertEqual(parse_rank_query("by=pace&min_left=25"), ("pace", 25.0))
        self.assertEqual(parse_rank_query("by=tier&min_left=0"), ("tier", 0.0))
        for bad in (
            "by=unknown",
            "by=quota&by=pace",
            "min_left=-1",
            "min_left=101",
            "min_left=nan",
            "min_left=abc",
            "min_left=",
            "sort=pace",
        ):
            with self.assertRaises(ValueError, msg=bad):
                parse_rank_query(bad)


class RankEndpointTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        self.server.snapshot = Snapshot({})
        self.now = 1_800_000_000
        with patch("server.time.time", return_value=self.now):
            self.server.snapshot.read_one(
                "codex", lambda: [bucket("Weekly", 10, self.now + 6 * DAY)]
            )
            self.server.snapshot.read_one(
                "alibaba", lambda: [bucket("Monthly", 85, self.now + 20 * DAY)]
            )
            self.server.snapshot.read_one(
                "claude",
                lambda: [
                    bucket("5-hour", 20, self.now + 3 * HOUR),
                    bucket("Weekly", 25, self.now + DAY),
                    bucket("Weekly · Fable", 10, self.now + DAY),
                ],
            )
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def fetch(self, path, method="GET", **headers):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.request(method, path, headers=headers)
        res = conn.getresponse()
        body = res.read().decode("utf-8")
        conn.close()
        return res.status, body

    def test_rank_endpoint_modes_and_errors(self):
        with patch("server.time.time", return_value=self.now):
            status, body = self.fetch("/api/rank")
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data["by"], "quota")
            self.assertEqual(data["ranked"][0]["id"], "codex-gpt-6.3-astra")
            self.assertEqual(data["ranked"][-1]["provider"], "alibaba")

            status, body = self.fetch("/api/rank?by=pace")
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data["by"], "pace")
            self.assertEqual(data["ranked"][0]["id"], "claude-fable")

            status, body = self.fetch("/api/rank?by=tier&min_left=20")
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(data["by"], "tier")
            self.assertEqual(data["minLeft"], 20)
            self.assertTrue(all(item["provider"] != "alibaba" for item in data["ranked"]))

            status, body = self.fetch("/api/rank", Accept="text/html")
            self.assertEqual(status, 200)
            self.assertIn("\n  ", body)

            status, body = self.fetch("/api/rank?by=bogus")
            self.assertEqual(status, 400)
            self.assertIn("error", json.loads(body))

            status, _ = self.fetch("/api/rank", method="POST")
            self.assertEqual(status, 404)

            status, _ = self.fetch("/api/rank", Origin="https://elsewhere.test")
            self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
