"""Offline checks for the bilingual checkout example and the published page."""

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from test_resolve_lanes import resolve_lanes

ROOT = TESTS.parent
PAGE = ROOT / "docs" / "index.html"
NODE = shutil.which("node")


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = PAGE.read_text(encoding="utf-8")
        cls.tags = Markup(cls.html).tags
        cls.script = cls.html.split("<script>", 1)[1].split("</script>", 1)[0]
        cls.scenes, _ = json.JSONDecoder().raw_decode(cls.script.split("const SCENES = ", 1)[1])
        dictionaries = cls.script.split("const words = {", 1)[1].split("const state =", 1)[0]
        cls.words = {}
        for lang, block in zip(("en", "tr"), dictionaries.split("tr: {")):
            pairs = re.findall(r'^\s*(\w+): ("(?:[^"\\]|\\.)*"),?$', block, re.M)
            cls.words[lang] = {key: json.loads(value) for key, value in pairs}
            if len(pairs) != len(cls.words[lang]):
                raise AssertionError(f"Duplicate translation in {lang}")

    def test_translations_and_references(self):
        en, tr = self.words["en"], self.words["tr"]
        self.assertEqual(en.keys(), tr.keys())
        for key in en:
            with self.subTest(key=key):
                self.assertTrue(en[key].strip() and tr[key].strip())
                self.assertCountEqual(re.findall(r"{\w+}", en[key]), re.findall(r"{\w+}", tr[key]))

        used = {a["data-i18n"] for _, a in self.tags if "data-i18n" in a}
        for args in re.findall(r'\b(?:text|message)\(([^)]*)\)', self.script):
            used.update(re.findall(r'"(\w+)"', args))
        # Keys selected by the calculator, roster, images, cart and phone.
        used.remove("reason")
        used.update("reason" + name for name in re.findall(r'\["(\w+)", "(?:claude-|gpt-)', self.script))
        used.update(re.findall(r'showPicture\([^\n]+, "(\w+)"\)', self.script))
        for keys in re.findall(r'(?:roles: |const roles = |const key of )(\[[^\]]+\])', self.script):
            used.update(json.loads(keys))
        for keys in re.findall(r'(\["\w+"(?:, "\w+")+\])\.forEach\(\(name,', self.script):
            used.update(json.loads(keys))
        for scene in self.scenes:
            used.add(scene["result"])
            used.update(scene["checks"])
            used.update(scene["phone"])
        # The private case takes its other states from the controls.
        lab = self.script.split("function labScene() {")[1].split("\n  }")[0]
        used.update(re.findall(r'(?:result:|\? |: |phone:\[)"(\w+)"', lab))
        used -= {"private", "Astra", "Opus", "partial", "reason", "codex", "Codex", "Claude"}
        self.assertEqual(set(en), used)

    def test_story_and_cases(self):
        steps, cases = self.scenes[:8], self.scenes[8:]
        self.assertEqual([s["id"] for s in steps],
                         ["start", "limit", "handover", "mistake", "fixed", "review", "ask", "done"])
        self.assertEqual([s["ms"] for s in steps], [2700, 3000, 3500, 3400, 2800, 2800, 0, 0])
        self.assertEqual([s["cart"] for s in steps], ["initial", "partial", "partial", "wrong"] + ["fixed"] * 4)
        self.assertEqual([s["id"] for s in cases], ["private", "full", "kept", "changed", "undo", "failed"])
        self.assertEqual([s["result"] for s in cases],
                         ["waiting", "waiting", "kept", "expired", "restored", "rejected"])
        self.assertEqual(cases[0]["use"], steps[1]["use"])
        self.assertEqual(cases[1]["use"], [95, 95, 95])
        self.assertTrue(all(s["use"][0] == 100 for s in (*steps[1:], cases[0], *cases[2:])))
        self.assertEqual(steps[2]["roles"], ["Astra", "Sol"])
        self.assertEqual(steps[5]["roles"], ["Astra", "Sol", "Neon"])
        for scene in self.scenes:
            with self.subTest(scene=scene["id"]):
                for lang in ("en", "tr"):
                    title, body = scene[lang]
                    self.assertTrue(title.strip() and body.strip())
                self.assertEqual(len(scene["use"]), 3)
                self.assertTrue(all(0 <= n <= 100 for n in scene["use"]))
                self.assertIn(scene["active"], (None, "claude", "codex", "gemini"))
                self.assertIn(scene["roles"], ([], ["Opus", "Sonnet"], ["Astra"], ["Astra", "Sol"],
                                                ["Astra", "Sol", "Neon"]))
                self.assertIn(scene["cart"], ("initial", "partial", "wrong", "fixed", "changed"))
                self.assertTrue(scene["checks"])
                if scene in cases:
                    self.assertEqual(scene["ms"], 0)
                    self.assertTrue(scene["phone"])
        for lang in ("en", "tr"):
            self.assertTrue(all(s.strip() for s in steps[-1]["no" + lang.upper()]))
            fallback = self.html.split("<noscript>")[1].split("</noscript>")[0]
            items = re.findall(r"<li>(.*?)</li>", fallback.split(f'lang="{lang}"')[1].split("</ol>")[0])
            self.assertEqual(len(items), 8)
            for item, step in zip(items, steps):
                for phrase in step[lang]:
                    self.assertIn(phrase, item)
            self.assertIn(self.words[lang]["phoneNote"], items[6])

    def test_feature_groups(self):
        features = self.html.split('id="features">')[1].split("</section>")[0]
        self.assertEqual(re.findall(r"<details\b[^>]*>", features), ["<details>"] * 8)
        for prefix, suffix, count in (("fg", "", 8), ("f", "", 48), ("f", "d", 48)):
            pattern = rf"{prefix}\d+{suffix}"
            expected = [f"{prefix}{n}{suffix}" for n in range(1, count + 1)]
            self.assertCountEqual(re.findall(rf'data-i18n="({pattern})"', features), expected)
            for words in self.words.values():
                self.assertCountEqual([key for key in words if re.fullmatch(pattern, key)], expected)

    def test_offline_page(self):
        self.assertLessEqual(len(self.html.encode("utf-8")), 141_000)
        self.assertIn("default-src 'none'", self.html)
        self.assertIn("connect-src 'none'", self.html)
        self.assertEqual([attrs for tag, attrs in self.tags if tag == "script"], [{}])
        images = {"icon.png", "panel-web.png", "panel-web.tr.png", "phone.png", "phone.tr.png"}
        # The film is the only outside file. It loads when a visitor presses play, never before.
        films = [attrs for tag, attrs in self.tags if tag == "video"]
        self.assertEqual(len(films), 1)
        self.assertEqual(films[0]["preload"], "none")
        self.assertNotIn("autoplay", films[0])
        self.assertEqual(films[0]["poster"], "film.jpg")
        self.assertNotIn("src", films[0])
        # The release sends a general file type, so Safari needs the type here.
        self.assertEqual([attrs for tag, attrs in self.tags if tag == "source"], [{
            "type": "video/mp4", "src": "https://github.com/ahmedkececi/ultimate-orchestration-skills"
                                        "/releases/download/v4.8.1/uos-film.mp4"}])
        tracks = [attrs["src"] for tag, attrs in self.tags if tag == "track"]
        self.assertEqual(tracks, ["film.en.vtt", "film.tr.vtt"])
        for name in ["film.jpg", *tracks]:
            self.assertTrue(PAGE.with_name(name).is_file(), name)
        for name in ("README.md", "README.tr.md"):
            self.assertRegex((ROOT / name).read_text(encoding="utf-8"),
                             r"\n\nhttps://github\.com/user-attachments/assets/[0-9a-f-]{36}\n\n")
        for tag, attrs in self.tags:
            if tag not in ("a", "video", "source", "track"):
                for key in ("href", "src", "poster", "srcset", "data"):
                    if key in attrs:
                        self.assertIn(attrs[key], images)
            self.assertNotIn("ping", attrs)
        self.assertNotRegex(self.html, r"(?i)@import\b|\burl\s*\((?!location\.href)")
        self.assertNotRegex(self.script, r"\b(?:fetch|import|sendBeacon)\s*\(|\b(?:XMLHttpRequest|WebSocket|EventSource)\b")
        for name in images:
            self.assertIn(f'"{name}"', self.html)

    def test_picture_dimensions(self):
        images = {a["src"]: a for tag, a in self.tags if tag == "img"}
        for name in ("panel-web.png", "phone.png"):
            size = tuple(int(images[name][k]) for k in ("width", "height"))
            for suffix in (".png", ".tr.png"):
                path = PAGE.with_name(name.replace(".png", suffix))
                if name == "phone.png" and not path.exists():
                    self.assertEqual(size, (780, 1688))
                    continue
                with path.open("rb") as f:
                    self.assertEqual(struct.unpack(">II", f.read(24)[16:24]), size, path.name)

    def test_resolver_can_start_sonnet_and_then_sol(self):
        start, limit = self.scenes[:2]
        self.assertEqual(start["roles"], ["Opus", "Sonnet"])
        self.assertEqual(start["use"], [82, 25, 30])
        self.assertEqual(limit["use"], [100, 25, 30])
        now = "2026-12-26T12:00:00Z"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            state = folder / resolve_lanes.WORKSPACE_STATE
            state.parent.mkdir()
            for scene, expected, projected in ((start, "claude-sonnet-5-6", 87.46), (limit, "gpt-6.2-sol", 32)):
                providers = {
                    pool: dict(five_hour_pct=used, weekly_pct=week, observed_at=now)
                    for pool, used, week in zip(("claude", "codex", "gemini"), scene["use"], (58, 35, 40))
                }
                state.write_text(json.dumps(providers), encoding="utf-8")
                report = resolve_lanes.resolve_from_paths(
                    workspace=folder, profile_path=ROOT / "skills/uos-astra/project-profile.example.md",
                    role="coding", unit_size="m", now=resolve_lanes.parse_iso_utc(now),
                )
                decision = report["decision"]
                choice = decision["selected"] if decision["can_start"] else decision["next_startable"]
                self.assertEqual((choice["model"], choice["effort"]), (expected, "high"))
                lane = next(r for r in report["ranked"] if r["model"] == expected and r["effort"] == "high")
                self.assertEqual(lane["projected_five_hour_pct"], projected)
                self.assertLess(projected, resolve_lanes.FIVE_HOUR_MOVE_PCT)

    @unittest.skipUnless(NODE, "Node.js is needed to run the page calculator")
    def test_page_calculator(self):
        # Run the inline script up to DOM initialization, using its real story data.
        runner = r"""
const vm = require("node:vm");
const script = require("node:fs").readFileSync(0, "utf8");
const check = `
  const ready = (scene, restricted) => choices(scene.use[0], "m", restricted)
    .filter(r => r.ready && r.allowed).map(r => [r.name, r.used, r.total]);
  report([ready(SCENES[0], false), ready(SCENES[1], false), ready(SCENES[8], true)]);
  return;
`;
vm.runInNewContext(script.replace("const state =", check + "const state ="),
  {report: result => console.log(JSON.stringify(result))});
"""
        proc = subprocess.run([NODE, "-e", runner], input=self.script, timeout=20,
                              encoding="utf-8", capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sol = ["Sol", 25, 32]
        self.assertEqual(json.loads(proc.stdout), [[["Sonnet", 82, 87.46], sol], [sol], []])

    @unittest.skipUnless(NODE, "Node.js is needed to run the page calculator")
    def test_private_case_follows_its_controls(self):
        runner = r"""
const vm = require("node:vm");
const script = require("node:fs").readFileSync(0, "utf8");
const start = script.indexOf("  function labScene() {");
const labScene = script.slice(start, script.indexOf("\n  }", start) + 4);
const check = `
{
  let left, locked;
  const byId = id => ({usage: {value: left}, size: {value: "m"}, private: {checked: locked}})[id];
  const cases = SCENES.slice(8), state = {lang: "en"}, text = key => key;
  ${labScene}
  report([[58, true], [18, true], [18, false], [0, false], [0, true]].map(pair => {
    [left, locked] = pair;
    const s = labScene();
    return [s.use[0], s.active, s.roles, s.result, s.checks[0], s.en[1]];
  }));
  return;
}
`;
vm.runInNewContext(script.replace("const state =", check + "const state ="),
  {report: result => console.log(JSON.stringify(result))});
"""
        proc = subprocess.run([NODE, "-e", runner], input=self.script, timeout=20,
                              encoding="utf-8", capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [
            [42, "claude", ["Opus", "Opus"], "working", "onlyClaude", "privateReason"],
            [82, "claude", ["Opus", "Sonnet"], "working", "onlyClaude", "privateReason"],
            [82, "claude", ["Opus", "Sonnet"], "working", "shared", "reasonSonnet"],
            [100, "codex", ["Astra", "Sol"], "working", "shared", "reasonSol"],
            [100, None, [], "waiting", "onlyClaude", self.scenes[8]["en"][1]],
        ])

    def test_moving_the_mouse_does_not_stop_the_simulation(self):
        self.assertIn('["pointerdown", "keydown", "focusin", "click"]', self.script)
        self.assertNotIn("pointermove", self.script)


if __name__ == "__main__":
    unittest.main()
