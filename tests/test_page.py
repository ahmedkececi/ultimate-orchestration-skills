"""Offline checks for the bilingual Quebee page, including its actual simulation."""

from html import unescape
from html.parser import HTMLParser
from itertools import product
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import unittest

import _test_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "index.html"
NODE = shutil.which("node")
LANGS = ("en", "tr")
READMES = {lang: (ROOT / name).read_text(encoding="utf-8")
           for lang, name in zip(LANGS, ("README.md", "README.tr.md"))}
ACCOUNTS = ("claude", "codex", "gemini", "api")
CASES = ("enough", "private", "relay", "full", "undo")
# View name, filename stem, layout size and pixel density of the delivered screenshots.
PICTURES = {
    "general": ("panel-general", 1500, 900, 1.3),
    "managers": ("panel-managers", 1500, 930, 1.3),
    "chat": ("panel-chat", 1500, 1060, 1.3),
    "phone": ("phone-chat", 390, 844, 2),
}


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def webp_size(path):
    with path.open("rb") as f:
        header = f.read(30)
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        kind = header[12:16]
        if kind == b"VP8 " and header[23:26] == b"\x9d\x01\x2a":
            return tuple(n & 0x3fff for n in struct.unpack("<HH", header[26:30]))
        if kind == b"VP8X":
            return tuple(int.from_bytes(header[i:i+3], "little") + 1 for i in (24, 27))
        if kind == b"VP8L" and header[20] == 47:
            packed = int.from_bytes(header[21:25], "little")
            return (packed & 0x3fff) + 1, ((packed >> 14) & 0x3fff) + 1
    raise AssertionError(f"Bad WebP image: {path.name}")


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = PAGE.read_text(encoding="utf-8")
        cls.tags = Markup(cls.html).tags
        cls.script = cls.html.split("<script>", 1)[1].split("</script>", 1)[0]
        dictionaries = cls.script.split("const words = {", 1)[1].split("const state =", 1)[0]
        cls.words = {}
        for lang, block in zip(LANGS, dictionaries.split("tr: {")):
            pairs = re.findall(r'^\s*(\w+): ("(?:[^"\\]|\\.)*"),?$', block, re.M)
            cls.words[lang] = {key: json.loads(value) for key, value in pairs}
            if len(pairs) != len(cls.words[lang]):
                raise AssertionError(f"Duplicate translation in {lang}")

    def run_script(self, check, prelude=""):
        # Execute the real inline script in its closure. Pure story checks need no DOM.
        script = self.script.rsplit("})();", 1)[0] if prelude else self.script.split("  const byId =", 1)[0]
        if not prelude:
            prelude = 'const location = {search:""}, matchMedia = () => ({matches:false});'
        program = prelude + "\n" + script + "\n" + check + "\n})();"
        proc = subprocess.run([NODE, "-"], input=program, timeout=20, encoding="utf-8", capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_translations_and_references(self):
        en, tr = self.words["en"], self.words["tr"]
        self.assertEqual(en.keys(), tr.keys())
        for key in en:
            with self.subTest(key=key):
                self.assertTrue(en[key].strip() and tr[key].strip())
                self.assertCountEqual(re.findall(r"{\w+}", en[key]), re.findall(r"{\w+}", tr[key]))
        used = {a["data-i18n"] for _, a in self.tags if "data-i18n" in a}
        body = self.script.split("const state =", 1)[1]
        used.update(re.findall(r'\b(?:text|say)\("(\w+)"', body))
        used.update(set(re.findall(r'"(\w+)"', body)) & en.keys())
        used.update(view + suffix for view in PICTURES for suffix in ("Alt", "Caption"))
        self.assertEqual(set(en), used)
        # Static fallback strings must not drift away from the rendered page.
        defaults = re.findall(r'data-i18n="(\w+)"[^>]*>([^<]*)<', self.html)
        self.assertEqual({key for key, _ in defaults}, {a["data-i18n"] for _, a in self.tags if "data-i18n" in a})
        for key, value in defaults:
            self.assertEqual(unescape(value), en[key], key)

    def test_structure_and_copy(self):
        order = ["top", "intro", "sim", "cases", "gains", "panelShot", "film", "install", "method"]
        positions = [self.html.index(f'id="{key}"') for key in order]
        self.assertEqual(positions, sorted(positions))
        ids = [a["id"] for _, a in self.tags if "id" in a]
        self.assertEqual(len(ids), len(set(ids)))
        for ref in re.findall(r'byId\("([^"]+)"\)', self.script):
            self.assertIn(ref, ids)
        for tag, attrs in self.tags:
            for key in ("href", "aria-labelledby", "aria-controls"):
                value = attrs.get(key, "")
                if value and (key != "href" or value.startswith("#")):
                    self.assertIn(value.lstrip("#"), ids)
        self.assertEqual([a["data-case"] for _, a in self.tags if "data-case" in a], list(CASES))
        self.assertEqual([a["data-client"] for _, a in self.tags if "data-client" in a],
                         ["claude", "codex", "antigravity"])
        for field, default in (("manager", "codex"), ("writer", "claude")):
            select = self.html.split(f'<select id="{field}">')[1].split("</select>")[0]
            options = [a for t, a in Markup(select).tags if t == "option"]
            self.assertEqual([a["value"] for a in options], list(ACCOUNTS))
            self.assertEqual([a["value"] for a in options if "selected" in a], [default])
            self.assertIn("Antigravity (Gemini)", select)
        self.assertIn('<strong data-i18n="lead">', self.html)
        metadata = {a.get("name", a.get("property")): a.get("content") for t, a in self.tags if t == "meta"}
        for key in ("description", "og:description"):
            self.assertIn("one team", metadata[key])
            self.assertIn("parallel", metadata[key])
            self.assertNotRegex(metadata[key], r"Claude|Codex|Gemini|Antigravity")
        self.assertEqual([a["data-for"] for _, a in self.tags if "data-for" in a], ["command", "prompt"])
        self.assertTrue(all("open" not in a for tag, a in self.tags if tag == "details"))
        for lang, title in zip(LANGS, ("Your quota runs out. Your work goes on.", "Kotan biter, işin sürer.")):
            words = self.words[lang]
            self.assertEqual(words["headline"], title)
            self.assertIn(f'\n**{words["lead"]}** {words["leadWork"]}\n', READMES[lang])
            supported = next(line for line in READMES[lang].splitlines() if "** · Claude Code ·" in line)
            self.assertEqual(words["connections"], supported.split("** · ")[1].split(". [")[0])
            for value in ("/hooks", "--no-hooks", "Codex", "automatically" if lang == "en" else "otomatik",
                          "once" if lang == "en" else "bir kez"):
                self.assertIn(value, words["hooks"])
            for key in ("wrong", "right", "missed", "match", "expects"):
                self.assertIn("$" if lang == "en" else "₺", words[key])
                self.assertNotIn("₺" if lang == "en" else "$", words[key])
        self.assertIn("test_checkout_total", self.html)
        self.assertLess(self.html.index("sum(items[1:])"), self.html.index("sum(items)"))
        self.assertNotRegex(self.html, r"(?i)not (?:yet )?(?:tried|tested)|tried (?:here|on)|henüz denenmedi|denenmedi|"
                                       r"leaves? hooks off|hooks stay off|kancaları kapalı|BUNDLED_CANDIDATES|"
                                       r'id="(?:lab|profile|usage)"|\b(?:orchestrator|lane|pool)\b')

    def test_gains_follow_readme_rows(self):
        section = self.html.split('id="gains">')[1].split("</section>")[0]
        cards = re.findall(r'<article class="gain card">(.*?)</article>', section, re.S)
        self.assertEqual(len(cards), 6)
        for lang, readme in READMES.items():
            table = re.search(r"^\| (?:Without Quebee|Quebee olmadan) .+?\n\| --- .*?\n(.+?)\n\n",
                              readme, re.M | re.S).group(1)
            table = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", table.replace("**", ""))
            # The README adds the details of the estimate in brackets.
            table = re.sub(r" \([^)]*\)", "", table)
            rows = [tuple(line.strip("| ").split(" | ")) for line in table.splitlines()]
            shown = []
            for card in cards:
                copy, sample = card.split('<div class="sample">')
                self.assertRegex(sample, r'class="(?:track|mini|row mini)')
                keys = re.findall(r'data-i18n="(\w+)"', copy)
                shown.append(tuple(self.words[lang][k] for k in keys))
            self.assertEqual(len(set(shown)), len(cards))
            self.assertEqual(shown, [row for row in rows if row in shown])
        self.assertNotIn('<p', section.split('</article>')[-1])

    def test_film_cues(self):
        for lang, lines in zip(LANGS, (("Add all your AIs,", "even your own.", "One team."),
                                     ("Bütün yapay zekâlarını ekle,", "kendi modelini bile.", "Tek ekip."))):
            vtt = PAGE.with_name(f"film.{lang}.vtt").read_text(encoding="utf-8")
            cues = vtt.strip().split("\n\n")
            self.assertEqual(cues.pop(0), "WEBVTT")
            self.assertEqual([cue.split("\n")[1] for cue in cues[-5:-2]], list(lines))
            self.assertTrue(cues[-5].startswith("00:00:30.750"))
            previous = "00:00:00.000"
            for cue in cues:
                timing, caption = cue.split("\n", 1)
                start, end = timing.split(" --> ")
                self.assertTrue(caption.strip())
                self.assertLessEqual(previous, start)
                self.assertLess(start, end)
                previous = end

    def test_offline_page(self):
        self.assertLessEqual(len(self.html.encode("utf-8")), 141_000)
        policies = [attrs["content"] for tag, attrs in self.tags
                    if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"]
        self.assertEqual(len(policies), 1)
        self.assertEqual({part.strip() for part in policies[0].split(";")}, {
            "default-src 'none'", "connect-src 'none'", "base-uri 'none'", "form-action 'none'",
            "img-src 'self'", "script-src 'unsafe-inline'", "style-src 'unsafe-inline'",
            "media-src 'self' https://github.com https://release-assets.githubusercontent.com",
        })
        self.assertEqual([attrs for tag, attrs in self.tags if tag == "script"], [{}])
        films = [attrs for tag, attrs in self.tags if tag == "video"]
        self.assertEqual(len(films), 1)
        self.assertEqual(films[0]["preload"], "none")
        self.assertIn("controls", films[0])
        self.assertNotIn("autoplay", films[0])
        self.assertEqual(films[0]["poster"], "film.jpg")
        self.assertNotIn("src", films[0])
        self.assertNotIn(".play()", self.script)
        self.assertEqual([attrs for tag, attrs in self.tags if tag == "source"], [{
            "type": "video/mp4", "src": "https://github.com/ahmedkececi/ultimate-orchestration-skills"
                                        "/releases/download/v4.10.1/uos-film.mp4"}])
        tracks = [a for tag, a in self.tags if tag == "track"]
        self.assertEqual([(a["src"], a["kind"], a["srclang"]) for a in tracks],
                         [(f"film.{lang}.vtt", "subtitles", lang) for lang in LANGS])
        for name in ["film.jpg", "logo.svg", *(a["src"] for a in tracks)]:
            self.assertTrue(PAGE.with_name(name).is_file(), name)
        for name in ("README.md", "README.tr.md"):
            self.assertRegex((ROOT / name).read_text(encoding="utf-8"),
                             r"\n\nhttps://github\.com/user-attachments/assets/[0-9a-f-]{36}\n\n")
        for tag, attrs in self.tags:
            if tag not in ("a", "video", "source", "track"):
                for key in ("href", "src", "poster", "srcset", "data"):
                    if key in attrs:
                        if tag == "use":
                            self.assertRegex(attrs[key], r"^#\w+-mark$")
                        else:
                            self.assertIn(attrs[key], {"logo.svg", "panel-general-dark.en.webp"})
            self.assertNotIn("ping", attrs)
        self.assertNotRegex(self.html, r"(?i)@import\b|\burl\s*\((?!location\.href)")
        self.assertNotRegex(self.script, r"\b(?:fetch|import|sendBeacon)\s*\(|\b(?:XMLHttpRequest|WebSocket|EventSource)\b")

    def test_picture_dimensions(self):
        images = {a["id"]: a for tag, a in self.tags if tag == "img" and "id" in a}
        first = images["panelImage"]
        self.assertEqual(first["loading"], "eager")
        self.assertEqual(first["src"], "panel-general-dark.en.webp")
        self.assertEqual((int(first["width"]), int(first["height"])), PICTURES["general"][1:3])
        self.assertEqual([a["data-view"] for _, a in self.tags if "data-view" in a], list(PICTURES))
        for (stem, w, h, scale), theme, lang in product(PICTURES.values(), ("dark", "light"), LANGS):
            file = PAGE.with_name(f"{stem}-{theme}.{lang}.webp")
            with self.subTest(file=file.name):
                self.assertTrue(file.is_file(), file)
                self.assertEqual(webp_size(file), (round(w * scale), round(h * scale)))

    def test_moving_the_mouse_does_not_stop_the_simulation(self):
        self.assertIn('["pointerdown", "keydown", "focusin", "click"]', self.script)
        self.assertNotIn("pointermove", self.script)
        self.assertIn("prefers-reduced-motion: reduce", self.script)
        self.assertIn('role="status" aria-atomic="true"', self.html)
        for key in ("ArrowLeft", "ArrowRight"):
            self.assertIn(key, self.script)

    @unittest.skipUnless(NODE, "Node.js is needed to run the page")
    def test_story_and_cases(self):
        frames = self.run_script(r"""
console.log(JSON.stringify(["en", "tr"].map(lang => story({...state,lang}))));
""")
        for lang, steps in zip(LANGS, frames):
            self.assertEqual([s["n"] for s in steps], list(range(1, 9)))
            self.assertEqual([s["ms"] for s in steps], [2500, 2700, 2900, 2800, 4000, 2500, 2600, 0])
            self.assertEqual(sum(s["ms"] for s in steps), 20000)
            self.assertEqual([s["question"] for s in steps], [False] * 7 + [True])
            self.assertEqual([s["result"] for s in steps], ["before"] * 4 + ["wrong"] + ["right"] * 3)
            self.assertEqual([s["active"] for s in steps],
                             ["claude", "claude", None, "api", "api", "api", None, None])
            self.assertEqual([s["current"] for s in steps], ["Codex"] * 8)
            self.assertEqual([s["reviewer"] for s in steps], ["gemini"] * 8)
            self.assertEqual([[c["left"] for c in s["cards"]] for s in steps], [
                [18, 75, 70, 360], [18, 74, 70, 360], [0, 74, 70, 360], [0, 73, 70, 352],
                [0, 73, 70, 352], [0, 73, 70, 349], [0, 72, 67, 349], [0, 72, 67, 349],
            ])
            self.assertEqual([c["role"] for c in steps[0]["cards"]], ["writes", "manages", "idle", "backup"])
            self.assertEqual([s["cards"][2]["role"] for s in steps],
                             ["idle"] * 6 + ["reviews", "reviewed"])
            self.assertEqual([j["name"] for j in steps[0]["jobs"]],
                             ["Codex · second account" if lang == "en" else "Codex · ikinci hesap",
                              "Kimi API", "Qwen API"])
            self.assertEqual([j["task"] for j in steps[0]["jobs"]],
                             ["search", "translations", "writes tests for the address form"] if lang == "en" else
                             ["arama", "çeviriler", "adres formunun testlerini yazar"])
            self.assertEqual(steps[-1]["body"], self.words[lang]["summary"])
            self.assertEqual([c["weekly"] for c in steps[-1]["cards"]], [65, 80, 73, None])
            self.assertEqual(steps[4]["amount"], "$50" if lang == "en" else "50 ₺")
            self.assertEqual(steps[5]["amount"], "$60" if lang == "en" else "60 ₺")
            fallback = self.html.split(f'<ol id="{lang}-story">')[1].split("</ol>")[0]
            items = re.findall(r"<li>(.*?)</li>", fallback)
            self.assertEqual(len(items), 8)
            for item, step in zip(items, steps):
                for phrase in (step["title"], step["body"]):
                    self.assertIn(phrase, unescape(item))
            self.assertIn(self.words[lang]["mode"], items[-1])
            self.assertIn("sample/shop · main", items[-1])

    @unittest.skipUnless(NODE, "Node.js is needed to run the page")
    def test_every_cast_and_scenario(self):
        # Validate all intermediate frames, not just the default cast or the final result.
        report = self.run_script(r"""
const assert = require("node:assert/strict");
let count = 0, steps = 0;
const filled = value => {
  assert.equal(typeof value, "string");
  assert(value.trim());
  assert.doesNotMatch(value, /undefined|null|NaN|[{}]/);
};
for (const manager of accounts) for (const writer of accounts) {
  if (manager === writer) continue;
  const {reviewer,backup} = cast(manager,writer);
  assert.equal(new Set([manager,writer,backup,reviewer]).size,4);
  assert(accounts.includes(reviewer) && reviewer !== "api");
  for (const scenario of ["","enough","private","relay","full","undo"]) for (const lang of ["en","tr"]) {
    const input = {manager,writer,scenario,lang};
    const rows = story(input);
    const waiting = ["private","full"].includes(scenario), enough = scenario === "enough";
    assert.equal(rows.length, waiting ? 3 : 8);
    assert.deepEqual(rows.map(row => row.n),waiting ? [1,2,3] : [1,2,3,4,5,6,7,8]);
    const authors = new Set(rows.map(s => s.active).filter(Boolean));
    assert(!authors.has(reviewer));
    assert.deepEqual(authors, new Set(enough || waiting ? [writer] : [writer,backup]));
    const account = (row,id) => row.cards.find(c => c.id === id);
    for (const row of rows) {
      steps++;
      assert.equal(row.manager,manager);
      assert.equal(row.reviewer,reviewer);
      assert.equal(row.cards.length,4);
      assert.equal(row.jobs.length,3);
      assert.equal(new Set([...row.cards,...row.jobs].map(item=>item.name)).size,7);
      assert.deepEqual(row.jobs.map(j=>j.task),["search","translations","address"].map(k=>words[lang][k]));
      assert.deepEqual(row.jobs.map(j=>j.name),rows[0].jobs.map(j=>j.name));
      for (const [i,job] of row.jobs.entries()) {
        filled(job.name);
        filled(job.task);
        assert(job.progress > 0 && job.progress <= 100);
        if (row.n > 1) {
          const prior = rows[row.n-2].jobs[i].progress;
          assert(prior === 100 ? job.progress === 100 : job.progress > prior);
        }
        assert.equal(job.status === words[lang].complete,job.progress === 100);
        if (job.name === words[lang].second) assert.notEqual(row.current,"Codex 2");
        assert(![row.current,names[row.active],names[writer]].includes(job.name));
      }
      assert.deepEqual(row.cards.map(c => c.id),accounts);
      assert.equal(row.ms === 0, row.n === rows.length);
      for (const key of ["title","body","chat","assignment","amount","check","pay","proof","progress"])
        filled(row[key]);
      assert(row.chat.includes(row.current));
      assert.equal(row.current,names[manager] + (scenario === "relay" && row.n >= 4 ? " 2" : ""));
      const writing = row.cards.filter(c => c.role === "writes").map(c => c.id);
      assert.deepEqual(writing,row.active ? [row.active] : []);
      for (const c of row.cards) {
        filled(c.name);
        filled(words[lang][c.role]);
        assert(Number.isFinite(c.left) && c.left >= 0 && c.left <= (c.id === "api" ? 2000 : 100));
        if (c.id === "api") {
          assert.equal(c.weekly,null);
          assert(!["reviews","reviewed"].includes(c.role));
        }
        else assert(Number.isFinite(c.weekly) && c.weekly >= 0 && c.weekly <= 100);
        if (["reviews","reviewed"].includes(c.role)) {
          assert.equal(c.id,reviewer);
          assert(!authors.has(c.id));
        }
      }
    }
    const end = rows[rows.length-1];
    if (!waiting) {
      assert.equal(account(rows[6],reviewer).role,"reviews");
      assert.equal(account(end,reviewer).role,"reviewed");
      const finishes = end.jobs.map((job,i)=>rows.find(s=>s.jobs[i].progress === 100).n);
      assert.equal(new Set(finishes).size,3);
      assert(finishes.every(n=>n > 1 && n <= 8));
      if (reviewer === "gemini") assert(finishes[2] < 7);
    }
    assert.equal(end.question,!waiting && scenario !== "undo");
    if (enough) {
      assert.equal(account(end,writer).left,writer === "api" ? 349 : 50);
      assert.equal(account(end,backup).left,account(rows[0],backup).left);
    }
    if (scenario === "private") {
      assert.equal(end.body,words[lang].privateReason.replace("{first}",names[writer]));
      assert.equal(account(end,backup).role,"noAccess");
      assert.equal(account(end,reviewer).role,"noAccess");
    }
    if (scenario === "full") {
      assert(end.cards.every(c => c.left === 0));
      assert(end.jobs.every(j => j.status === words[lang].waiting));
      assert.equal(end.body,words[lang].fullReason);
    }
    if (scenario === "undo") {
      assert.equal(end.result,"restored");
      assert.equal(end.amount,words[lang].missing);
    }
    if (scenario === "relay") {
      assert.equal(account(rows[2],manager).left,0);
      assert.equal(account(rows[2],manager).role,"empty");
      assert(account(rows[3],manager).left > 0);
      assert.equal(account(rows[3],manager).role,"manages");
      assert.equal(account(rows[3],manager).name,rows[3].current);
      assert(rows[3].body.includes(names[manager]));
      assert(rows[3].title.includes(end.current));
      assert(rows[3].body.includes(names[backup]));
    }
    if (scenario === "") {
      if (manager === "api") assert.deepEqual(rows.map(s => account(s,manager).left),
                                              [360,348,348,336,336,336,324,324]);
      if (writer === "api") {
        assert(account(rows[2],writer).left > 0);
        assert.equal(account(rows[2],writer).role,"blocked");
        assert.equal(account(end,backup).left,67);
      }
    }
    if (end.question) for (const answer of ["allow","deny"]) {
      const result = story({...input,answer})[7];
      assert(!result.question);
      assert.equal(result.title,words[lang][answer === "allow" ? "allowed" : "denied"]);
      filled(result.body);
      assert.deepEqual(result.cards,end.cards);
    }
    count++;
  }
}
console.log(JSON.stringify({count,steps}));
""")
        self.assertEqual(report, {"count": 144, "steps": 912})

    @unittest.skipUnless(NODE, "Node.js is needed to run the page")
    def test_picture_switch(self):
        views = self.run_script(r"""
const views = [];
for (const view of Object.keys(pictures)) for (const lang of ["en","tr"]) for (const dark of [false,true])
  views.push([view,lang,dark,picture(view,dark,lang)]);
console.log(JSON.stringify(views));
""")
        self.assertEqual(len(views), 16)
        for view, lang, dark, picture in views:
            stem, width, height, _ = PICTURES[view]
            self.assertEqual(picture["src"], f"{stem}-{'dark' if dark else 'light'}.{lang}.webp")
            self.assertEqual((picture["width"], picture["height"]), (width, height))
            for key in ("alt", "caption"):
                self.assertEqual(picture[key], self.words[lang][view + key.capitalize()])

    @unittest.skipUnless(NODE, "Node.js is needed to run the page")
    def test_player_and_page_controls(self):
        # Give the whole page its actual IDs, data attributes, buttons and option values.
        # Stub only the DOM operations and clock. No browser, dependencies or network.
        plugin = re.search(r'<code id="command"[^>]*>([^<]+)', self.html).group(1)
        prelude = "const tags = " + json.dumps(self.tags) + ";\n"
        prelude += "const initialCommand = " + json.dumps(plugin) + ";\n" + r"""
const assert = require("node:assert/strict");
const location = {search:"", hash:"", protocol:"file:"};
const timers = new Map();
let tick = 0;
const setTimeout = (fn, ms) => { timers.set(++tick,{fn,ms}); return tick; };
const clearTimeout = id => timers.delete(id);
const matchMedia = query => ({matches: query.includes("reduced-motion") && reduced, addEventListener() {}});
class Element {
  constructor(tag, attrs = {}) {
    this.tagName = tag.toUpperCase();
    this.attrs = attrs;
    this.value = attrs.value;
    this.hidden = "hidden" in attrs;
    this.dataset = {};
    for (const [key,value] of Object.entries(attrs))
      if (key.startsWith("data-")) this.dataset[key.slice(5)] = value;
    this.style = {};
    this.classList = {toggle() {}};
    this.children = [];
    this.options = [];
    this.listeners = {};
    this.textTracks = [];
  }
  append(...els) { this.children.push(...els); }
  addEventListener(key,fn) { (this.listeners[key] ||= []).push(fn); }
  dispatch(key, e) { this.listeners[key].forEach(fn => fn(e)); }
  getAttribute(key) { return this.attrs[key]; }
  setAttribute(key,v) { this.attrs[key] = String(v); }
  toggleAttribute(key,v) { this.attrs[key] = v; }
  contains(el) { return el === this; }
  getBoundingClientRect() { return {left:0, top:0}; }
  focus() {}
}
const elements = tags.map(([tag,attrs]) => new Element(tag,attrs));
let picker;
for (const el of elements) {
  if (el.tagName === "SELECT") picker = el;
  if (el.tagName === "OPTION") picker.options.push(el);
}
const document = {
  documentElement: new Element("html"),
  createElement: tag => new Element(tag),
  getElementById: id => elements.find(el => el.attrs.id === id),
  querySelectorAll: selector => elements.filter(el => selector.startsWith("[") ?
    selector.slice(1,-1) in el.attrs : (el.attrs.class || "").split(" ").includes(selector.slice(1))),
  addEventListener() {}
};
document.getElementById("command").textContent = initialCommand;
"""
        for reduced in (False, True):
            with self.subTest(reduced=reduced):
                result = self.run_script(r"""
const button = (key,value) => all("[data-" + key + "]").find(b => b.dataset[key] === value);
const click = el => {
  assert(!el.disabled && !el.hidden);
  const event = {target:el};
  for (const name of ["pointerdown","focusin","click"]) sim.dispatch(name,event);
  el.onclick();
};
const verify = () => {
  const s = frames[state.step];
  for (const [id,key] of Object.entries({story:"title", reply:"body", "chat-name":"chat",
        assignment:"assignment", check:"check", total:"amount", pay:"pay"}))
    assert.equal(byId(id).textContent,s[key]);
  assert.equal(byId("request").hidden,!s.question);
  if (s.question) assert.equal(byId("summary").textContent,s.body);
  assert.equal(byId("jobs").children.length,3);
  for (const [i,job] of s.jobs.entries()) {
    const [name,task,status] = byId("jobs").children[i].children;
    assert.equal(name.textContent,job.name);
    assert.equal(task.textContent,job.task);
    assert.equal(status.children[0].textContent,job.status || percent(job.progress));
    assert.equal(status.children[1].children[0].style.width,job.progress + "%");
  }
  for (const c of s.cards) {
    const tile = tiles[c.id];
    assert.equal(tile.name.textContent,c.name);
    assert.equal(tile.role.textContent,words[state.lang][c.role]);
    const width = parseFloat(tile.short.el.children[1].children[0].style.width);
    assert(width >= 0 && width <= 100);
  }
  assert.equal(dots[state.step].getAttribute("aria-current"),"step");
  assert.doesNotMatch(byId("announce").textContent,/undefined|null|NaN|[{}]/);
};
verify();
assert.equal(timers.size,reduced ? 0 : 1);
if (reduced) click(play);
click(play);
assert.equal(timers.size,0);
assert(byId("connections").hidden);
click(byId("add"));
assert(!byId("connections").hidden);
assert.equal(byId("connections").textContent,words.en.connections);
assert.equal(byId("add").getAttribute("aria-expanded"),"true");
click(byId("add"));
assert(byId("connections").hidden);
assert.equal(byId("add").getAttribute("aria-expanded"),"false");
click(play);
sim.dispatch("pointerdown",{target:byId("accounts")});
assert.equal(timers.size,0);
click(play);
let elapsed = 0;
for (let n=1;n<=7;n++) {
  assert.equal(timers.size,1);
  const [[id,{fn,ms}]] = timers;
  timers.delete(id);
  fn();
  elapsed += ms;
  assert.equal(state.step,n);
  verify();
}
assert.equal(timers.size,0);
assert(!byId("request").hidden);
button("lang","tr").onclick();
byId("theme").onclick();
verify();
assert.equal(state.step,7);
assert.equal(timers.size,0);
assert.equal(byId("story").textContent,"GitHub’a yükleyeyim mi?");
assert(byId("features").href.endsWith("docs/features.tr.md"));
click(byId("deny"));
assert.equal(state.answer,"deny");
click(byId("back"));
assert(!byId("request").hidden);
click(byId("allow"));
assert.equal(state.answer,"allow");
click(byId("replay"));
assert.equal(timers.size,reduced ? 0 : 1);
assert.equal(state.step,0);
click(byId("next"));
assert.equal(timers.size,0);
assert.equal(state.step,1);
sim.dispatch("keydown",{key:"ArrowLeft",target:byId("next"),preventDefault() {}});
assert.equal(state.step,0);
click(dots[4]);
assert.equal(byId("total").textContent,"50 ₺");
byId("step-select").value = "5";
byId("step-select").onchange();
assert.equal(byId("total").textContent,"60 ₺");
click(byId("swap"));
assert.equal(state.manager,"claude");
assert.equal(state.writer,"codex");
assert.equal(state.step,0);
for (const id of ["manager","writer"])
  assert.deepEqual(byId(id).options.filter(o=>o.disabled).map(o=>o.value),[id === "manager" ? "codex" : "claude"]);
byId("manager").onchange({target:{value:"api"}});
verify();
byId("writer").onchange({target:{value:"gemini"}});
verify();
assert.equal(state.manager,"api");
assert.equal(state.writer,"gemini");
for (const b of all("[data-case]")) {
  click(b);
  assert.equal(state.scenario,b.dataset.case);
  assert.equal(timers.size,0);
  verify();
  click(b);
  assert.equal(state.scenario,"");
}
for (const b of all("[data-view]")) {
  b.onclick();
  assert.equal(byId("fullImage").href,picture(b.dataset.view,state.dark,state.lang).src);
}
const install = [];
for (const lang of ["en","tr"]) {
  button("lang",lang).onclick();
  for (const b of all("[data-client]")) {
    b.onclick();
    install.push([lang,byId("command").textContent,byId("prompt").textContent]);
  }
}
console.log(JSON.stringify({elapsed,install}));
""", prelude="const reduced = " + json.dumps(reduced) + ";\n" + prelude)
                self.assertEqual(result["elapsed"], 20000)
                self.assertEqual(len({tuple(row) for row in result["install"]}), 6)
                for lang, command, prompt in result["install"]:
                    self.assertIn(f"\n{command}\n", READMES[lang])
                    self.assertIn(f"`{prompt}`", READMES[lang])


if __name__ == "__main__":
    unittest.main()
