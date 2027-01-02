import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills/qb-benchmarks/scripts"
sys.path.insert(0, str(SCRIPTS))

import auto_update  # noqa: E402
import client_hooks  # noqa: E402

SHELL = (auto_update.tools() or ["sh"])[0]


def ours(path, client):
    data = json.loads(path.read_text(encoding="utf-8"))
    return sorted(client_hooks._arg(hook) for _, hook in client_hooks._hook_events(data, client))


class ClientHooksTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="hook set up ")
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name).resolve() / "my project"
        self.project.mkdir()
        self.home = self.project.parent / "home"
        self.home.mkdir()
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "CLAUDE_CONFIG_DIR": str(self.home / ".claude")}
        plain = patch.dict(os.environ, {key: self.env[key] for key in ("HOME", "USERPROFILE", "CLAUDE_CONFIG_DIR")})
        plain.start()
        self.addCleanup(plain.stop)
        self.settings = self.project / ".claude/settings.json"

    def skills(self, folder, *names):
        place = self.project / folder / "skills"
        for name in ("qb-benchmarks", *names):
            (place / name / "scripts").mkdir(parents=True)
            (place / name / "SKILL.md").write_text(name)
        return place

    def install(self, folder, names, *options, source=REPO_ROOT):
        result = subprocess.run(
            [SHELL, (source / "install.sh").as_posix(), "--source", source.as_posix(), "--dir",
             (self.project / folder / "skills").as_posix(), *(["--skills", names] if names else []), *options],
            cwd=self.project, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout + result.stderr

    def test_examples_are_what_a_project_gets(self):
        for client in ("codex", "antigravity"):
            shipped = json.loads((REPO_ROOT / f"examples/hooks/{client}-hooks.json").read_text())
            self.assertEqual(client_hooks.template(client), shipped)
        plugin = json.loads((REPO_ROOT / "hooks/hooks.json").read_text())["hooks"]
        copied = client_hooks.template("claude")["hooks"]
        self.assertEqual(list(plugin), list(copied))
        for event, entries in plugin.items():
            self.assertEqual([entry.get("matcher") for entry in entries], [entry.get("matcher") for entry in copied[event]])
            for left, right in zip(entries, copied[event]):
                left, right = left["hooks"][0], right["hooks"][0]
                self.assertEqual({**left, "command": 0}, {**right, "command": 0})
                self.assertEqual(client_hooks._arg(left), client_hooks._arg(right))

    def test_a_first_install_sets_up_every_client_and_keeps_other_settings(self):
        self.settings.parent.mkdir()
        before = '{\n    "language": "Türkçe",\n    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say"}]}]}\n}\n'
        self.settings.write_text(before, encoding="utf-8")
        out = self.install(".claude", "qb-opus qb-benchmarks")
        self.assertIn("Set up the Quebee hooks in .claude/settings.json", out)
        self.assertEqual(ours(self.settings, "claude"), sorted(arg for _, arg in client_hooks.EVENTS["claude"]))
        text = self.settings.read_text(encoding="utf-8")
        self.assertIn('\n    "language": "Türkçe"', text)
        self.assertEqual(json.loads(text)["hooks"]["Stop"][0]["hooks"][0]["command"], "say")
        copy, = (self.project / ".claude/skill-backups/auto-update").glob("claude-hooks-*.json")
        self.assertEqual(copy.read_text(encoding="utf-8"), before)

        out = self.install(".agents", "qb-sol qb-benchmarks")
        self.assertIn("type /hooks", out)
        self.assertEqual(ours(self.project / ".codex/hooks.json", "codex"),
                         sorted(arg for _, arg in client_hooks.EVENTS["codex"]))
        self.assertFalse((self.project / ".agents/hooks.json").exists())
        self.install(".agents", "qb-neon qb-benchmarks")
        self.assertEqual(ours(self.project / ".agents/hooks.json", "antigravity"),
                         sorted(arg for _, arg in client_hooks.EVENTS["antigravity"]))

        # The next update changes nothing, and a hook that the user took out stays out.
        data = json.loads(text)
        del data["hooks"]["PostToolUse"]
        self.settings.write_text(json.dumps(data))
        self.assertNotIn("Set up the Quebee hooks", self.install(".claude", "qb-opus qb-benchmarks"))
        self.assertNotIn("post-tool-use", ours(self.settings, "claude"))
        self.settings.unlink()
        self.install(".claude", "qb-opus qb-benchmarks")
        self.assertFalse(self.settings.exists())

    def test_the_user_can_refuse_and_change_their_mind(self):
        self.assertIn("hooks are off", self.install(".claude", "qb-opus qb-benchmarks", "--no-hooks"))
        self.install(".claude", "qb-opus qb-benchmarks")  # An update later.
        self.assertFalse(self.settings.exists())
        script = [sys.executable, "-I", "-B", str(self.project / ".claude/skills/qb-benchmarks/scripts/auto_update.py"), "hooks"]
        subprocess.run([*script, "on"], env=self.env, check=True, stdout=subprocess.DEVNULL)
        data = json.loads(self.settings.read_text())
        data["model"] = "opus"
        self.settings.write_text(json.dumps(data))
        subprocess.run([*script, "off"], env=self.env, check=True, stdout=subprocess.DEVNULL)
        self.assertEqual(json.loads(self.settings.read_text()), {"model": "opus"})
        preview = self.install(".agents", "qb-sol qb-benchmarks", "--dry-run")
        self.assertIn("Would add missing Quebee hooks", preview)
        self.assertFalse((self.project / ".codex").exists())

    def test_going_back_takes_out_only_what_the_old_version_does_not_know(self):
        old = self.project.parent / "old"
        old.mkdir()
        shutil.copy(REPO_ROOT / "install.sh", old / "install.sh")
        for name in ("qb-opus", "qb-benchmarks"):
            shutil.copytree(REPO_ROOT / "skills" / name, old / "skills" / name)
        scripts = old / "skills/qb-benchmarks/scripts"
        (scripts / "client_hooks.py").unlink()
        (scripts / "hook_events.py").write_text('EVENTS = ("pre-tool-use", "session-start", "user-prompt-submit", "stop")')
        self.install(".claude", "qb-opus qb-benchmarks", source=old)
        self.assertFalse(self.settings.exists())
        self.install(".claude", "qb-opus qb-benchmarks")
        self.assertIn("wait", ours(self.settings, "claude"))
        self.install(".claude", "", "--rollback")
        self.assertEqual(ours(self.settings, "claude"), ["pre-tool-use", "session-start", "stop", "user-prompt-submit"])
        self.install(".claude", "qb-opus qb-benchmarks")
        self.assertEqual(len(ours(self.settings, "claude")), len(client_hooks.EVENTS["claude"]))

    @unittest.skipIf(os.name == "nt", "These commands are for a POSIX shell. CI runs the Windows command in test_hooks")
    def test_commands_run_the_hook_and_stay_silent_without_it(self):
        nested = self.project / "a part"
        nested.mkdir()
        (self.project / ".git").mkdir()
        for workspace in (self.project, nested):
            for client, folder, cwd in (("claude", ".claude", "/"), ("codex", ".agents", workspace),
                                        ("antigravity", ".agents", workspace / ".agents")):
                script = workspace / folder / client_hooks.SCRIPT
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_text("import sys\nif __name__ == '__main__':\n    print(*sys.argv[1:], sys.stdin.read())\n    sys.exit(2)\n")
                prefix = client_hooks._prefix(workspace) if client == "codex" else ""
                fake = self.project.parent / "git"
                fake.write_text(f'#!/bin/sh\necho "{self.project}"\n')
                fake.chmod(0o755)
                env = {**self.env, "CLAUDE_PROJECT_DIR": str(workspace), "PATH": f"{fake.parent}:{self.env['PATH']}"}
                for event, arg in client_hooks.EVENTS[client]:
                    hook = client_hooks._hook(client, arg, prefix)

                    def call(command=hook["command"], cwd=cwd, env=env):
                        return subprocess.run(["sh", "-c", command], cwd=cwd, env=env, input="in", capture_output=True, text=True)
                    with self.subTest(client=client, arg=arg, workspace=workspace.name):
                        result = call()
                        self.assertEqual((result.returncode, result.stdout), (2, f"--client {client} --event {arg} in\n"))
                script.unlink()
                result = call()
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_a_model_has_to_ask_before_it_takes_the_hooks_out(self):
        import hook_events

        for action, expected in (("off", "ask"), ("never", "ask"), ("on", "allow"), ("setup", "allow")):
            command = f'cd . && python3 -I -B ".claude/skills/qb-benchmarks/scripts/auto_update.py" hooks {action}'
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.project)}
            self.assertEqual(hook_events.evaluate_pre_tool_use(payload, self.project)[0], expected, action)

    def test_plugin_links_and_broken_files_are_left_alone(self):
        skills = self.skills(".claude")
        state = {}
        (self.home / ".claude").mkdir()
        (self.home / ".claude/settings.json").write_text('{"enabledPlugins": {"quebee@x": true}}')
        self.assertEqual(client_hooks.complete_hooks(self.project, state, skills), [])
        (self.home / ".claude/settings.json").unlink()
        for text in ("{broken", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}'):
            with self.subTest(text=text):
                self.settings.write_text(text)
                skipped = []
                self.assertEqual(client_hooks.complete_hooks(self.project, state, skills, skipped=skipped), [])
                self.assertEqual((len(skipped), self.settings.read_text()), (1, text))
        self.settings.unlink()
        self.assertEqual(client_hooks.complete_hooks(self.project, state, skills), ["claude"])
        self.assertEqual(client_hooks.clients(self.home, self.home / ".claude/skills"), [])

    def test_hooks_copied_by_hand_get_the_new_ones_in_the_same_file(self):
        skills = self.skills(".claude")
        data = client_hooks.template("claude")
        for event in ("PreToolUse", "PermissionRequest", "PostToolUse", "SessionEnd"):
            del data["hooks"][event]
        for entries in data["hooks"].values():
            entries[0]["hooks"][0]["command"] = entries[0]["hooks"][0]["command"].replace("python3", "/my/python")
        data["hooks"]["Stop"].pop()
        local = self.settings.with_name("settings.local.json")
        local.write_text(json.dumps(data))
        self.assertEqual(client_hooks.complete_hooks(self.project, {}, skills), ["claude"])
        self.assertFalse(self.settings.exists())
        self.assertNotIn("pre-tool-use", ours(local, "claude"))  # It was left out on purpose.
        self.assertEqual(len(ours(local, "claude")), len(client_hooks.EVENTS["claude"]) - 1)
        for _, hook in client_hooks._hook_events(json.loads(local.read_text()), "claude"):
            self.assertTrue(hook["command"].startswith("/my/python "))

    def test_replaces_old_hooks_and_keeps_current_hooks_and_other_entries(self):
        for client, folder, preset in (("claude", ".claude", "qb-opus"), ("codex", ".agents", "qb-sol"),
                                       ("antigravity", ".agents", "qb-neon")):
            with self.subTest(client=client):
                skills = self.project / folder / "skills"
                (skills / preset).mkdir(parents=True)
                (skills / preset / "SKILL.md").touch()
                data = client_hooks.template(client)
                old = json.loads(json.dumps(data).replace("qb-benchmarks", "uos-benchmarks"))
                foreign = {"type": "command", "command": "echo keep me"}
                client_hooks.add(old, client, "Stop", foreign)
                client_hooks.add(old, client, "Stop", client_hooks._hook(client, "stop"))
                path = self.project / client_hooks.FILES[client][0]
                path.parent.mkdir(exist_ok=True)
                path.write_text(json.dumps(old))
                state = {}
                self.assertIn(client, client_hooks.complete_hooks(self.project, state, skills))
                saved = path.read_text()
                self.assertNotIn("uos-benchmarks", saved)
                self.assertIn("echo keep me", saved)
                self.assertEqual(ours(path, client), sorted(arg for _, arg in client_hooks.EVENTS[client]))
                self.assertNotIn(client, client_hooks.complete_hooks(self.project, state, skills))


if __name__ == "__main__":
    unittest.main()
