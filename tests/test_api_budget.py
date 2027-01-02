"""API budget limits, usage and sharing without a provider."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))
import connect_ai


class BudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ws = self.root / "one"
        self.ws.mkdir()
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.root / "private" / "quota.json"))
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, ws=None, ok=True):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            try:
                rc = connect_ai.main(["--workspace", str(ws or self.ws), *args])
            except SystemExit as error:
                rc = error.code
        self.assertEqual(rc == 0, ok, output.getvalue())
        return output.getvalue().strip()

    def add(self, *args, pool="lab", ws=None, ok=True):
        self.cli("add", "--pool", pool, "--runner", "claude", "--base-url", "http://127.0.0.1:1",
                 "--model", "model-a", *args, ws=ws, ok=ok)

    def test_total_money_status_text_and_json(self):
        self.add("--limit", "money", "--total-usd", "50", "--input-usd", "10", "--output-usd", "20")
        card = connect_ai.load(self.ws)["lab"]
        connect_ai.charge(self.ws, "lab", card, "2026-12")
        connect_ai.charge(self.ws, "lab", card, "2026-12", (2700000, 0))
        self.assertEqual(self.cli("budget"), "Local-1 (lab) · 27.00 / 50 USD · 54% · total")
        expected = [dict(pool="lab", name="lab", spent=27, limit=50, unit="USD", pct=54, period="total")]
        self.assertEqual(connect_ai.budgets(self.ws), expected)
        self.assertEqual(json.loads(self.cli("budget", "--pool", "lab", "--format", "json")), expected)
        connect_ai.charge(self.ws, "lab", card, "2027-01")
        self.assertEqual(connect_ai.budgets(self.ws)[0]["spent"], 27.14)

    def test_token_budget_without_prices_and_monthly_reset(self):
        for flag, pool in (("--monthly-tokens", "monthly"), ("--total-tokens", "lifetime")):
            self.add("--limit", "tokens", flag, "25000", pool=pool)
            card = connect_ai.load(self.ws)[pool]
            connect_ai.charge(self.ws, pool, card, "2026-12")
            connect_ai.charge(self.ws, pool, card, "2026-12", (100, 10, 20, 30))
            connect_ai.charge(self.ws, pool, card, "2027-01")
            rows = {r["pool"]: r for r in connect_ai.budgets(self.ws, month="2027-01")}
            self.assertEqual(rows[pool]["spent"], 12160 if pool == "lifetime" else 12000)
            self.assertEqual(rows[pool]["unit"], "tokens")
            self.assertEqual(rows[pool]["period"], "total" if pool == "lifetime" else "2027-01")
        self.add("--limit", "tokens", "--total-tokens", "25000", "--monthly-tokens", "24000", ok=False)
        self.add("--limit", "tokens", "--total-tokens", "1.5", ok=False)
        self.add("--limit", "tokens", "--total-tokens", "10", "--input-usd", "2", ok=False)

    def test_one_private_budget_across_simultaneous_starts(self):
        other = self.root / "two"
        other.mkdir()
        for ws, pool in ((self.ws, "lab"), (other, "second")):
            self.add("--limit", "tokens", "--total-tokens", "20000", "--budget", "team",
                     pool=pool, ws=ws)
        gate = Barrier(2)

        def reserve(ws, pool):
            card = connect_ai.load(ws)[pool]
            gate.wait(timeout=5)
            try:
                connect_ai.charge(ws, pool, card, "2026-12")
            except ValueError as error:
                self.assertIn("budget", str(error))
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as workers:
            starts = [workers.submit(reserve, ws, pool) for ws, pool in ((self.ws, "lab"), (other, "second"))]
            self.assertEqual(sum(f.result() for f in starts), 1)
        self.assertEqual(connect_ai.budgets(other)[0]["spent"], 12000)
        self.cli("budget", "--pool", "lab", "--set", "30000")
        self.assertEqual(connect_ai.budgets(other)[0]["limit"], 30000)
        private = self.root / "private"
        posix = os.name != "nt"  # Windows has no such mode bits.
        self.assertTrue(not posix or private.stat().st_mode & 0o777 == 0o700)
        for path in private.glob("*.json"):
            self.assertTrue(not posix or path.stat().st_mode & 0o777 == 0o600)
            self.assertNotIn(str(self.root), path.read_text())
        self.assertFalse((other / connect_ai.LEDGER).exists())

    def test_a_shared_budget_names_each_connection(self):
        for pool in ("lab", "second"):
            self.add("--limit", "tokens", "--total-tokens", "20000", "--budget", "team", pool=pool)
        self.assertEqual(self.cli("budget"), "Local-1 (lab), Local-2 (second) · team · 0 / 20000 tokens · 0% · total")

    def test_missing_budget_blocks_only_its_pool_and_can_be_set_again(self):
        self.add("--limit", "tokens", "--total-tokens", "20000")
        card = connect_ai.load(self.ws)["lab"]
        path = connect_ai.budget_path(self.ws, card)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "budget"):
            connect_ai.charge(self.ws, "lab", card, "2026-12")
        self.add("--limit", "tokens", "--total-tokens", "30000", pool="other")
        other = connect_ai.load(self.ws)["other"]
        connect_ai.charge(self.ws, "other", other, "2026-12")
        states = {}
        connect_ai.prepare(self.ws, connect_ai.load(self.ws), [], states, {}, None, datetime.now(timezone.utc))
        self.assertTrue(states["lab"]["excluded"])
        self.assertFalse(states["other"]["excluded"])
        self.assertIn("40000", self.cli("budget", "--pool", "lab", "--set", "40000"))
        self.assertEqual(connect_ai.budgets(self.ws, "other")[0]["spent"], 12000)

    def test_set_recreates_a_deleted_budget_file(self):
        self.add("--limit", "tokens", "--total-tokens", "20000")
        connect_ai.budget_path(self.ws, connect_ai.load(self.ws)["lab"]).unlink()
        self.assertIn("50000", self.cli("budget", "--pool", "lab", "--set", "50000"))

    def test_damaged_budget_does_not_stop_subscription_routing(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        self.addCleanup(sys.path.pop, 0)
        from test_resolve_lanes import authorized_lane, fresh_state, profile_text, resolve_lanes

        self.add("--limit", "tokens", "--total-tokens", "20000")
        cards = connect_ai.load(self.ws)
        path = connect_ai.budget_path(self.ws, cards["lab"])
        lane = authorized_lane("gpt-6.2-sol", "high", "codex", roles=["coding"])
        (self.ws / resolve_lanes.WORKSPACE_PROFILE).write_text(profile_text(lane))
        state = fresh_state(datetime.now(timezone.utc).isoformat())
        (self.ws / resolve_lanes.WORKSPACE_STATE).write_text(json.dumps({"codex": state}))
        for text in ("{", '{"limits":{"lab":null}}', '{"limits":[]}'):
            path.write_text(text)
            report = resolve_lanes.resolve_from_paths(workspace=self.ws, candidate="gpt-6.2-sol:high", unit_size="s")
            self.assertTrue(report["decision"]["can_start"])
            with self.assertRaises(ValueError):
                connect_ai.charge(self.ws, "lab", cards["lab"], "2026-12")
            self.cli("budget", "--pool", "lab", "--set", "20000", ok=False)
            self.assertEqual(path.read_text(), text)

    def test_cache_prices_and_per_model_override(self):
        self.add("--limit", "money", "--total-usd", "50", "--input-usd", "30", "--output-usd", "15",
                 "--model", "model-b", "--model-price", "model-b=30,15,3,6")
        card = connect_ai.load(self.ws)["lab"]
        usage = dict(input_tokens=5000, output_tokens=4000, cache_read_input_tokens=100000)
        claude = json.dumps(dict(type="result", subtype="success", usage=usage))
        codex = json.dumps(dict(type="turn.completed", usage=dict(
            input_tokens=105000, output_tokens=4000, cached_input_tokens=100000)))
        for runner, output in (("claude", claude), ("codex", codex)):
            tokens = connect_ai.result(runner, output)[2]
            self.assertEqual(sum(tokens), 109000)
            self.assertEqual(connect_ai.cost(card, tokens, "model-a"), Decimal("3.21"))
            self.assertEqual(connect_ai.cost(card, tokens, "model-b"), Decimal("0.51"))
        self.assertIn("full input price", self.cli("show", "--pool", "lab"))
        self.add("--limit", "money", "--total-usd", "50", "--input-usd", "30", "--output-usd", "15",
                 "--cache-read-usd", "0", "--cache-write-usd", "6")
        card = connect_ai.load(self.ws)["lab"]
        usage["cache_creation_input_tokens"] = 20000
        tokens = connect_ai.result("claude", json.dumps(dict(type="result", subtype="success", usage=usage)))[2]
        self.assertEqual(connect_ai.cost(card, tokens, "model-a"), Decimal("0.33"))

    def test_projected_size_hits_stop_at_exactly_95_percent(self):
        self.add("--limit", "tokens", "--total-tokens", "40000")
        card = connect_ai.load(self.ws)["lab"]
        with self.assertRaisesRegex(ValueError, "budget"):
            connect_ai.charge(self.ws, "lab", card, "2026-12", size="xl")
        connect_ai.charge(self.ws, "lab", card, "2026-12", size="xs")
        connect_ai.charge(self.ws, "lab", card, "2026-12", (23000, 3000), size="xs")
        with self.assertRaisesRegex(ValueError, "budget"):
            connect_ai.charge(self.ws, "lab", card, "2026-12", size="m")
        self.assertEqual(connect_ai.budgets(self.ws)[0]["spent"], 26000)
        state = {"api_budget": {"spent": "33000", "limit": "40000"}}
        self.assertTrue(connect_ai.budget_projection(card, "model-a", "xs", state)["deprioritized"])
        connect_ai.charge(self.ws, "lab", card, "2026-12", size="xs")
        connect_ai.charge(self.ws, "lab", card, "2026-12", (7000, 0), size="xs")
        with self.assertRaisesRegex(ValueError, "budget"):
            connect_ai.charge(self.ws, "lab", card, "2026-12", size="xs")
