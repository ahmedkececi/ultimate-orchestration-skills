"""Weekly quota pacing from a known reset."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/qb-benchmarks/scripts"))
from pace import daily_share


class PaceTests(unittest.TestCase):
    now = datetime(2026, 12, 26, tzinfo=timezone.utc)

    def test_share_uses_fractional_days_and_windows(self):
        reset = self.now + timedelta(hours=36)
        self.assertEqual(daily_share(60, reset, self.now), (20, 7.2))
        self.assertEqual(daily_share(96, reset, self.now), (0, 7.2))

    def test_missing_past_or_invalid_values_give_no_share(self):
        reset = self.now + timedelta(hours=24)
        for pct, when, now in ((None, reset, self.now), (30, None, self.now), (30, reset, None),
                               (30, self.now, self.now), (30, self.now - timedelta(hours=1), self.now),
                               (float("nan"), reset, self.now), (101, reset, self.now)):
            with self.subTest(pct=pct, when=when, now=now):
                self.assertIsNone(daily_share(pct, when, now))
