"""The short command `uos` and the browser panel that does not need its terminal."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "uos-benchmarks" / "scripts"))

import uos
import web_panel


class CommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home, self.bin = self.root / "home", self.root / "home" / "my bin"
        self.bin.mkdir(parents=True)
        self.name = "uos.cmd" if os.name == "nt" else "uos"
        path = os.pathsep.join([str(self.bin), os.environ["PATH"] if os.name == "nt" else "/usr/bin:/bin"])
        env = patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home), "PATH": path,
                                      "LOCALAPPDATA": str(self.root / "local")})
        env.start()
        self.addCleanup(env.stop)

    def install(self, name):
        script = self.root / name / ".claude" / "skills" / "uos-benchmarks" / "scripts" / "uos.py"
        script.parent.mkdir(parents=True)
        script.write_text(f"import sys\nprint({name!r}, *sys.argv[1:])\nsys.exit(3)\n", encoding="utf-8")
        return script

    def run_command(self):
        command = [str(self.bin / self.name), "t"]
        done = subprocess.run(["cmd", "/c", *command] if os.name == "nt" else command, capture_output=True, text=True)
        return done.returncode, done.stdout.strip()

    def test_the_newest_install_runs_and_a_deleted_one_is_skipped(self):
        first, second = self.install("a & 'b'"), self.install("çay")
        for script in (first, second):
            self.assertEqual(uos.setup([self.bin], script), (self.bin / self.name, True))
        with patch.dict(os.environ, {"PYTHONIOENCODING": "utf-8"}):
            self.assertEqual(self.run_command()[0], 3)
            self.assertEqual(uos.known((self.bin / self.name).read_text(encoding="utf-8")), [str(second), str(first)])
            shutil.rmtree(self.root / "çay")
            self.assertEqual(self.run_command(), (3, "a & 'b' t"))
            shutil.rmtree(first.parent)
            self.assertEqual(self.run_command()[0], 1)

    def test_the_windows_command_names_its_installs(self):
        scripts = [str(self.install("100% a & b")), str(self.install("çay"))]
        with patch.object(uos, "WINDOWS", True):
            text = uos.launcher(scripts)
            self.assertEqual(uos.known(text), scripts)
        self.assertEqual(text.splitlines()[-1], "exit /b %errorlevel%")

    def test_another_program_is_never_replaced(self):
        script, other = self.install("a"), self.bin / self.name
        other.write_text("mine")
        other.chmod(0o755)
        self.assertIsNone(uos.setup([self.bin], script))
        self.assertIsNone(uos.setup([self.home / "elsewhere"], script))  # It would hide the other program or never run.
        self.assertEqual(other.read_text(), "mine")

    def test_a_folder_outside_path_is_reported(self):
        place = self.home / ".local" / "bin"
        self.assertEqual(uos.setup([place], self.install("a")), (place / self.name, False))

    def test_temporary_installs_and_the_switch_write_nothing(self):
        with patch.object(uos, "setup", side_effect=AssertionError):
            with patch.object(uos, "HERE", self.root):
                self.assertIsNone(uos.command())
            with patch.object(uos, "temporary", return_value=False), patch.dict(os.environ, {"ORCHESTRATION_NO_COMMAND": "1"}):
                self.assertIsNone(uos.command())

    def test_project_of_the_current_folder(self):
        project, inner = self.home / "shop", self.home / "shop" / "src" / "deep"
        inner.mkdir(parents=True)
        installed = self.home / "last" / ".agents" / "skills" / "uos-benchmarks" / "scripts"
        self.assertEqual(uos.project(inner, installed), inner)
        (project / ".git").mkdir()
        self.assertEqual(uos.project(inner, installed), project)
        self.assertEqual(uos.project(self.home, installed), self.home / "last")
        (self.home / ".orchestration").mkdir()  # The home folder is never a project.
        self.assertEqual(uos.project(inner, installed), project)

    def test_the_language_is_remembered(self):
        with patch.dict(os.environ, {"ORCHESTRATION_SHARED_QUOTA": str(self.home / "uos" / "shared.json")}), \
                patch("web_panel.main", return_value=0) as web, patch("panel.main") as terminal, patch("builtins.print"):
            uos.main(["--workspace", str(self.home), "--lang", "tr"])
            uos.main(["--workspace", str(self.home)])
            uos.main(["t", "--workspace", str(self.home)])
        self.assertEqual([call.args[0][-2:] for call in web.call_args_list], [["--lang", "tr"]] * 2)
        self.assertEqual(terminal.call_args.args[0][-1], "tr")

    def test_a_sandbox_gets_a_clear_next_step(self):
        with patch.object(uos.socket, "create_server", side_effect=PermissionError), patch("builtins.print") as output:
            self.assertEqual(uos.main(["--workspace", str(self.home)]), 3)
        self.assertIn("outside the sandbox", output.call_args.args[0])

    def test_words_and_window(self):
        with patch.dict(os.environ, {"LC_ALL": "tr_TR.UTF-8"}):
            self.assertEqual(uos.language(), "tr")
        with patch.dict(os.environ, {"SSH_CONNECTION": "x"}), patch.object(uos, "WINDOWS", False):
            self.assertFalse(uos.window(["true"], self.root))

    def test_bare_queue_and_plan_give_local_examples(self):
        for lang, usage in (("en", "Usage"), ("tr", "Kullanım")):
            for command, example in (("queue", "list"), ("plan", "--units units.json")):
                with self.subTest(lang=lang, command=command):
                    done = subprocess.run([sys.executable, "-I", "-B", uos.__file__, "--lang", lang, command],
                                          cwd=self.root, capture_output=True, encoding="utf-8", timeout=5)
                    self.assertEqual(done.returncode, 2)
                    self.assertIn(usage, done.stderr)
                    self.assertIn(f"uos {command} {example}", done.stderr)
                    self.assertNotIn(".py", done.stderr)

    def test_subcommands_use_the_project_and_pass_through_arguments_and_exit_code(self):
        project = self.root / "shop"
        project.mkdir()
        (project / ".git").mkdir()
        inner = project / "src"
        inner.mkdir()
        routes = {"run": ("run.py",), "undo": ("run.py", "undo"),
                  "queue": ("work_queue.py",), "budget": ("connect_ai.py", "budget"),
                  "plan": ("plan.py",), "status": ("unit.py", "list"),
                  "doctor": ("doctor.py",), "why": ("why.py",), "relay": ("relay.py",)}
        scripts = self.root / "scripts"
        scripts.mkdir()
        for name, *_ in routes.values():
            (scripts / name).touch()
        with patch.object(uos, "HERE", scripts), patch.object(Path, "cwd", return_value=inner), \
                patch.object(uos, "command", side_effect=AssertionError), \
                patch.object(uos.socket, "create_server", side_effect=AssertionError), \
                patch.object(uos.subprocess, "run", return_value=subprocess.CompletedProcess([], 4)) as run:
            for name, (script, *prefix) in routes.items():
                with self.subTest(name=name):
                    self.assertEqual(uos.main([name, "--child-option", "two words"]), 4)
                    run.assert_called_with([sys.executable, "-I", "-B", str(scripts / script),
                                            *prefix, "--child-option", "two words"], cwd=project)
            self.assertEqual(uos.main(["--workspace", str(inner), "--lang", "tr", "doctor", "--all"]), 4)
            run.assert_called_with([sys.executable, "-I", "-B", str(scripts / "doctor.py"),
                                    "--lang", "tr", "--all"], cwd=inner)
            self.assertEqual(uos.main(["--lang", "tr", "relay", "say", "bir dakika", "--now"]), 4)
            run.assert_called_with([sys.executable, "-I", "-B", str(scripts / "relay.py"),
                                    "--lang", "tr", "say", "bir dakika", "--now"], cwd=project)

    def test_missing_sibling_reports_one_sentence(self):
        with patch.object(uos, "HERE", self.root), patch.object(uos, "language", return_value="en"), \
                patch.object(uos, "command", side_effect=AssertionError), patch("builtins.print") as output:
            self.assertEqual(uos.main(["run"]), 1)
        output.assert_called_once()
        self.assertEqual(output.call_args.args[0], "UOS could not find run.py.")

    def test_todo_lists_by_default_and_adds_a_single_line(self):
        with patch.object(uos, "command", side_effect=AssertionError):
            for args, expected in (([], "Görev yok."), (["Write the outline"], "1 numaralı görev eklendi."),
                                   ([], "1 [açık] Write the outline"), (["done", "1"], "1 numaralı görev güncellendi."),
                                   (["--lang", "en"], "No items.")):
                result = subprocess.run([sys.executable, "-I", "-B", str(uos.HERE / "uos.py"), "--workspace",
                                         str(self.root), "--lang", "tr", "todo", *args],
                                        capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout.startswith(expected), result.stdout)

    def test_review_and_rename_short_commands(self):
        routes = ((["review"], "unit.py", "review-mode", "status"),
                  (["review", "on"], "unit.py", "review-mode", "on"),
                  (["review", "off"], "unit.py", "review-mode", "off"),
                  (["rename", "lab", "My name"], "connect_ai.py", "rename", "--pool", "lab", "--name", "My name"),
                  (["rename", "lab", ""], "connect_ai.py", "rename", "--pool", "lab", "--name", ""),
                  (["rename", "--pool", "lab", "--name", "x"], "connect_ai.py", "rename", "--pool", "lab", "--name", "x"))
        with patch.object(uos.subprocess, "run", return_value=subprocess.CompletedProcess([], 4)) as run:
            for args, script, *child_args in routes:
                with self.subTest(args=args):
                    self.assertEqual(uos.main(["--workspace", str(self.root), *args]), 4)
                    run.assert_called_with([sys.executable, "-I", "-B", str(uos.HERE / script), *child_args], cwd=self.root)
        self.assertNotIn("phone", uos.COMMANDS)


class BackgroundTests(unittest.TestCase):
    def test_the_panel_outlives_its_command_and_stops_without_a_page(self):
        children, real = [], subprocess.Popen

        def start(*args, **kwargs):
            children.append(real(*args, **kwargs))
            return children[-1]

        with patch.object(web_panel.subprocess, "Popen", start), patch("builtins.print") as output:
            self.assertEqual(web_panel.main(["--demo", "--background", "--no-open"]), 0)
        child = children[0]
        try:
            with urlopen(output.call_args.args[0], timeout=10) as page:
                self.assertEqual(page.status, 200)
            self.assertIsNone(child.poll())
            if os.name != "nt":
                self.assertNotEqual(os.getsid(child.pid), os.getsid(0))  # Closing the terminal does not reach it.
        finally:
            child.kill()
            child.wait()
        with patch.object(web_panel, "IDLE", -1), patch("builtins.print"), \
                patch.object(web_panel.time, "sleep", side_effect=AssertionError):
            web_panel.main(["--demo", "--no-open", "--until-closed"])  # Ends by itself.


if __name__ == "__main__":
    unittest.main()
