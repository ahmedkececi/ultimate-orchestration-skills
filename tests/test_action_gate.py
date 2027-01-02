"""Tests for split commands, client tools and project action rules."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import _test_env  # noqa: F401


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import action_gate  # noqa: E402
import orchestration_hook  # noqa: E402


def command(text):
    cmd, = orchestration_hook._shell_commands(text)
    return cmd.prog, cmd.args


class ClassificationTests(unittest.TestCase):
    def test_named_commands(self):
        examples = {
            "publish": (
                "npm publish", "pnpm publish", "yarn publish", "twine upload dist/*", "cargo publish",
                "gem push pkg.gem", "docker push repo/image", "gh release create v1", "gh release edit v1",
                "gh release delete v1",
            ),
            "merge": ("gh pr merge 12", "gh -R owner/repo pr merge --squash"),
            "deploy": (
                "vercel --prod", "netlify deploy --prod", "terraform -chdir=infra apply", "terraform destroy",
                "kubectl --context prod apply -f app.yml", "kubectl delete pod app", "helm install app chart",
                "kubectl apply --dry-run=none -f app.yml",
                "helm upgrade app chart", "helm uninstall app", "fly deploy", "firebase deploy", "wrangler deploy",
            ),
            "live-db": (
                "supabase db push", "prisma migrate deploy", "psql -c 'DROP TABLE t'",
                "mysql -e 'truncate table t'", "sqlite3 app.db 'DELETE FROM t'",
                "psql -c \"UPDATE t SET v='where'; SELECT * FROM t WHERE id=1\"",
                "mysql -e 'ALTER TABLE t DROP a'", "psql -c 'GRANT ALL ON t TO app'",
                "psql -c 'REVOKE ALL ON t FROM app'", "sqlite3 app.db 'DELETE FROM t /* WHERE */'",
                "psql -c 'UPDATE t SET n=(SELECT n FROM s WHERE id=1)'",
                "psql -c 'WITH s AS (SELECT * FROM t WHERE id=1) DELETE FROM t'",
            ),
            "delete": (
                "rm -rf src", "rm --recursive build src", "rm -R build/../docs", "rm -r -- -dir",
                "git clean -fdx", "git -C repo reset --hard HEAD", "git branch -D old", "find . -delete",
            ),
            "message": (
                "mail user@example.org", "sendmail -t", "gh issue comment 4", "gh pr comment 3",
                "gh issue create", "gh pr create", "curl -X POST https://example.org",
                "curl -sXDELETE https://localhost.example.org", "curl -d a=b https://example.org",
                "wget --method=PUT https://example.org", "wget --post-data=a=b https://example.org",
                "curl --request PATCH http://localhost https://example.org",
            ),
            "spend": (
                "stripe charges create", "stripe payment_intents confirm pi", "paypal payments capture",
                "gh codespace create",
            ),
        }
        for kind, commands in examples.items():
            for text in commands:
                with self.subTest(text=text):
                    hits = action_gate.classify(*command(text))
                    self.assertEqual([name for name, reason in hits], [kind])
                    self.assertTrue(hits[0][1])

    def test_destructive_commands(self):
        examples = {
            "delete": (
                "git restore .", "git restore FILE", "git restore --staged --worktree FILE",
                "git checkout -- .", "git checkout .", "git checkout -- FILE", "git checkout HEAD -- FILE",
                "git stash drop", "git stash clear", "find . -name '*.log' -exec rm {} +",
                "find . -execdir /bin/rm -f {} \\;", "shred FILE", "truncate -s 0 FILE",
                "truncate --size=0 FILE", "unlink FILE", "dd if=input of=FILE",
                "docker volume rm data", "docker system prune --volumes", "docker compose down -v",
                "docker compose -f compose.yml down --volumes",
                "python3 -c 'import shutil; shutil.rmtree(path)'", "python3 -c 'os.remove(path)'",
                "python3 -c 'os.unlink(path)'", "node -e 'fs.rm(path)'", "node -e 'fs.rmSync(path)'", "node -e 'fs.unlinkSync(path)'",
                """node -e 'require("fs").rmSync("src", {recursive: true})'""",
                """node -e 'require("node:fs/promises").unlink("a")'""",
                "node -e 'fs.promises.rm(path)'", "ssh HOST 'rm -rf /srv/app'", "ssh -p 22 host 'rm -rf build'",
                "docker exec app rm -rf dist", "kubectl exec app -- rm file",
                "ssh host 'cd /srv/app && rm -rf build'", "ssh host 'uptime; sudo true; rm notes'",
                "docker exec app sh -c 'cd /data && rm -rf old'", "kubectl exec app -- bash -lc 'rm -rf /data'",
            ),
            "live-db": (
                "docker exec DB psql -c 'DROP TABLE x'", "docker compose exec -T DB psql -c 'DROP TABLE x'",
                "kubectl -n prod exec DB -c db -- psql -c 'DROP TABLE x'", "ssh host 'redis-cli FLUSHALL'",
                "redis-cli FLUSHALL", "redis-cli -h host -n 1 flushdb", "mongosh --eval 'db.dropDatabase()'",
                "mongo test --eval 'db.users.drop()'",
            ),
            "publish": ("ssh host 'npm publish'", "docker exec -u user app npm publish"),
        }
        for kind, commands in examples.items():
            for text in commands:
                with self.subTest(text=text):
                    self.assertEqual([hit[0] for hit in action_gate.classify(*command(text))], [kind])

    def test_harmless_commands(self):
        for text in (
            "git checkout BRANCH", "git checkout -b x", "git stash", "git stash list",
            "git restore --staged", "git restore --staged FILE", "git restore -S FILE", "git restore --help",
            "find . -name x -exec grep rm {} +", "rm -f", "dd if=file", "truncate -s +10 FILE",
            "docker ps", "docker compose down", "docker system prune", "docker volume rm --help",
            "docker compose --dry-run down -v", "docker exec DB psql -c 'SELECT 1'",
            "kubectl exec db -- psql -c 'SELECT 1'", "ssh host 'echo rm -rf /srv'",
            "ssh host 'cd /srv && ls | grep rm'", "docker exec app sh -c 'ls -la && df -h'", "ssh host",
            "ssh host 'npm publish --dry-run'", "python3 -c 'print(1)'", "node -e 'fs.readFile(path)'",
            "redis-cli GET FLUSHALL", "mongo --eval 'db.users.find()'", "shred --help",
        ):
            with self.subTest(text=text):
                self.assertEqual(action_gate.classify(*command(text)), [])

    def test_inline_code_can_mention_removal(self):
        for text in (
            """python3 -c 'print("os.remove(path)")'""", """node -e 'console.log("fs.rm(path)")'""",
            """mongosh --eval 'print("db.users.drop()")'""",
        ):
            with self.subTest(text=text):
                self.assertEqual(action_gate.classify(*command(text)), [])

    def test_only_the_commands_own_preview_options_count(self):
        for text in (
            "rm -rf src", "find . -delete", "git clean -fd", "terraform apply", "terraform destroy",
            "python3 -c 'shutil.rmtree(\"src\")'", "node -e 'fs.rmSync(\"src\")'",
            "ssh host 'rm -rf src'", "docker exec app rm -rf src", "psql -c 'DROP TABLE t'",
            "kubectl exec app -- rm -rf src", "docker compose exec app rm -rf src",
        ):
            for suffix in (" --dry-run", " --help"):
                with self.subTest(text=text, suffix=suffix):
                    self.assertTrue(action_gate.classify(*command(text + suffix)))
        for text in (
            "npm publish -- --dry-run", "npm publish --tag --dry-run", "kubectl delete pod x --dry-run",
            "helm upgrade app chart --set --help", "git clean -fd -e --help", "git clean -fd -e -n",
            "python3 -c 'pathlib.Path(\"notes\").unlink()'", """awk 'BEGIN{system("rm -rf src")}'""",
        ):
            with self.subTest(text=text):
                self.assertTrue(action_gate.classify(*command(text)))
        for text in (
            "npm publish --dry-run", "pnpm publish --dry-run", "yarn publish --help",
            "cargo publish --dry-run", "twine check dist/*", "git clean -ndf",
            "kubectl delete pod x --dry-run=server", "helm install x chart --dry-run",
            """awk 'BEGIN{system("echo hi")}'""", """python3 -c 'print("Path(x).unlink()")'""",
        ):
            with self.subTest(text=text):
                self.assertEqual(action_gate.classify(*command(text)), [])

    def test_package_runners_and_named_actions(self):
        for prefix in ("npx", "npx -y", "npx -p tool", "pnpm exec", "pnpm dlx", "bunx", "yarn dlx", "uvx",
                       "poetry run", "uv run", "uv run --with tool"):
            with self.subTest(prefix=prefix):
                hits = action_gate.classify(*command(prefix + " prisma migrate deploy"))
                self.assertEqual([hit[0] for hit in hits], ["live-db"])
                self.assertEqual(action_gate.classify(*command(prefix + " vitest")), [])
        for kind, commands in (
            ("live-db", ("supabase db reset --linked", "npx supabase db push")),
            ("delete", ("aws s3 rm s3://bucket --recursive", "aws s3 rb s3://bucket", "gh repo delete a/b",
                        "heroku apps:destroy app", "heroku addons destroy x", "gcloud compute instances delete vm")),
            ("deploy", ("pulumi up", "pulumi destroy", "railway up", "pnpm exec wrangler deploy",
                        "npx vercel --prod", "npx firebase deploy", "bunx kubectl delete pod x", "yarn dlx helm upgrade x y")),
            ("publish", ("uvx twine upload dist/*",)),
        ):
            for text in commands:
                with self.subTest(text=text):
                    self.assertEqual([hit[0] for hit in action_gate.classify(*command(text))], [kind])
        for manager in ("npm", "pnpm", "yarn", "bun"):
            for script, kind in (("deploy:prod", "deploy"), ("publish", "publish"), ("release-next", "publish")):
                with self.subTest(manager=manager, script=script):
                    self.assertEqual([hit[0] for hit in action_gate.classify(manager, ["run", script])], [kind])
        for text in ("supabase db reset --local", "aws s3 ls", "heroku apps", "gcloud projects list",
                     "pulumi preview", "npm run predeploy", "npm run build deploy", "yarn run test",
                     "pnpm exec helm list", "npx kubectl get pods", "uv run pytest", "poetry run pytest"):
            with self.subTest(text=text):
                self.assertEqual(action_gate.classify(*command(text)), [])

    def test_near_misses(self):
        for text in (
            "npm pack", "npm run build", "npm publish --dry-run", "cargo publish --help",
            "gh release view v1", "gh pr view 12", "gh pr list --search merge", "echo 'gh pr merge'",
            "vercel", "netlify deploy", "terraform plan", "kubectl get pods", "helm template app",
            "vercel list --prod", "git reset -- --hard", "git clean -- --force", "rm -- --recursive",
            "kubectl apply --dry-run=client -f app.yml", "helm upgrade app chart --dry-run=server",
            "supabase db pull", "prisma migrate status", "sqlite3 app.db 'UPDATE t SET n=0 WHERE id=1'",
            "mysql -e 'DELETE FROM t WHERE id=1'", "psql -c \"SELECT 'drop table t'\"",
            "psql -c 'SELECT * FROM t FOR UPDATE'", "psql -c 'SELECT 1 -- DROP TABLE t'",
            "psql -f drop.sql", "rm -rf .pytest_cache .mypy_cache",
            "rm -f src/a", "rm -rf ./build dist target .cache tmp pkg/__pycache__",
            "rm -r cache temp", "git clean -nfd", "git clean -d", "git reset --soft", "git branch -d old",
            "find . -print", "gh issue list", "curl https://example.org", "wget https://example.org",
            "curl -X GET -d a=b https://example.org", "curl -X POST https://localhost:3000/api",
            "curl --json '{}' http://127.0.0.1:8000", "wget --method DELETE 'http://[::1]:8000'",
            "stripe charges list", "stripe payment_intents retrieve pi", "gh codespace list",
            "stripe charge list", "stripe get charge",
        ):
            with self.subTest(text=text):
                self.assertEqual(action_gate.classify(*command(text)), [])

    def test_recursive_cleanup_requires_only_relative_output_folders(self):
        for name in ("node_modules", "dist", "build", "out", "target", "coverage", ".next", ".turbo",
                     ".cache", ".pytest_cache", "__pycache__", ".venv", "venv", ".mypy_cache", ".ruff_cache",
                     "cache", "tmp", "temp"):
            with self.subTest(name=name):
                self.assertEqual(action_gate.classify(*command(f"rm -rf ./pkg/{name}/ -- build")), [])
        for text in (
            "rm -rf ./build dist target .cache tmp /tmp/test pkg/__pycache__",
            "rm -R /tmp/build", "rm --recursive ../dist", "rm -rf pkg/../build",
            "rm -rf build/source", "rm -rf */dist", "rm -rf ~/build", "rm -rf $DIR/build",
            "rm -rf x?/build", "rm -rf [ab]/build", "rm -rf -- build src", "rm -rf dist -- ../build",
        ):
            with self.subTest(text=text):
                self.assertEqual(action_gate.classify(*command(text)), [("delete", "recursive removal")])

    def test_curl_combined_flags(self):
        for flags in ("-sd a=b", "-sF f=@x", "-sT x", "-fsSda=b", "-4sFf=@x", "-sTx", "-4sXPOST",
                      "-XPOST -sGd a=b", "-XPOST --get -d a=b"):
            with self.subTest(flags=flags):
                self.assertEqual(action_gate.classify(*command(f"curl {flags} https://example.org")),
                                 [("message", "curl remote write")])
        for flags in ("-sGd a=b", "-sId a=b", "-sHContent-Type:data", "-oXPOST", "-sXGET -sd a=b"):
            with self.subTest(flags=flags):
                self.assertEqual(action_gate.classify(*command(f"curl {flags} https://example.org")), [])

    def test_request_option_values_are_not_hosts(self):
        for request, options in (
            ("curl -X POST", ("-m 5", "--max-time 5", "--connect-timeout 5", "-w '%{http_code}'",
                              "-b a=b", "-c cookies", "-sH X-Test:1", "-e https://example.org",
                              "--proxy http://proxy.example.org", "--retry 2", "--output=out.json",
                              "-sd a=b", "-sF f=@x", "-sT x")),
            ("wget --method=POST", ("-O out.json", "-t 2", "-T 5", "-qO out.json", "--timeout 5",
                                    "--output-document out.json", "--body-data a=b", "--tries=2")),
        ):
            for option in options:
                with self.subTest(request=request, option=option):
                    local = f"{request} {option} http://localhost:3000/api"
                    self.assertEqual(action_gate.classify(*command(local)), [])
                    self.assertEqual(action_gate.classify(*command(local + " example.org/api")),
                                     [("message", request.split()[0] + " remote write")])
        self.assertEqual(action_gate.classify(*command("wget -d -T 5 https://example.org")), [])

    def test_forced_branch_delete(self):
        for flags in ("-d -f", "-df", "--delete --force"):
            with self.subTest(flags=flags):
                self.assertEqual(action_gate.classify(*command(f"git branch {flags} old")),
                                 [("delete", "git branch -D")])

    def test_tool_without_input(self):
        self.assertEqual(action_gate.classify_tool("send_email", None), [("message", "send_email")])

    def test_tool_actions_and_readers(self):
        for name, kind in (
            ("mcp__chat__send_message", "message"), ("sendEmail", "message"), ("send-mail", "message"),
            ("mcp__github__create_issue_comment", "message"), ("post_message", "message"),
            ("mcp__files__delete_file", "delete"), ("publish_post", "publish"),
            ("github.create_release", "publish"), ("mcp__github__merge_pull_request", "merge"),
            ("merge_pr", "merge"),
        ):
            with self.subTest(name=name):
                self.assertEqual([hit[0] for hit in action_gate.classify_tool(name, {})], [kind])
        for name in ("get_send_message", "list_releases", "read_email", "search_delete_files",
                     "mcp__chat__draft_message", "create_draft", "mcp__publish__get_post", "merge_preview"):
            with self.subTest(name=name):
                self.assertEqual(action_gate.classify_tool(name, {"text": "send_message"}), [])
        self.assertEqual(action_gate.classify_tool("delete_file", {"dry_run": True}), [])


class DecisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / ".orchestration" / "action-gate.json"
        env = mock.patch.dict(os.environ, {"ORCHESTRATION_ALLOW_ACTIONS": ""})
        env.start()
        self.addCleanup(env.stop)

    def decide(self, text):
        return action_gate.decide(*command(text), action_gate.load_rules(self.root))

    def test_client_approval_only(self):
        self.assertEqual(self.decide("npm pack")[0], "allow")
        self.assertEqual(self.decide("ORCHESTRATION_ALLOW_ACTIONS=publish npm publish")[0], "ask")
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "publish, merge"
        self.assertEqual(self.decide("npm publish")[0], "allow")
        self.assertEqual(self.decide("gh pr merge 1")[0], "allow")
        self.assertEqual(action_gate.decide("merge_pull_request", {})[0], "allow")
        self.assertEqual(action_gate.decide("send_email", {})[0], "ask")
        self.assertEqual(self.decide("terraform apply")[0], "ask")

    def test_turning_off_review_always_needs_operator_approval(self):
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "review-off"
        for text in ("qb review off", "qb.cmd --lang en --workspace project review off",
                     "python3 -I -B scripts/unit.py finish --unit u1 --result accepted --review-waived 'checked locally'",
                     "python unit.py --workspace project finish --review-waived=checked",
                     "python unit.py finish --review-w checked",
                     "python3 -I -B scripts/unit.py --workspace project review-mode off",
                     "python3 unit.py review-mode off --workspace project", "python qb.py review off",
                     "python3 unit.py review-mode --workspace project off", "qb review --workspace project off"):
            with self.subTest(text=text):
                self.assertEqual(self.decide(text)[0], "ask")
        for text in ("qb review on", "qb review", "python3 unit.py review-mode status",
                     "python3 unit.py finish --unit u1 --result accepted --check test",
                     "echo qb review off", "python3 other.py review-mode off"):
            with self.subTest(text=text):
                self.assertEqual(self.decide(text)[0], "allow")

    def test_unattended_worker_cannot_waive_review(self):
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "review-off"
        command = "python3 unit.py --work project finish --unit u1 --result accepted --review-waived checked"
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        path = self.root / orchestration_hook.CHECKPOINT_REL
        path.parent.mkdir()
        path.write_text("AUTONOMOUS ACTIVE\n")
        self.assertEqual(orchestration_hook.evaluate_pre_tool_use(payload, self.root)[0], "deny")

    def test_allowing_a_setting_requires_approval(self):
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "review-off"
        for group in ("checks", "workers"):
            command = "python3 -I -B scripts/connect_ai.py --workspace project " + group
            self.assertEqual(self.decide(command)[0], "allow")
            self.assertEqual(self.decide(command + " allow DATABASE_URL")[0], "ask")

    def test_file_removal_checks_local_files(self):
        (self.root / "important.txt").touch()
        (self.root / "docs").mkdir()
        (self.root / "docs/a.md").touch()
        (self.root / "pkg/build/sub").mkdir(parents=True)
        (self.root / "pkg/build/sub/file").touch()
        (self.root / "dist").symlink_to(self.root, target_is_directory=True)
        scratch = self.root / "scratch"
        scratch.mkdir()
        (scratch / "note").touch()
        with mock.patch.object(tempfile, "tempdir", str(scratch)):
            for text in ("rm important.txt", "rm --help important.txt", "rm -f -- important.txt", "rm missing important.txt",
                         "rm dist/important.txt", "rm pkg/build/../../important.txt",
                         "rm docs/*.md", "rm -f ./impor?ant.txt", "rm docs/[ab].md"):
                with self.subTest(text=text):
                    self.assertEqual(self.decide(text)[0], "ask")
            for text in ("rm missing", "rm docs/*.txt", "rm pkg/build/sub/*", "rm pkg/build/sub/file", f"rm '{scratch}/note'"):
                with self.subTest(text=text):
                    self.assertEqual(self.decide(text)[0], "allow")

    def test_checkout_of_an_existing_file(self):
        (self.root / "notes.md").touch()
        for text in ("git checkout notes.md", "git checkout HEAD notes.md"):
            self.assertEqual(self.decide(text)[0], "ask")
        for text in ("git checkout main", "git checkout -b notes", "git checkout -b missing.md"):
            self.assertEqual(self.decide(text)[0], "allow")

    def test_checkout_prefers_a_branch_only_for_an_ambiguous_name(self):
        (self.root / "topic").mkdir()
        with mock.patch("subprocess.run") as git:
            git.return_value.returncode = 0
            self.assertEqual(self.decide("git checkout topic")[0], "allow")
            self.assertEqual(git.call_count, 1)
            for args in ("checkout -- topic", "checkout topic/", "checkout HEAD topic", "checkout -f topic"):
                self.assertEqual(self.decide("git " + args)[0], "ask")
            for args in ("switch topic", "checkout missing", "checkout -b topic"):
                self.assertEqual(self.decide("git " + args)[0], "allow")
            self.assertEqual(git.call_count, 1)

    def test_removal_arguments_expand_like_in_a_shell(self):
        (self.root / "b [1]").mkdir()
        for name in ("one.md", "two.md"):
            (self.root / "b [1]" / name).touch()
        home = str(self.root / "home")
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            self.assertEqual(list(action_gate._expand(self.root, "", "~/a.txt")), [home + "/a.txt"])
        self.assertEqual(sorted(action_gate._expand(self.root, "b [1]", "*.md")), ["*.md", "one.md", "two.md"])

    def test_output_file_cannot_escape_through_a_link(self):
        (self.root / "build").mkdir()
        (self.root / "build/link").symlink_to(self.root, target_is_directory=True)
        (self.root / "file").touch()
        self.assertEqual(self.decide("rm build/link/file")[0], "ask")

    def test_cleanup_rejects_files_and_symlinks_at_any_depth(self):
        (self.root / "pkg").mkdir()
        (self.root / "build").symlink_to(self.root / "pkg", target_is_directory=True)
        (self.root / "dist").write_text("keep")
        self.assertEqual(self.decide("rm -rf pkg/build")[0], "allow")
        for operand in ("build", "build/target", "dist"):
            with self.subTest(operand=operand):
                self.assertEqual(self.decide("rm -rf .cache " + operand)[0], "ask")

    def test_project_prefixes_only_tighten(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({
            "version": 1, "ask": ["npm run release", "npm publish", "terraform"],
            "deny": ["terraform destroy", "npm run .*"],
        }), encoding="utf-8")
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "publish,deploy"
        self.assertEqual(self.decide("npm run release --tag next")[0], "ask")
        self.assertEqual(self.decide("npm run release-local")[0], "allow")
        self.assertEqual(self.decide("npm run 'release now'")[0], "allow")
        self.assertEqual(self.decide("npm run .*")[0], "deny")
        self.assertEqual(self.decide("npm publish")[0], "ask")
        self.assertEqual(self.decide("terraform destroy -auto-approve")[0], "deny")
        self.assertEqual(self.decide("git reset --hard")[0], "ask")

    def test_project_prefixes_with_global_options(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({
            "version": 1, "ask": ["npm publish", "npm run release", "terraform -chdir=infra"],
            "deny": ["terraform destroy", "gh pr merge", "npm --silent run test"],
        }), encoding="utf-8")
        for allowed in ("", "deploy,publish,merge"):
            os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = allowed
            for text, mode, prefix in (
                ("terraform -chdir=infra destroy", "deny", "terraform destroy"),
                ("terraform -chdir=prod destroy", "deny", "terraform destroy"),
                ("uv run terraform -chdir=prod destroy", "deny", "terraform destroy"),
                ("gh -R owner/repo pr merge 1", "deny", "gh pr merge"),
                ("npm -w pkg publish", "ask", "npm publish"),
                ("npm --silent publish", "ask", "npm publish"),
                ("npm --silent -w pkg run release", "ask", "npm run release"),
                ("npm --silent run test", "deny", "npm --silent run test"),
            ):
                with self.subTest(allowed=allowed, text=text):
                    self.assertEqual(self.decide(text), (mode, f"Project {mode} rule for {prefix}"))
            self.assertEqual(self.decide("npm -w pkg run release-local")[0], "allow" if allowed else "ask")

    def test_command_iterator(self):
        self.assertEqual(action_gate.decide("npm", iter(["publish"]))[0], "ask")

    def test_tool_decision_without_input(self):
        self.assertEqual(action_gate.decide("send_email", None)[0], "ask")

    def test_invalid_rules_require_approval_and_explain_why(self):
        self.path.parent.mkdir()
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "publish,merge"
        for raw, why in (
            ("{", "JSON"), ('{"version":2}', "version"), ('{"version":true}', "version"),
            ('{"version":1,"allow":[]}', "unknown"), ('{"version":1,"ask":"npm"}', "ask"),
            ('{"version":1,"deny":[""]}', "deny"),
        ):
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8")
                for text in ("npm publish", "gh pr merge 1"):
                    decision, reason = self.decide(text)
                    self.assertEqual(decision, "ask")
                    self.assertIn(why, reason)
                self.assertEqual(self.decide("npm pack")[0], "allow")

    def test_symlinks_require_approval(self):
        os.environ["ORCHESTRATION_ALLOW_ACTIONS"] = "publish"
        self.path.parent.mkdir()
        self.path.symlink_to(self.root / "missing")
        for link in (self.path, self.path.parent):
            if link == self.path.parent:
                link.rename(self.root / "rules")
                link.symlink_to(self.root / "missing", target_is_directory=True)
            decision, reason = self.decide("npm publish")
            self.assertEqual(decision, "ask")
            self.assertIn("symlink", reason)


if __name__ == "__main__":
    unittest.main()
