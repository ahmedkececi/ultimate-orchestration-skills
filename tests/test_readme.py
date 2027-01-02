"""Offline checks for the English and Turkish project introductions."""

from html.parser import HTMLParser
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import unquote, urlsplit

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skills import REPO_ROOT, extract_markdown_heading_anchors, strip_fenced_code_blocks
from api_accounts import PROVIDERS


SITE = "https://ahmedkececi.github.io/quebee/"
READMES = {"en": "README.md", "tr": "README.tr.md"}
FEATURES = {"en": "docs/features.md", "tr": "docs/features.tr.md"}


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids = set()
        self.links = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        for key in ("href", "src"):
            if key in attrs:
                self.links.append(attrs[key])
        if "srcset" in attrs:
            for candidate in attrs["srcset"].split(","):
                self.links.append(candidate.split()[0])


def links(text):
    # Match both the inner image and the outer link in a linked screenshot.
    return re.findall(r"\]\(([^)\n]+)\)", text) + Page(text).links


def destination(link):
    # Localized guides have different heading slugs. Check each fragment separately.
    if link.startswith(SITE):
        return link.replace("?lang=tr&", "?").replace("?lang=tr#", "#").removesuffix("?lang=tr")
    return (link.partition("#")[0].replace("README.tr.md", "README.md")
            .replace("features.tr.md", "features.md").replace(".tr.webp", ".en.webp"))


class ReadmeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readmes = {
            lang: (REPO_ROOT / name).read_text(encoding="utf-8")
            for lang, name in READMES.items()
        }
        cls.features = {
            lang: (REPO_ROOT / name).read_text(encoding="utf-8")
            for lang, name in FEATURES.items()
        }

    def test_feature_guides(self):
        def guides(lang):
            text = self.features[lang]
            groups = re.findall(r"<details>\s*<summary>(.*?)</summary>(.*?)</details>", text, re.S)
            self.assertEqual(len(groups), 8, FEATURES[lang])
            ordered = []
            for title, body in groups:
                entries = re.findall(r"^- \[.*?\]\(([^)]+)\)", body, re.M)
                self.assertTrue(entries, title)
                self.assertRegex(title, rf"\({len(entries)}\) · \S.+")
                ordered.append([destination(link) for link in entries])
            flat = [guide for group in ordered for guide in group]
            self.assertEqual(len(flat), 48, FEATURES[lang])
            self.assertEqual(flat.count("../skills/qb-awake/SKILL.md"), 1)
            return ordered

        self.assertEqual(guides("en"), guides("tr"))

    def test_no_trial_history(self):
        caveat = re.compile(
            r"\b(?:not yet|tried|tested on|untested|what (?:was|is) measured|henüz|denendi|denenmedi|"
            r"test edildi|test edilmedi|neler ölçülüyor)\b|#(?:what-is-measured|neler-ölçülüyor)", re.I)
        for files, texts in ((READMES, self.readmes), (FEATURES, self.features)):
            for lang, text in texts.items():
                with self.subTest(file=files[lang]):
                    self.assertNotRegex(text, caveat)

    def test_api_providers(self):
        for lang, text in self.readmes.items():
            with self.subTest(lang=lang):
                label = "Works with" if lang == "en" else "Birlikte çalışır"
                line = next((line for line in text.splitlines() if line.startswith(f"**{label}**")), "")
                clients = line.split(" · ")[1:]
                self.assertEqual(clients[:3], ["Claude Code", "Codex", "Antigravity (Gemini)"])
                # The last two entries are compatible addresses and local models.
                self.assertCountEqual(clients[3:-2], list(PROVIDERS))

    def test_matching_destinations(self):
        for texts in (self.readmes, self.features):
            self.assertEqual(
                [destination(link) for link in links(strip_fenced_code_blocks(texts["en"]))],
                [destination(link) for link in links(strip_fenced_code_blocks(texts["tr"]))],
            )

    def test_local_links_and_fragments(self):
        anchors = {}
        for name in (*READMES.values(), *FEATURES.values()):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            for link in links(strip_fenced_code_blocks(text)):
                with self.subTest(name=name, link=link):
                    if link.startswith(SITE):
                        link = "/docs/index.html" + link[len(SITE):]
                    url = urlsplit(link)
                    if url.scheme or url.netloc:
                        continue
                    base = REPO_ROOT if url.path.startswith("/") else (REPO_ROOT / name).parent
                    path = (base / (unquote(url.path).lstrip("/") or Path(name).name)).resolve()
                    self.assertTrue(path.is_relative_to(REPO_ROOT))
                    self.assertTrue(path.is_file(), path)
                    if url.fragment:
                        if path not in anchors:
                            source = path.read_text(encoding="utf-8")
                            anchors[path] = (Page(source).ids if path.suffix == ".html"
                                             else extract_markdown_heading_anchors(source))
                        self.assertIn(unquote(url.fragment), anchors[path])

    def test_incoming_anchors(self):
        for path in [REPO_ROOT / "docs/index.html", *(REPO_ROOT / "examples").glob("*.md")]:
            source = path.read_text(encoding="utf-8")
            for lang, filename in READMES.items():
                for fragment in re.findall(rf'\b{re.escape(filename)}#([\w%-]+)', source):
                    with self.subTest(source=path.name, target=filename, fragment=fragment):
                        self.assertIn(unquote(fragment), extract_markdown_heading_anchors(self.readmes[lang]))

    def test_navigation_and_picture(self):
        for lang, text in self.readmes.items():
            with self.subTest(lang=lang):
                header = text.split("\n## ", 1)[0]
                navigation = links(header)
                target = SITE + ("?lang=tr" if lang == "tr" else "")
                install, gains, other = (("#quick-install", "#what-you-gain", "tr") if lang == "en"
                                         else ("#hızlı-kurulum", "#ne-kazanırsın", "en"))
                self.assertEqual(navigation, [target, install, gains, FEATURES[lang], READMES[other]])
                picture = re.search(r'<a href="([^"]+)">\s*<picture>(.*?)</picture>\s*</a>', text, re.S)
                self.assertIsNotNone(picture)
                self.assertEqual(picture[1], target)
                pictures = re.findall(r"<picture>(.*?)</picture>", text, re.S)
                names = ["panel-general", "panel-managers", "panel-chat", "phone-chat"]
                self.assertEqual(len(pictures), len(names))
                self.assertEqual(pictures[0], picture[2])
                for name, body in zip(names, pictures):
                    dark = "(prefers-color-scheme: dark)"
                    phone = "(max-width: 600px)"
                    expected = []
                    if name == "panel-general":
                        expected.extend([
                            (f"{phone} and {dark}", f"docs/phone-chat-dark.{lang}.webp"),
                            (phone, f"docs/phone-chat-light.{lang}.webp"),
                        ])
                    expected.append((dark, f"docs/{name}-dark.{lang}.webp"))
                    self.assertEqual(re.findall(r'<source media="([^"]+)" srcset="([^"]+)">', body), expected)
                    self.assertIn(f'<img src="docs/{name}-light.{lang}.webp"', body)
                    self.assertRegex(body, r'<img\b[^>]*\balt="[^"]+"')

    def test_picture_starts_an_html_block(self):
        # Without the block, GitHub splits <picture> and shows the light picture in the dark theme.
        for name in ("README.md", "README.tr.md"):
            with self.subTest(name=name):
                text = (REPO_ROOT / name).read_text(encoding="utf-8")
                self.assertRegex(text, r'(?m)^<p><a href="[^"]+"><picture>\n(?:  <.+>\n)+</picture></a></p>$')


if __name__ == "__main__":
    unittest.main()
