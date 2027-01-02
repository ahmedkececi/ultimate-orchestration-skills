"""Tests for the project verification recipe."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _test_env  # noqa: F401


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))


class RecipeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ws = Path(directory.name)
        self.profile = self.ws / ".orchestration" / "project-profile.md"

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / "recipe.py"), *args],
                              cwd=self.ws, capture_output=True, text=True, encoding="utf-8")

    def test_text_and_show_read_the_real_section(self):
        import recipe

        self.assertEqual(recipe.text(self.ws), "")
        self.profile.parent.mkdir()
        section = ("## Doğrulama tarifi\n\nBaşlat: Uygulamayı aç.\nKullan: Eski kayıt ekle.\n"
                   "Kanıt: Sonucu kaydet.\nTemizle: Uygulamayı kapat.")
        self.profile.write_text("# Profile\n\n```md\n## Verification recipe\nStart: example\n```\n\n"
                                + section + "\n\n## Other\nOther data.\n", encoding="utf-8-sig")
        self.assertEqual(recipe.text(self.ws), section)
        shown = self.cli("show")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(shown.stdout.strip(), section)

    def test_draft_is_read_only_until_write_and_keeps_existing_content(self):
        (self.ws / "package.json").write_text(
            '{"scripts": {"dev": "touch ran", "test:integration": "touch ran"}}', encoding="utf-8")
        draft = self.cli("draft")
        self.assertEqual(draft.returncode, 0, draft.stderr)
        for token in ("Start:", "Use:", "Evidence:", "Clean up:", "guess", "npm run dev", "npm run test:integration"):
            self.assertIn(token, draft.stdout)
        self.assertFalse(self.profile.parent.exists())
        self.profile.parent.mkdir()
        original = b"\xef\xbb\xbf# Old profile\n\nOther settings.  "
        self.profile.write_bytes(original)
        written = self.cli("draft", "--write")
        self.assertEqual(written.returncode, 0, written.stderr)
        saved = self.profile.read_bytes()
        self.assertTrue(saved.startswith(original + b"\n\n"), saved)
        self.assertEqual(self.cli("show").stdout, draft.stdout)
        self.assertNotEqual(self.cli("draft", "--write").returncode, 0)
        self.assertEqual(self.profile.read_bytes(), saved)
        self.assertFalse((self.ws / "ran").exists())

    def test_draft_uses_the_package_manager(self):
        package = self.ws / "package.json"
        for lock, manager in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
                              ("bun.lock", "bun"), ("bun.lockb", "bun")):
            with self.subTest(lock=lock):
                package.write_text('{"scripts":{"dev":"serve","test":"check"}}')
                (self.ws / lock).touch()
                draft = self.cli("draft").stdout
                (self.ws / lock).unlink()
                self.assertIn(f"Run `{manager} run dev`", draft)
                self.assertIn(f"Run `{manager} run test`", draft)
        package.write_text('{"packageManager":"yarn@4.2.1","scripts":{"test":"check"}}')
        (self.ws / "package-lock.json").touch()
        self.assertIn("Run `yarn run test`", self.cli("draft").stdout)

    def test_windows_line_ends_stay(self):
        self.profile.parent.mkdir()
        self.profile.write_bytes(b"# Profile\r\n")
        self.assertEqual(self.cli("draft", "--write").returncode, 0)
        saved = self.profile.read_bytes()
        self.assertEqual(saved.count(b"\n"), saved.count(b"\r\n"))

    def test_even_an_empty_existing_recipe_is_kept(self):
        self.profile.parent.mkdir()
        original = "# Profile\n\n## Doğrulama tarifi\n\n## Other\n"
        self.profile.write_text(original, encoding="utf-8")
        result = self.cli("draft", "--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already has a verification recipe", result.stderr)
        self.assertEqual(self.profile.read_text(encoding="utf-8"), original)

    def test_draft_uses_available_project_files(self):
        for filename, contents, command in (
            ("Makefile", "# test:\ncheck: build\n\t@true\n", "make check"),
            ("pyproject.toml", "[tool.pytest.ini_options]\n", "python -m pytest"),
            ("pyproject.toml", '[project]\nname = "demo"\n', "python -m unittest discover"),
            ("pytest.ini", "[pytest]\n", "python -m pytest"),
            ("Cargo.toml", "[package]\n", "cargo test"),
            ("go.mod", "module demo\n", "go test ./..."),
            ("compose.yaml", "services: {}\n", "docker compose up -d"),
        ):
            with self.subTest(filename=filename, command=command):
                path = self.ws / filename
                path.write_text(contents, encoding="utf-8")
                result = self.cli("draft")
                path.unlink()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(command, result.stdout)
