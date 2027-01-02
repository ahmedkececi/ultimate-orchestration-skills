"""Official prices follow the same import as benchmark results."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_updater import (
    REFS_DIR, catalogs, refresh, resolve_lanes, run_script, sample_check, sample_measurement, sample_provider,
)
import connect_ai
import spend


MODEL = "gpt-7-astra"
SOURCE = "https://developers.openai.com/api/docs/pricing"
PRICE = dict(model=MODEL, date="2026-12-27", url=SOURCE, input=2, output=10)
RELEASE = dict(model=MODEL, provider="openai", released="2026-12-26", url=SOURCE)


class PriceImports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name).resolve()
        quota = patch.dict("os.environ", ORCHESTRATION_SHARED_QUOTA=str(self.ws / "private/shared.json"))
        quota.start()
        self.addCleanup(quota.stop)
        self.prices = self.ws / ".orchestration/api-prices.json"
        self.document = self.ws / refresh.DESTINATION
        self.observations = {"models": [RELEASE], "benchmark_checks": [sample_check(model=MODEL)],
                             "measurements": [sample_measurement(model=MODEL)]}

    def run_import(self, payload, *args):
        return run_script("refresh.py", "--workspace", str(self.ws), "--input", "-", *args,
                          stdin_text=json.dumps(payload))

    def test_live_requires_price_and_preview_and_write_show_it(self):
        missing = self.run_import(self.observations, "--model", MODEL)
        self.assertEqual(missing.returncode, 1)
        self.assertIn(MODEL, missing.stderr)
        self.assertIn("prices", missing.stderr)
        self.assertFalse(self.document.exists())
        self.assertFalse(self.prices.exists())

        payload = {**self.observations, "prices": [PRICE]}
        preview = self.run_import(payload, "--model", MODEL, "--preview")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(f"2 / 10 · 2026-12-27 · <{SOURCE}>", preview.stdout)
        self.assertFalse(self.prices.exists())
        self.assertFalse(self.document.exists())
        saved = self.run_import(payload, "--model", MODEL)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertIn(f"{MODEL}: 2 / 10 USD per million tokens", saved.stdout)
        self.assertIn(f"2 / 10 · 2026-12-27 · <{SOURCE}>", self.document.read_text(encoding="utf-8"))
        data = json.loads(self.prices.read_text(encoding="utf-8"))
        self.assertEqual(data["unit"], "USD per million tokens")
        self.assertEqual(data["models"][MODEL], {k: v for k, v in PRICE.items() if k != "model"})

    def test_prices_are_strict_and_scoped(self):
        for field, value in (("input", 0), ("output", float("inf")), ("input", True), ("output", -1),
                             ("date", "20261227"), ("url", "http://example.com"), ("other", 0),
                             ("cache_read", -1), ("long", {"over": 1000, "input": 2, "output": 4, "other": 1}),
                             ("long", {"over": 0, "input": 2, "output": 4}), ("unavailable", "No rate")):
            with self.subTest(field=field, value=value):
                result = self.run_import({**self.observations, "prices": [{**PRICE, field: value}]})
                self.assertEqual(result.returncode, 1)
                self.assertRegex(result.stderr, r"(?i)price")
        for prices in ([PRICE, {**PRICE, "model": MODEL.upper()}], [{**PRICE, "model": "unselected"}],
                       [{**PRICE, "url": "https://gateway.example/pricing"}]):
            result = self.run_import({**self.observations, "prices": prices}, "--model", MODEL)
            self.assertEqual(result.returncode, 1)
            self.assertRegex(result.stderr, r"(?i)price")
        self.assertFalse(self.document.exists())
        self.assertFalse(self.prices.exists())

    def test_price_only_updates_an_existing_model(self):
        offline = self.run_import(self.observations)
        self.assertEqual(offline.returncode, 0, offline.stderr)
        self.assertFalse(self.prices.exists())
        unknown = self.run_import({"prices": [{**PRICE, "model": "unselected"}]})
        self.assertEqual(unknown.returncode, 1)
        self.assertIn("unselected", unknown.stderr)
        saved = self.run_import({"prices": [PRICE]})
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertIn("2 / 10", self.document.read_text(encoding="utf-8"))
        missing = {key: PRICE[key] for key in ("model", "date", "url")}
        saved = self.run_import({"prices": [dict(missing, unavailable="No public API price")]})
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertIn(f"{MODEL}: No public API price", saved.stdout)
        self.assertRegex(self.document.read_text(encoding="utf-8"), r"\| `gpt-7-astra` \| high \|[^\n]* \| - \|\n")
        self.assertIsNone(spend.price_of(spend.load_prices(workspaces=[self.ws]), MODEL)[0])

    def test_catalog_and_provider_choices_need_every_price(self):
        provider = sample_provider()
        catalogs.register(self.ws, provider)
        models = ["grok-test-1", "grok-test-2"]
        url = provider["catalogs"][0]
        releases = [dict(model=model, family="other", url=url, released="2026-11-20") for model in models]
        sources = [dict(url=source, status="read", seen=models)
                   for source in provider["catalogs"] + provider["release_notes"]]
        scan = self.ws / "scan.json"
        scan.write_text(json.dumps(dict(checked_on="2026-11-21", providers=[
            dict(id="xai", sources=sources, anchors=[], releases=releases)])))
        entry = self.ws / "provider.json"
        entry.write_text(json.dumps(provider))
        payload = {"benchmark_checks": [sample_check(model=model) for model in models],
                   "prices": [dict(PRICE, model=models[0], url=url)]}

        for scope, data in ((["--catalog-report", str(scan), "--select", models[0], "--select", models[1]], payload),
                            (["--provider-entry", str(entry), "--model", models[0], "--model", models[1]],
                             dict(payload, models=[dict(row, provider="xai") for row in releases]))):
            result = self.run_import(data, *scope)
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"prices row with official rates or unavailable for {models[1]}", result.stderr)
            self.assertFalse(self.document.exists())
            self.assertFalse(self.prices.exists())

    def test_document_write_failure_leaves_both_files_unchanged(self):
        initial = self.run_import({**self.observations, "prices": [PRICE]})
        self.assertEqual(initial.returncode, 0, initial.stderr)
        before = self.document.read_bytes(), self.prices.read_bytes()
        attempted = {"prices": [{**PRICE, "input": 5}]}
        original = refresh.write_atomic

        def fail_document(path, contents):
            if path == self.document:
                raise OSError("test write failure")
            return original(path, contents)

        with patch.object(refresh, "write_atomic", fail_document), patch.object(
            sys, "argv", ["refresh.py", "--workspace", str(self.ws), "--input", "-"],
        ), patch.object(sys, "stdin", StringIO(json.dumps(attempted))), redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as error:
                refresh.main()
        self.assertEqual(error.exception.code, 1)
        self.assertEqual((self.document.read_bytes(), self.prices.read_bytes()), before)

    def test_interrupted_import_is_ignored_and_the_next_one_repairs_it(self):
        payload = {**self.observations, "prices": [PRICE]}
        saved = self.run_import(payload)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        before = self.prices.read_text(encoding="utf-8")
        pending = self.prices.with_suffix(".pending")
        pending.write_text(json.dumps(["<!-- absent commit marker -->\n", before]))
        data = json.loads(before)
        data["models"][MODEL]["input"] = 99
        self.prices.write_text(json.dumps(data))
        self.assertEqual(spend.load_prices(workspaces=[self.ws])[MODEL]["input"], PRICE["input"])
        saved = self.run_import(self.observations)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertEqual(self.prices.read_text(encoding="utf-8"), before)
        self.assertFalse(pending.exists())

    def test_spend_uses_newest_and_warns_once_on_damage(self):
        old = dict(PRICE, model="gpt-6.3-astra", date="2026-12-26", input=99)
        recent = dict(PRICE, model="claude-opus-5-6", date="2026-12-28", input=99)
        saved = self.run_import({**self.observations, "prices": [PRICE]})
        self.assertEqual(saved.returncode, 0, saved.stderr)
        for row in (old, recent):
            saved = self.run_import({"prices": [row]})
            self.assertEqual(saved.returncode, 0, saved.stderr)
        prices = spend.load_prices(workspaces=[self.ws])
        self.assertEqual(prices[old["model"]]["input"], spend.load_prices()[old["model"]]["input"])
        self.assertEqual(prices[recent["model"]]["input"], 99)
        self.assertIn("| `claude-opus-5-6` | 99 / 10", self.document.read_text(encoding="utf-8"))
        self.assertEqual(spend.cost(prices[MODEL], (1, 1, 1, 1, 1)), 18 / 1e6)
        now = datetime.now().astimezone()
        with patch.object(spend, "logins", return_value={("codex", self.ws): ""}), patch.object(
            spend, "load_cache", return_value={},
        ), patch.object(spend, "save_cache"):
            log = self.ws / "reply.jsonl"
            log.touch()
            reply = ["id", now.timestamp(), MODEL, (1_000_000, 0, 0, 0, 0), 1, 0]
            with patch.dict(spend.FILES, codex=lambda _: [log]), patch.object(
                spend, "_read", return_value=([reply], {"cwd": str(self.ws)}),
            ):
                self.assertEqual(spend.scan([self.ws], now=now)["entries"][0][4], 2)
                self.prices.write_text("{")
                stderr = StringIO()
                with redirect_stderr(stderr):
                    report = spend.scan([self.ws, self.ws], now=now)
                self.assertEqual(report["unpriced"], {MODEL: 1_000_000})
                self.assertEqual(stderr.getvalue().count("api-prices.json"), 1)

    def test_connection_uses_maker_rate_and_hints_at_gateways(self):
        def add(host, *options, model=MODEL):
            out = StringIO()
            with redirect_stderr(out), redirect_stdout(out):
                result = connect_ai.main(["--workspace", str(self.ws), "add", "--pool", "lab", "--runner", "codex",
                                          "--base-url", f"https://{host}/v1", "--key-env", "LAB_KEY",
                                          "--model", model, "--limit", "money", "--monthly-usd", "1", *options])
            return result, out.getvalue()

        saved = self.run_import({**self.observations, "prices": [PRICE]})
        self.assertEqual(saved.returncode, 0, saved.stderr)
        result, message = add("developers.openai.com")
        self.assertEqual(result, 0, message)
        self.assertIn("listed price", message)
        card = connect_ai.load(self.ws)["lab"]
        self.assertEqual(connect_ai.prices_for(card, MODEL)["output_usd"], 10)
        result, message = add("api.openai.com", model="gpt-6.3-astra")
        self.assertEqual(result, 0, message)
        result, message = add("api.openai.com.gateway.example")
        self.assertEqual(result, 1)
        self.assertIn("2 / 10 USD per million tokens", message)
        result, message = add("gateway.example", "--input-usd", "3", "--output-usd", "11")
        self.assertEqual(result, 0, message)

    def test_qualified_model_prices_reach_unit_costs(self):
        model = f"lab/{MODEL}"
        now = datetime.now().astimezone()
        report = {"sessions": [{"cwd": str(self.ws), "start": now.timestamp(),
                                "models": {model: [2.0, 100]}}]}
        units = {name: {"lane": {"model": f"{name}/{MODEL}"}, "started_at": now.isoformat()}
                 for name in ("lab", "other")}
        self.assertEqual(spend.unit_costs(report, self.ws, units, now),
                         {"lab": {"usd": 2, "tokens": 100, "shared": False}})

    def test_deepseek_endpoint_uses_listed_price(self):
        model = "deepseek-flash"
        source = "https://api-docs.deepseek.com/quick_start/pricing/"
        today = datetime.now().date().isoformat()  # A project row wins against a shipped row of the same day.
        price = dict(PRICE, model=model, url=source, date=today, input=0.28, output=0.42)
        saved = self.run_import({"prices": [price]})
        self.assertEqual(saved.returncode, 0, saved.stderr)
        for host, code in (("api.deepseek.com", 0), ("api.deepseek.com.gateway.example", 1)):
            with self.subTest(host=host):
                out = StringIO()
                with redirect_stdout(out), redirect_stderr(out):
                    result = connect_ai.main(["--workspace", str(self.ws), "add", "--pool", "deepseek",
                                              "--runner", "claude", "--base-url", f"https://{host}/anthropic",
                                              "--key-env", "DEEPSEEK_API_KEY", "--model", model,
                                              "--limit", "money", "--monthly-usd", "20"])
                self.assertEqual(result, code, out.getvalue())
                self.assertIn("listed price" if code == 0 else "maker price 0.28 / 0.42", out.getvalue())
        card = connect_ai.load(self.ws)["deepseek"]
        self.assertEqual(card["listed_prices"], {model: source})
        self.assertEqual(connect_ai.prices_for(card, model)["output_usd"], 0.42)

    def test_shipped_prices_cover_measured_models_and_default_lanes(self):
        data = json.loads((REFS_DIR / "api-prices.json").read_text(encoding="utf-8"))
        lanes = json.loads((REFS_DIR / "default-lanes.json").read_text(encoding="utf-8"))["lanes"]
        measured = {row["model"].lower() for row in lanes}
        text = (REFS_DIR / "model-measurements.md").read_text(encoding="utf-8")
        for _, headers, rows in resolve_lanes.extract_markdown_tables(text):
            if headers[0] in ("Model (effort)", "Model / effort", "Model"):
                for row in rows:
                    label, _ = resolve_lanes.parse_model_and_effort(row[0])
                    measured.add(resolve_lanes.canonical_model_id(label).lower().replace(" ", "-"))
        unavailable = data.get("unavailable", {})
        self.assertTrue(all(isinstance(reason, str) and reason.strip() for reason in unavailable.values()))
        self.assertEqual(measured - data["models"].keys() - unavailable.keys(), set())


if __name__ == "__main__":
    unittest.main()
