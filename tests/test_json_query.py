"""Unit tests for token-safe JSON query helper (json_query.py)."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills" / "update-orchestration-skills" / "scripts" / "json_query.py"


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


if __name__ == "__main__":
    unittest.main()
