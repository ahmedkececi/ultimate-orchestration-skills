"""Offline checks for the English and Turkish project introductions."""

from html.parser import HTMLParser
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skills import REPO_ROOT, extract_markdown_heading_anchors, strip_fenced_code_blocks


SITE = "https://ahmedkececi.github.io/ultimate-orchestration-skills/"
READMES = {"en": "README.md", "tr": "README.tr.md"}
FEATURES = {"en": "docs/features.md", "tr": "docs/features.tr.md"}


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids = set()
        self.features = []
        self.links = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag == "a" and re.fullmatch(r"f\d+", attrs.get("data-i18n", "")):
            self.features.append(attrs["data-file"])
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
            .replace("features.tr.md", "features.md").replace("panel-web.tr.png", "panel-web.png").replace("handoff-tr-", "handoff-en-"))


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
        page = Page((REPO_ROOT / "docs/index.html").read_text(encoding="utf-8"))
        self.assertEqual(len(page.features), 48, "docs/index.html")
        for lang, text in self.features.items():
            with self.subTest(lang=lang):
                self.assertIn(f"({FEATURES[lang]})", self.readmes[lang])
                heading = "All features" if lang == "en" else "Tüm özellikler"
                section = text.split("# " + heading + "\n", 1)[1].split("\n## ", 1)[0]
                groups = re.findall(r"<details>\s*<summary>(.*?)</summary>(.*?)</details>", section, re.S)
                self.assertEqual(len(groups), 8)
                guides = []
                for title, body in groups:
                    entries = re.findall(r"^- \[.*?\]\(([^)]+)\)", body, re.M)
                    self.assertTrue(entries, title)
                    self.assertTrue(title.endswith(f"({len(entries)})"), title)
                    # Each translation links to its own section of the same guide.
                    guides.extend(link.partition("#")[0].removeprefix("../") for link in entries)
                self.assertEqual(len(guides), 48)
                self.assertEqual(guides, page.features)
                self.assertEqual(guides.count("skills/uos-awake/SKILL.md"), 1)
                caveat = "not yet" if lang == "en" else "henüz"
                self.assertEqual(section.lower().count(caveat), 7)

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
                self.assertIn(READMES["tr" if lang == "en" else "en"], navigation)
                self.assertLessEqual(len(navigation), 5)
                target = SITE + ("?lang=tr" if lang == "tr" else "")
                picture = re.search(r'<a href="([^"]+)">\s*<picture>(.*?)</picture>\s*</a>', text, re.S)
                self.assertIsNotNone(picture)
                self.assertEqual(picture[1], target)
                sources = re.findall(r'<source media="([^"]+)" srcset="([^"]+)">', picture[2])
                self.assertEqual(sources, [
                    ("(max-width: 600px) and (prefers-color-scheme: dark)", f"assets/handoff-{lang}-dark-phone.svg"),
                    ("(max-width: 600px)", f"assets/handoff-{lang}-light-phone.svg"),
                    ("(prefers-color-scheme: dark)", f"assets/handoff-{lang}-dark.svg"),
                ])
                self.assertIn(f'src="assets/handoff-{lang}-light.svg"', picture[2])
                self.assertRegex(picture[2], r'<img\b[^>]*\balt="[^"]+"')

    def test_handoff_svgs_are_self_contained(self):
        for lang in READMES:
            for theme in ("light", "dark", "light-phone", "dark-phone"):
                path = REPO_ROOT / "assets" / f"handoff-{lang}-{theme}.svg"
                with self.subTest(file=path.name):
                    source = path.read_text(encoding="utf-8")
                    self.assertNotRegex(source, r"(?i)<!DOCTYPE|<\?xml-stylesheet")
                    root = ET.fromstring(source)
                    self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
                    for node in root.iter():
                        self.assertNotIn(node.tag.split("}")[-1].lower(), ("script", "foreignobject"))
                        for attr in node.attrib:
                            name = attr.split("}")[-1].lower()
                            self.assertFalse(name.startswith("on"), attr)
                            self.assertNotIn(name, ("href", "src", "base"))
                        for value in [node.text or "", node.tail or "", *node.attrib.values()]:
                            self.assertNotRegex(value, r"(?i)//|@import|url\s*\((?!#\w+\))|(?:javascript|data|file):")

    def test_picture_starts_an_html_block(self):
        # Without the block, GitHub splits <picture> and shows the light picture in the dark theme.
        for name in ("README.md", "README.tr.md"):
            with self.subTest(name=name):
                text = (REPO_ROOT / name).read_text(encoding="utf-8")
                self.assertRegex(text, r'(?m)^<p><a href="[^"]+"><picture>\n(?:  <.+>\n)+</picture></a></p>$')


if __name__ == "__main__":
    unittest.main()
