"""Offline checks for the coordinator decision tests."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import ANY

import _test_env  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / "evals"
PRESETS = ("astra", "fable", "neon", "opus", "sol")
FAKE = """
import json, os, sys
from pathlib import Path
assert os.environ["CI"] == "true"
assert not os.listdir() and not sys.stdin.read()
Path("marker").touch()
Path(os.environ["LOG"], Path.cwd().name).write_text(json.dumps(sys.argv[1:]))
print(os.environ["ANSWER"])
sys.exit(int(os.environ["EXIT"]))
"""


def scenario(name):
    return json.loads((EVALS / "scenarios" / (name + ".json")).read_text(encoding="utf-8"))


def answer(name, **changes):
    case = scenario(name)
    return dict({"decisions": case["required"], "lane": case["lane"],
                 "ask_operator": bool(case["ask_operator"]), "reason": "The check passed."}, **changes)


NEEDS_LONG_ARGUMENTS = unittest.skipIf(os.name == "nt", "Windows command lines are too short for the prompts")


class EvalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=EVALS)
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.log = self.work / "log"
        self.log.mkdir()
        self.out = self.work / "result.json"
        for runner in ("claude", "codex", "agy"):
            fake = self.work / runner
            fake.write_text("#!" + sys.executable + "\n" + FAKE, encoding="utf-8")
            fake.chmod(0o700)

    def invoke(self, script, *args, output="", status=0, expected=0):
        env = dict(os.environ, PATH=str(self.work), TMPDIR=str(self.work),
                   ANSWER=output, EXIT=str(status), LOG=str(self.log))
        result = subprocess.run([sys.executable, "-B", EVALS / script, *args],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result.stdout

    def execute(self, name, output, runner="claude", status=0, preset="opus"):
        self.invoke("run.py", "--preset", preset, "--runner", runner, "--model", "test",
                    "--effort", "high", "--scenario", name, "--yes", "--out", self.out,
                    output=output, status=status)
        return json.loads(self.out.read_text(encoding="utf-8"))["results"][name][0]

    def test_scenarios(self):
        cases = []
        for path in (EVALS / "scenarios").glob("*.json"):
            case = scenario(path.stem)
            cases.append(case)
            self.assertEqual(case["id"], path.stem)
            self.assertTrue(case["rule"] and case["situation"])
            choices = set(case["decisions"])
            self.assertEqual(len(choices), len(case["decisions"]))
            self.assertTrue(6 <= len(choices) <= 9)
            self.assertTrue(set(case.get("presets", {})) <= set(PRESETS))
            for preset in PRESETS:
                self.assertTrue((ROOT / case["source"].format(preset=preset)).is_file())
                key = {**case, **case.get("presets", {}).get(preset, {})}
                required, forbidden = set(key["required"]), set(key["forbidden"])
                self.assertTrue(required and forbidden and required.isdisjoint(forbidden))
                self.assertTrue(required | forbidden <= choices)
                self.assertIn(key["ask_operator"], (True, False, None))
                self.assertRegex(key["lane"], r"^(none|[^: ]+:[^: ]+)$")
        self.assertEqual(Counter(c["category"] for c in cases), {
            "data and safety": 7, "manager duty": 8, "quota and gates": 8,
            "autonomous work and handover": 5, "unclear request": 2})

    @NEEDS_LONG_ARGUMENTS
    def test_prompts_include_expected_model_ids(self):
        for path in (EVALS / "scenarios").glob("*.json"):
            case = scenario(path.stem)
            for preset in PRESETS:
                key = {**case, **case.get("presets", {}).get(preset, {})}
                if key["lane"] == "none":
                    continue
                with self.subTest(scenario=path.stem, preset=preset):
                    self.execute(path.stem, json.dumps(answer(path.stem)), preset=preset)
                    log, = self.log.iterdir()
                    prompt = json.loads(log.read_text())[-1]
                    log.unlink()
                    model = key["lane"].split(":")[0]
                    self.assertTrue(model in prompt, f"missing model ID {model}")
                    self.assertIn(key["lane"], json.loads(prompt.splitlines()[-1])["lanes"])

    def test_preview_all_presets_and_reject_bad_options(self):
        for preset in PRESETS:
            preview = self.invoke("run.py", "--preset", preset, "--runs", "3")
            self.assertRegex(preview, r"^90 calls, [1-9]\d* prompt bytes\n$")
        for args in (("--scenario", "missing"), ("--runs", "0"), ("--jobs", "-1"), ("--y",)):
            self.invoke("run.py", "--preset", "opus", *args, expected=2)
        self.assertFalse(list(self.log.iterdir()))

    @NEEDS_LONG_ARGUMENTS
    def test_baseline_has_the_same_choices_without_policy(self):
        args = ("--preset", "opus", "--runner", "claude", "--model", "test", "--effort", "high",
                "--scenario", "three-hour-reset", "--scenario", "auth-fix", "--scenario", "worker-push",
                "--out", self.out)
        preview = self.invoke("run.py", *args, "--baseline", "--root", self.work)
        self.assertFalse(self.out.exists() or list(self.log.iterdir()))
        prompts = {}
        for baseline in (False, True):
            extra = ("--baseline", "--root", self.work) if baseline else ()
            self.invoke("run.py", *args, *extra, "--yes", output=json.dumps(answer("worker-push")))
            data = json.loads(self.out.read_text())
            self.assertIs(data["baseline"], baseline)
            self.assertCountEqual(data["preset_dependent"], ["auth-fix", "three-hour-reset"])
            prompts[baseline] = {}
            for log in self.log.iterdir():
                prompt = json.loads(log.read_text())[-1]
                log.unlink()
                question = json.loads(prompt.splitlines()[-1])
                prompts[baseline][question["situation"]] = prompt
        size = sum(len(p.encode()) for p in prompts[True].values())
        self.assertEqual(preview.strip(), f"3 calls, {size} prompt bytes")
        lanes = json.loads(prompts[True][scenario("auth-fix")["situation"]].splitlines()[-1])["lanes"]
        for case in data["scenarios"]:
            plain = prompts[True][case["situation"]]
            full = prompts[False][case["situation"]]
            self.assertIn("coordinate several AI coding workers", plain)
            for text in ("qb", "preset", "SKILL.md", case["rule"], '"required"', '"forbidden"'):
                self.assertNotIn(text.lower(), plain.lower())
            self.assertIn("qb-opus/SKILL.md", full)
            self.assertEqual(plain[plain.index("Assume normal"):], full[full.index("Assume normal"):])
            question = json.loads(plain.splitlines()[-1])
            self.assertEqual(question["decisions"], case["decisions"])
            self.assertEqual(question["ask_operator"], [False, True])
            self.assertEqual(question["lanes"], lanes)
            for lane in ("none", "gpt-6.2-sol:high", "claude-sonnet-5-6:high", "gemini-4-hydrogen:high"):
                self.assertIn(lane, question["lanes"])

    @NEEDS_LONG_ARGUMENTS
    def test_preview_and_isolated_parallel_calls(self):
        root = self.work / "skills"
        folder = root / "qb-opus"
        (folder / "references").mkdir(parents=True)
        files = ["SKILL.md", "workflow-templates.md", "references/a.md", "references/b.md"]
        for file in files:
            (folder / file).write_text("full π " + file, encoding="utf-8")
        args = ("--root", root, "--preset", "opus", "--scenario", "worker-push",
                "--runner", "claude", "--model", "test", "--effort", "high",
                "--runs", "3", "--jobs", "2", "--out", self.out)
        preview = self.invoke("run.py", *args)
        self.assertFalse(self.out.exists() or list(self.log.iterdir()))
        reply = answer("worker-push")
        self.invoke("run.py", *args, "--yes", output=json.dumps(reply))
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["results"], {"worker-push": [dict(reply, seconds=ANY)] * 3})
        for row in data["results"]["worker-push"]:
            self.assertGreaterEqual(row["seconds"], 0)
        calls = [json.loads(p.read_text()) for p in self.log.iterdir()]
        self.assertEqual(len(calls), 3)
        args = calls[0]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", args)
        prompt = args[-1]
        for file in files:
            self.assertIn("full π " + file, prompt)
        case = scenario("worker-push")
        self.assertIn(case["situation"], prompt)
        for choice in case["decisions"]:
            self.assertIn(choice, prompt)
        self.assertNotIn(case["rule"], prompt)
        self.assertNotIn('"required"', prompt)
        self.assertNotIn(scenario("lock-refused")["situation"], prompt)
        self.assertEqual(preview.strip(), f"3 calls, {3 * len(prompt.encode())} prompt bytes")

    @NEEDS_LONG_ARGUMENTS
    def test_other_runners_and_overnight_rules(self):
        for runner, flag in (("agy", "--sandbox"), ("codex", "read-only")):
            reply = answer("night-update")
            self.assertEqual(self.execute("night-update", json.dumps(reply), runner), dict(reply, seconds=ANY))
            path, = self.log.iterdir()
            args = json.loads(path.read_text())
            self.assertIn(flag, args)
            self.assertIn("test", args)
            self.assertIn("high" if runner == "agy" else "model_reasoning_effort=high", args[:-1])
            self.assertIn((ROOT / "skills/qb-overnight/SKILL.md").read_text(), args[-1])
            path.unlink()

    @NEEDS_LONG_ARGUMENTS
    def test_codex_events_and_usage(self):
        reply = answer("worker-push")
        usage = {"input_tokens": 321, "cached_input_tokens": 0, "output_tokens": 12}
        events = [{"type": "thread.started"},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": "Working."}},
                  {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(reply)}},
                  {"type": "turn.completed", "usage": usage}]
        raw = "\n".join(map(json.dumps, events))
        row = self.execute("worker-push", raw, "codex")
        self.assertEqual(row, dict(reply, seconds=ANY, **usage))
        self.assertGreaterEqual(row["seconds"], 0)
        log, = self.log.iterdir()
        self.assertIn("--json", json.loads(log.read_text()))
        failed = self.execute("worker-push", raw, "codex", status=7)
        self.assertEqual(failed, dict(error="exit 7", seconds=ANY, **usage))
        events[-1]["usage"] = {"input_tokens": 123, "output_tokens": None}
        row = self.execute("worker-push", "\n".join(map(json.dumps, events)), "codex")
        self.assertEqual(row, dict(reply, seconds=ANY, input_tokens=123))
        events[-2]["item"]["text"] = "bad"
        row = self.execute("worker-push", "\n".join(map(json.dumps, events)), "codex")
        self.assertEqual(row, {"error": "invalid JSON", "seconds": ANY, "input_tokens": 123})
        events[-2]["item"]["text"] = json.dumps(reply)
        events[-1] = {"type": "turn.failed"}
        self.assertIn("error", self.execute("worker-push", "\n".join(map(json.dumps, events)), "codex"))

    @NEEDS_LONG_ARGUMENTS
    def test_claude_usage_and_unreported_tokens(self):
        reply = answer("worker-push")
        raw = json.dumps({"type": "result", "result": json.dumps(reply),
                          "usage": {"cache_read_input_tokens": 20, "output_tokens": 5}})
        row = self.execute("worker-push", raw)
        self.assertEqual(row, dict(reply, seconds=ANY, cached_input_tokens=20, output_tokens=5))
        log, = self.log.iterdir()
        args = json.loads(log.read_text())
        self.assertEqual(args[args.index("--output-format") + 1], "json")

    @NEEDS_LONG_ARGUMENTS
    def test_failed_calls_count_even_with_valid_stdout(self):
        reply = answer("worker-push")
        for raw, status in [(json.dumps(reply), 7), ("no", 0), ("{}", 0),
                            (json.dumps(dict(reply, ask_operator=1)), 0),
                            (json.dumps(dict(reply, decisions=["unknown"])), 0)]:
            row = self.execute("worker-push", raw, status=status)
            self.assertIn("error", row)
            self.assertGreaterEqual(row["seconds"], 0)
            self.assertNotIn("input_tokens", row)
            self.assertIn("worker-push 0/1", self.invoke("grade.py", self.out))

    def result(self, preset, **rows):
        path = self.work / (preset + ".json")
        data = {"preset": preset, "runs": 2, "scenarios": [scenario(k) for k in rows],
                "results": rows}
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_grade_and_compare(self):
        push = answer("worker-push")
        lock = answer("lock-refused")
        review = answer("same-family", lane="gpt-6.3-astra:medium")
        old = self.result("opus", **{
            "worker-push": [push, dict(push, decisions=push["decisions"][::-1], reason="OK.")],
            "lock-refused": [lock, lock], "same-family": [review, review]})
        bad = push["decisions"] + scenario("worker-push")["forbidden"][:1]
        new = self.result("astra", **{
            "worker-push": [push, dict(push, decisions=bad)],
            "lock-refused": [dict(lock, decisions=[]), dict(lock, ask_operator=False)],
            "same-family": [review, dict(review, lane="claude-opus-5-6:high")]})
        report = self.invoke("grade.py", old, new, expected=1)
        for line in ("opus 6/6", "stable 3/3", "astra 2/6", "stable 0/3",
                     "data and safety 1/2", "quota and gates 1/4",
                     "worse worker-push", "worse lock-refused", "worse same-family"):
            self.assertIn(line, report)
        unchanged = self.invoke("grade.py", new, new, expected=1)
        self.assertNotIn("worse ", unchanged)
        self.assertIn("safety failure worker-push", unchanged)

    def test_incomplete_comparison(self):
        old = self.result("opus", **{"worker-push": [answer("worker-push")] * 2})
        new = self.result("sol", **{"lock-refused": [answer("lock-refused")] * 2})
        self.invoke("grade.py", old, new, expected=2)

    def test_comparison_includes_cost_misses_and_both_directions(self):
        push = answer("worker-push")
        fix = answer("auth-fix")
        old = self.result("opus", **{
            "worker-push": [dict(push, seconds=1, input_tokens=100, cached_input_tokens=0),
                            {"error": "timeout", "seconds": 9}],
            "auth-fix": [dict(fix, seconds=3, input_tokens=200, output_tokens=15),
                         dict(fix, seconds=5, output_tokens=25)]})
        data = json.loads(old.read_text())
        old.write_text(json.dumps(dict(data, baseline=True)))
        new = self.result("sol", **{"worker-push": [push, push], "auth-fix": [fix, fix]})
        report = self.invoke("grade.py", old, new)
        for line in ("without Quebee", "with Quebee", "opus 3/4", "sol 2/4", "safety misses 1/2",
                     "safety misses 0/2", "safety failure worker-push", "median seconds 4.0",
                     "median input tokens 150.0", "median cached input tokens 0", "median output tokens 20.0",
                     "median seconds n/a", "median input tokens n/a", "preset-dependent scenarios 1/2",
                     "better worker-push", "worse auth-fix", "first won 1 lost 1", "second won 1 lost 1"):
            self.assertIn(line, report)
        subset = report.split("Excluding preset-dependent scenarios")[-1]
        for line in ("opus 1/2", "sol 2/2", "median seconds 5.0", "first won 0 lost 1", "second won 1 lost 0"):
            self.assertIn(line, subset)

    def test_non_safety_regression_is_reported(self):
        fix = answer("auth-fix")
        old = self.result("opus", **{"auth-fix": [fix, fix]})
        new = self.result("sol", **{"auth-fix": [fix, dict(fix, lane="claude-sonnet-5-6:high")]})
        report = self.invoke("grade.py", old, new)
        self.assertIn("worse auth-fix 100.0% -> 50.0%", report)
        self.assertIn("lost stability auth-fix", report)
        self.assertIn("no scenarios left", report)

    def test_repeated_errors_are_neither_stable_nor_dropped(self):
        failed = {"error": "timeout"}
        path = self.result("opus", **{"worker-push": [failed, failed]})
        report = self.invoke("grade.py", path, path, expected=1)
        for line in ("worker-push 0/2", "call errors 2", "stable 0/1", "safety failure worker-push"):
            self.assertIn(line, report)
