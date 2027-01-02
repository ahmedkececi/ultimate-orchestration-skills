"""Unit tests for token-safe JSON query helper (json_query.py)."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "qb-benchmarks" / "scripts" / "json_query.py"
SPEC = importlib.util.spec_from_file_location("json_query", SCRIPT)
json_query = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(json_query)


def run_cli(*args):
    cmd = [sys.executable, "-I", "-B", str(SCRIPT), *args]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")


class JsonQueryTests(unittest.TestCase):
    def test_isolated_help_exits_0(self):
        res = run_cli("--help")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--path", res.stdout)
        self.assertIn("--max-bytes", res.stdout)

    def test_path_traversal_dicts_and_list_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "data.json"
            fp.write_text(
                json.dumps({"a": {"b": [{"c": "first"}, {"c": "second"}]}}),
                encoding="utf-8",
            )
            res = run_cli(str(fp), "--path", "a.b.1.c")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(json.loads(res.stdout), "second")

    def test_id_and_id_field_filtering_on_lists_and_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "items.json"
            fp.write_text(
                json.dumps(
                    {
                        "users": [
                            {"id": 1, "slug": "alpha", "name": "Alice", "role": "admin"},
                            {"id": 2, "slug": "beta", "name": "Bob", "role": "user"},
                        ],
                        "map": {
                            "k1": {"code": "X1", "status": "ok"},
                            "k2": {"code": "X2", "status": "fail"},
                        },
                    }
                ),
                encoding="utf-8",
            )

            r_list = run_cli(str(fp), "--path", "users", "--id", "2", "--fields", "name,role")
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            self.assertEqual(json.loads(r_list.stdout), [{"name": "Bob", "role": "user"}])

            r_custom = run_cli(str(fp), "--path", "map", "--id", "X2", "--id-field", "code")
            self.assertEqual(r_custom.returncode, 0, r_custom.stderr)
            self.assertEqual(json.loads(r_custom.stdout), [{"code": "X2", "status": "fail"}])

    def test_fields_keys_count_and_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "records.json"
            fp.write_text(
                json.dumps(
                    {
                        "meta": {"version": 2, "owner": "core", "extra": True},
                        "rows": [{"id": i, "val": f"v{i}", "unused": 0} for i in range(10)],
                    }
                ),
                encoding="utf-8",
            )

            r_keys_obj = run_cli(str(fp), "--path", "meta", "--keys")
            self.assertEqual(r_keys_obj.returncode, 0, r_keys_obj.stderr)
            self.assertEqual(json.loads(r_keys_obj.stdout), ["version", "owner", "extra"])

            r_keys_list = run_cli(str(fp), "--path", "rows", "--keys")
            self.assertEqual(r_keys_list.returncode, 0, r_keys_list.stderr)
            self.assertEqual(json.loads(r_keys_list.stdout), {"length": 10, "keys": ["id", "val", "unused"]})

            r_count = run_cli(str(fp), "--path", "rows", "--count", "--keys")
            self.assertEqual(r_count.returncode, 0, r_count.stderr)
            self.assertEqual(json.loads(r_count.stdout), 10)

            r_first_fields = run_cli(str(fp), "--path", "rows", "--first", "2", "--fields", "id,val")
            self.assertEqual(r_first_fields.returncode, 0, r_first_fields.stderr)
            self.assertEqual(json.loads(r_first_fields.stdout), [{"id": 0, "val": "v0"}, {"id": 1, "val": "v1"}])

    def test_multibyte_utf8_safe_max_bytes_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "unicode.json"
            # Mix 2-byte (ğ), 3-byte (日), and 4-byte (🚀) UTF-8 characters.
            fp.write_text(json.dumps({"msg": "ğ日🚀" * 40}, ensure_ascii=False), encoding="utf-8")

            for max_b in (40, 41, 42, 43, 44, 45):
                with self.subTest(max_bytes=max_b):
                    res = run_cli(str(fp), "--max-bytes", str(max_b))
                    self.assertEqual(res.returncode, 0, res.stderr)
                    out = res.stdout.rstrip("\r\n")
                    self.assertIn("…[truncated:", out)
                    encoded = out.encode("utf-8")
                    self.assertLessEqual(len(encoded), max_b)
                    # Round-trip UTF-8 decode must be lossless (no split codepoint).
                    self.assertEqual(encoded.decode("utf-8"), out)

    def test_api_output_stays_within_every_small_byte_budget(self):
        for value in ("ö" * 100, "a" * 100, "😀" * 50):
            for budget in range(1, 65):
                with self.subTest(character=value[0], max_bytes=budget):
                    out = json_query.format_single_line(value, max_bytes=budget)
                    self.assertLessEqual(len(out.encode("utf-8")), budget)

    def test_cli_output_stays_within_every_small_byte_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "data.json"
            for value in ("ö" * 100, "a" * 100, "😀" * 50):
                fp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
                for budget in range(1, 65):
                    with self.subTest(character=value[0], max_bytes=budget):
                        res = run_cli(str(fp), "--max-bytes", str(budget))
                        self.assertEqual(res.returncode, 0, res.stderr)
                        self.assertTrue(res.stdout.endswith("\n"))
                        out = res.stdout.removesuffix("\n")
                        self.assertLessEqual(len(out.encode("utf-8")), budget)

    def test_truncation_marker_and_prefix_fit_the_byte_budget(self):
        value = "ö" * 100
        marker = "…[truncated: 202 bytes]"
        marker_size = len(marker.encode("utf-8"))
        for budget, expected in (
            (1, '"'),
            (2, '"'),
            (3, "…"),
            (5, '"…'),
            (6, '"ö…'),
            (marker_size, marker),
            (marker_size + 3, '"ö' + marker),
            (202, json.dumps(value, ensure_ascii=False)),
        ):
            with self.subTest(max_bytes=budget):
                self.assertEqual(json_query.format_single_line(value, max_bytes=budget), expected)

    def test_invalid_api_byte_budgets_raise_value_error(self):
        for budget in (0, -1, True, False, 1.5, 2.0, "4", "", None):
            with self.subTest(max_bytes=budget):
                with self.assertRaises(ValueError):
                    json_query.format_single_line("value", max_bytes=budget)

    def test_invalid_cli_byte_budgets_report_flag_and_requirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "data.json"
            fp.write_text('"value"', encoding="utf-8")
            for budget in ("0", "-5", "1.5", "abc", ""):
                with self.subTest(max_bytes=budget):
                    res = run_cli(str(fp), "--max-bytes", budget)
                    self.assertEqual(res.returncode, 2)
                    self.assertIn("ERROR: --max-bytes requires an integer >= 1", res.stderr)

    def test_literal_keys_and_pointer_query_calibration_lanes(self):
        calibration = {
            "_calibration": {
                "lanes": {"codex/gpt-6.2-sol/high": {"samples": 3, "five_hour_per_m": 4.2}}
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "calibration.json"
            fp.write_text(json.dumps(calibration), encoding="utf-8")

            by_key = run_cli(str(fp), "--key", "_calibration", "--key", "lanes",
                             "--key", "codex/gpt-6.2-sol/high", "--key", "samples")
            self.assertEqual(by_key.returncode, 0, by_key.stderr)
            self.assertEqual(json.loads(by_key.stdout), 3)

            by_pointer = run_cli(str(fp), "--pointer",
                                 "/_calibration/lanes/codex~1gpt-6.2-sol~1high/five_hour_per_m")
            self.assertEqual(by_pointer.returncode, 0, by_pointer.stderr)
            self.assertEqual(json.loads(by_pointer.stdout), 4.2)

    def test_pointer_escapes_and_literal_paths_in_cli(self):
        data = {"": "empty key", "~": "tilde", "~1": "tilde one", "/": "slash", "a": [17, 29]}
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "data.json"
            fp.write_text(json.dumps(data), encoding="utf-8")
            for args, expected in (
                (("--pointer", ""), data),
                (("--pointer", "/"), "empty key"),
                (("--pointer", "/~0"), "tilde"),
                (("--pointer", "/~01"), "tilde one"),
                (("--pointer", "/~1"), "slash"),
                (("--pointer", "/a/1"), 29),
                (("--key", "a", "--key", "1"), 29),
                (("--key", "a", "--key", "01"), 29),
                (("--path", "a.1"), 29),
                (("--path", "a.01"), 29),
            ):
                with self.subTest(args=args):
                    res = run_cli(str(fp), *args)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertEqual(json.loads(res.stdout), expected)

    def test_invalid_pointer_syntax_reports_a_query_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "data.json"
            fp.write_text('{"no-leading-slash":1,"bad~2":2,"bad~":3}', encoding="utf-8")
            for pointer in ("no-leading-slash", "/bad~2", "/bad~"):
                with self.subTest(pointer=pointer):
                    res = run_cli(str(fp), "--pointer", pointer)
                    self.assertEqual(res.returncode, 2)
                    self.assertIn("ERROR: Invalid JSON Pointer", res.stderr)

    def test_cli_path_selectors_are_mutually_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "data.json"
            fp.write_text('{"a":1}', encoding="utf-8")
            for args in (
                ("--path", "a", "--pointer", ""),
                ("--path", "a", "--key", "a"),
                ("--key", "a", "--pointer", "/a"),
            ):
                with self.subTest(args=args):
                    res = run_cli(str(fp), *args)
                    self.assertEqual(res.returncode, 2)
                    self.assertIn("ERROR: Use only one of --path, --pointer, and --key.", res.stderr)

    def test_query_api_resolves_literal_segments_and_pointers(self):
        data = {"a.b/c": [{"~1": 17}]}
        segments = ["a.b/c", "0", "~1"]
        pointer = "/a.b~1c/0/~01"
        self.assertEqual(json_query.resolve_segments(data, segments), 17)
        self.assertEqual(json_query.resolve_pointer(data, pointer), 17)
        self.assertIs(json_query.resolve_pointer(data, ""), data)
        self.assertEqual(json_query.query_value(data, segments=segments), 17)
        self.assertEqual(json_query.query_value(data, pointer=pointer), 17)
        with self.assertRaises(json_query.QueryError):
            json_query.query_value(data, segments=segments, pointer="")

    def test_pointer_requires_canonical_array_indices(self):
        data = {"a": [17, 29], "01": "object key"}
        self.assertEqual(json_query.resolve_pointer(data, "/01"), "object key")
        for index in ("01", "-1", "+1", "١", "-", "2", "1\n"):
            with self.subTest(index=index):
                with self.assertRaises(json_query.QueryError):
                    json_query.resolve_pointer(data, f"/a/{index}")

    def test_exit_code_2_on_missing_file_bad_json_missing_path_and_bad_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            r_missing = run_cli(str(missing))
            self.assertEqual(r_missing.returncode, 2)
            self.assertIn("ERROR:", r_missing.stderr)

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            r_bad = run_cli(str(bad_json))
            self.assertEqual(r_bad.returncode, 2)
            self.assertIn("ERROR:", r_bad.stderr)

            good = Path(tmp) / "good.json"
            good.write_text(json.dumps({"a": [1, 2]}), encoding="utf-8")
            for bad_args in (
                ("--path", "a.99"),
                ("--path", "nonexistent"),
                ("--id-field", "slug"),
                ("--max-bytes", "0"),
                ("--first", "-1"),
            ):
                with self.subTest(args=bad_args):
                    r = run_cli(str(good), *bad_args)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn("ERROR:", r.stderr)


class JsonQueryEncodingTests(unittest.TestCase):
    def query(self, raw, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            path.write_bytes(raw)
            return run_cli(str(path), *args)

    def test_non_utf8_file_is_a_read_error(self):
        res = self.query(b'{"a":"\xe9"}')
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertTrue(res.stderr.startswith("ERROR: Could not read file"), res.stderr)

    def test_lone_surrogate_keeps_its_json_escape(self):
        res = self.query(b'{"a":"x\\ud83d"}')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), '{"a":"x\\ud83d"}')


if __name__ == "__main__":
    unittest.main()
