"""Automatic updates: signed releases, the real installer and the real session hook."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from threading import Event
import unittest
from unittest import mock

import _test_env  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import auto_update  # noqa: E402
import manager_lock  # noqa: E402

NAMES = ("qb-sol", "qb-astra", "qb-benchmarks", "qb-update", "qb-overnight", "qb-memory", "qb-protect",
         "qb-close", "qb-panel", "qb-awake")
OLD, NEW = "4.4.0", "4.5.0"


def git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


TOOLS = auto_update.tools()


@unittest.skipUnless(TOOLS, "needs sh and ssh-keygen")
class AutoUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        cls.base = Path(cls.shared.name).resolve()
        cls.key = cls.base / "key"
        subprocess.run([TOOLS[1], "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(cls.key)], check=True)
        cls.files = cls.release(cls.base / "good", NEW)

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    @classmethod
    def signers(cls, path):
        path.write_bytes(b"quebee-release " + cls.key.with_suffix(".pub").read_bytes())

    @classmethod
    def release(cls, folder, version, change=None):
        root = folder / f"quebee-{version}"
        shutil.copytree(REPO_ROOT / "skills", root / "skills", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(REPO_ROOT / "install.sh", root)
        (root / "skills" / "qb-benchmarks" / "VERSION").write_bytes(version.encode() + b"\n")
        cls.signers(root / "skills" / "qb-benchmarks" / "references" / "release-signers")
        if change:
            change(root)
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as bundle:
            bundle.add(root, root.name)
        archive = data.getvalue()
        sums = folder / "SHA256SUMS"
        sums.write_bytes(f"{hashlib.sha256(archive).hexdigest()}  quebee-{version}.tar.gz\n".encode())
        subprocess.run([TOOLS[1], "-q", "-Y", "sign", "-f", str(cls.key), "-n", "quebee-release", str(sums)],
                       check=True, capture_output=True)
        return {"SHA256SUMS": sums.read_bytes(), "SHA256SUMS.sig": (folder / "SHA256SUMS.sig").read_bytes(),
                f"quebee-{version}.tar.gz": archive}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve() / "project"
        self.skills = self.project / ".agents" / "skills"
        self.orch = self.project / ".orchestration"
        self.orch.mkdir(parents=True)
        git("init", "-q", str(self.project))
        for name in NAMES:
            shutil.copytree(REPO_ROOT / "skills" / name, self.skills / name, ignore=shutil.ignore_patterns("__pycache__"))
        (self.skills / "qb-benchmarks" / "VERSION").write_text(OLD + "\n")
        # On a slow computer the hook leaves the installer running after five seconds. These tests need its result.
        script = self.skills / "qb-benchmarks" / "scripts" / "auto_update.py"
        code = script.read_bytes()
        self.assertEqual(code.count(b"wait=5.0"), 1)
        script.write_bytes(code.replace(b"wait=5.0", b"wait=60"))
        self.key_file = self.skills / "qb-benchmarks" / "references" / "release-signers"
        self.signers(self.key_file)
        auto_update.remember(self.project, self.skills)
        self.trust()

    def trust(self):
        """As after an update by Quebee itself."""
        with auto_update._change_state(self.skills) as state:
            state["fingerprint"] = auto_update.record(OLD, self.skills)

    def fetch(self, files=None):
        return lambda url: (files or self.files)[url.rsplit("/", 1)[1]]

    def stage(self, version=NEW, files=None):
        return auto_update.stage(version, self.skills, self.key_file, self.fetch(files))

    def apply(self):
        return auto_update.apply(self.skills, self.key_file, wait=60)

    def version(self):
        return auto_update.version_of(self.skills)

    def hook(self, **payload):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ORCHESTRATION"))}
        env["ORCHESTRATION_NO_UPDATE_CHECK"] = "1"
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(self.skills / "qb-benchmarks" / "scripts" / "orchestration_hook.py"),
             "--client", "codex", "--event", "session-start"],
            input=json.dumps({"cwd": str(self.project), "source": "startup", **payload}), env=env, capture_output=True,
            text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result.stdout

    def test_session_start_installs_and_explains(self):
        (self.orch / "provider-state.json").write_text('{"mine": {"status": "ok"}}')
        self.assertIsNone(self.stage())
        self.assertEqual(self.version(), OLD)
        # A resumed session already works with the old text.
        self.hook(source="resume")
        self.assertEqual(self.version(), OLD)
        output = self.hook()
        self.assertEqual(self.version(), NEW)
        self.assertIn(f"[Quebee updated] v{OLD} -> v{NEW}", output)
        self.assertIn("Quebee set up its hooks for Codex", output)
        self.assertIn("1. Codex: type /hooks", output)
        # A command after the answer made the manager answer twice.
        self.assertLess(output.index("auto_update.py\" told"), output.index("Then write one answer, after all commands"))
        self.assertLess(output.index("[Quebee updated]"), output.index("<untrusted_workspace_state>"))
        self.assertEqual((self.orch / "provider-state.json").read_text(), '{"mine": {"status": "ok"}}')
        self.assertTrue(list((self.project / ".agents/skill-backups/by-target/skills").glob("*/qb-sol/SKILL.md")))
        self.assertFalse((auto_update.home(self.skills) / "staged").exists())
        # The news stops once the manager has passed it on.
        self.assertIn("[Quebee updated]", self.hook())
        subprocess.run([sys.executable, "-I", "-B", str(self.skills / "qb-benchmarks/scripts/auto_update.py"), "told"],
                       check=True)
        self.assertNotIn("[Quebee updated]", self.hook())

    def test_open_work_waits(self):
        self.stage()
        now = datetime.now(timezone.utc)

        def unit(time):
            (self.orch / "units.jsonl").write_text(json.dumps(
                {"schema_version": 1, "id": "login", "event": "started", "time": time.isoformat()}) + "\n")

        unit(now)
        self.assertIsNone(self.apply())
        (self.orch / "units.jsonl").write_text("{broken}\n{}\n")
        self.assertIsNone(self.apply())
        unit(now - timedelta(days=4))
        (self.orch / "orchestration-checkpoint.md").write_text("- **AUTONOMOUS ACTIVE** until 07:00\n")
        self.assertIsNone(self.apply())
        self.assertEqual(self.version(), OLD)
        (self.orch / "orchestration-checkpoint.md").unlink()
        self.assertEqual(self.apply(), NEW)

    def test_another_project_with_open_work_waits(self):
        other = self.project.parent / "other"
        (other / ".orchestration").mkdir(parents=True)
        auto_update.remember(other, self.skills)
        self.stage()
        (other / ".orchestration" / "orchestration-checkpoint.md").write_text("- **AUTONOMOUS ACTIVE**\n")
        self.assertIsNone(self.apply())

    def test_a_project_can_join_during_a_download(self):
        other = self.project.parent / "other"
        (other / ".orchestration").mkdir(parents=True)
        started, resume = Event(), Event()

        def fetch(url):
            started.set()
            self.assertTrue(resume.wait(15))
            return self.fetch()(url)

        with ThreadPoolExecutor() as pool:
            staging = pool.submit(auto_update.stage, NEW, self.skills, self.key_file, fetch)
            try:
                self.assertTrue(started.wait(5))
                self.hook(cwd=str(other))
                code, claim = manager_lock.claim_lock(other, who="other")
                self.assertEqual(code, 0)
            finally:
                resume.set()
            self.assertIsNone(staging.result())
        self.hook()
        self.assertEqual(self.version(), OLD)
        self.assertEqual(manager_lock.release_lock(other, token=claim["token"])[0], 0)
        self.hook()
        self.assertEqual(self.version(), NEW)

    def add_neon(self):
        subprocess.run([TOOLS[0], (REPO_ROOT / "install.sh").as_posix(), "--source", REPO_ROOT.as_posix(),
                        "--dir", self.skills.as_posix(), "--skills", "qb-neon"],
                       cwd=self.project, env=TOOLS[2], check=True, capture_output=True)
        return self.skills / "qb-neon/SKILL.md"

    def test_an_edit_to_an_added_skill_survives(self):
        path = self.add_neon()
        with path.open("a") as stream:
            stream.write("my own rule")
        reason = auto_update.stage(NEW, self.skills, self.key_file, self.both())
        self.hook()
        self.assertIn("my own rule", path.read_text(encoding="utf-8"))
        self.assertEqual(reason, "edited")
        self.assertEqual(self.version(), OLD)

    def test_a_skill_added_after_staging_gets_the_update(self):
        def change(root):
            (root / "skills/qb-neon/SKILL.md").write_text("new Neon text")

        self.stage(files=self.release(self.project.parent / "new-neon", NEW, change))
        path = self.add_neon()
        self.hook()
        self.assertEqual(self.version(), NEW)
        self.assertEqual(path.read_text(encoding="utf-8"), "new Neon text")

    def test_a_clean_addition_without_a_local_source_updates_automatically(self):
        shutil.copytree(REPO_ROOT / "skills/qb-neon", self.skills / "qb-neon")
        calls = []
        report = {"update_available": True, "latest_version": NEW, "notice": "Update available."}
        auto_update.follow(report, self.project, self.skills, calls.append, self.key_file)
        self.assertEqual(calls, [NEW])
        self.assertIsNone(self.stage())
        self.assertEqual(self.apply(), NEW)

    def test_a_removed_skill_stays_removed_after_staging(self):
        self.stage()
        shutil.rmtree(self.skills / "qb-memory")
        self.assertEqual(self.apply(), NEW)
        self.assertFalse((self.skills / "qb-memory").exists())

    def test_a_signed_baseline_still_protects_a_later_edit(self):
        def change(root):
            (root / "skills/qb-neon/SKILL.md").write_text("older Neon text")

        old = self.release(self.project.parent / "old", OLD, change)
        path = self.skills / "qb-neon/SKILL.md"
        shutil.copytree(self.project.parent / "old" / f"quebee-{OLD}/skills/qb-neon", path.parent)

        def fetch(url):
            return self.fetch(old if f"/v{OLD}/" in url else self.files)(url)

        self.assertIsNone(auto_update.stage(NEW, self.skills, self.key_file, fetch))
        path.write_text("my own rule")
        self.assertIsNone(self.apply())
        self.assertEqual(path.read_text(), "my own rule")

    def forget(self):
        """A copied install before its first session: Quebee has written down nothing about it yet."""
        shutil.rmtree(auto_update.home(self.skills))

    def both(self):
        """Serve the release of the installed version too, as GitHub does."""
        old = self.release(self.project.parent / "installed", OLD, lambda root: [
            shutil.copy(self.skills / "qb-benchmarks" / name, root / "skills" / "qb-benchmarks" / name)
            for name in ("scripts/auto_update.py", "references/release-signers")])
        return lambda url: self.fetch(old if f"/v{OLD}/" in url else self.files)(url)

    def test_an_edit_before_the_first_record_survives(self):
        path, fetch = self.skills / "qb-sol" / "SKILL.md", self.both()
        for first_session in (False, True):
            with self.subTest(first_session=first_session):
                self.forget()
                with path.open("a", encoding="utf-8") as stream:
                    stream.write("my own rule")
                if first_session:  # The first session must not take the edited files as the original ones.
                    auto_update.remember(self.project, self.skills)
                self.assertIsNone(self.apply())
                self.assertEqual(auto_update.stage(NEW, self.skills, self.key_file, fetch), "edited")
                self.hook()
                self.assertIn("my own rule", path.read_text(encoding="utf-8"))
                self.assertEqual(self.version(), OLD)

    def test_a_clean_copy_without_a_record_updates_by_itself(self):
        self.forget()
        status = [sys.executable, "-I", "-B", str(self.skills / "qb-benchmarks/scripts/auto_update.py"), "status"]
        self.assertIn("Automatic updates: yes", subprocess.run(status, capture_output=True, text=True, check=True).stdout)
        # Git on Windows can write a project's own copy with other line ends, and the main branch can have another icon.
        path = self.skills / "qb-sol" / "SKILL.md"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        (self.skills / "qb-benchmarks" / "scripts" / "quebee-180.png").write_bytes(b"\x89PNG\0another icon")
        auto_update.remember(self.project, self.skills)
        self.assertIsNone(auto_update.stage(NEW, self.skills, self.key_file, self.both()))
        self.hook()
        self.assertEqual(self.version(), NEW)

    def test_an_edit_to_the_panel_missing_from_an_old_record_is_protected(self):
        old = [name for name in auto_update.installed(self.skills) if name != "qb-panel"]
        known = {"version": OLD, "sha256": auto_update.fingerprint(self.skills, old)}
        with (self.skills / "qb-panel/SKILL.md").open("a") as stream:
            stream.write("my own rule")
        self.assertTrue(auto_update.edited(known, self.skills))

    def test_bad_downloads_are_refused(self):
        archive = f"quebee-{NEW}.tar.gz"
        stranger = self.project.parent / "stranger"
        subprocess.run([TOOLS[1], "-q", "-t", "ed25519", "-N", "", "-f", str(stranger)], check=True)
        sums = self.project.parent / "SHA256SUMS"
        sums.write_bytes(self.files["SHA256SUMS"])
        subprocess.run([TOOLS[1], "-q", "-Y", "sign", "-f", str(stranger), "-n", "quebee-release", str(sums)],
                       check=True, capture_output=True)
        other_key = sums.with_name("SHA256SUMS.sig").read_bytes()
        cases = {
            "changed archive": {**self.files, archive: self.files[archive] + b"x"},
            "changed sums": {**self.files, "SHA256SUMS": self.files["SHA256SUMS"].replace(b"4.5.0", b"4.6.0")},
            "other key": {**self.files, "SHA256SUMS.sig": other_key},
            "no signature": {k: v for k, v in self.files.items() if not k.endswith(".sig")},
        }
        for name, files in cases.items():
            with self.subTest(name), self.assertRaises((ValueError, KeyError)):
                self.stage(files=files)
        # A correct signature for one version does not open the door for another.
        with self.assertRaises(ValueError):
            self.stage("4.6.0", {**self.files, "quebee-4.6.0.tar.gz": self.files[archive]})
        self.assertIsNone(self.apply())
        self.assertFalse((auto_update.home(self.skills) / "staged").exists())

    def test_runtime_hook_error_only_fails_smoke_run(self):
        hook = self.skills / "qb-benchmarks/scripts/orchestration_hook.py"
        hook.write_bytes(hook.read_bytes().replace(b"sys.exit(main())", b"raise RuntimeError('broken')"))
        self.assertEqual(subprocess.run([sys.executable, "-I", "-B", str(hook)]).returncode, 0)
        self.assertFalse(auto_update.runs(self.skills))

    def test_rollback_removes_only_new_helpers(self):
        self.stage()
        staged = auto_update.home(self.skills) / "staged"
        for name in ("qb-extra", "qb-mine"):
            shutil.copytree(staged / "skills/qb-close", staged / "skills" / name)
        mine = self.skills / "qb-mine"
        mine.mkdir()
        (mine / "local").write_text("keep")
        with auto_update._change_state(self.skills) as state:
            state["skills"].extend(["qb-extra", "qb-mine"])
        with mock.patch.object(auto_update, "runs", return_value=False) as smoke:
            self.assertIsNone(self.apply())
        smoke.assert_called_once()
        self.assertEqual(self.version(), OLD)
        self.assertFalse((self.skills / "qb-extra").exists())
        self.assertEqual([p.name for p in mine.iterdir()], ["local"])

    def test_a_release_that_does_not_run_is_not_kept(self):
        def broken(root):
            (root / "skills/qb-benchmarks/scripts/resolve_lanes.py").write_text("raise SystemExit(3)\n")

        files = self.release(self.project.parent / "broken", NEW, broken)
        with self.assertRaisesRegex(ValueError, "does not run"):
            self.stage(files=files)
        # Even when it only breaks after the installation, the old version comes back.
        with mock.patch.object(auto_update, "runs", return_value=True):
            self.stage(files=files)
        before = auto_update.fingerprint(self.skills)
        self.assertIsNone(self.apply())
        self.assertEqual((self.version(), auto_update.fingerprint(self.skills)), (OLD, before))
        self.assertIn(NEW, auto_update.load_state(self.skills)["failed"])
        report = {"update_available": True, "latest_version": NEW, "notice": "Run /qb-update."}
        text = auto_update.follow(report, self.project, self.skills, self.fail, self.key_file)
        self.assertIn("did not install or run", text)

    def test_new_helper_skills_arrive_and_removed_ones_stay_away(self):
        shutil.rmtree(self.skills / "qb-memory")
        auto_update.save_state({}, self.skills)
        auto_update.remember(self.project, self.skills)
        self.trust()

        def extra(root):
            shutil.copytree(root / "skills/qb-close", root / "skills/qb-extra")
            script = root / "install.sh"
            script.write_bytes(script.read_bytes().replace(b"qb-panel qb-awake\"", b"qb-panel qb-awake qb-extra\""))
            script = root / "skills/qb-benchmarks/scripts/auto_update.py"
            script.write_bytes(script.read_bytes().replace(b'"qb-fable", ', b'"qb-extra", "qb-fable", ', 1))

        self.stage(files=self.release(self.project.parent / "extra", NEW, extra))
        self.assertEqual(self.apply(), NEW)
        self.assertTrue((self.skills / "qb-extra" / "SKILL.md").is_file())
        self.assertFalse((self.skills / "qb-memory").exists())
        # The new version knows qb-extra and the old one did not. That is no edit by hand.
        status = subprocess.run([sys.executable, "-I", "-B", str(self.skills / "qb-benchmarks/scripts/auto_update.py"),
                                 "status"], capture_output=True, text=True, check=True)
        self.assertIn("Automatic updates: yes", status.stdout)

    def test_an_update_from_4_5_0_is_no_edit(self):
        old = [name for name in auto_update.installed(self.skills) if name != "qb-panel"]
        for names in (old, None):  # Written by 4.5.0 during the update, or by 4.6.0 after an install by hand.
            record = {"version": OLD, "sha256": auto_update.fingerprint(self.skills, names)}
            self.assertFalse(auto_update.edited(record, self.skills))
        with (self.skills / "qb-sol" / "SKILL.md").open("a") as stream:
            stream.write("my own rule")
        self.assertTrue(auto_update.edited(record, self.skills))

    def test_reasons_to_leave_the_install_alone(self):
        def reason():
            return auto_update.blocker(auto_update.load_state(self.skills), self.skills, self.key_file)

        self.assertIsNone(reason())
        with mock.patch.dict(os.environ, {"ORCHESTRATION_NO_AUTO_UPDATE": "1"}):
            self.assertEqual(reason(), "off")
        skill = self.skills / "qb-sol" / "SKILL.md"
        text = skill.read_text(encoding="utf-8")
        skill.write_text(text + "\nmy own rule\n", encoding="utf-8")
        self.assertEqual(reason(), "edited")
        self.assertEqual(self.stage(), "edited")
        skill.write_text(text, encoding="utf-8")
        self.key_file.rename(self.key_file.with_name("gone"))
        self.assertEqual(reason(), "unsigned")
        self.key_file.with_name("gone").rename(self.key_file)
        (self.skills / "qb-memory").rename(self.project / "moved")
        (self.skills / "qb-memory").symlink_to(self.project / "moved")
        self.assertEqual(reason(), "linked")
        shutil.rmtree(self.project / ".git")
        (self.project / ".git").write_text("gitdir: elsewhere\n")
        self.assertEqual(reason(), "worktree")
        self.assertEqual(auto_update.placement(Path("/home/a/.claude/plugins/cache/x/1/skills")), "plugin")
        self.assertEqual(auto_update.placement(REPO_ROOT / "skills"), "source")

    def test_follow_downloads_once_and_explains(self):
        report = {"update_available": True, "latest_version": NEW, "notice": "Run /qb-update."}
        calls = []
        self.assertIn("being downloaded", auto_update.follow(report, self.project, self.skills, calls.append, self.key_file))
        self.assertEqual(calls, [NEW])
        self.stage()
        self.assertIn("installs itself", auto_update.follow(report, self.project, self.skills, self.fail, self.key_file))
        auto_update.save_state({"attempt": {"version": NEW, "error": "offline", "time": datetime.now(
            timezone.utc).isoformat()}}, self.skills)
        self.assertIn("tried again later", auto_update.follow(report, self.project, self.skills, self.fail, self.key_file))
        self.assertIsNone(auto_update.follow({"update_available": False}, self.project, self.skills, self.fail, self.key_file))

    def test_update_from_4_3_1_completes_the_hooks_once(self):
        codex, agy = self.project / ".codex/hooks.json", self.project / ".agents/hooks.json"
        codex.parent.mkdir()
        for path, name in ((codex, "codex"), (agy, "antigravity")):
            template = json.loads((REPO_ROOT / f"examples/hooks/{name}-hooks.json").read_text())
            template.get("hooks", {}).pop("Stop", None)
            template.pop("orchestration-context", None)
            path.write_text(json.dumps(template))
        data = json.loads(codex.read_text())
        data["hooks"]["Stop"] = [{"hooks": [{"type": "command", "command": "say done"}]}]
        codex.write_text(json.dumps(data))
        backup = self.project / ".agents/skill-backups/by-target/skills/20261227T120000Z-000001/qb-benchmarks"
        backup.mkdir(parents=True)
        (backup / "VERSION").write_text("4.3.1\n")

        text = auto_update.guide(self.project, self.skills)
        self.assertIn("v4.3.1 -> v4.4.0", text)
        self.assertIn("1. Codex: type /hooks", text)
        self.assertIn("web panel", text)
        saved = json.loads(codex.read_text())["hooks"]["Stop"]
        self.assertEqual(saved[0]["hooks"][0]["command"], "say done")
        shipped = json.loads((REPO_ROOT / "examples/hooks/codex-hooks.json").read_text())["hooks"]["Stop"]
        self.assertEqual(saved[1:], shipped)
        self.assertEqual(json.loads(agy.read_text()),
                         json.loads((REPO_ROOT / "examples/hooks/antigravity-hooks.json").read_text()))
        # The user takes one out again. It stays out.
        codex.write_text(json.dumps(data))
        self.assertEqual(json.loads(codex.read_text()), data)
        auto_update.guide(self.project, self.skills)
        self.assertEqual(json.loads(codex.read_text()), data)
        self.assertIsNotNone(auto_update.guide(self.project, self.skills))
        self.assertIsNone(auto_update.guide(self.project, self.skills))

    def test_windows_commands_reach_old_copies_once_and_preserve_edits(self):
        path = self.project / ".codex/hooks.json"
        path.parent.mkdir()
        template = json.loads((REPO_ROOT / "examples/hooks/codex-hooks.json").read_text())
        old = json.loads(json.dumps(template))
        for entries in old["hooks"].values():
            del entries[0]["hooks"][0]["commandWindows"]
        old["hooks"]["PreToolUse"][0]["hooks"][0]["commandWindows"] = "my own check"
        old["hooks"]["Stop"][0]["hooks"][0]["command"] += " --workspace elsewhere"
        path.write_text(json.dumps(old))
        state = {"hooks": [f"codex:Stop:{self.project}"]}
        self.assertEqual(auto_update.complete_hooks(self.project, state, self.skills), ["codex"])
        saved = json.loads(path.read_text())["hooks"]
        for event in ("SessionStart", "UserPromptSubmit"):
            self.assertEqual(saved[event], template["hooks"][event])
        for event in ("PreToolUse", "Stop"):
            self.assertEqual(saved[event], old["hooks"][event])
        path.write_text(json.dumps(old))
        self.assertEqual(auto_update.complete_hooks(self.project, state, self.skills), [])
        self.assertEqual(json.loads(path.read_text()), old)

    def test_permission_request_added_once_with_time_to_answer_and_windows_command(self):
        path = self.project / ".codex/hooks.json"
        path.parent.mkdir()
        data = json.loads((REPO_ROOT / "examples/hooks/codex-hooks.json").read_text())
        expected = data["hooks"].pop("PermissionRequest")
        path.write_text(json.dumps(data))
        state = {"hooks": [f"codex:{key}:{self.project}" for key in ("commandWindows", "Stop", "PostToolUse")]}
        self.assertEqual(auto_update.complete_hooks(self.project, state, self.skills), ["codex"])
        self.assertEqual(json.loads(path.read_text())["hooks"]["PermissionRequest"], expected)
        path.write_text(json.dumps(data))
        self.assertEqual(auto_update.complete_hooks(self.project, state, self.skills), [])
        self.assertEqual(json.loads(path.read_text()), data)

    def test_post_tool_reaches_a_project_that_already_has_windows_hooks_once(self):
        path = self.project / ".codex/hooks.json"
        path.parent.mkdir()
        data = json.loads((REPO_ROOT / "examples/hooks/codex-hooks.json").read_text())
        expected = data["hooks"].pop("PostToolUse")
        custom = {"hooks": [{"command": "custom"}]}
        data["hooks"]["PostToolUse"] = [custom]
        path.write_text(json.dumps(data))
        state = {"hooks": [f"codex:{key}:{self.project}" for key in ("commandWindows", "Stop")]}
        self.assertEqual(auto_update.complete_hooks(self.project, state, self.skills), ["codex"])
        self.assertEqual(json.loads(path.read_text())["hooks"]["PostToolUse"], [custom, *expected])
        self.assertEqual(auto_update.complete_hooks(self.project, state, self.skills), [])

    def test_hooks_come_once_beside_foreign_ones(self):
        hooks = self.project / ".codex/hooks.json"
        hooks.parent.mkdir()
        hooks.write_text('{"hooks": {"SessionStart": [{"hooks": [{"command": "date"}]}]}}')
        text = auto_update.guide(self.project, self.skills)
        self.assertIn("Quebee set up its hooks for Codex.", text)
        self.assertIn("1. Codex: type /hooks", text)
        saved = json.loads(hooks.read_text())["hooks"]
        self.assertEqual(saved["SessionStart"][0], {"hooks": [{"command": "date"}]})
        self.assertEqual(len(saved["SessionStart"]), 2)
        auto_update.told(self.skills)
        self.assertIsNone(auto_update.guide(self.project, self.skills))
        self.assertEqual(json.loads(hooks.read_text())["hooks"], saved)

    def test_unread_news_is_joined_with_the_next_update(self):
        auto_update.save_state({"told": "4.3.1"}, self.skills)
        self.assertIn("v4.3.1 -> v4.4.0", auto_update.guide(self.project, self.skills))
        (self.skills / "qb-benchmarks" / "VERSION").write_text(NEW)
        self.assertIn("v4.3.1 -> v4.5.0", auto_update.guide(self.project, self.skills))

    def test_own_files_stay_out_of_git(self):
        git("-C", str(self.project), "add", ".agents")
        listed = subprocess.run(["git", "-C", str(self.project), "status", "--porcelain", "-uall"], capture_output=True,
                                text=True, check=True).stdout
        self.assertNotIn("auto-update/", listed)

    def test_tracked_skills_ask_for_a_commit(self):
        git("-C", str(self.project), "add", ".agents")
        auto_update.save_state({"told": "4.3.1"}, self.skills)
        self.assertIn("Commit them", auto_update.guide(self.project, self.skills))


class NewsTests(unittest.TestCase):
    def test_each_minor_release_has_news(self):
        entries = json.loads(auto_update.NEWS.read_text(encoding="utf-8"))
        version = (SCRIPTS.parent / "VERSION").read_text().strip()
        parsed = auto_update.check_updates.parse_semver(version)
        if parsed >= (4, 4, 0) and parsed[2] == 0:
            self.assertIn(version, entries)
        for entry in entries.values():
            self.assertEqual(set(entry), {"automatic", "optional"})
            for item in entry["optional"]:
                self.assertEqual(set(item), {"what", "say"})


if __name__ == "__main__":
    unittest.main()
