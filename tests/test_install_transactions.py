"""Local-only coverage for installer transactions and usage guidance."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

import _test_env  # noqa: F401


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

    def fake_github(self, tag="v4.3.2"):
        (self.root / "latest").write_text(json.dumps({"tag_name": tag}), encoding="utf-8")
        for command in ("curl", "wget", "git"):
            stub = self.bin / command
            stub.write_text("""#!/bin/sh
set -eu
echo "${0##*/} $*" >> calls
if [ "${0##*/}" = git ]; then
  [ "$1" = clone ] || exit 1
  for dest do :; done
  exec cp -R "source repo" "$dest"
fi
while [ $# -gt 0 ]; do
  case "$1" in
    -o|-O) shift; out=$1 ;;
    https://*) url=$1 ;;
  esac
  shift
done
case "$url" in
  https://api.github.com/repos/ahmedkececi/quebee/releases/latest) ;;
  https://github.com/ahmedkececi/quebee/releases/download/v*/quebee-*.tar.gz) ;;
  https://github.com/ahmedkececi/quebee/releases/download/v*/SHA256SUMS) ;;
  *) exit 1 ;;
esac
cp "${url##*/}" "$out"
""", encoding="utf-8")
            stub.chmod(0o755)

    def release(self, extra=None):
        self.fake_github()
        archive = self.root / "quebee-4.3.2.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(self.source, arcname="quebee-4.3.2")
            if extra:
                bundle.addfile(extra)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        sums = self.root / "SHA256SUMS"
        sums.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
        return archive, sums

    def test_release_upgrades_old_layout_and_preserves_local_files(self):
        old = "update-orchestration-skills"
        self.write_skill(self.source / "skills", "qb-opus", "old coordinator")
        self.fake_github("v4.3.1")
        first = self.run_installer(self.alpha, "--skills", "qb-opus", injected=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.write_skill(self.alpha, old, f"---\nname: {old}\n---\n")
        (self.alpha / old / "local.md").write_text("legacy", encoding="utf-8")
        (self.alpha / "qb-opus/local.md").write_text("current", encoding="utf-8")
        state = self.root / ".orchestration/skill-local/qb-benchmarks.md"
        state.parent.mkdir(parents=True)
        state.write_text("project", encoding="utf-8")
        for name in ("qb-opus", "qb-benchmarks", "qb-protect", "qb-close", "qb-panel", "qb-awake"):
            shutil.copytree(ROOT / "skills" / name, self.source / "skills" / name, dirs_exist_ok=True)
        self.release()
        done = self.run_installer(self.alpha, "--skills", f"qb-opus {old}", injected=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        calls = (self.root / "calls").read_text()
        self.assertIn("/releases/download/v4.3.2/quebee-4.3.2.tar.gz", calls)
        self.assertIn("/releases/download/v4.3.2/SHA256SUMS", calls)
        self.assertEqual(calls.count("git clone"), 1)
        self.assertFalse((self.alpha / old / "SKILL.md").exists())
        self.assertTrue((self.alpha / old / "scripts/resolve_lanes.py").is_file())
        self.assertEqual(self.marker(self.alpha, "qb-opus"), self.marker(ROOT / "skills", "qb-opus"))
        self.assertEqual(self.marker(self.alpha, "qb-benchmarks"), self.marker(ROOT / "skills", "qb-benchmarks"))
        self.assertEqual(state.read_text(), "project")
        self.assertEqual(self.marker(self.alpha, "second"), "alpha second")
        backups = self.alpha.parent / "skill-backups"
        self.assertEqual(next(backups.glob(f"renamed/*/{old}/local.md")).read_text(), "legacy")
        self.assertEqual(next(backups.glob("by-target/alpha/*/qb-opus/local.md")).read_text(), "current")

    def test_reproducible_tagged_assets_install_with_wget(self):
        from unittest.mock import patch

        # Give a shallow checkout a private test tag without changing its refs.
        git_dir = self.root / ".git"
        (git_dir / "refs/tags").mkdir(parents=True)
        (git_dir / "objects/info").mkdir(parents=True)
        objects = subprocess.check_output(["git", "rev-parse", "--git-path", "objects"], cwd=ROOT, text=True)
        (git_dir / "objects/info/alternates").write_text(str((ROOT / objects.strip()).resolve()) + "\n")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT)
        (git_dir / "HEAD").write_bytes(head)
        (git_dir / "refs/tags/v4.3.2").write_bytes(head)
        (self.root / "README.md").write_text("dirty")
        cmd = [sys.executable, "-B", str(ROOT / "tools/release_assets.py"), "--tag", "v4.3.2", "--out"]
        for folder in (self.root, self.root / "another"):
            result = subprocess.run([*cmd, str(folder)], cwd=self.root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        archive = self.root / "quebee-4.3.2.tar.gz"
        self.assertEqual(archive.read_bytes(), (self.root / "another" / archive.name).read_bytes())
        self.assertEqual(archive.read_bytes()[4:8], bytes(4))  # No build time in the gzip header.
        self.assertEqual((self.root / "SHA256SUMS").read_text(),
                         f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
        tracked = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"], cwd=ROOT, text=True).splitlines()
        with tarfile.open(archive) as bundle:
            self.assertEqual(bundle.pax_headers["comment"], head.decode().strip())
            self.assertEqual({m.name for m in bundle if m.isfile()},
                             {"quebee-4.3.2/" + path for path in tracked})
            self.assertEqual(bundle.extractfile("quebee-4.3.2/README.md").read(),
                             subprocess.check_output(["git", "show", "HEAD:README.md"], cwd=ROOT))

        # The tag above tests the committed tree, which can predate a working-copy rename.
        if "skills/qb-opus/SKILL.md" in tracked:
            self.fake_github()
        else:
            self.write_skill(self.source / "skills", "qb-opus", "release coordinator")
            self.release()
        (self.bin / "curl").unlink()
        for name in "sh python3 dirname basename date mktemp mkdir cp mv rm rmdir stat find grep sed tr cat".split():
            (self.bin / name).symlink_to(shutil.which(name))
        with patch.dict(os.environ, PATH=str(self.bin)):
            done = self.run_installer(self.alpha, "--skills", "qb-opus", injected=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.root / "calls").read_text().count("wget "), 3)
        self.assertTrue((self.alpha / "qb-opus/SKILL.md").is_file())

    def test_legacy_releases_clone_only_the_published_tag(self):
        for tag in ("v3.10.9", "v4.2.10", "v4.3.1"):
            with self.subTest(tag=tag):
                self.fake_github(tag)
                done = self.run_installer(self.alpha, "--skills", "first", injected=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn(f"--branch {tag} ", (self.root / "calls").read_text())
                self.assertIn("no checksum", done.stdout + done.stderr)
                self.assertEqual(self.marker(self.alpha, "first"), "source first")

    def test_explicit_refs_and_preview_do_not_fetch_releases(self):
        self.fake_github()
        for ref in ("main", "v4.3.2"):
            done = self.run_installer(self.alpha, "--skills", "first", "--ref", ref, injected=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(f"--branch {ref} ", (self.root / "calls").read_text())
        preview = self.run_installer(self.alpha, "--dry-run", injected=True)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertNotIn("/releases/", (self.root / "calls").read_text())
        self.assertIn("latest release", preview.stdout)
        self.assertIn("main is the development state", self.run_installer(None, "--help").stdout)

    def assert_release_refused(self):
        result = self.run_installer(self.alpha, "--skills", "first", injected=True)
        self.assertNotEqual(result.returncode, 0)
        self.assert_original(self.alpha, "alpha")
        self.assertFalse((self.alpha.parent / "skill-backups").exists())
        self.assertNotIn("git clone", (self.root / "calls").read_text())

    def test_bad_tags_and_missing_new_assets_fail_closed(self):
        for tag in ("main", "4.3.1", "v4.3.1-rc1", "v4.3.1\n", "v4.3.2", "v4.10.0", "v5.0.0"):
            with self.subTest(tag=tag):
                self.fake_github(tag)
                self.assert_release_refused()

    def test_missing_wrong_and_truncated_release_files(self):
        for case in ("absent", "wrong", "other file", "cut", "cut with matching hash"):
            with self.subTest(case=case):
                archive, sums = self.release()
                if case == "absent":
                    sums.unlink()
                elif case == "wrong":
                    sums.write_text("0" * 64 + f"  {archive.name}\n")
                elif case == "other file":
                    sums.write_text(sums.read_text().replace(archive.name, "other.tar.gz"))
                else:
                    archive.write_bytes(archive.read_bytes()[:-8])
                    if case == "cut with matching hash":
                        sums.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
                self.assert_release_refused()

    def test_unsafe_members_after_valid_skills_are_rejected(self):
        for path, kind in (("quebee-4.3.2/../escaped", tarfile.REGTYPE), ("other", tarfile.REGTYPE),
                           (str(self.root / "absolute"), tarfile.REGTYPE),
                           ("quebee-4.3.2/link", tarfile.SYMTYPE), ("quebee-4.3.2/hard", tarfile.LNKTYPE)):
            with self.subTest(path=path):
                member = tarfile.TarInfo(path)
                member.type = kind
                member.linkname = "../../outside"
                self.release(member)
                self.assert_release_refused()
                self.assertFalse((self.root / "absolute").exists())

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
            self.assertEqual(loaded, {"mine", "qb-opus", "qb-benchmarks", "qb-protect", "qb-close", "qb-panel", "qb-awake"})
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
            self.assertTrue((target / "qb-opus/SKILL.md").is_file())
            self.assertTrue((store / "SKILL.md").is_file())

    def test_rename_backs_up_only_known_old_skills(self):
        owned = {"uos-opus", "uos-memory"}
        for name in owned | {"uos-mine"}:
            self.write_skill(self.alpha, name, f"---\nname: {name}\n---\n")
        self.write_skill(self.alpha, "uos-panel", "---\nname: someone-else\n---\n")
        args = ("--source", str(ROOT), "--skills", "qb-opus")
        preview = self.run_installer(self.alpha, *args, "--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("uos-memory", preview.stdout)
        self.assertTrue((self.alpha / "uos-memory").is_dir())
        done = self.run_installer(self.alpha, *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual({p.name for p in self.alpha.glob("uos-*")}, {"uos-mine", "uos-panel"})
        self.assertTrue((self.alpha / "qb-memory/SKILL.md").is_file())
        renamed = self.alpha.parent.glob("skill-backups/by-target/alpha/*/.renamed/*/SKILL.md")
        self.assertEqual({p.parent.name for p in renamed}, owned)

    def test_rename_restores_old_folder_if_activation_fails(self):
        self.write_skill(self.alpha, "uos-opus", "---\nname: uos-opus\n---\n")
        self.inject("mv", '[ "${2##*/}" = qb-memory ] && [ "$3" = "$TEST_TARGET/qb-memory" ]', 'exit 47')
        result = self.run_installer(self.alpha, "--source", str(ROOT), "--skills", "qb-opus qb-memory", injected=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.alpha / "uos-opus/SKILL.md").is_file())
        self.assertFalse((self.alpha / "qb-opus").exists())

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
                    None, "--client", "claude", "--skills", "qb-astra",
                    "--source", str(ROOT), flag, str(target),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("  $qb-astra ", result.stdout)
                self.assertNotIn("$qb-sol", result.stdout)
                self.assertTrue(result.stdout.startswith(
                    f"Destination: {target.resolve()}\n--skills overrides --client claude\n"
                ), result.stdout)

    def test_31_fable_only_recommends_fable(self):
        for flag in ("--dir", "--target"):
            with self.subTest(flag=flag):
                result = self.run_installer(
                    None, "--skills", "qb-fable", "--source", str(ROOT),
                    flag, str(self.root / f"fable {flag}"),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("  /qb-fable ", result.stdout)
                self.assertNotIn("/qb-opus", result.stdout)

    def test_31_memory_audit_only_prints_helper_usage(self):
        for flag in ("--dir", "--target"):
            with self.subTest(flag=flag):
                target = self.root / f"memory {flag}"
                result = self.run_installer(
                    None, "--skills", "qb-memory", "--source", str(ROOT),
                    flag, str(target),
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                for command in ("$qb-sol", "$qb-astra",
                                "/qb-neon", "/qb-opus",
                                "/qb-fable"):
                    self.assertNotIn(command, result.stdout)
                script = target.resolve() / "qb-memory" / "scripts" / "extract_transcripts.py"
                self.assertIn(f"  python3 -I -B '{script}' --help\n", result.stdout)

    def test_31_preview_reports_skills_override_and_resolved_destination(self):
        target = self.root.resolve() / ".agents" / "skills"
        result = self.run_installer(
            None, "--client", "claude", "--skills", "qb-astra",
            "--source", str(ROOT), "--dry-run",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Destination: {target}\n", result.stdout)
        self.assertIn("--skills overrides --client claude", result.stdout)
        self.assertLess(result.stdout.index("--skills overrides --client claude"),
                        result.stdout.index("Skills:\n"))
        self.assertIn("  - qb-astra\n", result.stdout)
        self.assertNotIn(".claude/skills", result.stdout)
        self.assertNotIn("qb-opus", result.stdout)
        self.assertFalse(target.exists())
