"""Zero-dependency integrity tests for skill files, progressive disclosure, and Markdown links."""

from pathlib import Path
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from urllib.parse import unquote

import _test_env  # noqa: F401


REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "skills"
SCRIPTS_DIR = SKILLS_DIR / "qb-benchmarks" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import resolve_lanes  # noqa: E402

EXPECTED_SKILLS = (
    "qb-add-provider",
    "qb-astra",
    "qb-overnight",
    "qb-close",
    "qb-panel",
    "qb-awake",
    "qb-fable",
    "qb-memory",
    "qb-neon",
    "qb-opus",
    "qb-protect",
    "qb-sol",
    "qb-benchmarks",
    "qb-update",
)

COORDINATOR_PRESETS = (
    "qb-astra",
    "qb-sol",
    "qb-neon",
    "qb-fable",
    "qb-opus",
)

REQUIRED_COORDINATOR_REFERENCES = (
    "references/delegation-and-verification.md",
    "references/quota-and-failover.md",
    "references/cli-lanes-and-ledger.md",
)

MAX_COORDINATOR_SKILL_LINES = 450
MAX_DESCRIPTION_CHARS = 1024

TOP_LEVEL_DOCS = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "README.tr.md",
    REPO_ROOT / "docs" / "features.md",
    REPO_ROOT / "docs" / "features.tr.md",
    REPO_ROOT / "SECURITY.md",
    REPO_ROOT / "examples" / "first-run.md",
    REPO_ROOT / "examples" / "autonomous-and-hooks.md",
    REPO_ROOT / "examples" / "live-panel.md",
    REPO_ROOT / "examples" / "workspace-and-faq.md",
    REPO_ROOT / "CONTRIBUTING.md",
    REPO_ROOT / "CHANGELOG.md",
)

INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\n]+)\)")
FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})")
ATX_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}[ \t]+(.+?)\s*#*\s*$")
MD_INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)\n]+\)")
HTML_TAG_RE = re.compile(r"<[^>]+>")
HTML_ANCHOR_RE = re.compile(r"""<a\b[^>]*\b(?:id|name)=["']([^"']+)["']""", re.IGNORECASE)

V120_INVARIANT_PATTERNS = (
    ("five_hour_pct", re.compile(r"five_hour_pct")),
    ("observed_at", re.compile(r"observed_at")),
    ("BLOCKER", re.compile(r"\bBLOCKER\b")),
    ("Timeout / Hung", re.compile(r"timeout\s*/\s*hung", re.IGNORECASE)),
    ("Compaction", re.compile(r"\bcompaction\b", re.IGNORECASE)),
    ("Test Integrity", re.compile(r"test\s+integrity", re.IGNORECASE)),
    ("External Action", re.compile(r"external\s+action", re.IGNORECASE)),
    ("git push", re.compile(r"git\s+push", re.IGNORECASE)),
    ("First-run bootstrap", re.compile(r"first-run\s+bootstrap", re.IGNORECASE)),
    ("claude auth status", re.compile(r"claude\s+auth\s+status")),
    ("codex login status", re.compile(r"codex\s+login\s+status")),
    ("agy auth login", re.compile(r"agy\s+auth\s+login")),
    ("resolve_lanes.py", re.compile(r"resolve_lanes\.py")),
    ("scope_drift", re.compile(r"scope_drift")),
    ("first_pass_ok", re.compile(r"first_pass_ok")),
    ("--unit-size", re.compile(r"--unit-size")),
    ("--record-burn", re.compile(r"--record-burn")),
    ("projected-overflow", re.compile(r"projected-overflow")),
    ("90% move threshold", re.compile(r"90\s*%")),
    ("95% stop threshold", re.compile(r"95\s*%")),
    ("manager_lock.py", re.compile(r"manager_lock\.py")),
    ("manager-lock.json", re.compile(r"manager-lock\.json")),
    ("manager lock --claim-file", re.compile(r"--claim-file")),
    ("--candidate", re.compile(r"--candidate")),
    ("read_quota manual source", re.compile(r"--source\s+manual")),
    ("record-burn --unit", re.compile(r"--record-burn\s+--unit")),
    ("dispatch_ok", re.compile(r"dispatch_ok")),
)

V200_INVARIANT_PATTERNS = (
    ("session_audit.py", re.compile(r"session_audit\.py")),
    ("reject_tracker.py", re.compile(r"reject_tracker\.py")),
    ("brief_lint.py", re.compile(r"brief_lint\.py")),
    ("json_query.py", re.compile(r"json_query\.py")),
    ("CODE ACCEPTED", re.compile(r"CODE ACCEPTED")),
    ("Task backlog", re.compile(r"Task backlog")),
    ("Deferred verification queue", re.compile(r"Deferred verification queue")),
    ("skill-local", re.compile(r"skill-local")),
)

LEGACY_WEEKLY_85_RE = re.compile(r"(?:\b85\s*%|%85\b)")
LEGACY_QUOTA_RATIO_RE = re.compile(r"2\.5\s*[x×]", re.IGNORECASE)


