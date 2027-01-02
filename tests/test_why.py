"""Saved choices and live routing explanations."""

import ast
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))

import resolve_lanes as lanes
import unit
import why


class WhyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(os.environ, {"ORCHESTRATION_SHARED_QUOTA": str(self.root / "shared.json")})
        env.start()
        self.addCleanup(env.stop)
        self.log = self.root / unit.LOG
        self.log.parent.mkdir()
        self.now = datetime.now(timezone.utc)
        self.lane = {"model": "gpt-6.2-sol", "effort": "high", "pool": "codex"}

    def event(self, uid, event, **fields):
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(schema_version=1, id=uid, event=event,
                                         time=self.now.isoformat(), **fields)) + "\n")

    def run_why(self, *args, lang="en"):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = why.main(["--workspace", str(self.root), "--lang", lang, *args])
        return code, out.getvalue()

    def test_latest_finished_choice_and_open_legacy_unit(self):
        self.event("old", "started", lane=self.lane, role="coding", size="m")
        self.event("new", "started", lane=self.lane, role="coding", size="m",
                   choice={"chosen": {**self.lane, "score": 92, "headroom": 45, "reason_codes": ["ready"]},
                           "alternatives": [{**self.lane, "effort": "medium", "score": 88, "headroom": 39,
                                             "reason_codes": ["projected_overflow", "future_reason"]}]})
        self.event("new", "finished", result="accepted")
        code, output = self.run_why()
        self.assertEqual(code, 0)
        for text in ("new", "accepted", "gpt-6.2-sol:high", "gpt-6.2-sol:medium", "92", "45%", "future_reason"):
            self.assertIn(text, output)
        self.assertNotIn("projected_overflow", output)
        code, output = self.run_why("old", lang="tr")
        self.assertEqual(code, 0)
        self.assertIn("gpt-6.2-sol:high", output)
        self.assertIn("kaydedilmedi", output)
        self.assertIn("açık", output)

    def test_live_checklist_uses_real_resolver_without_reserving(self):
        profile, state = (self.root / p for p in (lanes.WORKSPACE_PROFILE, lanes.WORKSPACE_STATE))
        profile.write_text(lanes.PROFILE_MARKER + '\n```json\n{"extends":"default","pools":["codex"]}\n```\n')
        def write_state(pct, **more):
            state.write_text(json.dumps({"codex": {"five_hour_pct": pct, "weekly_pct": 5,
                                                  "observed_at": self.now.isoformat()}, **more}))
        write_state(5)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        args = ("--role", "coding", "--unit-size", "m", "--candidate", "gpt-6.2-sol:high")
        code, output = self.run_why(*args)
        self.assertEqual(code, 0)
        for line in ("Allowed: yes.", "Fits the work: yes.", "Quota read: yes.",
                     "Quota enough after this unit: yes.", "Reserved by others: no.", "Pool open: yes."):
            self.assertIn(line, output.splitlines())
        self.assertIn("gpt-6.2-sol:high", output.splitlines()[-1])
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)
        write_state(79, _pending={"another": {**self.lane, "unit_size": "m", "five_hour_pct": 79,
                   "weekly_pct": 5, "observed_at": self.now.isoformat(), "created_at": self.now.isoformat(),
                   "reservations": {"codex": {"five_hour": {"pct": 79, "remaining": 10,
                                                             "source_time": self.now.isoformat()}}}}})
        code, output = self.run_why(*args)
        self.assertEqual(code, 0)
        self.assertIn("Quota enough after this unit: no.", output)
        self.assertIn("Reserved by others: yes.", output)
        code, output = self.run_why(*args, "--restricted-data")
        self.assertEqual(code, 0)
        self.assertIn("Allowed: no.", output)
        self.assertIn("Fits the work: yes.", output)

    def test_budget_words_also_fit_lifetime_token_limits(self):
        for lang, monthly in (("en", "monthly"), ("tr", "aylık")):
            step = why.next_step(dict(can_start=False, next_startable=None), ["pool_budget"],
                                 lambda en, tr: tr if lang == "tr" else en, False)
            self.assertNotIn(monthly, why.reason("pool_budget", lang) + step)

    def test_missing_units_and_invalid_preview_fail_with_a_next_step(self):
        code, output = self.run_why()
        self.assertEqual(code, 1)
        self.assertIn("No units have been recorded", output)
        code, output = self.run_why("--role", "coding")
        self.assertEqual(code, 1)
        self.assertIn("--unit-size", output)

    def test_every_resolver_reason_code_has_two_sentences(self):
        source = ast.parse(Path(lanes.__file__).read_text(encoding="utf-8"))
        functions = {item.name: item for item in source.body if isinstance(item, ast.FunctionDef)}

        def values(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return {node.value}
            if isinstance(node, (ast.List, ast.Tuple)):
                return set().union(*(values(item) for item in node.elts))
            if isinstance(node, ast.IfExp):
                return values(node.body) | values(node.orelse)
            return set()

        codes = set(lanes.EXCLUSION_CODES.values())
        for name in ("_reason_codes", "build_decision"):
            for node in ast.walk(functions[name]):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append":
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "codes":
                        codes.update(values(node.args[0]))
                if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "codes" for t in node.targets):
                    codes.update(values(node.value))
                    if isinstance(node.value, ast.ListComp):
                        codes.update(values(node.value.generators[0].iter))
        for node in ast.walk(functions["parse_provider_state"]):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "effective_state" for t in node.targets):
                codes.update("pool_" + state.replace("-", "_") for state in values(node.value))
        codes.add("pool_budget")  # A connection card supplies this state.
        self.assertGreater(len(codes), 25)
        for code in codes:
            with self.subTest(code=code):
                for lang in ("en", "tr"):
                    self.assertTrue(why.reason(code, lang).endswith("."))
        self.assertEqual(why.reason("unknown_code", "en"), "unknown_code")


if __name__ == "__main__":
    unittest.main()
