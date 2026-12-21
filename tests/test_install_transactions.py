"""Local-only coverage for installer target isolation and interrupted activation."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.sh"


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
        return subprocess.run(
            ["sh", str(INSTALLER), "--dir", str(target), *args],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=15,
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
