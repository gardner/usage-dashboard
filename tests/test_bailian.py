"""Bailian CLI quota contract. No cloud calls or stored credentials."""

import json
import subprocess
import unittest
from unittest.mock import patch

import quotas
from server import Snapshot


class BailianTests(unittest.TestCase):
    def test_monthly_usage_is_a_fraction_and_reset_is_epoch_milliseconds(self):
        result = quotas.parse_alibaba(
            {
                "per1MonthPercentage": 0.314,
                "per1MonthResetTime": 1_810_000_000_000,
                "hasQuotaData": True,
            }
        )
        self.assertEqual(result, [{"name": "Monthly", "left": 68.6, "reset": 1810000000}])

    def test_multiple_windows_and_zero_usage(self):
        result = quotas.parse_alibaba(
            {
                "per1WeekPercentage": 1,
                "per5HourPercentage": 0,
                "per1MonthPercentage": 0.5,
                "per1DayResetTime": 1_810_000_000_000,
            }
        )
        self.assertEqual(
            [(r["name"], r["left"]) for r in result],
            [("5-hour", 100), ("Weekly", 0), ("Monthly", 50)],
        )
        self.assertIsNone(result[0]["reset"])

    def test_no_quota_or_invalid_data_never_means_full_balance(self):
        for item in (
            {},
            {"hasQuotaData": False},
            {"per1MonthResetTime": 123},
            {"per1MonthPercentage": None},
            {"per1MonthPercentage": True},
            {"per1MonthPercentage": 42},
            {"per1MonthPercentage": -1},
            {"per1MonthPercentage": float("nan")},
        ):
            with self.subTest(item=item), self.assertRaises(ValueError):
                quotas.parse_alibaba(item)

    def test_invokes_only_singapore_console_usage(self):
        with patch("quotas.command", return_value=json.dumps({"per1MonthPercentage": 0.25})) as cli:
            self.assertEqual(quotas.READERS["alibaba"]()[0]["left"], 75)
        args = cli.call_args.args
        self.assertEqual(args[:3], ("bl", "usage", "token-plan"))
        for flag, value in (
            ("--console-site", "international"),
            ("--console-region", "ap-southeast-1"),
            ("--output", "json"),
        ):
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertNotIn("--api-key", args)

    def test_needs_login_then_recovers_and_preserves_last_good_value(self):
        snap = Snapshot({})
        error = subprocess.CalledProcessError(3, ["bl"], output=b"sensitive info")
        fake = json.dumps({"per1MonthPercentage": 0.2, "private": "sensitive info"})
        with patch("quotas.command", side_effect=[error, fake, error]):
            snap.read_one("alibaba", quotas.alibaba)
            failed = snap.snapshot()["sources"]["alibaba"]
            self.assertTrue(failed["failed"])
            self.assertTrue(failed["loginRequired"])
            self.assertNotIn("value", failed)
            snap.read_one("alibaba", quotas.alibaba)
            live = snap.snapshot()["sources"]["alibaba"]
            self.assertFalse(live["failed"])
            self.assertFalse(live.get("loginRequired"))
            snap.read_one("alibaba", quotas.alibaba)
            stale = snap.snapshot()["sources"]["alibaba"]
            self.assertTrue(stale["failed"])
            self.assertEqual(stale["value"], live["value"])
            self.assertNotIn("sensitive info", json.dumps(snap.snapshot()))