def parse_frontmatter(text):
    """Parse simple YAML frontmatter from a Markdown file without third-party dependencies."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("Missing opening YAML frontmatter delimiter '---'")

    end_index = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_index = idx
            break
    if end_index is None:
        raise ValueError("Missing closing YAML frontmatter delimiter '---'")

    data = {}
    i = 1
    while i < end_index:
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in line:
            raise ValueError(f"Malformed frontmatter line {i + 1}: {line!r}")

        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()

        if val in (">", ">-", ">+", "|", "|-", "|+"):
            is_folded = val.startswith(">")
            block_lines = []
            i += 1
            while i < end_index:
                next_line = lines[i]
                if next_line.startswith((" ", "\t")):
                    block_lines.append(next_line.strip())
                    i += 1
                elif not next_line.strip():
                    block_lines.append("")
                    i += 1
                else:
                    break
            while block_lines and block_lines[-1] == "":
                block_lines.pop()
            if is_folded:
                paragraphs = []
                current = []
                for bl in block_lines:
                    if bl == "":
                        if current:
                            paragraphs.append(" ".join(current))
                            current = []
                    else:
                        current.append(bl)
                if current:
                    paragraphs.append(" ".join(current))
                data[key] = "\n\n".join(paragraphs)
            else:
                data[key] = "\n".join(block_lines)
        else:
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            data[key] = val
            i += 1

    return data


def strip_fenced_code_blocks(text):
    """Remove fenced code blocks from Markdown text while keeping other lines intact."""
    out = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in text.splitlines():
        if not in_fence:
            match = FENCE_OPEN_RE.match(line)
            if match:
                token = match.group(1)
                in_fence = True
                fence_char = token[0]
                fence_len = len(token)
                continue
            out.append(line)
        else:
            stripped = line.strip()
            if (
                stripped
                and set(stripped) == {fence_char}
                and len(stripped) >= fence_len
            ):
                in_fence = False
                fence_char = ""
                fence_len = 0
    return "\n".join(out)


def slugify_github_heading(heading_text):
    """Generate a GitHub-Flavored Markdown heading anchor slug (Unicode-aware)."""
    cleaned = MD_INLINE_LINK_RE.sub(r"\1", heading_text)
    cleaned = HTML_TAG_RE.sub("", cleaned)
    cleaned = cleaned.replace("`", "").replace("*", "")
    cleaned = cleaned.strip().lower()

    out = []
    for ch in cleaned:
        if ch == " ":
            out.append("-")
        elif ch in ("-", "_"):
            out.append(ch)
        else:
            cat = unicodedata.category(ch)
            if cat and cat[0] in ("L", "M", "N"):
                out.append(ch)
    return "".join(out)


def extract_markdown_heading_anchors(text):
    """Return the set of valid GitHub heading and explicit HTML anchors in Markdown text."""
    stripped = strip_fenced_code_blocks(text)
    anchors = set()
    counts = {}

    for line in stripped.splitlines():
        for html_match in HTML_ANCHOR_RE.finditer(line):
            anchors.add(html_match.group(1).strip().lower())

        match = ATX_HEADING_RE.match(line)
        if not match:
            continue
        base = slugify_github_heading(match.group(1))
        if not base:
            continue
        seen = counts.get(base, 0)
        anchor = base if seen == 0 else f"{base}-{seen}"
        counts[base] = seen + 1
        anchors.add(anchor)

    return anchors


def extract_markdown_link_targets(text):
    """Return raw link targets from Markdown outside fenced and inline code."""
    cleaned = INLINE_CODE_RE.sub("", strip_fenced_code_blocks(text))
    targets = []
    for match in MD_LINK_RE.finditer(cleaned):
        raw = match.group(1).strip()
        if raw.startswith("<") and ">" in raw:
            raw = raw[1 : raw.index(">")]
        elif " " in raw:
            raw = raw.split()[0]
        if raw:
            targets.append(raw)
    return targets


def split_gfm_table_row(line):
    """Split a GFM/Markdown-it table row on unescaped pipes and unescape \\|."""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        backslashes = 0
        idx = len(text) - 2
        while idx >= 0 and text[idx] == "\\":
            backslashes += 1
            idx -= 1
        if backslashes % 2 == 0:
            text = text[:-1]
    cells = []
    buf = []
    for ch in text:
        if ch == "|":
            backslashes = 0
            idx = len(buf) - 1
            while idx >= 0 and buf[idx] == "\\":
                backslashes += 1
                idx -= 1
            if backslashes % 2 == 1:
                buf.pop()
                buf.append("|")
            else:
                cells.append("".join(buf).strip())
                buf = []
        else:
            buf.append(ch)
    cells.append("".join(buf).strip())
    return cells


def is_gfm_table_separator(line):
    """Return True if line is a GFM table delimiter row (e.g. | --- | --- |)."""
    if "|" not in line:
        return False
    cells = split_gfm_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


class SkillIntegrityTests(unittest.TestCase):
    def test_all_skills_have_valid_frontmatter(self):
        discovered = sorted(p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md"))
        self.assertEqual(discovered, sorted(EXPECTED_SKILLS))

        for skill_name in discovered:
            skill_path = SKILLS_DIR / skill_name / "SKILL.md"
            with self.subTest(skill=skill_name):
                text = skill_path.read_text(encoding="utf-8")
                meta = parse_frontmatter(text)

                self.assertEqual(meta.get("name"), skill_name)
                description = meta.get("description", "").strip()
                self.assertTrue(description, "Frontmatter description must be non-empty")
                self.assertLessEqual(
                    len(description),
                    MAX_DESCRIPTION_CHARS,
                    f"Description length {len(description)} exceeds {MAX_DESCRIPTION_CHARS}",
                )
                self.assertRegex(
                    description,
                    r"\bUse\b",
                    "Frontmatter description must include a 'Use' trigger phrase",
                )

    def test_coordinator_presets_progressive_disclosure(self):
        for preset in COORDINATOR_PRESETS:
            preset_dir = SKILLS_DIR / preset
            skill_path = preset_dir / "SKILL.md"
            with self.subTest(preset=preset):
                self.assertTrue(skill_path.is_file(), f"Missing {skill_path}")
                text = skill_path.read_text(encoding="utf-8")
                line_count = len(text.splitlines())
                self.assertLessEqual(
                    line_count,
                    MAX_COORDINATOR_SKILL_LINES,
                    f"{preset}/SKILL.md has {line_count} lines (limit {MAX_COORDINATOR_SKILL_LINES})",
                )

                linked_targets = set(
                    unquote(t.split("#", 1)[0].split("?", 1)[0])
                    for t in extract_markdown_link_targets(text)
                )

                for rel_ref in REQUIRED_COORDINATOR_REFERENCES:
                    ref_path = preset_dir / rel_ref
                    self.assertTrue(
                        ref_path.is_file(),
                        f"Missing required reference file: {ref_path.relative_to(REPO_ROOT)}",
                    )
                    self.assertTrue(
                        ref_path.read_text(encoding="utf-8").strip(),
                        f"Reference file is empty: {ref_path.relative_to(REPO_ROOT)}",
                    )
                    self.assertIn(
                        rel_ref,
                        linked_targets,
                        f"{preset}/SKILL.md must link to {rel_ref}",
                    )

    def test_all_local_relative_markdown_links_resolve(self):
        md_files = sorted(SKILLS_DIR.rglob("*.md")) + list(TOP_LEVEL_DOCS)
        anchor_cache = {}

        def get_anchors(path):
            if path not in anchor_cache:
                anchor_cache[path] = extract_markdown_heading_anchors(
                    path.read_text(encoding="utf-8")
                )
            return anchor_cache[path]

        for md_path in md_files:
            self.assertTrue(md_path.is_file(), f"Expected Markdown file missing: {md_path}")
            text = md_path.read_text(encoding="utf-8")
            rel_md = md_path.relative_to(REPO_ROOT)

            for raw_target in extract_markdown_link_targets(text):
                if raw_target.startswith(("http://", "https://", "mailto:")):
                    continue

                path_and_query, _, raw_fragment = raw_target.partition("#")
                path_part = unquote(path_and_query.split("?", 1)[0])
                fragment = unquote(raw_fragment).strip().lower()

                with self.subTest(source=str(rel_md), target=raw_target):
                    if rel_md == Path("CHANGELOG.md") and path_part.startswith("skills/uos-"):
                        # Historical entries keep the original names. Check their renamed destinations.
                        path_part = path_part.replace("skills/uos-", "skills/qb-", 1)
                    if not path_part:
                        if not fragment:
                            continue
                        resolved = md_path.resolve()
                    else:
                        resolved = (md_path.parent / path_part).resolve()
                        self.assertTrue(
                            resolved.is_relative_to(REPO_ROOT),
                            f"Link {raw_target!r} in {rel_md} escapes repository root",
                        )
                        self.assertTrue(
                            resolved.exists(),
                            f"Broken relative link {raw_target!r} in {rel_md} -> {resolved}",
                        )

                    if fragment:
                        self.assertTrue(
                            resolved.is_file() and resolved.suffix.lower() == ".md",
                            f"Fragment link {raw_target!r} in {rel_md} does not target a Markdown file",
                        )
                        anchors = get_anchors(resolved)
                        self.assertIn(
                            fragment,
                            anchors,
                            f"Broken heading anchor #{fragment} in {rel_md} -> {resolved.relative_to(REPO_ROOT)} "
                            f"(available: {sorted(anchors)})",
                        )

    def test_workflow_templates_are_byte_identical(self):
        reference_preset = COORDINATOR_PRESETS[0]
        reference_path = SKILLS_DIR / reference_preset / "workflow-templates.md"
        self.assertTrue(reference_path.is_file(), f"Missing {reference_path}")
        reference_bytes = reference_path.read_bytes()
        self.assertTrue(reference_bytes, "workflow-templates.md must not be empty")

        for preset in COORDINATOR_PRESETS[1:]:
            template_path = SKILLS_DIR / preset / "workflow-templates.md"
            with self.subTest(preset=preset):
                self.assertTrue(template_path.is_file(), f"Missing {template_path}")
                self.assertEqual(
                    template_path.read_bytes(),
                    reference_bytes,
                    f"{preset}/workflow-templates.md differs from {reference_preset}/workflow-templates.md",
                )

    def test_coordinator_presets_v120_invariants(self):
        for preset in COORDINATOR_PRESETS:
            preset_dir = SKILLS_DIR / preset
            combined_parts = [(preset_dir / "SKILL.md").read_text(encoding="utf-8")]
            for rel_ref in REQUIRED_COORDINATOR_REFERENCES:
                combined_parts.append((preset_dir / rel_ref).read_text(encoding="utf-8"))
            combined_text = "\n".join(combined_parts)

            for label, pattern in V120_INVARIANT_PATTERNS + V200_INVARIANT_PATTERNS:
                with self.subTest(preset=preset, invariant=label):
                    self.assertIsNotNone(
                        pattern.search(combined_text),
                        f"{preset} is missing invariant {label!r}",
                    )

            for rel_doc in (
                "SKILL.md",
                "references/quota-and-failover.md",
                "references/cli-lanes-and-ledger.md",
                "project-profile.example.md",
            ):
                doc_text = (preset_dir / rel_doc).read_text(encoding="utf-8")
                with self.subTest(preset=preset, doc=rel_doc, invariant="no-legacy-85pct"):
                    self.assertIsNone(
                        LEGACY_WEEKLY_85_RE.search(doc_text),
                        f"{preset}/{rel_doc} still contains a legacy 85% threshold reference",
                    )

            for rel_doc in (
                "SKILL.md",
                "references/delegation-and-verification.md",
                "references/quota-and-failover.md",
                "references/cli-lanes-and-ledger.md",
                "project-profile.example.md",
                "workflow-templates.md",
            ):
                doc_text = (preset_dir / rel_doc).read_text(encoding="utf-8")
                with self.subTest(preset=preset, doc=rel_doc, invariant="no-unverified-2.5x"):
                    self.assertIsNone(
                        LEGACY_QUOTA_RATIO_RE.search(doc_text),
                        f"{preset}/{rel_doc} still contains an unverified 2.5x/2.5× quota ratio claim",
                    )

    def test_skills_carry_no_remote_shell_installs_or_lock_tokens(self):
        banned = (
            re.compile(r"\b(?:curl|wget)\b[^\n`]*\|\s*(?:ba|z)?sh\b"),
            re.compile(r"\b(?:irm|iwr)\b[^\n`]*\|\s*iex\b"),
            re.compile(r"npm\s+(?:install|i)\s+(?:-g|--global)"),
            re.compile(r"token:\s*<hex>|--token\s+<"),
        )
        for path in sorted(SKILLS_DIR.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            for pattern in banned:
                with self.subTest(path=str(path.relative_to(REPO_ROOT)), pattern=pattern.pattern):
                    self.assertIsNone(pattern.search(text))

    def test_updater_commands_do_not_depend_on_lost_shell_state(self):
        text = (SKILLS_DIR / "qb-update" / "SKILL.md").read_text(encoding="utf-8")
        # Each tool call starts a new shell, so a variable set in one step is empty in the next.
        self.assertNotIn("$tmp_dir", text)
        self.assertNotRegex(text, r"(?m)^\s*sh install\.sh")
        # The clone must outlive the last install that reads from it.
        self.assertLess(text.rindex('--source "<tmp_dir>/repo"'), text.index('rm -rf -- "<tmp_dir>"'))
        self.assertLess(text.index("update each directory separately"), text.index('rm -rf -- "<tmp_dir>"'))

    def test_coordinator_routing_decisions(self):
        pools = {
            "qb-opus": "claude",
            "qb-fable": "claude",
            "qb-sol": "codex",
            "qb-astra": "codex",
            "qb-neon": "gemini",
        }
        for preset in COORDINATOR_PRESETS:
            folder = SKILLS_DIR / preset
            with self.subTest(preset=preset, check="routing"):
                profile = (folder / "project-profile.example.md").read_text(encoding="utf-8")
                self.assertEqual(
                    resolve_lanes.parse_routing(profile),
                    {"easy_floor": 75, "manager_pool": pools[preset], "easy_learning": True},
                )
                self.assertIn('"easy_floor": 75', profile)
                self.assertIn("`null`", profile)

            skill = (folder / "SKILL.md").read_text(encoding="utf-8")
            with self.subTest(preset=preset, check="easy"):
                easy = next((line for line in skill.splitlines() if "--difficulty easy" in line), "")
                for term in ("clear spec", "cheap check", "nothing sensitive", "never auth",
                             "security", "live data", "migrations", "restricted decisions"):
                    self.assertIn(term, easy)
            with self.subTest(preset=preset, check="high-stakes"):
                self.assertIn("--high-stakes", skill)
            with self.subTest(preset=preset, check="start"):
                self.assertIn("only when it says `Can start: yes`", skill)
                self.assertNotIn("dispatch_ok", skill)

    def test_routing_guidance_in_both_languages(self):
        features_en = (REPO_ROOT / "docs/features.md").read_text(encoding="utf-8")
        features_tr = (REPO_ROOT / "docs/features.tr.md").read_text(encoding="utf-8")
        first_en, first_tr = (REPO_ROOT / "examples/first-run.md").read_text(encoding="utf-8").split("## Türkçe", 1)
        sections = (
            ("docs/features.md", "en", features_en),
            ("docs/features.tr.md", "tr", features_tr),
            ("examples/first-run.md", "en", first_en),
            ("examples/first-run.md", "tr", first_tr),
        )
        for path, language, section in sections:
            for term in ("--difficulty easy", "--high-stakes", "decision.can_start", "refresh.py --preview"):
                with self.subTest(path=path, language=language, term=term):
                    self.assertIn(term, section)

    def test_readme_split_line_budget_and_present_tools(self):
        en = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        tr = (REPO_ROOT / "README.tr.md").read_text(encoding="utf-8")
        en_lines = en.splitlines()
        tr_lines = tr.splitlines()
        self.assertLessEqual(len(en_lines), 230, f"README.md has {len(en_lines)} lines (limit 230)")
        self.assertLessEqual(len(tr_lines), 230, f"README.tr.md has {len(tr_lines)} lines (limit 230)")
        self.assertNotIn("## Türkçe", en)
        self.assertIn("(README.tr.md)", "\n".join(en_lines[:15]))
        self.assertIn("(README.md)", "\n".join(tr_lines[:15]))
        for name in ("docs/features.md", "docs/features.tr.md"):
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            for tool in ("unit.py", "plan.py", "panel.py", "shared_quota.py", "session_audit.py", "orchestration_hook.py"):
                with self.subTest(file=name, tool=tool):
                    self.assertIn(tool, text)
        docs_html = (REPO_ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn("README.tr.md", docs_html)

    def test_example_project_profiles_authorize_valid_lanes(self):
        state_path = REPO_ROOT / "examples" / "provider-state.json"
        now = resolve_lanes.parse_iso_utc("2026-11-21T16:00:00Z")
        role_checks = (
            ("coding", None),
            ("reasoning", None),
            ("accuracy", None),
            ("knowledge", None),
            ("review", "claude"),
            ("review", "openai"),
            ("review", "google"),
        )
        for preset in COORDINATOR_PRESETS:
            profile_path = SKILLS_DIR / preset / "project-profile.example.md"
            with self.subTest(preset=preset, check="schema"):
                self.assertTrue(profile_path.is_file(), f"Missing {profile_path}")
                lanes = resolve_lanes.parse_authorized_lanes(
                    profile_path.read_text(encoding="utf-8")
                )
                self.assertIsInstance(lanes, dict)
                self.assertTrue(lanes, f"{preset}/project-profile.example.md must authorize at least one lane")

            for role, author_family in role_checks:
                with self.subTest(preset=preset, role=role, author_family=author_family):
                    report = resolve_lanes.resolve_from_paths(
                        workspace=REPO_ROOT,
                        profile_path=profile_path,
                        state_path=state_path,
                        role=role,
                        author_family=author_family,
                        now=now,
                    )
                    self.assertFalse(report["advisory"])
                    self.assertEqual(report["warnings"], [], f"Unexpected warnings for {preset}/{role}: {report['warnings']}")
                    self.assertIsNotNone(report["recommended"], f"No recommended lane for {preset}/{role}")
                    if role == "review" and author_family is not None:
                        self.assertFalse(
                            report["recommended"]["same_family"],
                            f"{preset} review for author={author_family} should prefer a cross-family reviewer",
                        )

    def test_claude_plugin_manifests_and_icon(self):
        plugin_dir = REPO_ROOT / ".claude-plugin"
        plugin_path = plugin_dir / "plugin.json"
        marketplace_path = plugin_dir / "marketplace.json"
        icon_path = plugin_dir / "icon.png"

        self.assertTrue(plugin_path.is_file(), f"Missing {plugin_path}")
        self.assertTrue(marketplace_path.is_file(), f"Missing {marketplace_path}")

        plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
        marketplace = json.loads(marketplace_path.read_text(encoding="utf-8"))

        self.assertIsInstance(plugin, dict)
        self.assertIsInstance(marketplace, dict)

        plugin_name = plugin.get("name")
        plugin_version = plugin.get("version")
        self.assertIsInstance(plugin_name, str)
        self.assertTrue(plugin_name.strip(), "plugin.json name must be non-empty")
        self.assertIsInstance(plugin_version, str)
        self.assertTrue(plugin_version.strip(), "plugin.json version must be non-empty")

        self.assertEqual(
            marketplace.get("name"),
            plugin_name,
            "marketplace.json name must match plugin.json name",
        )
        self.assertEqual(
            marketplace.get("metadata", {}).get("version"),
            plugin_version,
            "marketplace.json metadata.version must match plugin.json version",
        )
        version_file = SKILLS_DIR / "qb-benchmarks" / "VERSION"
        self.assertTrue(version_file.is_file(), f"Missing {version_file}")
        self.assertEqual(
            version_file.read_text(encoding="utf-8").strip(),
            plugin_version,
            "skills/qb-benchmarks/VERSION must match plugin.json version",
        )

        plugins = marketplace.get("plugins")
        self.assertIsInstance(plugins, list)
        self.assertTrue(plugins, "marketplace.json plugins list must not be empty")
        self.assertIsNot(plugins[0].get("strict"), False, "With plugin.json, Claude Code then refuses to load the plugin")

        matching_plugins = [p for p in plugins if isinstance(p, dict) and p.get("name") == plugin_name]
        self.assertTrue(
            matching_plugins,
            f"marketplace.json must include a plugin entry named {plugin_name!r}",
        )
        for entry in matching_plugins:
            self.assertEqual(
                entry.get("version"),
                plugin_version,
                "marketplace.json plugin entry version must match plugin.json version",
            )

        for idx, entry in enumerate(plugins):
            with self.subTest(plugin_index=idx, plugin_name=entry.get("name")):
                skills = entry.get("skills")
                self.assertIsInstance(skills, list)
                self.assertTrue(skills, "marketplace.json plugin entry must list at least one skill")
                for rel_skill in skills:
                    self.assertIsInstance(rel_skill, str)
                    resolved = (REPO_ROOT / rel_skill).resolve()
                    self.assertTrue(
                        resolved.is_relative_to(REPO_ROOT),
                        f"Skill path {rel_skill!r} escapes repository root",
                    )
                    self.assertTrue(
                        resolved.is_dir(),
                        f"Skill directory listed in marketplace.json does not exist: {rel_skill}",
                    )
                    self.assertTrue(
                        (resolved / "SKILL.md").is_file(),
                        f"Skill directory listed in marketplace.json is missing SKILL.md: {rel_skill}",
                    )

        self.assertTrue(icon_path.is_file(), f"Missing {icon_path}")
        icon_bytes = icon_path.read_bytes()
        self.assertTrue(
            icon_bytes.startswith(b"\x89PNG\r\n\x1a\n"),
            ".claude-plugin/icon.png must start with valid PNG magic bytes",
        )
        self.assertLess(
            len(icon_bytes),
            2 * 1024 * 1024,
            f".claude-plugin/icon.png is too large ({len(icon_bytes)} bytes, limit 2 MB)",
        )

    @unittest.skipIf(sys.platform == "win32", "POSIX sh installer")
    def test_install_sh_syntax_flags_and_end_to_end(self):
        install_sh = REPO_ROOT / "install.sh"
        self.assertTrue(install_sh.is_file(), f"Missing {install_sh}")

        syntax = subprocess.run(
            ["sh", "-n", str(install_sh)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            syntax.returncode,
            0,
            f"sh -n install.sh failed: {syntax.stderr}",
        )

        help_res = subprocess.run(
            ["sh", str(install_sh), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(help_res.returncode, 0, f"install.sh --help failed: {help_res.stderr}")
        self.assertIn("Usage:", help_res.stdout)
        self.assertIn("--client", help_res.stdout)
        self.assertIn("--dry-run", help_res.stdout)
        self.assertIn("--rollback", help_res.stdout)

        dry_res = subprocess.run(
            ["sh", str(install_sh), "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(dry_res.returncode, 0, f"install.sh --dry-run failed: {dry_res.stderr}")
        self.assertIn("Dry run", dry_res.stdout)
        self.assertIn("qb-sol", dry_res.stdout)
        self.assertIn("qb-astra", dry_res.stdout)
        self.assertIn("qb-memory", dry_res.stdout)
        self.assertIn("qb-benchmarks", dry_res.stdout)

        for bad_ref in ("../bad", "main;rm", ""):
            with self.subTest(bad_ref=bad_ref):
                bad_res = subprocess.run(
                    ["sh", str(install_sh), "--ref", bad_ref, "--dry-run"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(
                    bad_res.returncode,
                    0,
                    f"install.sh must reject unsafe --ref {bad_ref!r}",
                )
                self.assertIn("invalid --ref", bad_res.stderr)

        with tempfile.TemporaryDirectory() as tmp_dir:
            target_dir = Path(tmp_dir) / "skills-out"
            e2e = subprocess.run(
                [
                    "sh",
                    str(install_sh),
                    "--source",
                    str(REPO_ROOT),
                    "--client",
                    "antigravity",
                    "--with-provider",
                    "--dir",
                    str(target_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                e2e.returncode,
                0,
                f"install.sh end-to-end install failed: {e2e.stderr}",
            )

            expected_installed = sorted(
                (
                    "qb-neon",
                    "qb-overnight",
                    "qb-memory",
                    "qb-protect",
                    "qb-close",
                    "qb-panel",
                    "qb-awake",
                    "qb-benchmarks",
                    "qb-update",
                    "qb-add-provider",
                )
            )
            actual_installed = sorted(p.name for p in target_dir.iterdir() if p.is_dir())
            self.assertEqual(actual_installed, expected_installed)

            # Verify explicit --skills flag and safe rejection of traversal & glob characters.
            for bad_skill_arg in ("../evil", "*"):
                with self.subTest(bad_skill=bad_skill_arg):
                    bad_skill = subprocess.run(
                        ["sh", str(install_sh), "--skills", bad_skill_arg, "--dry-run"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(
                        bad_skill.returncode,
                        0,
                        f"install.sh must reject unsafe --skills {bad_skill_arg!r}",
                    )
                    self.assertIn("invalid skill name", bad_skill.stderr)

            custom_dir = Path(tmp_dir) / "custom-skills"
            custom = subprocess.run(
                [
                    "sh",
                    str(install_sh),
                    "--source",
                    str(REPO_ROOT),
                    "--skills",
                    "qb-sol,qb-update",
                    "--dir",
                    str(custom_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(custom.returncode, 0, custom.stderr)
            self.assertEqual(
                sorted(p.name for p in custom_dir.iterdir() if p.is_dir()),
                ["qb-sol", "qb-update"],
            )

            for skill in expected_installed:
                self.assertTrue(
                    (target_dir / skill / "SKILL.md").is_file(),
                    f"Installed skill {skill} is missing SKILL.md",
                )

            for rel_ref in REQUIRED_COORDINATOR_REFERENCES:
                self.assertTrue(
                    (target_dir / "qb-neon" / rel_ref).is_file(),
                    f"Installed qb-neon is missing {rel_ref}",
                )

            self.assertTrue(
                (target_dir / "qb-memory" / "scripts" / "extract_transcripts.py").is_file(),
                "Installed qb-memory is missing scripts/extract_transcripts.py",
            )
            self.assertTrue(
                (target_dir / "qb-benchmarks" / "VERSION").is_file(),
                "Installed qb-benchmarks is missing VERSION",
            )
            for script_name in (
                "resolve_lanes.py",
                "manager_lock.py",
                "orchestration_hook.py",
                "session_audit.py",
                "state_lock.py",
                "reject_tracker.py",
                "check_updates.py",
                "brief_lint.py",
                "json_query.py",
                "codex_pool.py",
                "records_commit_guard.py",
            ):
                self.assertTrue(
                    (target_dir / "qb-benchmarks" / "scripts" / script_name).is_file(),
                    f"Installed qb-benchmarks is missing scripts/{script_name}",
                )

    @unittest.skipIf(sys.platform == "win32", "POSIX sh installer")
    def test_install_sh_backs_up_existing_skill_folders(self):
        install_sh = REPO_ROOT / "install.sh"
        with tempfile.TemporaryDirectory() as tmp:
            skills = Path(tmp) / "proj" / ".claude" / "skills"
            args = ["sh", str(install_sh), "--preset", "opus", "--dir", str(skills), "--source", str(REPO_ROOT)]
            first = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertNotIn("Backed up", first.stdout)
            planted = skills / "qb-opus" / "project-local-notes.md"
            planted.write_text("keep me", encoding="utf-8")
            backup_root = skills.parent / "skill-backups" / "by-target" / skills.name
            before_preview = set(backup_root.rglob("*"))

            dry = subprocess.run(args + ["--dry-run"], capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("Would back up", dry.stdout)
            self.assertIn("project-local-notes.md", dry.stdout)
            self.assertTrue(planted.is_file(), "--dry-run must not move anything")
            self.assertEqual(set(backup_root.rglob("*")), before_preview)

            real = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(real.returncode, 0, real.stderr)
            self.assertIn("Backed up", real.stdout)
            self.assertIn("project-local file not in upstream: project-local-notes.md", real.stdout)
            backups = sorted(backup_root.glob("*/qb-opus"))
            self.assertEqual(len(backups), 1)
            self.assertEqual((backups[0] / "project-local-notes.md").read_text(encoding="utf-8"), "keep me")
            manifest = (backups[0].parent / "manifest").read_text(encoding="utf-8").splitlines()
            self.assertIn(f"target={skills.resolve()}", manifest)
            self.assertIn(f"source={REPO_ROOT.resolve()}", manifest)
            self.assertTrue(any(line.startswith("version=") and line != "version=" for line in manifest))
            self.assertFalse((skills / "qb-opus" / "project-local-notes.md").exists())
            self.assertTrue((skills / "qb-opus" / "SKILL.md").is_file())
            self.assertFalse(
                any(p.name.startswith("skill-backups") for p in skills.iterdir()),
                "backups must live outside the skills directory",
            )

    @unittest.skipIf(sys.platform == "win32", "POSIX sh installer")
    def test_install_sh_rollback(self):
        install_sh = REPO_ROOT / "install.sh"
        with tempfile.TemporaryDirectory() as tmp:
            skills = Path(tmp) / "proj" / ".claude" / "skills"
            backup_root = skills.parent / "skill-backups" / "by-target" / skills.name
            install_args = [
                "sh",
                str(install_sh),
                "--preset",
                "opus",
                "--dir",
                str(skills),
                "--source",
                str(REPO_ROOT),
            ]
            first = subprocess.run(install_args, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            (skills / "qb-opus" / "v1-local.md").write_text("original-v1", encoding="utf-8")

            second = subprocess.run(install_args, capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertFalse((skills / "qb-opus" / "v1-local.md").exists())
            (skills / "qb-opus" / "v2-current.md").write_text("current-v2", encoding="utf-8")

            dry = subprocess.run(
                [
                    "sh",
                    str(install_sh),
                    "--rollback",
                    "qb-opus",
                    "--dir",
                    str(skills),
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("Dry run", dry.stdout)
            self.assertIn("Would move current", dry.stdout)
            self.assertIn("Would restore", dry.stdout)
            self.assertTrue((skills / "qb-opus" / "v2-current.md").is_file())
            self.assertFalse((skills / "qb-opus" / "v1-local.md").exists())

            rollback = subprocess.run(
                [
                    "sh",
                    str(install_sh),
                    "--rollback",
                    "qb-opus",
                    "--dir",
                    str(skills),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(rollback.returncode, 0, rollback.stderr)
            self.assertIn("Moved current", rollback.stdout)
            self.assertIn("Restored", rollback.stdout)
            self.assertEqual(
                (skills / "qb-opus" / "v1-local.md").read_text(encoding="utf-8"),
                "original-v1",
            )
            self.assertTrue((skills / "qb-opus" / "SKILL.md").is_file())
            self.assertFalse((skills / "qb-opus" / "v2-current.md").exists())

            pre_rollbacks = sorted(backup_root.glob("pre-rollback-*/qb-opus"))
            self.assertEqual(
                len(pre_rollbacks),
                1,
                "rollback must preserve the replaced skill folder under skill-backups/*-pre-rollback-*",
            )
            self.assertEqual(
                (pre_rollbacks[0] / "v2-current.md").read_text(encoding="utf-8"),
                "current-v2",
            )

    def test_docs_simulator_and_demo_gif(self):
        docs_index = REPO_ROOT / "docs" / "index.html"
        self.assertTrue(docs_index.is_file(), f"Missing {docs_index}")
        html = docs_index.read_text(encoding="utf-8")
        self.assertTrue(html.strip(), "docs/index.html must not be empty")
        self.assertIn("<html", html.lower(), "docs/index.html must contain an <html> element")
        self.assertIn('href="logo.svg"', html, "docs/index.html must reference the logo.svg favicon")
        self.assertIn('src="logo.svg"', html, "docs/index.html must render the logo.svg brand logo")
        version = (SKILLS_DIR / "qb-benchmarks" / "VERSION").read_text(encoding="utf-8").strip()
        self.assertIn(f'<span class="version-pill">v{version}</span>', html, "docs/index.html must display the released version")
        self.assertNotIn(
            "89 zero-dependency",
            html,
            "docs/index.html must not contain stale '89 zero-dependency' test count",
        )
        self.assertNotIn(
            "89 sıfır-bağımlılıklı",
            html,
            "docs/index.html must not contain stale '89 sıfır-bağımlılıklı' test count",
        )

        plugin_icon = REPO_ROOT / ".claude-plugin" / "icon.png"
        docs_icon = REPO_ROOT / "docs" / "icon.png"
        self.assertTrue(docs_icon.is_file(), f"Missing {docs_icon}")
        self.assertEqual(
            docs_icon.read_bytes(),
            plugin_icon.read_bytes(),
            "docs/icon.png must stay byte-identical to .claude-plugin/icon.png",
        )

        demo_gif = REPO_ROOT / "assets" / "demo.gif"
        self.assertTrue(demo_gif.is_file(), f"Missing {demo_gif}")
        gif_bytes = demo_gif.read_bytes()
        self.assertTrue(
            gif_bytes.startswith((b"GIF89a", b"GIF87a")),
            "assets/demo.gif must start with valid GIF magic bytes (GIF89a or GIF87a)",
        )
        self.assertLess(
            len(gif_bytes),
            1024 * 1024,
            f"assets/demo.gif is too large ({len(gif_bytes)} bytes, limit 1 MB)",
        )

    def test_coordinator_safety_rules_and_manager_duties_aligned(self):
        for preset in COORDINATOR_PRESETS:
            text = (SKILLS_DIR / preset / "SKILL.md").read_text(encoding="utf-8")
            with self.subTest(preset=preset, check="hard-rules-7-and-13"):
                hard_rules = text.split("## The hard rules", 1)[1]
                rule_7 = re.search(r"(?ms)^7\.\s+.*?(?=^8\.\s)", hard_rules)
                rule_13 = re.search(r"(?ms)^13\.\s+.*?(?=^##\s|\Z)", hard_rules)
                self.assertIsNotNone(rule_7, f"{preset} missing hard rule 7")
                self.assertIsNotNone(rule_13, f"{preset} missing hard rule 13")
                rule_7_norm = " ".join(rule_7.group(0).split())
                rule_13_norm = " ".join(rule_13.group(0).split())
                self.assertIn(
                    "client data, including unpublished client documents",
                    rule_7_norm,
                )
                self.assertIn("send messages", rule_13_norm)
                self.assertIn("spend money", rule_13_norm)

            with self.subTest(preset=preset, check="manager-unclear-request-rule"):
                manager_section = text.split("## The manager rule", 1)[1].split("\n## ", 1)[0]
                norm = " ".join(manager_section.split()).lower()
                self.assertIn("unclear in a way that changes the result", norm)
                self.assertIn("all questions in one message before starting", norm)
                self.assertIn("say what was chosen", norm)
                self.assertIn("autonomous mode", norm)
                self.assertIn("safe option", norm)

            with self.subTest(preset=preset, check="read-quota-source-all"):
                self.assertIn("read_quota.py --source all --write", text)
                self.assertIn("--source manual", text)
                self.assertNotIn("read_quota.py --write", text)

            with self.subTest(preset=preset, check="size"):
                size = len((SKILLS_DIR / preset / "SKILL.md").read_bytes())
                self.assertLess(size, 9250, f"{preset}/SKILL.md is {size} bytes (limit < 9250)")

        overnight_size = len((SKILLS_DIR / "qb-overnight" / "SKILL.md").read_bytes())
        self.assertLess(overnight_size, 10250, f"qb-overnight/SKILL.md is {overnight_size} bytes (limit < 10250)")

    def test_failover_ladders_and_scores_no_stale_comparisons(self):
        resolver_sentence = (
            "The resolver compares current scores; when it marks a lane below, "
            "raise verification one step."
        )
        stale_fragments = (
            "**below**",
            "equal or better on all profiles",
            "equal or better, slower",
            "borderline on knowledge",
            "accuracy is unmeasured",
            "accuracy comparison is unmeasured",
        )
        for preset in COORDINATOR_PRESETS:
            qaf_text = (SKILLS_DIR / preset / "references" / "quota-and-failover.md").read_text(
                encoding="utf-8"
            )
            norm = " ".join(qaf_text.split())
            with self.subTest(preset=preset, check="resolver-sentence-once"):
                self.assertEqual(norm.count(resolver_sentence), 1)
            for fragment in stale_fragments:
                with self.subTest(preset=preset, stale=fragment):
                    self.assertNotIn(fragment, norm)

        neon_text = (SKILLS_DIR / "qb-neon" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIsNone(
            re.search(r"(?:Coding|Reasoning|Accuracy|Knowledge work)\s*\(\d+\)", neon_text),
            "qb-neon/SKILL.md must not contain fixed benchmark score numbers",
        )

    def test_sonnet_medium_and_profile_rows_and_bootstrap(self):
        opus_deleg = (
            SKILLS_DIR / "qb-opus" / "references" / "delegation-and-verification.md"
        ).read_text(encoding="utf-8")
        opus_deleg_norm = " ".join(opus_deleg.split()).lower()
        self.assertNotIn("no profile score", opus_deleg_norm)
        self.assertIn("claude-sonnet-5-6:medium", opus_deleg_norm)

        expected_verify = {
            "qb-opus": ".claude/skills/verify/SKILL.md",
            "qb-fable": ".claude/skills/verify/SKILL.md",
            "qb-sol": ".agents/skills/verify/SKILL.md",
            "qb-astra": ".agents/skills/verify/SKILL.md",
            "qb-neon": ".agents/skills/verify/SKILL.md",
        }
        sonnet_key = resolve_lanes.lane_key("claude-sonnet-5-6", "medium", "claude")

        for preset in COORDINATOR_PRESETS:
            profile_text = (SKILLS_DIR / preset / "project-profile.example.md").read_text(
                encoding="utf-8"
            )
            with self.subTest(preset=preset, check="sonnet-medium-lane"):
                lanes = resolve_lanes.parse_authorized_lanes(profile_text)
                self.assertIn(sonnet_key, lanes)
                self.assertIn("coding", lanes[sonnet_key]["roles"])
                self.assertTrue(lanes[sonnet_key]["restricted_data"])

            with self.subTest(preset=preset, check="profile-rows"):
                self.assertIn("| End-to-end verification |", profile_text)
                self.assertIn("| Principles |", profile_text)
                e2e_line = next(
                    line for line in profile_text.splitlines()
                    if line.startswith("| End-to-end verification |")
                )
                self.assertIn(expected_verify[preset], e2e_line)
                self.assertNotIn("read_quota.py --write", profile_text)
                self.assertIn("read_quota.py --source all --write", profile_text)

            with self.subTest(preset=preset, check="bootstrap-asks-e2e"):
                bootstrap_path = SKILLS_DIR / preset / "references" / "cli-lanes-and-ledger.md"
                bootstrap_text = bootstrap_path.read_text(encoding="utf-8")
                step2 = re.search(r"(?m)^2\.\s+\*\*Ask which pools to enable:\*\*.*$", bootstrap_text)
                self.assertIsNotNone(step2, f"{preset} missing first-run bootstrap step 2")
                self.assertIn("end-to-end", bootstrap_text[step2.start():bootstrap_text.index("\n3. ", step2.start())])
                for part in ("Existing project:", "New or empty project:", "Never open files that look private"):
                    self.assertIn(part, bootstrap_text)

    def test_overnight_manager_rule_and_update_smoke_checks(self):
        overnight_text = (SKILLS_DIR / "qb-overnight" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("never edit deliverables directly", overnight_text)
        self.assertIn("small edits it allows", overnight_text)

        update_text = (SKILLS_DIR / "qb-update" / "SKILL.md").read_text(encoding="utf-8")
        for script in (
            "outcomes.py",
            "pool_limits.py",
            "manager_lock.py",
            "refresh.py",
            "catalogs.py",
        ):
            with self.subTest(script=script):
                self.assertIn(f'qb-benchmarks/scripts/{script}" --help', update_text)

    def test_sonnet_medium_table_agreement_and_scoped_quota_refresh(self):
        state_bytes = (REPO_ROOT / "examples" / "provider-state.json").read_bytes()
        now = resolve_lanes.parse_iso_utc("2026-11-21T16:00:00Z")

        for preset in COORDINATOR_PRESETS:
            preset_dir = SKILLS_DIR / preset
            profile_path = preset_dir / "project-profile.example.md"
            profile_text = profile_path.read_text(encoding="utf-8")
            skill_text = (preset_dir / "SKILL.md").read_text(encoding="utf-8")
            cli_ref_text = (preset_dir / "references" / "cli-lanes-and-ledger.md").read_text(
                encoding="utf-8"
            )

            with self.subTest(preset=preset, check="authorized-workers-table-lists-sonnet-medium"):
                auth_line = next(
                    line for line in profile_text.splitlines()
                    if line.startswith("| Authorized workers |")
                )
                sonnet_match = re.search(r"`Claude Sonnet 5\.6`\s*\(([^)]+)\)", auth_line)
                self.assertIsNotNone(sonnet_match, f"{preset} missing Claude Sonnet 5.6 in Authorized workers")
                efforts = sonnet_match.group(1)
                self.assertIn("`medium`", efforts, f"{preset} Authorized workers table omits Sonnet medium")
                self.assertIn("`high`", efforts, f"{preset} Authorized workers table omits Sonnet high")

                with tempfile.TemporaryDirectory() as tmp:
                    ws = Path(tmp)
                    orch = ws / ".orchestration"
                    orch.mkdir()
                    tmp_state = orch / "provider-state.json"
                    tmp_state.write_bytes(state_bytes)
                    report = resolve_lanes.resolve_from_paths(
                        workspace=ws,
                        profile_path=profile_path,
                        state_path=tmp_state,
                        role="coding",
                        restricted_data=True,
                        candidate="claude-sonnet-5-6:medium",
                        unit_size="xs",
                        unit="demo",
                        now=now,
                    )
                    self.assertTrue(report["candidate"]["dispatch_ok"])

            with self.subTest(preset=preset, check="skill-scoped-quota-refresh"):
                self.assertNotIn("authorized pools via `read_quota.py --source all --write`", skill_text)
                self.assertIn("--source codex|claude|antigravity", skill_text)

            with self.subTest(preset=preset, check="profile-scoped-quota-refresh"):
                usage_line = next(
                    line for line in profile_text.splitlines()
                    if line.startswith("| Usage and spending |")
                )
                self.assertIn(r"--source codex\|claude\|antigravity", usage_line)
                usage_cells = split_gfm_table_row(usage_line)
                self.assertEqual(len(usage_cells), 2, f"{preset} Usage and spending row split by unescaped pipe")
                self.assertIn("--source codex|claude|antigravity", usage_cells[1])
                self.assertIn("--source manual", usage_cells[1])
                self.assertIn("90%", usage_cells[1])
                self.assertIn("95%", usage_cells[1])
                self.assertIn("$0", usage_cells[1])

            with self.subTest(preset=preset, check="cli-ref-scoped-quota-refresh"):
                compact_line = next(
                    line for line in cli_ref_text.splitlines()
                    if "Compact gate & live multi-pool quota reader" in line
                )
                self.assertIn("authorized", compact_line.lower())
                self.assertIn("--source codex|claude|antigravity", compact_line)

        overnight_text = (SKILLS_DIR / "qb-overnight" / "SKILL.md").read_text(encoding="utf-8")
        with self.subTest(skill="qb-overnight", check="scoped-quota-refresh"):
            self.assertNotIn(
                "First refresh authorized pools (`python3 -I -B <skills>/qb-benchmarks/scripts/read_quota.py --source all --write`, or",
                overnight_text,
            )
            self.assertIn("--source codex|claude|antigravity", overnight_text)

    def test_skill_markdown_tables_escape_pipes(self):
        for md_path in sorted(SKILLS_DIR.rglob("*.md")):
            lines = md_path.read_text(encoding="utf-8").splitlines()
            in_fence = False
            i = 0
            while i < len(lines):
                stripped = lines[i].strip()
                if FENCE_OPEN_RE.match(stripped):
                    in_fence = not in_fence
                    i += 1
                    continue
                if not in_fence and i > 0 and is_gfm_table_separator(stripped):
                    expected_cols = len(split_gfm_table_row(stripped))
                    with self.subTest(file=str(md_path.relative_to(REPO_ROOT)), line=i):
                        self.assertEqual(len(split_gfm_table_row(lines[i - 1])), expected_cols)
                    j = i + 1
                    while j < len(lines) and "|" in lines[j] and not FENCE_OPEN_RE.match(lines[j].strip()):
                        with self.subTest(file=str(md_path.relative_to(REPO_ROOT)), line=j + 1):
                            self.assertEqual(
                                len(split_gfm_table_row(lines[j])),
                                expected_cols,
                                f"Unescaped pipe splits Markdown table row at {md_path}:{j + 1}",
                            )
                        j += 1
                    i = j
                    continue
                i += 1


if __name__ == "__main__":
    unittest.main()
