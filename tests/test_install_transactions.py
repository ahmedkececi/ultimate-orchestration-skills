"""Local-only coverage for installer transactions and usage guidance."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.sh"


@unittest.skipIf(sys.platform == "win32", "POSIX sh installer")
@unittest.skipUnless(shutil.which("sh"), "POSIX shell is unavailable")
class InstallerTransactionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source repo"
        self.alpha = self.root / "shared parent" / "alpha"
        self.beta = self.alpha.with_name("beta")
        for skill in ("first", "second"):
            self.write_skill(self.source / "skills", skill, f"source {skill}")
            self.write_skill(self.alpha, skill, f"alpha {skill}")
            self.write_skill(self.beta, skill, f"beta {skill}")
        self.bin = self.root / "bin"
        self.bin.mkdir()

    @staticmethod
    def write_skill(target, skill, marker):
        folder = target / skill
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(marker, encoding="utf-8")

    def marker(self, target, skill):
        return (target / skill / "SKILL.md").read_text(encoding="utf-8")

    def run_installer(self, target, *args, injected=False):
        env = os.environ.copy()
        if injected:
            env["PATH"] = str(self.bin) + os.pathsep + env["PATH"]
            env["TEST_TARGET"] = str(target.resolve())
        target_args = ["--dir", str(target)] if target is not None else []
        return subprocess.run(
            ["sh", str(INSTALLER), *target_args, *args],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=60,
        )

    def update(self, target, *flags, injected=False):
        return self.run_installer(target, "--source", str(self.source), "--skills", "first,second",
                                  *flags, injected=injected)

    def assert_original(self, target, name):
        for skill in ("first", "second"):
            self.assertEqual(self.marker(target, skill), f"{name} {skill}")

    def inject(self, command, condition, failure):
        real = shutil.which(command)
        self.assertIsNotNone(real)
        import shlex
        stub = self.bin / command
        stub.write_text(
            f"#!/bin/sh\nif {condition}; then\n{failure}\nfi\nexec {shlex.quote(real)} \"$@\"\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)

    def test_an_install_from_before_the_prefix_moves_to_the_new_names(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder).resolve() / "skills"
            for name in ("opus-orchestration", "update-orchestration-skills", "mine"):
                (target / name).mkdir(parents=True)
                (target / name / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
            done = subprocess.run(
                ["sh", str(ROOT / "install.sh"), "--source", str(ROOT), "--dir", str(target),
                 "--skills", "opus-orchestration update-orchestration-skills"], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            loaded = {path.parent.name for path in target.glob("*/SKILL.md")}
            self.assertEqual(loaded, {"mine", "uos-opus", "uos-benchmarks", "uos-protect", "uos-close"})
            hook = target / "update-orchestration-skills/scripts/resolve_lanes.py"
            shown = subprocess.run([sys.executable, "-I", "-B", str(hook), "--help"], capture_output=True, text=True)
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertEqual(len(list(target.parent.glob("skill-backups/renamed/*/*/SKILL.md"))), 2)

    def test_old_links_from_npx_do_not_load_a_skill_twice(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            store, target = root / ".agents/skills/opus-orchestration", root / ".claude/skills"
            store.mkdir(parents=True)
            target.mkdir(parents=True)
            (store / "SKILL.md").write_text("---\nname: opus-orchestration\n---\n", encoding="utf-8")
            (target / "opus-orchestration").symlink_to("../../.agents/skills/opus-orchestration")
            done = subprocess.run(["sh", str(ROOT / "install.sh"), "--source", str(ROOT), "--dir", str(target),
                                   "--skills", "opus-orchestration"], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((target / "opus-orchestration").is_symlink())
            self.assertTrue((target / "uos-opus/SKILL.md").is_file())
            self.assertTrue((store / "SKILL.md").is_file())

    def test_29_sibling_targets_roll_back_to_their_own_contents(self):
        for target in (self.alpha, self.beta):
            update = self.update(target)
            self.assertEqual(update.returncode, 0, update.stderr)
        for target in (self.alpha, self.beta):
            rollback = self.run_installer(target, "--rollback")
            self.assertEqual(rollback.returncode, 0, rollback.stderr)
            self.assert_original(target, target.name)

    def test_29_legacy_backup_does_not_override_an_unrelated_target(self):
        legacy = self.alpha.parent / "skill-backups"
        self.write_skill(legacy, "first-20261220T120000Z", "uncertain")
        rollback = self.run_installer(self.alpha, "--rollback", "first")
        self.assertNotEqual(rollback.returncode, 0)
        self.assertIn("legacy", rollback.stderr.lower())
        self.assert_original(self.alpha, "alpha")
        self.assertTrue((legacy / "first-20261220T120000Z").is_dir())

    def test_30_missing_source_is_reported_in_preview_and_before_activation(self):
        shutil.rmtree(self.source / "skills" / "second")
        for flags in (("--dry-run",), ()):
            with self.subTest(flags=flags):
                result = self.update(self.alpha, *flags)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("second", result.stderr)
                self.assert_original(self.alpha, "alpha")

    def test_30_copy_error_keeps_every_active_skill(self):
        self.inject("cp", '[ "${3##*/}" = second ]', 'exit 47')
        result = self.update(self.alpha, injected=True)
        self.assertNotEqual(result.returncode, 0)
        self.assert_original(self.alpha, "alpha")

    def test_30_activation_error_rolls_back_an_already_activated_skill(self):
        self.inject("mv", '[ "${2##*/}" = second ] && [ "$3" = "$TEST_TARGET/second" ]'
                          ' && [ ! -e "$TEST_TARGET/fail-once" ]',
                    'touch "$TEST_TARGET/fail-once"\nexit 47')
        result = self.update(self.alpha, injected=True)
        self.assertNotEqual(result.returncode, 0)
        self.assert_original(self.alpha, "alpha")

    def test_30_term_mid_activation_restores_every_active_skill(self):
        self.inject("mv", '[ "${2##*/}" = second ] && [ "$3" = "$TEST_TARGET/second" ]'
                          ' && [ ! -e "$TEST_TARGET/signal-once" ]',
                    'touch "$TEST_TARGET/signal-once"\nkill -TERM "$PPID"\nexit 47')
        result = self.update(self.alpha, injected=True)
        self.assertNotEqual(result.returncode, 0)
        self.assert_original(self.alpha, "alpha")

    def test_30_next_write_recovers_after_kill_during_activation(self):
        self.inject("mv", '[ "${2##*/}" = second ] && [ "$3" = "$TEST_TARGET/second" ]'
                          ' && [ ! -e "$TEST_TARGET/kill-once" ]',
                    'touch "$TEST_TARGET/kill-once"\nkill -KILL "$PPID"\nexit 47')
        killed = self.update(self.alpha, injected=True)
        self.assertNotEqual(killed.returncode, 0)
        self.assertEqual(self.marker(self.alpha, "first"), "source first")

        # A fresh step fails before activation, so the active layout should be
        # exactly the previous installation recovered from the on-disk journal.
        self.inject("cp", '[ "${3##*/}" = second ]', 'exit 47')
        second = self.update(self.alpha, injected=True)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("could not stage", second.stderr)
        self.assert_original(self.alpha, "alpha")

    def test_31_astra_only_recommends_astra(self):
        for flag in ("--dir", "--target"):
            with self.subTest(flag=flag):
                target = self.root / f"astra {flag}"
                result = self.run_installer(
                    None, "--client", "claude", "--skills", "uos-astra",
                    "--source", str(ROOT), flag, str(target),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("  $uos-astra ", result.stdout)
                self.assertNotIn("$uos-sol", result.stdout)
                self.assertTrue(result.stdout.startswith(
                    f"Destination: {target.resolve()}\n--skills overrides --client claude\n"
                ), result.stdout)

    def test_31_fable_only_recommends_fable(self):
        for flag in ("--dir", "--target"):
            with self.subTest(flag=flag):
                result = self.run_installer(
                    None, "--skills", "uos-fable", "--source", str(ROOT),
                    flag, str(self.root / f"fable {flag}"),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("  /uos-fable ", result.stdout)
                self.assertNotIn("/uos-opus", result.stdout)

    def test_31_memory_audit_only_prints_helper_usage(self):
        for flag in ("--dir", "--target"):
            with self.subTest(flag=flag):
                target = self.root / f"memory {flag}"
                result = self.run_installer(
                    None, "--skills", "uos-memory", "--source", str(ROOT),
                    flag, str(target),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                for command in ("$uos-sol", "$uos-astra",
                                "/uos-neon", "/uos-opus",
                                "/uos-fable"):
                    self.assertNotIn(command, result.stdout)
                script = target.resolve() / "uos-memory" / "scripts" / "extract_transcripts.py"
                self.assertIn(f"  python3 -I -B '{script}' --help\n", result.stdout)

    def test_31_preview_reports_skills_override_and_resolved_destination(self):
        target = self.root.resolve() / ".agents" / "skills"
        result = self.run_installer(
            None, "--client", "claude", "--skills", "uos-astra",
            "--source", str(ROOT), "--dry-run",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Destination: {target}\n", result.stdout)
        self.assertIn("--skills overrides --client claude", result.stdout)
        self.assertLess(result.stdout.index("--skills overrides --client claude"),
                        result.stdout.index("Skills:\n"))
        self.assertIn("  - uos-astra\n", result.stdout)
        self.assertNotIn(".claude/skills", result.stdout)
        self.assertNotIn("uos-opus", result.stdout)
        self.assertFalse(target.exists())
