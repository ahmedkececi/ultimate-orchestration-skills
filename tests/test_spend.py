"""Token logs of the three clients, priced as API calls."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import spend

PRICES = {"claude-opus-5-6": {"input": 4, "output": 20, "cache_read": 0.4, "cache_write": 5, "cache_write_1h": 8},
          "gpt-x": {"input": 1, "output": 10, "cache_read": 0.1, "cache_write": 1,
                    "long": {"over": 1000, "input": 2, "output": 20, "cache_read": 0.2, "cache_write": 2}},
          "gemini-x": {"input": 1, "output": 2, "cache_read": 0.1, "cache_write": 0}}


def number(field, value):
    return varint(field << 3) + varint(value)


def varint(value):
    out = b""
    while value > 127:
        out += bytes([value & 127 | 128])
        value >>= 7
    return out + bytes([value])


def message(field, body):
    return varint(field << 3 | 2) + varint(len(body)) + body


class SpendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.ws = self.home / "project"
        self.ws.mkdir()
        self.now = datetime.now().astimezone()
        env = patch.dict(os.environ, ORCHESTRATION_SHARED_QUOTA=str(self.home / "private" / "shared.json"))
        env.start()
        self.addCleanup(env.stop)
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(name, None)
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def stamp(self, **back):
        return (self.now - timedelta(**back)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def log(self, name, rows):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def claude(self, name, uid, output, **more):
        use = {"input_tokens": 1000, "output_tokens": output, "cache_read_input_tokens": 10000,
               "cache_creation_input_tokens": 300, "cache_creation": {"ephemeral_1h_input_tokens": 100}, **more}
        return self.log(f".claude/projects/p/{name}.jsonl", [
            {"type": "assistant", "timestamp": self.stamp(), "requestId": "r", "cwd": str(self.ws),
             "message": {"id": uid, "model": "claude-opus-5-6-20261101", "usage": dict(use, output_tokens=count)}}
            for count in (1, output)])

    def codex_rows(self, model="gpt-x", start=0):
        def count(total, fresh):
            return {"timestamp": self.stamp(), "type": "event_msg", "payload": {"type": "token_count", "info": {
                "total_token_usage": {"total_tokens": total},
                "last_token_usage": {"input_tokens": fresh, "cached_input_tokens": 100, "output_tokens": 10}}}}
        return [{"timestamp": self.stamp(), "type": "turn_context", "payload": {"model": model, "cwd": str(self.ws)}},
                count(start + 210, 200), count(start + 210, 200), count(start + 2220, 2000)]

    def scan(self, **options):
        return spend.scan([self.ws], prices=PRICES, now=self.now, **options)

    def test_claude_counts_a_reply_once_with_its_final_size(self):
        self.claude("a", "m1", 500)
        self.claude("resumed", "m1", 500)
        report = self.scan()
        want = (1000 * 4 + 500 * 20 + 10000 * 0.4 + 200 * 5 + 100 * 8) / 1e6
        self.assertEqual(len(report["entries"]), 1)
        self.assertAlmostEqual(report["entries"][0][4], want)
        self.assertEqual(report["entries"][0][1:4], ["claude", "", "claude-opus-5-6"])
        self.claude("fast", "m2", 500, speed="fast", server_tool_use={"web_search_requests": 3})
        self.assertAlmostEqual(self.scan()["entries"][0][4], want * 3 + 0.03)

    def test_codex_skips_repeated_totals_and_prices_long_prompts(self):
        self.log(".codex/sessions/2026/a.jsonl", self.codex_rows())
        self.log(".codex-pc1/sessions/b.jsonl", self.codex_rows("unknown-model", 5))
        report = self.scan()
        want = (100 * 1 + 100 * 0.1 + 10 * 10 + 1900 * 2 + 100 * 0.2 + 10 * 20) / 1e6
        self.assertAlmostEqual(report["entries"][0][4], want)
        self.assertEqual(report["unpriced"], {"unknown-model": 2220})
        self.assertEqual(report["sessions"][0]["cwd"], str(self.ws))

    def test_compressed_codex_logs(self):
        path = self.log(".codex/sessions/a.jsonl", self.codex_rows())
        packed = path.with_name("a.jsonl.zst")
        try:
            from compression import zstd
            packed.write_bytes(zstd.compress(path.read_bytes()))
        except ImportError:
            if shutil.which("zstd"):
                subprocess.run(["zstd", "-q", str(path), "-o", str(packed)], check=True)
            else:
                packed.write_bytes(b"x")
        plain = self.scan()["entries"]
        path.unlink()
        if sys.version_info >= (3, 14) or shutil.which("zstd"):
            self.assertEqual(self.scan()["entries"], plain)
        if sys.version_info < (3, 14):
            spend.cache_path().unlink()
            with patch.object(spend.shutil, "which", return_value=None):
                report = self.scan()
            self.assertEqual((report["entries"], report["unread"]), ([], 1))

    def gemini(self, folder, name):
        path = self.home / f".gemini/{folder}/conversations/{name}.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        base = sqlite3.connect(path)
        base.execute("CREATE TABLE steps (idx INTEGER, metadata BLOB)")
        base.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
        base.execute("CREATE TABLE trajectory_metadata_blob (data BLOB)")
        base.execute("INSERT INTO steps VALUES (0, ?)", (message(1, number(1, int(self.now.timestamp()))),))
        body = message(4, number(2, 1000) + number(3, 200) + number(5, 5000)) + message(19, b"gemini-x-high")
        base.execute("INSERT INTO gen_metadata VALUES (0, ?)", (message(1, body),))
        base.execute("INSERT INTO gen_metadata VALUES (1, ?)", (b"\xff\xff",))
        base.execute("INSERT INTO trajectory_metadata_blob VALUES (?)", (message(1, b"file:///tmp/my%20app"),))
        base.commit()
        base.close()
        return path, body

    def test_gemini_database(self):
        path, _ = self.gemini("antigravity-cli", "c")
        before = sorted(path.parent.iterdir())
        report = self.scan()
        self.assertAlmostEqual(report["entries"][0][4], (1000 + 400 + 500) / 1e6)
        self.assertEqual(report["sessions"][0]["cwd"], "/tmp/my app")
        self.assertEqual(sorted(path.parent.iterdir()), before)

    def test_gemini_desktop_usage_and_copied_conversation(self):
        self.gemini("antigravity-cli", "shared")
        copied, body = self.gemini("antigravity", "shared")
        self.gemini("antigravity", "desktop")
        with sqlite3.connect(copied) as base:
            base.execute("INSERT INTO gen_metadata VALUES (2, ?)", (message(1, body),))
        base.close()
        report = self.scan()
        self.assertEqual(report["entries"][0][5], 3 * 6200)
        self.assertEqual(len(report["sessions"]), 2)

    def test_cache_serves_unchanged_files_and_drops_deleted_ones(self):
        path = self.claude("a", "msg-of-this-test", 500)
        first = self.scan()
        with patch.object(spend, "_read", side_effect=AssertionError):
            self.assertEqual(self.scan(), first)
        self.assertNotIn("msg-of-this-test", spend.cache_path().read_text(encoding="utf-8"))
        path.unlink()
        self.assertEqual(self.scan()["entries"], [])
        spend.cache_path().write_text("[", encoding="utf-8")
        self.assertEqual(self.scan()["entries"], [])

    def test_unit_cost_needs_the_model_the_folder_and_the_time(self):
        start = self.now.timestamp()
        session = {"provider": "claude", "account": "", "cwd": str(self.ws / "src"), "models": {"claude-opus-5-6": [3.0, 90]}}
        report = {"sessions": [dict(session, start=start - 300), dict(session, start=start - 9000),
                               dict(session, start=start - 300, cwd=str(self.home / "elsewhere")),
                               dict(session, start=start - 300, models={"gpt-x": [50, 1]})]}
        item = {"lane": {"model": "claude-opus-5-6"}, "started_at": self.stamp(minutes=10), "result": "accepted",
                "finished_at": self.stamp(minutes=2)}
        costs = spend.unit_costs(report, self.ws, {"u1": item}, self.now)
        self.assertEqual(costs, {"u1": {"usd": 3.0, "tokens": 90, "shared": False}})
        both = spend.unit_costs(report, self.ws, {"u1": item, "u2": item}, self.now)
        self.assertEqual(both["u2"], {"usd": 1.5, "tokens": 45, "shared": True})
        rows = [{"unit": uid, "role": "coding", "model": "claude-opus-5-6", "effort": "high", "result": result,
                 "date": "2026-12-20"} for uid, result in (("u1", "pass"), ("u2", "fail"))]
        card = spend.scorecard(rows, {"u1": item}, costs)["claude-opus-5-6"]
        self.assertEqual((card["passed"], card["total"], card["usd"], round(card["seconds"])), (1, 2, 3.0, 480))

    def test_price_list_is_complete(self):
        for name, price in spend.load_prices().items():
            self.assertEqual(name, name.lower())
            for rates in (price, price.get("long", price)):
                for field in ("input", "output", "cache_read", "cache_write"):
                    self.assertGreaterEqual(rates[field], 0, name)
            self.assertEqual(spend.price_of(spend.load_prices(), name)[1], name)

    def test_model_suffixes_match_prices_and_units(self):
        model = "claude-opus-5-6"
        prices = {**PRICES, f"lab/{model}": {"input": 6, "output": 20}}
        for prefix in ("", "lab/"):
            name = prefix + model
            for suffix in ("-20261101", "-2026-11-01", "-latest", "-preview", "-high"):
                with self.subTest(model=name + suffix):
                    self.assertEqual(spend.price_of(prices, name + suffix), (prices[name], name))
                    report = {"sessions": [{"cwd": str(self.ws), "start": self.now.timestamp(),
                                            "models": {name: [3.0, 90]}}]}
                    units = {"u1": {"lane": {"model": name + suffix}, "started_at": self.now.isoformat()}}
                    self.assertEqual(spend.unit_costs(report, self.ws, units, self.now),
                                     {"u1": {"usd": 3.0, "tokens": 90, "shared": False}})

    def test_effort_suffix_keeps_the_priced_model_variant(self):
        prices = spend.load_prices()
        for name, effort in (("gemini-3.1-pro-preview", "high"), ("gemini-3-flash-preview", "medium"),
                             ("gemini-pro-latest", "high"), ("gpt-daybreak-blue-latest", "high")):
            with self.subTest(name=name):
                self.assertEqual(spend.price_of(prices, f"lab/{name}-{effort}"), (prices[name], name))
        self.assertEqual(spend.price_of(PRICES, "gpt-x-20261101-high"), (PRICES["gpt-x"], "gpt-x"))

    def test_command(self):
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "spend.py"), "--workspace", str(self.ws),
                                 "--days", "2"], capture_output=True, encoding="utf-8", timeout=60,
                                env={**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Today", result.stdout)


if __name__ == "__main__":
    unittest.main()
