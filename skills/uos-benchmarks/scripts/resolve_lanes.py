"""Deterministically rank eligible orchestration lanes from measurements and live provider state."""

import argparse
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from itertools import combinations, groupby
import json
import math
import os
from pathlib import Path
import re
import stat
import statistics
import sys
from tempfile import NamedTemporaryFile

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from markdown_blocks import without_examples
from outcomes import MIN_UNITS, by_class, class_stats, load_outcomes, summarize, verdicts
from pace import WEEKLY_MOVE_PCT
from pool_limits import read_limits
from refresh import normalize
from state_lock import serialized_write, state_lock


SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_LANES = SKILL_DIR / "references" / "default-lanes.json"
BUNDLED_MEASUREMENTS = SKILL_DIR / "references" / "model-measurements.md"
WORKSPACE_MEASUREMENTS = Path(".orchestration/model-measurements.md")
WORKSPACE_STATE = Path(".orchestration/provider-state.json")
WORKSPACE_PROFILE = Path(".orchestration/project-profile.md")

ROLES = ("coding", "reasoning", "accuracy", "knowledge", "review")
AUTHOR_FAMILIES = ("claude", "openai", "google", "deepseek")
EQUIVALENCE_POINTS = 3.0
DIFFICULTIES = ("easy", "normal", "hard")
EASY_FLOOR = 75.0  # From this score on, a lane is good enough for easy work.
WEEKLY_STOP_PCT = 95.0
FIVE_HOUR_MOVE_PCT = 90.0
FIVE_HOUR_STOP_PCT = 95.0
SUGGEST_PROTECT_PCT = 80.0
SUGGEST_CLOSE_PCT = 90.0
OLD_EVIDENCE = timedelta(days=60)
DEFAULT_STALE_MINUTES = 5
QUOTA_WINDOWS = ("five_hour", "weekly")
QUOTA_PERIODS = {"five_hour": timedelta(hours=5), "weekly": timedelta(days=7)}
PENDING_TTL = timedelta(hours=48)
RESET_TIME_JITTER = timedelta(minutes=2)
# Lists models whose baseline rows repeat an earlier model's scores until they are measured.
PROXY_SCORES_RE = re.compile(r"<!--\s*proxy-scores:([^>]*?)-->")

UNIT_SIZES = ("xs", "s", "m", "l", "xl")
UNIT_SIZE_MULTIPLIERS = {
    "xs": 0.25,
    "s": 0.55,
    "m": 1.0,
    "l": 1.9,
    "xl": 3.2,
}
DEFAULT_BURN_PER_M = {
    "codex": {"five_hour_pct": 5.0, "weekly_pct": 2.0},
    "claude": {"five_hour_pct": 6.0, "weekly_pct": 2.5},
    "gemini": {"five_hour_pct": 4.5, "weekly_pct": 1.8},
    "deepseek": {"five_hour_pct": 2.0, "weekly_pct": 1.0},
}
FALLBACK_BURN_PER_M = {"five_hour_pct": 5.0, "weekly_pct": 2.0}

CALIBRATION_KEY = "_calibration"
PENDING_KEY = "_pending"
FINISHED_UNITS_KEY = "_finished_units"
RESERVED_STATE_KEYS = (CALIBRATION_KEY, PENDING_KEY, FINISHED_UNITS_KEY)
CALIBRATION_VERSION = 1
CALIBRATION_ALPHA = 0.35
SAFETY_MARGIN_COLD = 1.40
SAFETY_MARGIN_LOW_SAMPLES = 1.25
SAFETY_MARGIN_MIN_AUTO = 1.15
SAFETY_MARGIN_MAX_AUTO = 1.50
SAFETY_MARGIN_MIN_OVERRIDE = 1.0
SAFETY_MARGIN_MAX_OVERRIDE = 3.0
MAX_RATIO_MIN = 1.0
MAX_RATIO_MAX = 2.0
WINDOW_MARGINS = {"five_hour": "safety_margin_5h", "weekly": "safety_margin_weekly"}
HALF_COUNTER_STEP = 0.5
CALIBRATION_FRESH_DAYS = 30
CALIBRATION_OLD_DAYS = 90

POOL_ALIASES = {
    "anthropic": "claude",
    "claude": "claude",
    "openai": "codex",
    "chatgpt": "codex",
    "codex": "codex",
    "google": "gemini",
    "gemini": "gemini",
    "agy": "gemini",
    "antigravity": "gemini",
    "deepseek": "deepseek",
}

FAMILY_ALIASES = {
    "anthropic": "claude",
    "claude": "claude",
    "openai": "openai",
    "chatgpt": "openai",
    "codex": "openai",
    "google": "google",
    "gemini": "google",
    "agy": "google",
    "antigravity": "google",
    "deepseek": "deepseek",
}

HISTORICAL_MODEL_IDS = {
    "fable 5.2": "claude-fable-5-2",
    "fable-5.2": "claude-fable-5-2",
    "opus 5.5": "claude-opus-5-5",
    "opus-5.5": "claude-opus-5-5",
    "opus 5.6": "claude-opus-5-6",
    "opus-5.6": "claude-opus-5-6",
    "sonnet 5.5": "claude-sonnet-5-5",
    "sonnet-5.5": "claude-sonnet-5-5",
    "sonnet 5.6": "claude-sonnet-5-6",
    "sonnet-5.6": "claude-sonnet-5-6",
    "haiku 5.5": "claude-haiku-5-5",
    "haiku-5.5": "claude-haiku-5-5",
    "neon": "gemini-4-neon",
    "hydrogen": "gemini-4-hydrogen",
    "argon": "gemini-4-argon",
    "deepseek-flash": "deepseek-v4.1-flash-1214",
}

PROFILE_METRIC_ALIASES = {
    "coding": "coding",
    "reasoning": "reasoning",
    "accuracy": "accuracy",
    "knowledge": "knowledge",
    "knowledge-work": "knowledge",
    "knowledge_work": "knowledge",
    "knowledge work": "knowledge",
    "review": "review",
}

LATENCY_METRICS = {
    "seconds-per-task",
    "s-per-task",
    "latency-seconds",
}

ESTIMATED_LATENCY_METRICS = {
    "estimated-seconds-per-task",
}

INDEX_METRICS = {
    "index",
    "intelligence-index",
    "aa-intelligence-index",
}

MISSING_TOKENS = {"", "-", "\u2013", "\u2014", "null", "none", "n/a", "unknown"}
KNOWN_EFFORTS = {"low", "medium", "high", "xhigh", "max", "minimal", "default", "unspecified"}

WORKSPACE_DELIMITER = "<!-- workspace-measurements:v1 -->"
OBSERVATIONS_START_RE = re.compile(r"<!--\s*observations:start\s*-->")
OBSERVATIONS_RE = re.compile(
    r"<!--\s*observations:start\s*-->\s*```(?:json)?\s*\n(.*?)\n```\s*<!--\s*observations:end\s*-->",
    re.DOTALL,
)
BACKTICK_EFFORT_RE = re.compile(r"^(.*?)\s*`([^`]+)`\s*$")
PAREN_EFFORT_RE = re.compile(r"^(.*?)\s*\(([^)]+)\)\s*$")
LEADING_NUMBER_RE = re.compile(
    r"^[~*\s]*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)(.*)$"
)
RANGE_SUFFIX_RE = re.compile(r"^\s*[-\u2013\u2014]\s*[+-]?\d")
BAD_NUMBER_TAIL_RE = re.compile(r"^[.,eE\d]")
TABLE_SEP_RE = re.compile(r"^\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?$")
PROFILE_MARKER = "<!-- orchestration-lanes:v1 -->"
ROUTING_MARKER = "<!-- orchestration-routing:v1 -->"
PROFILE_LANES_RE = re.compile(r"^[ \t]*```json[ \t]*\r?\n(.*?)\r?\n[ \t]*```[ \t]*(?:\r?\n|$)", re.DOTALL)
LANE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}")
POOL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
CODEX_SEAT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
UNIT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
REQUIRED_LANE_FIELDS = {"model", "effort", "pool", "runner", "roles"}
MAX_LIMIT_LEN = 160

_ANTHROPIC_RE = re.compile(r"(?:^|[^a-z0-9])(?:claude(?=$|[^a-z])|(?:fable|opus|sonnet|haiku|mythos)(?=$|[^a-z0-9]))")
_OPENAI_RE = re.compile(r"(?:^|[^a-z0-9])(?:gpt(?=$|[^a-z])|(?:codex|o1|o3|o4|astra|sol|terra|luna)(?=$|[^a-z0-9]))")
_GOOGLE_RE = re.compile(r"(?:^|[^a-z0-9])(?:gemini(?=$|[^a-z])|(?:neon|hydrogen|argon)(?=$|[^a-z0-9]))")
_DEEPSEEK_RE = re.compile(r"(?:^|[^a-z0-9])deepseek(?=$|[^a-z])")
_ZHIPU_RE = re.compile(r"(?:^|[^a-z0-9])glm(?=$|[^a-z])")
_ALIBABA_RE = re.compile(r"(?:^|[^a-z0-9])qwen(?=$|[^a-z])")


def normalize_pool(raw):
    """Map provider/client names and aliases to canonical provider-state pool keys."""
    if not raw or not isinstance(raw, str):
        return "unknown"
    token = raw.split("/", 1)[0].strip().lower()
    if not token:
        return "unknown"
    return POOL_ALIASES.get(token, token)


def normalize_family(raw):
    """Map provider/client names and aliases to canonical model-family names."""
    if not raw or not isinstance(raw, str):
        return "unknown"
    token = raw.split("/", 1)[0].strip().lower()
    if not token:
        return "unknown"
    return FAMILY_ALIASES.get(token, token)


def canonical_model_id(model):
    """Resolve shipped benchmark aliases without guessing at other model IDs."""
    model = model.strip()
    return HISTORICAL_MODEL_IDS.get(model.lower(), model)


def normalize_state_key(raw):
    """Normalize known pool aliases without cutting namespaced model IDs at '/'."""
    key = canonical_model_id(raw).lower()
    if " / " in key:
        return normalize_pool(key)
    if "/" in key:
        left, right = (part.strip() for part in key.split("/", 1))
        left_pool = POOL_ALIASES.get(left)
        right_pool = POOL_ALIASES.get(right)
        if left_pool is not None and right_pool == left_pool:
            return left_pool
    return POOL_ALIASES.get(key, key)


def lane_key(model, effort, pool):
    return canonical_model_id(model).lower(), effort.lower(), pool



def _shared_lanes(spec):
    """Return authorized lanes and pool preferences from the shared defaults."""
    known = {"extends", "pools", "restricted_data_pools", "runners", "remove", "add"}
    if spec.get("extends") != "default" or spec.keys() - known or "pools" not in spec:
        raise ValueError('A lane object needs "extends": "default" and "pools", and allows only ' + ", ".join(sorted(known)) + ".")
    for field in ("pools", "restricted_data_pools", "remove", "add"):
        if not isinstance(spec.get(field, []), list):
            raise ValueError(f"Lane field {field} must be an array.")
    runners = spec.get("runners", {})
    if not isinstance(runners, dict):
        raise ValueError("Lane field runners must be an object of pool and runner.")
    pools = [_parse_pool_id(pool, "pool") for pool in spec["pools"]]
    restricted = {_parse_pool_id(pool, "pool") for pool in spec.get("restricted_data_pools", [])}
    if restricted - set(pools):
        raise ValueError("restricted_data_pools names a pool that is not in pools.")
    defaults = json.loads(DEFAULT_LANES.read_text(encoding="utf-8"))
    runners = {**defaults["runners"], **{_parse_pool_id(pool, "pool"): runner for pool, runner in runners.items()}}
    removed = set()
    for name in spec.get("remove", []):
        if not isinstance(name, str) or not name:
            raise ValueError("Lane field remove takes MODEL or MODEL:EFFORT names.")
        model, _, effort = name.partition(":")
        removed.add((canonical_model_id(model).lower(), effort.lower()))
    def key(row):
        return canonical_model_id(str(row.get("model"))).lower(), str(row.get("effort")).lower()
    added = spec.get("add", [])
    replaced = {key(row) for row in added if isinstance(row, dict)}
    lanes = [
        {**row, "runner": runners[row["pool"]], "restricted_data": row["pool"] in restricted}
        for row in defaults["lanes"]
        if row["pool"] in pools and key(row) not in replaced and not removed & {key(row), (key(row)[0], "")}
    ] + added
    return lanes, defaults.get("preferred_pools", {})


def parse_authorized_lanes(profile):
    """Read the explicit lane declarations from a project profile, if present."""
    profile = without_examples(profile, PROFILE_MARKER)
    if PROFILE_MARKER not in profile:
        return None
    if profile.count(PROFILE_MARKER) != 1:
        raise ValueError("Project profile requires exactly one orchestration-lanes:v1 marker.")
    match = PROFILE_LANES_RE.match(profile.split(PROFILE_MARKER, 1)[1].lstrip())
    if not match:
        raise ValueError("Place a fenced JSON lane array immediately after the orchestration-lanes:v1 marker.")
    try:
        rows = json.loads(match.group(1))
    except (json.JSONDecodeError, RecursionError) as err:
        raise ValueError(f"Invalid authorized lane JSON in project profile: {err}") from err
    preferred_pools = {}
    if isinstance(rows, dict):
        rows, preferred_pools = _shared_lanes(rows)
    if not isinstance(rows, list):
        raise ValueError("Authorized lanes must be a JSON array or an object that extends the defaults.")

    lanes = {}
    for index, row in enumerate(rows, 1):
        if (
            not isinstance(row, dict)
            or not REQUIRED_LANE_FIELDS.issubset(row)
            or row.keys() - REQUIRED_LANE_FIELDS - {"restricted_data", "family"}
        ):
            raise ValueError(f"Authorized lane {index} requires model, effort, pool, runner and roles.")
        for field in ("model", "effort", "pool"):
            pattern = POOL_ID if field == "pool" else LANE_ID
            if not isinstance(row[field], str) or not pattern.fullmatch(row[field]):
                raise ValueError(f"Authorized lane {index} has an invalid {field} ID.")
            if field == "effort" and "/" in row[field]:
                raise ValueError(f"Authorized lane {index} has an invalid effort ID.")
        runner = row["runner"]
        if not isinstance(runner, str) or not runner.strip() or any(ord(char) < 32 or ord(char) == 127 for char in runner):
            raise ValueError(f"Authorized lane {index} requires a runner name on one line.")
        roles = row["roles"]
        if (
            not isinstance(roles, list)
            or not roles
            or not all(isinstance(role, str) and role in ROLES for role in roles)
            or len(set(roles)) != len(roles)
        ):
            raise ValueError(f"Authorized lane {index} requires a non-empty list of unique supported roles.")
        restricted = row.get("restricted_data", False)
        if type(restricted) is not bool:
            raise ValueError(f"Authorized lane {index} requires a boolean restricted_data permission.")
        if "family" in row:
            _validate_family(row["family"])
        key = lane_key(row["model"], row["effort"], normalize_pool(row["pool"]))
        if key in lanes:
            raise ValueError(f"Duplicate authorized lane for {row['model']} at {row['effort']} in {row['pool']}.")
        lanes[key] = {**row, "runner": runner.strip(), "restricted_data": restricted}
        preferred = [role for role in roles if preferred_pools.get(role) == row["pool"]]
        if preferred:
            lanes[key]["preferred_roles"] = preferred
    return lanes


def parse_routing(profile):
    """Read the optional routing block of a project profile."""
    routing = {"easy_floor": EASY_FLOOR, "manager_pool": None, "easy_learning": True}
    profile = without_examples(profile, ROUTING_MARKER)
    if ROUTING_MARKER not in profile:
        return routing
    if profile.count(ROUTING_MARKER) != 1:
        raise ValueError("Project profile allows only one orchestration-routing:v1 marker.")
    match = PROFILE_LANES_RE.match(profile.split(ROUTING_MARKER, 1)[1].lstrip())
    if not match:
        raise ValueError("Place a fenced JSON object immediately after the orchestration-routing:v1 marker.")
    try:
        spec = json.loads(match.group(1))
    except (json.JSONDecodeError, RecursionError) as err:
        raise ValueError(f"Invalid routing JSON in project profile: {err}") from err
    if not isinstance(spec, dict) or spec.keys() - routing.keys():
        raise ValueError("The routing block must be a JSON object with only easy_floor, manager_pool and easy_learning.")
    if "easy_learning" in spec:
        if not isinstance(spec["easy_learning"], bool):
            raise ValueError("easy_learning must be true or false.")
        routing["easy_learning"] = spec["easy_learning"]
    if "easy_floor" in spec:
        floor = spec["easy_floor"]
        routing["easy_floor"] = None if floor is None else _validate_pct_value(floor, "easy_floor")
    if "manager_pool" in spec:
        routing["manager_pool"] = _parse_pool_id(spec["manager_pool"], "manager_pool")
    return routing


def infer_provider_from_model(model_name):
    """Best-effort provider inference when a historical table omits the Provider column."""
    low = canonical_model_id(model_name).lower()
    if _ANTHROPIC_RE.search(low):
        return "anthropic"
    if _OPENAI_RE.search(low):
        return "openai"
    if _GOOGLE_RE.search(low):
        return "google"
    if _DEEPSEEK_RE.search(low):
        return "deepseek"
    if _ZHIPU_RE.search(low):
        return "zhipu"
    if _ALIBABA_RE.search(low):
        return "alibaba"
    return "unknown"


def _infer_model_family(model):
    # A namespace can describe a host other than the model's origin.
    return normalize_family(infer_provider_from_model(model.rsplit("/", 1)[-1]))


def _validate_family(raw):
    if not isinstance(raw, str) or not POOL_ID.fullmatch(raw) or normalize_family(raw) == "unknown":
        raise ValueError(f"Invalid model family {raw!r}; expected a family ID such as claude or openai.")
    return normalize_family(raw)


def parse_iso_utc(raw, field_name="timestamp"):
    """Parse an ISO-8601 timestamp into timezone-aware UTC (Python 3.9+ compatible)."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{field_name} must be a non-empty ISO-8601 string.")
    text = raw.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Before Python 3.11, fromisoformat accepts only 3 or 6 fractional digits and an offset with a colon.
    text = re.sub(r"(:\d{2})[.,](\d+)", lambda m: f"{m.group(1)}.{m.group(2)[:6]:0<6}", text, count=1)
    text = re.sub(r"(:\d{2}(?:\.\d+)?[+-]\d{2})(\d{2})?$", lambda m: f"{m.group(1)}:{m.group(2) or '00'}", text)
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError) as err:
        raise ValueError(f"Invalid ISO-8601 {field_name}: {raw!r}") from err


def format_iso_utc(dt):
    """Format a UTC datetime as YYYY-MM-DDTHH:MM:SSZ."""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def format_iso_precise(dt):
    """Like format_iso_utc, but keep fractions so that events in the same second stay ordered."""
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_number(cell):
    """Parse a leading numeric value from a Markdown table cell, returning None when missing."""
    cleaned = cell.strip().replace("**", "").strip()
    if cleaned.lower() in MISSING_TOKENS:
        return None
    if cleaned.startswith(("-", "\u2013", "\u2014")) and not re.match(r"^-\d", cleaned):
        return None
    match = LEADING_NUMBER_RE.match(cleaned)
    if not match:
        return None
    raw_num, rest = match.group(1), match.group(2)
    if BAD_NUMBER_TAIL_RE.match(rest) or RANGE_SUFFIX_RE.match(rest):
        return None
    value = float(raw_num.replace(",", ""))
    if not math.isfinite(value):
        return None
    return 0.0 if value == 0.0 else value


def _strip_enclosing_backticks(text):
    text = text.strip()
    if len(text) >= 2 and text.startswith("`") and text.endswith("`") and "`" not in text[1:-1]:
        return text[1:-1].strip()
    return text


def parse_model_and_effort(cell):
    """Extract (model_name, effort) from routing-reference or profile-average table cells."""
    text = cell.strip()
    if len(text) >= 2 and text.startswith("`") and text.endswith("`") and "`" not in text[1:-1]:
        inner = text[1:-1].strip()
        if "/" in inner and "(" not in inner and " " not in inner:
            model_part, effort_part = inner.rsplit("/", 1)
            if effort_part.strip().lower() in KNOWN_EFFORTS:
                return model_part.strip(), effort_part.strip().lower()
        return inner, "default"

    bt_match = BACKTICK_EFFORT_RE.match(text)
    if bt_match and bt_match.group(1).strip():
        return _strip_enclosing_backticks(bt_match.group(1)), bt_match.group(2).strip().lower()

    if "/" in text and "(" not in text and " " not in text:
        model_part, effort_part = text.rsplit("/", 1)
        if effort_part.strip().lower() in KNOWN_EFFORTS:
            return _strip_enclosing_backticks(model_part), effort_part.strip().lower()

    paren_match = PAREN_EFFORT_RE.match(text)
    if paren_match:
        model_part = _strip_enclosing_backticks(paren_match.group(1))
        inner = paren_match.group(2).strip()
        low_inner = inner.lower()
        if low_inner in KNOWN_EFFORTS:
            return model_part, low_inner
        if "highest effort" in low_inner:
            return model_part, "max"
        return model_part, "unspecified"

    return _strip_enclosing_backticks(text), "unspecified"


def split_md_row(line):
    """Split a Markdown table row into stripped cell strings."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def extract_markdown_tables(text):
    """Return list of (heading, headers, rows) for all Markdown tables in text."""
    tables = []
    heading = ""
    lines = text.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            idx += 1
            continue
        if (
            "|" in line
            and idx + 1 < len(lines)
            and TABLE_SEP_RE.match(lines[idx + 1].strip())
        ):
            headers = split_md_row(line)
            idx += 2
            rows = []
            while idx < len(lines):
                row_line = lines[idx].strip()
                if not row_line or "|" not in row_line or row_line.startswith("#"):
                    break
                cells = split_md_row(row_line)
                if len(cells) >= len(headers):
                    rows.append(cells[: len(headers)])
                idx += 1
            tables.append((heading, headers, rows))
            continue
        idx += 1
    return tables


def _table_candidates(headers, rows):
    """Convert a parsed Markdown profile table into candidate dicts."""
    norm_headers = [h.strip().lower() for h in headers]
    col = {name: i for i, name in enumerate(norm_headers)}

    model_idx = None
    for key in ("model (effort)", "model / effort", "model"):
        if key in col:
            model_idx = col[key]
            break
    if model_idx is None:
        return []

    required_profiles = ("coding", "reasoning", "accuracy")
    if not all(name in col for name in required_profiles):
        return []

    provider_idx = None
    for key in ("provider / client", "provider", "pool"):
        if key in col:
            provider_idx = col[key]
            break

    knowledge_idx = col.get("knowledge work", col.get("knowledge"))
    family_idx = col.get("family")
    latency_idx = col.get("s/task", col.get("seconds/task"))
    index_idx = col.get("index", col.get("ii"))

    candidates = []
    for cells in rows:
        raw_model = cells[model_idx]
        model, effort = parse_model_and_effort(raw_model)
        if not model:
            continue
        raw_provider = cells[provider_idx] if provider_idx is not None else infer_provider_from_model(model)
        pool = normalize_pool(raw_provider)
        raw_family = cells[family_idx] if family_idx is not None else ""
        family = _validate_family(raw_family) if raw_family else _infer_model_family(model)

        profiles = {
            "coding": parse_number(cells[col["coding"]]),
            "reasoning": parse_number(cells[col["reasoning"]]),
            "accuracy": parse_number(cells[col["accuracy"]]),
            "knowledge": parse_number(cells[knowledge_idx]) if knowledge_idx is not None else None,
        }
        latency_cell = cells[latency_idx] if latency_idx is not None else ""
        latency_s = parse_number(latency_cell)
        index_val = parse_number(cells[index_idx]) if index_idx is not None else None

        candidates.append(
            {
                "model": model,
                "effort": effort,
                "pool": pool,
                "family": family,
                "family_explicit": bool(raw_family),
                "provider_label": raw_provider,
                "profiles": profiles,
                "review_override": None,
                "index": index_val,
                "latency_s": latency_s,
                "latency_kind": "estimate" if "*" in latency_cell else "measured",
                "source": "historical",
            }
        )
    return candidates


def parse_superseded_candidates(markdown_text):
    """Parse reference rows of replaced models. They count only for profiles that still authorize them."""
    for heading, headers, rows in extract_markdown_tables(markdown_text.split(WORKSPACE_DELIMITER, 1)[0]):
        if "superseded reference" in heading.lower():
            return [{**item, "proxy_score": frozenset()} for item in _table_candidates(headers, rows)]
    return []


def parse_historical_candidates(markdown_text):
    """Parse historical routing/profile tables from model-measurements.md."""
    baseline_part = markdown_text.split("<!-- workspace-measurements:v1 -->", 1)[0]
    proxy_profiles = {}  # model -> profiles carried over from an earlier model; a bare name means all of them
    for names in PROXY_SCORES_RE.findall(baseline_part):
        for name in names.split(","):
            model, _, profiles = name.strip().partition(":")
            proxy_profiles[canonical_model_id(model).lower()] = frozenset(profiles.split("+") if profiles else ROLES)
    tables = extract_markdown_tables(baseline_part)

    # Prefer the compact 'Historical routing reference' table when present because it
    # combines multi-source averages with provider/client and s/task columns.
    prioritized = []
    for heading, headers, rows in tables:
        low_heading = heading.lower()
        if "routing reference" in low_heading:
            prioritized.append((0, heading, headers, rows))
        elif "profile averages" in low_heading:
            prioritized.append((1, heading, headers, rows))
        elif "task profiles" in low_heading:
            prioritized.append((2, heading, headers, rows))
        elif "historical scores" in low_heading:
            prioritized.append((3, heading, headers, rows))
        else:
            prioritized.append((4, heading, headers, rows))

    prioritized.sort(key=lambda item: item[0])
    for _, _, headers, rows in prioritized:
        parsed = _table_candidates(headers, rows)
        if parsed:
            for item in parsed:
                item["proxy_score"] = proxy_profiles.get(canonical_model_id(item["model"]).lower(), frozenset())
            return parsed
    return []


def parse_workspace_observations(markdown_text, *, as_of=None, warnings=None):
    """Parse refreshed workspace models and measurements from <!-- observations:start --> JSON."""
    if WORKSPACE_DELIMITER in markdown_text:
        if markdown_text.count(WORKSPACE_DELIMITER) > 1:
            raise ValueError("Measurements file contains multiple workspace-measurements:v1 delimiters.")
        section = markdown_text.split(WORKSPACE_DELIMITER, 1)[1]
    else:
        section = markdown_text
    starts = OBSERVATIONS_START_RE.findall(section)
    if len(starts) > 1:
        raise ValueError("Measurements file contains multiple observations:start blocks.")
    match = OBSERVATIONS_RE.search(section)
    if not match:
        if starts:
            raise ValueError("Malformed observations block in measurements file.")
        return []
    raw_json = match.group(1).strip()
    try:
        payload = json.loads(raw_json)
    except (json.JSONDecodeError, RecursionError) as err:
        raise ValueError(f"Malformed observations JSON block in measurements file: {err}") from err
    if not isinstance(payload, dict):
        raise ValueError("Observations JSON block must be a JSON object.")

    payload.pop("catalog_audit", None)
    try:
        data = normalize(payload)
    except (TypeError, OverflowError) as err:
        raise ValueError(f"Invalid workspace observations: {err}") from err
    display_models = {}
    model_metadata = {}
    for row in data["models"]:
        mkey = row["model"].lower()
        display_models.setdefault(mkey, row["model"])
        model_metadata[mkey] = row
    variants = set()
    for row in data["benchmark_checks"]:
        mkey = row["model"].lower()
        display_models.setdefault(mkey, row["model"])
        variants.add((mkey, row["effort"].lower()))

    # Retain the exact cohort, unit, and dated source observations. An agent may
    # append distinct valid benchmarks for one model without changing its scale.
    observations = defaultdict(lambda: defaultdict(dict))
    future = set()
    for row in data["measurements"]:
        mkey = row["model"].lower()
        display_models.setdefault(mkey, row["model"])
        variant = mkey, row["effort"].lower()
        variants.add(variant)
        metric = row["metric"].lower()
        if metric in LATENCY_METRICS:
            metric = "seconds-per-task"
        elif metric in ESTIMATED_LATENCY_METRICS:
            metric = "estimated-seconds-per-task"
        elif metric in INDEX_METRICS:
            metric = "index"
        else:
            metric = PROFILE_METRIC_ALIASES.get(metric, metric)
        if metric not in (*PROFILE_METRIC_ALIASES.values(), "seconds-per-task", "estimated-seconds-per-task", "index"):
            continue
        if as_of is not None and row["date"] > as_of:
            future.add((row["model"], row["date"]))
            continue
        sources = observations[variant][metric].setdefault((row["cohort"].lower(), row["unit"]), {})
        source_key = row["source"].lower()
        prior = sources.get(source_key)
        if prior is None or row["date"] >= prior["date"]:
            sources[source_key] = row

    if future and warnings is not None:
        labels = ", ".join(f"{model} ({date})" for model, date in sorted(future))
        warnings.append(f"Ignored future workspace scores for {labels}.")
    represented_models = {mkey for mkey, _ in variants}
    variants.update((mkey, "unspecified") for mkey in model_metadata.keys() - represented_models)
    candidates = []
    for mkey, effort in sorted(variants, key=lambda pair: (display_models[pair[0]], pair[1])):
        model = display_models[mkey]
        inferred_provider = infer_provider_from_model(model)
        metadata = model_metadata.get(mkey, {})
        raw_provider = metadata.get("provider", inferred_provider)
        raw_family = metadata.get("family")
        candidates.append(
            {
                "model": model,
                "effort": effort,
                "pool": normalize_pool(raw_provider),
                "family": _validate_family(raw_family) if raw_family else _infer_model_family(model),
                "family_explicit": raw_family is not None,
                "provider_label": raw_provider or "unknown",
                "profiles": dict.fromkeys(ROLES[:-1]),
                "review_override": None,
                "latency_s": None,
                "index": None,
                "source": "workspace",
                "observations": observations[(mkey, effort)],
            }
        )
    return candidates


def _copy_candidate(item):
    copied = dict(item)
    if "profiles" in item and isinstance(item["profiles"], dict):
        copied["profiles"] = dict(item["profiles"])
    if "observations" in item and isinstance(item["observations"], dict):
        copied_obs = {}
        for metric, groups in item["observations"].items():
            copied_groups = {}
            for (cohort, unit), sources in groups.items():
                norm_group = (cohort.lower(), unit)
                target = copied_groups.setdefault(norm_group, {})
                for source, row in sources.items():
                    source_key = source.lower()
                    prev = target.get(source_key)
                    if prev is None or row["date"] >= prev["date"]:
                        target[source_key] = dict(row)
            copied_obs[metric] = copied_groups
        copied["observations"] = copied_obs
    return copied


def merge_candidates(historical, workspace):
    """Join matching variants while keeping historical and live evidence separate."""
    merged = {lane_key(item["model"], item["effort"], item["pool"]): _copy_candidate(item) for item in historical}
    for item in workspace:
        key = lane_key(item["model"], item["effort"], item["pool"])
        existing = merged.get(key)
        if existing is None:
            merged[key] = _copy_candidate(item)
            continue
        if item.get("family_explicit"):
            existing["family"] = item["family"]
            existing["family_explicit"] = True
        observations = existing.setdefault("observations", {})
        for metric, groups in item.get("observations", {}).items():
            for (cohort, unit), sources in groups.items():
                existing_sources = observations.setdefault(metric, {}).setdefault((cohort.lower(), unit), {})
                for source, row in sources.items():
                    source_key = source.lower()
                    previous = existing_sources.get(source_key)
                    if previous is None or row["date"] >= previous["date"]:
                        existing_sources[source_key] = dict(row)
    return list(merged.values())


def _groups(candidate, metric, unit):
    grouped = {}
    for (cohort, observed_unit), values in candidate.get("observations", {}).get(metric, {}).items():
        if observed_unit != unit:
            continue
        bucket = grouped.setdefault(cohort.lower(), {})
        for source, row in values.items():
            source_key = source.lower()
            prior = bucket.get(source_key)
            if prior is None or row["date"] >= prior["date"]:
                bucket[source_key] = row
    return grouped


def _role_cohorts(candidate, role):
    if role != "review":
        return _groups(candidate, role, "points").keys()
    direct = _groups(candidate, "review", "points").keys()
    accuracy = _groups(candidate, "accuracy", "points").keys()
    reasoning = _groups(candidate, "reasoning", "points").keys()
    return direct | (accuracy & reasoning)


def _mean(sources):
    return statistics.fmean(row["value"] for _, row in sorted(sources.items())) if sources else None


def _matched_sources(evidence):
    return set.intersection(*(set(rows) for rows in evidence)) if evidence else set()


def _select_comparable_group(evidence, metrics, same_family_flags=None):
    """Find the largest subset of represented candidates sharing non-empty source intersections."""
    represented = [idx for idx, row in enumerate(evidence) if all(row[metric] for metric in metrics)]
    if not represented:
        return [], {metric: set() for metric in (*metrics, "knowledge")}, []

    if len(represented) == 1:
        idx = represented[0]
        matched = {metric: set(evidence[idx][metric]) for metric in (*metrics, "knowledge")}
        return [idx], matched, []

    seen_groups = set()
    best_rank = None
    best_group = None
    best_matched = None

    if len(metrics) == 1:
        metric = metrics[0]
        all_sources = sorted(set().union(*(evidence[idx][metric].keys() for idx in represented)))
        candidate_groups = (
            tuple(idx for idx in represented if source in evidence[idx][metric])
            for source in all_sources
        )
    else:
        m0, m1 = metrics
        pairs = sorted({
            (s0, s1)
            for idx in represented
            for s0 in evidence[idx][m0]
            for s1 in evidence[idx][m1]
        })
        candidate_groups = (
            tuple(idx for idx in represented if s0 in evidence[idx][m0] and s1 in evidence[idx][m1])
            for s0, s1 in pairs
        )

    for group in candidate_groups:
        if len(group) < 2 or group in seen_groups:
            continue
        seen_groups.add(group)
        matched = {
            metric: _matched_sources([evidence[idx][metric] for idx in group])
            for metric in (*metrics, "knowledge")
        }
        if not all(matched[metric] for metric in metrics):
            continue
        if same_family_flags is not None:
            cross_count = sum(1 for idx in group if not same_family_flags[idx])
            has_cross = cross_count > 0
            cross_priority = (0 if has_cross else 1, -len(group), -cross_count)
        else:
            cross_priority = (0, -len(group), 0)
        rank = (
            *cross_priority,
            -sum(len(matched[metric]) for metric in metrics),
            -len(matched["knowledge"]),
            tuple(tuple(sorted(matched[metric])) for metric in metrics),
            tuple(sorted(matched["knowledge"])),
            group,
        )
        if best_rank is None or rank < best_rank:
            best_rank = rank
            best_group = list(group)
            best_matched = matched

    if best_group is None:
        return [], {metric: set() for metric in (*metrics, "knowledge")}, []

    comparable_set = set(best_group)
    outliers = [idx for idx in represented if idx not in comparable_set]
    return best_group, best_matched, outliers


def _shared_role_evidence(candidates, cohort, role, same_family_flags=None):
    """Choose one common scoring rubric and largest comparable source-matched group."""
    cohort_key = cohort.lower()

    def evaluate(metrics):
        evidence = [
            {metric: _groups(c, metric, "points").get(cohort_key, {}) for metric in (*metrics, "knowledge")}
            for c in candidates
        ]
        comparable, matched, outliers = _select_comparable_group(
            evidence, metrics, same_family_flags=same_family_flags
        )
        return metrics, evidence, comparable, matched, outliers

    if role == "review":
        ar_res = evaluate(("accuracy", "reasoning"))
        rev_res = evaluate(("review",))
        ar_comp = ar_res[2]
        rev_comp = rev_res[2]
        if same_family_flags is not None:
            ar_has_cross = any(not same_family_flags[idx] for idx in ar_comp)
            rev_has_cross = any(not same_family_flags[idx] for idx in rev_comp)
            if ar_comp and (not rev_comp or (ar_has_cross, len(ar_comp)) >= (rev_has_cross, len(rev_comp))):
                return ar_res
            if rev_comp:
                return rev_res
        else:
            if ar_comp and len(ar_comp) >= len(rev_comp):
                return ar_res
            if rev_comp:
                return rev_res
        return ar_res if any(row["accuracy"] and row["reasoning"] for row in ar_res[1]) else rev_res

    return evaluate((role,))


def _workspace_projection(candidate, cohort):
    """Render profiles from one cohort, and keep timing provenance for tie breaks."""
    cohort_key = cohort.lower() if cohort is not None else None
    profiles = {
        metric: _mean(_groups(candidate, metric, "points").get(cohort_key))
        for metric in ROLES[:-1]
    }
    latency_kind = None
    latency_cohort = None
    latency = None
    latency_sources = ()
    for metric, kind in (("seconds-per-task", "measured"), ("estimated-seconds-per-task", "estimate")):
        groups = _groups(candidate, metric, "seconds")
        if cohort_key is not None and cohort_key in groups:
            latency_cohort = cohort_key
            evidence = groups[cohort_key]
            latency = _mean(evidence)
            latency_sources = tuple(sorted(evidence))
            latency_kind = kind
            break
        if len(groups) == 1:
            latency_cohort, evidence = next(iter(groups.items()))
            latency = _mean(evidence)
            latency_sources = tuple(sorted(evidence))
            latency_kind = kind
            break
        if groups:
            break
    return {
        "profiles": profiles,
        "review_override": None,
        "latency_s": latency,
        "latency_kind": latency_kind,
        "latency_cohort": latency_cohort,
        "latency_sources": latency_sources,
        "index": _mean(_groups(candidate, "index", "points").get(cohort_key)),
        "source": "workspace" if candidate.get("observations") else candidate["source"],
    }


def _sources_disagree(eligible, evidence, comparable, metrics, matched, role):
    """True when two sources that measure all the score needs put different lanes first.

    In a mixed score, two sources that order any two lanes differently on one metric disagree as well.
    """
    rivals = [idx for idx in comparable if eligible[idx]["cross_family"]] or comparable
    if len(metrics) > 1:
        for metric in (*metrics, "knowledge"):
            for one, other in combinations(sorted(matched[metric]), 2):
                pairs = [(evidence[idx][metric][one]["value"], evidence[idx][metric][other]["value"]) for idx in rivals]
                if any(a[0] < b[0] and a[1] > b[1] or a[0] > b[0] and a[1] < b[1] for a, b in combinations(pairs, 2)):
                    return True
    leaders = []
    for source in set.intersection(*(matched[metric] for metric in metrics)):
        scores = {}
        for idx in rivals:
            values = {
                metric: evidence[idx][metric][source]["value"]
                for metric in (*metrics, "knowledge") if source in matched[metric]
            }
            scores[idx] = role_score({"profiles": values, "review_override": values.get("review")}, role)
        best = max(scores.values())
        leaders.append({idx for idx, score in scores.items() if score == best})
    return any(one.isdisjoint(other) for one, other in combinations(leaders, 2))


def _score_candidates(eligible, role, requested_cohort, warnings, norm_author=None):
    """Project eligible lanes into one comparable benchmark domain, and return the rows behind each score."""
    candidates = [item.pop("_candidate") for item in eligible]
    cohorts = sorted(set().union(*(_role_cohorts(candidate, role) for candidate in candidates)))
    requested_key = requested_cohort.lower() if requested_cohort is not None else None
    cohort = requested_key or (cohorts[0] if len(cohorts) == 1 else None)
    if requested_cohort is None and len(cohorts) > 1:
        warnings.append(
            f"Multiple live {role} cohorts ({', '.join(cohorts)}); using historical scores where available. "
            "Pass --cohort to select one comparable live cohort."
        )
    if cohort is None:
        return _score_candidates_from_history(eligible, candidates, role)

    same_family_flags = (
        [not item["cross_family"] for item in eligible]
        if role == "review" and norm_author and any(item["cross_family"] for item in eligible)
        else None
    )
    metrics, evidence, comparable, matched, outliers = _shared_role_evidence(
        candidates, cohort, role, same_family_flags=same_family_flags
    )
    display_cohort = requested_cohort if requested_cohort is not None else cohort
    if not comparable or not all(matched[metric] for metric in metrics):
        warnings.append(f"No matched {role} observations in live cohort '{display_cohort}'.")
        if requested_cohort is None:
            return _score_candidates_from_history(eligible, candidates, role)

    comparable_set = set(comparable)

    if role == "review" and norm_author and comparable_set:
        has_cross_family = any(item["cross_family"] for item in eligible)
        has_measured_cross = any(eligible[idx]["cross_family"] for idx in comparable_set)
        if has_cross_family and not has_measured_cross:
            if requested_cohort is None and any(
                item["cross_family"] and role_score(cand, role) is not None
                for item, cand in zip(eligible, candidates)
            ):
                warnings.append(
                    f"Live cohort '{cohort}' has only same-family review scores for author family '{norm_author}'; "
                    "falling back to historical scores so cross-family reviewers can be compared."
                )
                return _score_candidates_from_history(eligible, candidates, role)
            warnings.append(
                f"Live cohort '{display_cohort}' has no measured cross-family reviewers for author family '{norm_author}'; "
                "same-family lane cannot be recommended ahead of unmeasured cross-family reviewers."
            )

    if outliers:
        outlier_labels = ", ".join(
            f"{eligible[idx]['model']} ({eligible[idx]['effort']})" for idx in outliers
        )
        shared_sources = ", ".join(sorted(set().union(*(matched[metric] for metric in metrics))))
        warnings.append(
            f"Live cohort '{cohort}' excluded unshared-source {role} observations for {outlier_labels} "
            f"(scoring on shared source(s): {shared_sources})."
        )

    scored = metrics + (("knowledge",) if metrics == ("accuracy", "reasoning") else ())
    used_rows = {}
    for idx, (item, candidate, row) in enumerate(zip(eligible, candidates, evidence)):
        projection = _workspace_projection(candidate, cohort)
        if idx in comparable_set:
            for metric in metrics:
                common = {source: row[metric][source] for source in matched[metric]}
                if metric == "review":
                    projection["review_override"] = _mean(common)
                else:
                    projection["profiles"][metric] = _mean(common)
            if metrics == ("accuracy", "reasoning"):
                common = {source: row["knowledge"][source] for source in matched["knowledge"]}
                projection["profiles"]["knowledge"] = _mean(common)
            score = role_score(projection, role)
            used_rows[lane_key(item["model"], item["effort"], item["pool"])] = [
                row[metric][source] for metric in scored for source in sorted(matched[metric])
            ]
        else:
            score = None
        item.update(projection, score=score)
    basis = "workspace" if any(item["score"] is not None for item in eligible) else "unavailable"
    reported_cohort = cohort if basis == "workspace" else display_cohort
    return basis, reported_cohort, {
        "metrics": metrics, "matched": matched, "drop_knowledge": False, "rows": used_rows,
        "sources_disagree": _sources_disagree(eligible, evidence, comparable, metrics, matched, role),
    }


def _score_candidates_from_history(eligible, candidates, role):
    drop_knowledge = False
    if role == "review":
        review_measured = [
            cand for cand in candidates
            if cand.get("review_override") is None
            and cand["profiles"].get("accuracy") is not None
            and cand["profiles"].get("reasoning") is not None
        ]
        has_know = any(cand["profiles"].get("knowledge") is not None for cand in review_measured)
        missing_know = any(cand["profiles"].get("knowledge") is None for cand in review_measured)
        drop_knowledge = has_know and missing_know

    for item, candidate in zip(eligible, candidates):
        item.update(
            score=role_score(candidate, role, ignore_knowledge=drop_knowledge),
            latency_kind=candidate.get("latency_kind", "measured"),
            latency_cohort=None,
        )
    basis = "historical" if any(item["score"] is not None for item in eligible) else "unavailable"
    return basis, None, {
        "metrics": None, "matched": None, "drop_knowledge": drop_knowledge, "rows": {}, "sources_disagree": False,
    }


def _score_excluded(excluded, role, score_basis, score_cohort, score_meta):
    """Align excluded lane scores with the active scoring domain."""
    for item in excluded:
        cand = item.pop("_candidate")
        if score_basis == "workspace" and score_cohort is not None:
            cohort_key = score_cohort.lower()
            metrics = score_meta["metrics"]
            matched = score_meta["matched"]
            row = {
                metric: _groups(cand, metric, "points").get(cohort_key, {})
                for metric in (*metrics, "knowledge")
            }
            if all(matched[metric] and matched[metric].issubset(row[metric]) for metric in metrics):
                projection = _workspace_projection(cand, cohort_key)
                for metric in metrics:
                    common = {source: row[metric][source] for source in matched[metric]}
                    if metric == "review":
                        projection["review_override"] = _mean(common)
                    else:
                        projection["profiles"][metric] = _mean(common)
                if metrics == ("accuracy", "reasoning"):
                    if matched["knowledge"]:
                        if not matched["knowledge"].issubset(row["knowledge"]):
                            item["score"] = None
                            continue
                        common = {source: row["knowledge"][source] for source in matched["knowledge"]}
                        projection["profiles"]["knowledge"] = _mean(common)
                    else:
                        projection["profiles"]["knowledge"] = None
                item["score"] = role_score(projection, role)
                item["source"] = "workspace"
            else:
                item["score"] = None
        elif score_cohort is not None:
            item["score"] = None
        else:
            item["score"] = role_score(cand, role, ignore_knowledge=score_meta["drop_knowledge"])


def _effective_headroom(item):
    if item.get("quota_unknown"):
        return None
    if item.get("unit_size") is not None or item.get("projected_headroom_pct") is not None:
        return item.get("projected_headroom_pct")
    return item.get("headroom")


def _shared_latencies(eligible):
    """Use timings only when the lanes tied on pre-latency sort keys all have matched measurements."""
    tied = defaultdict(list)
    for item in eligible:
        key = (
            item.get("cross_family", False),
            item.get("deprioritized", False),
            item.get("stale", False),
            item.get("quota_unknown", False),
            _effective_headroom(item),
            item["score"],
        )
        tied[key].append(item)

    for (*_, score), items in tied.items():
        cohorts = {
            (item["latency_cohort"], item.get("latency_sources", ()))
            for item in items
        }
        comparable = score is not None and len(cohorts) == 1 and all(
            item["latency_s"] is not None and item["latency_kind"] == "measured" for item in items
        )
        for item in items:
            item["_comparable_latency"] = item["latency_s"] if comparable else float("inf")


def _easy_group(item, manager_pool):
    headroom = _effective_headroom(item)
    band = 0 if headroom is not None and headroom >= 50 else 1 if headroom is not None and headroom >= 25 else 2
    return not dispatch_ok(item), item["pool"] == manager_pool, band


def _learn_easy_order(eligible, floor, manager_pool, bounds):
    """Only lanes with enough evidence can exchange places. Equal bounds keep the time order."""
    groups = defaultdict(list)
    for index, item in enumerate(eligible):
        key = canonical_model_id(item["model"]).lower(), item["effort"].lower()
        if key in bounds and item["score"] is not None and item["score"] >= floor:
            group = item["protection_applies"], item["local_demotion"], _easy_group(item, manager_pool)
            groups[group].append((index, bounds[key], item))
    for entries in groups.values():
        ordered = sorted(entries, key=lambda entry: -entry[1])
        for (index, _, _), (old, _, item) in zip(entries, ordered):
            if old != index:
                item["rank_before_learning"] = old + 1
                eligible[index] = item


def _put_good_enough_first(eligible, floor, manager_pool):
    """Order the lanes that reach the easy floor by room and speed. The others keep their order behind them."""

    def group(item):
        return _easy_group(item, manager_pool)

    def measured(item):
        return item["latency_s"] is not None and item["latency_kind"] == "measured"

    def burn(item):
        estimate = item["estimated_burn"]
        return max(estimate["five_hour_pct"], estimate["weekly_pct"]) if estimate else 0.0

    good = [item for item in eligible if item["score"] is not None and item["score"] >= floor]
    timings = defaultdict(set)  # Seconds from different benchmarks do not compare.
    for item in filter(measured, good):
        timings[group(item)].add((item["latency_cohort"], item.get("latency_sources", ())))
    good.sort(key=lambda item: (
        group(item),
        item["latency_s"] if measured(item) and len(timings[group(item)]) == 1 else float("inf"),
        burn(item),
        item["model"].lower(),
        item["effort"].lower(),
        item["pool"],
    ))
    for item in good:
        if item["tier"] != "equivalent":
            item["flags"].remove(item["tier"])
            item["tier"] = "good enough"
    chosen = {id(item) for item in good}
    eligible[:] = good + [item for item in eligible if id(item) not in chosen]
    return bool(good)


def _optional_pct(entry, field):
    value = entry.get(field)
    if value is None:
        return None
    if type(value) not in (int, float):
        raise ValueError(f"Provider state field '{field}' must be a finite number or null.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"Provider state field '{field}' must be a finite number or null.")
    if value < 0 or value > 100:
        raise ValueError(f"Provider state field '{field}' must be between 0 and 100 (got {value}).")
    result = float(value)
    return 0.0 if result == 0.0 else result


def _optional_limit(entry, pool):
    value = entry.get("limit")
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or len(value) > MAX_LIMIT_LEN
        or "|" in value
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ValueError(
            f"Provider '{pool}' field 'limit' must be null or a single-line string (<= {MAX_LIMIT_LEN} chars, no '|')."
        )
    cleaned = value.strip()
    return cleaned or None


def _fmt_pct(pct):
    val = float(pct)
    return str(int(val)) if val.is_integer() else str(val)


def _fmt_proj_num(val):
    num = float(val)
    if num == 0.0:
        num = 0.0
    if round(num, 1) == num:
        return f"{num:.1f}"
    return f"{num:.2f}".rstrip("0").rstrip(".")


def _validate_stale_minutes(stale_minutes):
    if type(stale_minutes) is not int or stale_minutes < 0:
        raise ValueError(f"stale_minutes must be a non-negative integer (got {stale_minutes!r}).")
    return stale_minutes


def _validate_unit_size(unit_size):
    if not isinstance(unit_size, str):
        raise ValueError(f"unit_size must be one of {', '.join(UNIT_SIZES)} (got {unit_size!r}).")
    norm = unit_size.strip().lower()
    if norm not in UNIT_SIZE_MULTIPLIERS:
        raise ValueError(f"unit_size must be one of {', '.join(UNIT_SIZES)} (got {unit_size!r}).")
    return norm


def _validate_safety_margin(safety_margin):
    if type(safety_margin) not in (int, float):
        raise ValueError(
            f"safety_margin must be a finite number between {SAFETY_MARGIN_MIN_OVERRIDE:g} "
            f"and {SAFETY_MARGIN_MAX_OVERRIDE:g} (got {safety_margin!r})."
        )
    try:
        val = float(safety_margin)
    except OverflowError as err:
        raise ValueError(f"safety_margin is out of range: {safety_margin!r}") from err
    if not math.isfinite(val) or val < SAFETY_MARGIN_MIN_OVERRIDE or val > SAFETY_MARGIN_MAX_OVERRIDE:
        raise ValueError(
            f"safety_margin must be between {SAFETY_MARGIN_MIN_OVERRIDE:g} "
            f"and {SAFETY_MARGIN_MAX_OVERRIDE:g} (got {safety_margin!r})."
        )
    return round(val, 4)


def _validate_pct_value(value, field_name):
    if type(value) not in (int, float):
        raise ValueError(f"{field_name} must be a finite number between 0 and 100 (got {value!r}).")
    try:
        num = float(value)
    except OverflowError as err:
        raise ValueError(f"{field_name} is out of range: {value!r}") from err
    if not math.isfinite(num) or num < 0.0 or num > 100.0:
        raise ValueError(f"{field_name} must be between 0 and 100 (got {value!r}).")
    return 0.0 if num == 0.0 else num


def _validate_nonneg_float(value, field_name, *, max_value=None):
    if type(value) not in (int, float):
        raise ValueError(f"{field_name} must be a finite non-negative number (got {value!r}).")
    try:
        num = float(value)
    except OverflowError as err:
        raise ValueError(f"{field_name} is out of range: {value!r}") from err
    if not math.isfinite(num) or num < 0.0:
        raise ValueError(f"{field_name} must be a finite non-negative number (got {value!r}).")
    if max_value is not None and num > max_value:
        raise ValueError(f"{field_name} must be <= {max_value} (got {value!r}).")
    return 0.0 if num == 0.0 else num


def _validate_nonneg_int(value, field_name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer (got {value!r}).")
    return value


def model_burn_weight(model, effort="medium"):
    """Deterministic burn multiplier for cold-start and pool-level estimation."""
    low_model = (model or "").strip().lower()
    low_effort = (effort or "medium").strip().lower()
    tokens = set(re.findall(r"[a-z0-9]+", low_model))
    if "mythos" in tokens or "fable" in tokens:
        return 1.7
    if "astra" in tokens:
        return 1.6
    if "opus" in tokens and low_effort in ("high", "xhigh", "max"):
        return 1.2
    if "sol" in tokens and low_effort in ("xhigh", "max"):
        return 1.2
    if "sonnet" in tokens:
        return 0.65
    if "hydrogen" in tokens:
        return 0.55
    if "terra" in tokens or "luna" in tokens:
        return 0.5
    if "haiku" in tokens or "flash" in tokens:
        return 0.25
    return 1.0


def calibration_lane_key(provider, model, effort="medium"):
    """Canonical lowercased calibration lane key '<provider>/<model>/<effort>'."""
    pool = normalize_pool(provider)
    canon_model = canonical_model_id(str(model)).lower()
    norm_effort = str(effort or "medium").strip().lower() or "medium"
    return f"{pool}/{canon_model}/{norm_effort}"


def _parse_calibration_lane_key(raw_key):
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise ValueError(f"Invalid calibration lane key: {raw_key!r}.")
    text = raw_key.strip()
    first = text.find("/")
    last = text.rfind("/")
    if first <= 0 or last <= first + 1 or last >= len(text) - 1:
        raise ValueError(
            f"Calibration lane key {raw_key!r} must use '<provider>/<model>/<effort>' format."
        )
    provider_part = text[:first].strip()
    model_part = text[first + 1 : last].strip()
    effort_part = text[last + 1 :].strip()
    if not provider_part or not model_part or not effort_part:
        raise ValueError(
            f"Calibration lane key {raw_key!r} must use '<provider>/<model>/<effort>' format."
        )
    return calibration_lane_key(provider_part, model_part, effort_part)


def empty_calibration():
    """Return a fresh empty calibration structure."""
    return {
        "version": CALIBRATION_VERSION,
        "alpha": CALIBRATION_ALPHA,
        "lanes": {},
        "pools": {},
    }


def _window_calibration(raw_windows, entry, label):
    """Read the sample count, max ratio and last sample time that each window keeps.

    Files up to v3.1.0 share them. A window with a learned value inherits them, one without starts at zero.
    """
    raw_windows = {} if raw_windows is None else raw_windows
    if not isinstance(raw_windows, dict):
        raise ValueError(f"'{label}.windows' must be a JSON object.")
    windows = {}
    for window in QUOTA_WINDOWS:
        name = f"{label}.windows.{window}"
        item = raw_windows.get(window)
        if item is None:
            learned = entry.get(f"{window}_per_m") is not None or any(
                size.get(f"{window}_pct") is not None for size in (entry.get("by_size") or {}).values()
            )
            item = entry if learned else {}
        if not isinstance(item, dict):
            raise ValueError(f"'{name}' must be a JSON object.")
        max_ratio, updated_at = item.get("max_ratio"), item.get("updated_at")
        windows[window] = {
            "samples": _validate_nonneg_int(item.get("samples", 0), f"{name}.samples"),
            "max_ratio": 1.0 if max_ratio is None else _validate_nonneg_float(max_ratio, f"{name}.max_ratio"),
            "updated_at": (
                None if updated_at is None else format_iso_utc(parse_iso_utc(updated_at, f"{name}.updated_at"))
            ),
        }
    return windows


def _date_calibration_windows(lanes, pools):
    """Give undated windows the latest sample time known for the same pool and window."""
    entries = [(key.split("/", 1)[0], entry) for key, entry in lanes.items()] + list(pools.items())
    dates = {}
    for pool, entry in entries:
        for window, record in entry["windows"].items():
            dates[pool, window] = max(dates.get((pool, window), ""), record["updated_at"] or "")
    for pool, entry in entries:
        for window, record in entry["windows"].items():
            if record["samples"] and record["updated_at"] is None:
                record["updated_at"] = dates[pool, window] or None


def parse_calibration(raw_state):
    """Extract and validate optional '_calibration' section from raw provider-state dict."""
    if raw_state is None:
        return empty_calibration()
    if not isinstance(raw_state, dict):
        raise ValueError("provider-state.json must contain a JSON object.")
    raw_cal = raw_state.get(CALIBRATION_KEY)
    if raw_cal is None:
        return empty_calibration()
    if not isinstance(raw_cal, dict):
        raise ValueError(f"'{CALIBRATION_KEY}' must be a JSON object.")

    version = raw_cal.get("version", CALIBRATION_VERSION)
    if type(version) is not int or version != CALIBRATION_VERSION:
        raise ValueError(
            f"'{CALIBRATION_KEY}.version' must be integer {CALIBRATION_VERSION} (got {version!r})."
        )

    alpha_raw = raw_cal.get("alpha", CALIBRATION_ALPHA)
    alpha = _validate_nonneg_float(alpha_raw, f"'{CALIBRATION_KEY}.alpha'")
    if alpha <= 0.0 or alpha > 1.0:
        raise ValueError(f"'{CALIBRATION_KEY}.alpha' must be in (0, 1] (got {alpha_raw!r}).")

    raw_lanes = raw_cal.get("lanes", {})
    if not isinstance(raw_lanes, dict):
        raise ValueError(f"'{CALIBRATION_KEY}.lanes' must be a JSON object.")

    lanes = {}
    for raw_key, entry in raw_lanes.items():
        if not isinstance(entry, dict):
            raise ValueError(f"Calibration lane entry for {raw_key!r} must be a JSON object.")
        norm_key = _parse_calibration_lane_key(raw_key)
        if norm_key in lanes:
            raise ValueError(f"Conflicting calibration lane entries normalize to '{norm_key}'.")

        samples = _validate_nonneg_int(entry.get("samples", 0), f"{CALIBRATION_KEY}.lanes[{raw_key}].samples")
        five_hour_per_m = (
            _validate_nonneg_float(
                entry["five_hour_per_m"], f"{CALIBRATION_KEY}.lanes[{raw_key}].five_hour_per_m"
            )
            if entry.get("five_hour_per_m") is not None
            else None
        )
        weekly_per_m = (
            _validate_nonneg_float(
                entry["weekly_per_m"], f"{CALIBRATION_KEY}.lanes[{raw_key}].weekly_per_m"
            )
            if entry.get("weekly_per_m") is not None
            else None
        )
        max_ratio_raw = entry.get("max_ratio", 1.0)
        max_ratio = (
            _validate_nonneg_float(max_ratio_raw, f"{CALIBRATION_KEY}.lanes[{raw_key}].max_ratio")
            if max_ratio_raw is not None
            else 1.0
        )

        raw_by_size = entry.get("by_size", {})
        if not isinstance(raw_by_size, dict):
            raise ValueError(f"'{CALIBRATION_KEY}.lanes[{raw_key}].by_size' must be a JSON object.")
        by_size = {}
        for raw_size, size_entry in raw_by_size.items():
            norm_size = _validate_unit_size(raw_size)
            if norm_size in by_size:
                raise ValueError(f"Duplicate by_size key '{norm_size}' in calibration lane '{norm_key}'.")
            if not isinstance(size_entry, dict):
                raise ValueError(
                    f"'{CALIBRATION_KEY}.lanes[{raw_key}].by_size[{raw_size}]' must be a JSON object."
                )
            bs_samples = _validate_nonneg_int(
                size_entry.get("samples", 0),
                f"{CALIBRATION_KEY}.lanes[{raw_key}].by_size[{raw_size}].samples",
            )
            bs_5h = (
                _validate_pct_value(
                    size_entry["five_hour_pct"],
                    f"{CALIBRATION_KEY}.lanes[{raw_key}].by_size[{raw_size}].five_hour_pct",
                )
                if size_entry.get("five_hour_pct") is not None
                else None
            )
            bs_wk = (
                _validate_pct_value(
                    size_entry["weekly_pct"],
                    f"{CALIBRATION_KEY}.lanes[{raw_key}].by_size[{raw_size}].weekly_pct",
                )
                if size_entry.get("weekly_pct") is not None
                else None
            )
            by_size[norm_size] = {
                "samples": bs_samples,
                "five_hour_pct": bs_5h,
                "weekly_pct": bs_wk,
            }

        updated_at = entry.get("updated_at")
        if updated_at is not None:
            updated_at = format_iso_utc(
                parse_iso_utc(updated_at, f"{CALIBRATION_KEY}.lanes[{raw_key}].updated_at")
            )

        lanes[norm_key] = {
            "samples": samples,
            "five_hour_per_m": five_hour_per_m,
            "weekly_per_m": weekly_per_m,
            "max_ratio": max_ratio,
            "by_size": by_size,
            "updated_at": updated_at,
        }
        lanes[norm_key]["windows"] = _window_calibration(
            entry.get("windows"), lanes[norm_key], f"{CALIBRATION_KEY}.lanes[{raw_key}]"
        )

    raw_pools = raw_cal.get("pools", {})
    if not isinstance(raw_pools, dict):
        raise ValueError(f"'{CALIBRATION_KEY}.pools' must be a JSON object.")

    pools = {}
    for raw_pool, entry in raw_pools.items():
        if not isinstance(raw_pool, str) or not raw_pool.strip() or not isinstance(entry, dict):
            raise ValueError(f"Calibration pool entry for {raw_pool!r} must be a JSON object.")
        norm_pool = normalize_pool(raw_pool)
        if norm_pool == "unknown":
            raise ValueError(f"Invalid calibration pool key: {raw_pool!r}.")
        if norm_pool in pools:
            raise ValueError(f"Conflicting calibration pool entries normalize to '{norm_pool}'.")

        samples = _validate_nonneg_int(entry.get("samples", 0), f"{CALIBRATION_KEY}.pools[{raw_pool}].samples")
        five_hour_per_m = (
            _validate_nonneg_float(
                entry["five_hour_per_m"], f"{CALIBRATION_KEY}.pools[{raw_pool}].five_hour_per_m"
            )
            if entry.get("five_hour_per_m") is not None
            else None
        )
        weekly_per_m = (
            _validate_nonneg_float(
                entry["weekly_per_m"], f"{CALIBRATION_KEY}.pools[{raw_pool}].weekly_per_m"
            )
            if entry.get("weekly_per_m") is not None
            else None
        )
        max_ratio_raw = entry.get("max_ratio", 1.0)
        max_ratio = (
            _validate_nonneg_float(max_ratio_raw, f"{CALIBRATION_KEY}.pools[{raw_pool}].max_ratio")
            if max_ratio_raw is not None
            else 1.0
        )
        updated_at = entry.get("updated_at")
        if updated_at is not None:
            updated_at = format_iso_utc(
                parse_iso_utc(updated_at, f"{CALIBRATION_KEY}.pools[{raw_pool}].updated_at")
            )

        pools[norm_pool] = {
            "samples": samples,
            "five_hour_per_m": five_hour_per_m,
            "weekly_per_m": weekly_per_m,
            "max_ratio": max_ratio,
            "updated_at": updated_at,
        }
        pools[norm_pool]["windows"] = _window_calibration(
            entry.get("windows"), pools[norm_pool], f"{CALIBRATION_KEY}.pools[{raw_pool}]"
        )
    _date_calibration_windows(lanes, pools)

    return {
        "version": version,
        "alpha": alpha,
        "lanes": lanes,
        "pools": pools,
    }


def _auto_safety_margin(samples, max_ratio):
    if samples <= 0:
        return SAFETY_MARGIN_COLD
    if samples < 3:
        return SAFETY_MARGIN_LOW_SAMPLES
    bounded = min(SAFETY_MARGIN_MAX_AUTO, max(SAFETY_MARGIN_MIN_AUTO, float(max_ratio or 1.0)))
    return round(bounded, 2)


def _calibration_trust(updated_at, now):
    """Weight of a learned value: 1 up to 30 days after its last sample, then halved every 60 days.

    A value without any date counts as 90 days old. Without a current time, age is not applied.
    """
    if now is None:
        return 1.0
    if updated_at is None:
        return 0.5
    days = (_evaluation_time(now) - parse_iso_utc(updated_at)).total_seconds() / 86400
    half_life = CALIBRATION_OLD_DAYS - CALIBRATION_FRESH_DAYS
    return 1.0 if days <= CALIBRATION_FRESH_DAYS else 0.5 ** ((days - CALIBRATION_FRESH_DAYS) / half_life)


def _aged(value, cold, trust):
    return trust * value + (1.0 - trust) * cold


def estimate_burn(
    provider,
    model,
    effort,
    unit_size,
    *,
    calibration=None,
    safety_margin=None,
    now=None,
):
    """Estimate five-hour and weekly quota burn for one unit using calibration or cold-start priors.

    Each window has its own margin. safety_margin is the larger one. Pass now to let old calibration fade.
    """
    norm_size = _validate_unit_size(unit_size)
    margin_override = _validate_safety_margin(safety_margin) if safety_margin is not None else None
    pool = normalize_pool(provider)
    mult = UNIT_SIZE_MULTIPLIERS[norm_size]
    weight = model_burn_weight(model, effort)
    defaults = DEFAULT_BURN_PER_M.get(pool.partition(":")[0], FALLBACK_BURN_PER_M)
    cold = {
        "five_hour_pct": defaults["five_hour_pct"] * weight * mult,
        "weekly_pct": defaults["weekly_pct"] * weight * mult,
    }

    cal = calibration if isinstance(calibration, dict) else empty_calibration()
    cal_lanes = cal.get("lanes") or {}
    cal_pools = cal.get("pools") or {}

    lkey = calibration_lane_key(pool, model, effort)
    lane_entry = cal_lanes.get(lkey)
    pool_entry = cal_pools.get(pool)

    has_pool = bool(
        isinstance(pool_entry, dict)
        and pool_entry.get("samples", 0) > 0
        and (
            pool_entry.get("five_hour_per_m") is not None
            or pool_entry.get("weekly_per_m") is not None
        )
    )

    def pool_or_cold(pct_field, per_m_field):
        if has_pool and pool_entry.get(per_m_field) is not None:
            return pool_entry[per_m_field] * weight * mult
        return cold[pct_field]

    by_size_entry = (
        (lane_entry.get("by_size") or {}).get(norm_size)
        if isinstance(lane_entry, dict)
        else None
    )
    has_by_size = bool(
        isinstance(by_size_entry, dict)
        and by_size_entry.get("samples", 0) > 0
        and (
            by_size_entry.get("five_hour_pct") is not None
            or by_size_entry.get("weekly_pct") is not None
        )
    )
    has_lane = bool(
        isinstance(lane_entry, dict)
        and lane_entry.get("samples", 0) > 0
        and (
            has_by_size
            or lane_entry.get("five_hour_per_m") is not None
            or lane_entry.get("weekly_per_m") is not None
        )
    )

    if has_lane:
        samples = int(lane_entry["samples"])
        if has_by_size:
            source = "lane_exact"
            bs_samples = int(by_size_entry["samples"])
            estimates = {}
            for pct_field, per_m_field in (
                ("five_hour_pct", "five_hour_per_m"),
                ("weekly_pct", "weekly_per_m"),
            ):
                bs_val = by_size_entry.get(pct_field)
                per_m_val = lane_entry.get(per_m_field)
                scaled_val = per_m_val * mult if per_m_val is not None else None
                if bs_samples >= 2:
                    if bs_val is not None:
                        estimates[pct_field] = bs_val
                    elif scaled_val is not None:
                        estimates[pct_field] = scaled_val
                    else:
                        estimates[pct_field] = pool_or_cold(pct_field, per_m_field)
                else:
                    if bs_val is not None and scaled_val is not None:
                        estimates[pct_field] = 0.65 * bs_val + 0.35 * scaled_val
                    elif bs_val is not None:
                        estimates[pct_field] = bs_val
                    elif scaled_val is not None:
                        estimates[pct_field] = scaled_val
                    else:
                        estimates[pct_field] = pool_or_cold(pct_field, per_m_field)
            est_5h = estimates["five_hour_pct"]
            est_weekly = estimates["weekly_pct"]
        else:
            source = "lane_scaled"
            est_5h = (
                lane_entry["five_hour_per_m"] * mult
                if lane_entry.get("five_hour_per_m") is not None
                else pool_or_cold("five_hour_pct", "five_hour_per_m")
            )
            est_weekly = (
                lane_entry["weekly_per_m"] * mult
                if lane_entry.get("weekly_per_m") is not None
                else pool_or_cold("weekly_pct", "weekly_per_m")
            )
    elif has_pool:
        source = "pool_scaled"
        samples = int(pool_entry["samples"])
        est_5h = (
            pool_entry["five_hour_per_m"] * weight * mult
            if pool_entry.get("five_hour_per_m") is not None
            else cold["five_hour_pct"]
        )
        est_weekly = (
            pool_entry["weekly_per_m"] * weight * mult
            if pool_entry.get("weekly_per_m") is not None
            else cold["weekly_pct"]
        )
    else:
        source = "cold_start"
        samples = 0
        est_5h = cold["five_hour_pct"]
        est_weekly = cold["weekly_pct"]

    # Age and margin follow the entry that supplied each window's estimate.
    burn = {"five_hour": est_5h, "weekly": est_weekly}
    margins = {}
    for window in QUOTA_WINDOWS:
        pct_field, per_m_field = f"{window}_pct", f"{window}_per_m"
        if has_lane and (
            lane_entry.get(per_m_field) is not None
            or (has_by_size and by_size_entry.get(pct_field) is not None)
        ):
            entry = lane_entry
        elif has_pool and pool_entry.get(per_m_field) is not None:
            entry = pool_entry
        else:
            margins[window] = SAFETY_MARGIN_COLD
            continue
        record = _window_calibration(entry.get("windows"), entry, CALIBRATION_KEY)[window]
        trust = _calibration_trust(record["updated_at"], now)
        burn[window] = _aged(burn[window], cold[pct_field], trust)
        margins[window] = _auto_safety_margin(record["samples"], record["max_ratio"])
        if trust <= 0.5:
            margins[window] = max(margins[window], SAFETY_MARGIN_LOW_SAMPLES)
    if margin_override is not None:
        margins = dict.fromkeys(QUOTA_WINDOWS, margin_override)
    out_5h = round(float(burn["five_hour"]), 2)
    out_weekly = round(float(burn["weekly"]), 2)
    return {
        "unit_size": norm_size,
        "five_hour_pct": 0.0 if out_5h == 0.0 else out_5h,
        "weekly_pct": 0.0 if out_weekly == 0.0 else out_weekly,
        "safety_margin": max(margins.values()),
        **{field: margins[window] for window, field in WINDOW_MARGINS.items()},
        "source": source,
        "samples": samples,
    }


def _default_file_mode():
    mask = os.umask(0o022)
    os.umask(mask)
    return 0o666 & ~mask


def _write_json_atomic(path, payload):
    """Atomically write JSON to path, preserving mode/umask and rejecting symlinks."""
    target = Path(path)
    if target.is_symlink() or target.parent.is_symlink():
        raise ValueError(f"Refusing to write provider state through symlink: {target}")
    if target.exists() and target.is_dir():
        raise ValueError(f"Provider state path is a directory: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.parent.is_symlink():
        raise ValueError(f"Refusing to write provider state through symlink parent: {target.parent}")
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else _default_file_mode()
    contents = json.dumps(payload, indent=2, ensure_ascii=True, allow_nan=False) + "\n"
    handle = NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False)
    temp = Path(handle.name)
    try:
        with handle:  # Windows can neither replace nor delete a file that is still open.
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        if target.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink: {target}")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _validate_unit_id(unit_id):
    if not isinstance(unit_id, str) or not unit_id.strip():
        raise ValueError(f"unit ID must be a non-empty string (got {unit_id!r}).")
    cleaned = unit_id.strip()
    if not UNIT_ID.fullmatch(cleaned) or any(ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in cleaned):
        raise ValueError(f"Invalid unit ID: {unit_id!r}.")
    return cleaned


def parse_candidate_spec(raw):
    """Parse MODEL:EFFORT candidate specification (splitting on the last ':')."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("--candidate must use MODEL:EFFORT format (e.g. claude-opus-5-6:medium).")
    text = raw.strip()
    if ":" not in text or any(ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in text):
        raise ValueError(f"Invalid --candidate {raw!r}; expected MODEL:EFFORT.")
    model_part, effort_part = text.rsplit(":", 1)
    model_clean = model_part.strip()
    effort_clean = effort_part.strip().lower()
    if not model_clean or not effort_clean:
        raise ValueError(f"Invalid --candidate {raw!r}; expected MODEL:EFFORT.")
    return model_clean, effort_clean


def _parse_pool_id(raw, field):
    if not isinstance(raw, str) or not POOL_ID.fullmatch(raw) or normalize_pool(raw) == "unknown":
        raise ValueError(f"Invalid {field} {raw!r}; expected a pool ID.")
    return normalize_pool(raw)


def _parse_account(raw):
    account = raw.lower() if isinstance(raw, str) else ""
    if not _is_codex_account(account):
        raise ValueError("--account must use the codex-<name> account ID from codex_pool.py.")
    return account


def _is_codex_account(pool):
    return pool.startswith("codex-") and CODEX_SEAT_ID.fullmatch(pool[len("codex-"):]) is not None


def preserve_window_metadata(entry, window):
    """Keep legacy observation metadata before a writer touches shared fields."""
    entry.setdefault(f"{window}_observed_at", entry.get("observed_at"))
    entry.setdefault(f"{window}_source_time", entry.get("source_time", entry.get("observed_at")))
    entry.setdefault(f"{window}_source_stale", entry.get("source_stale", False))
    entry.setdefault(f"{window}_origin", entry.get("origin"))
    entry.setdefault(f"{window}_resets_at", entry.get("resets_at"))


def _quota_observation(entry, window):
    observed_at = entry.get(f"{window}_observed_at", entry.get("observed_at"))
    if f"{window}_observed_at" in entry:
        source_time = entry.get(f"{window}_source_time", observed_at)
    else:
        source_time = entry.get(f"{window}_source_time", entry.get("source_time", observed_at))
    observation = {
        "pct": _optional_pct(entry, f"{window}_pct"),
        "source_time": source_time,
        "resets_at": entry.get(f"{window}_resets_at", entry.get("resets_at")),
    }
    if entry.get(f"{window}_origin", entry.get("origin")) == "session_log":
        observation["read_at"] = observed_at
    return observation


def _covers_completion(snapshot, observation, finish, *, own_account=True):
    """True when a reading includes everything the unit used.

    Codex logs its last quota event shortly before it exits. When the log is read after the exit
    and its latest event falls within the run, no later usage by the unit can be missing. That holds
    only for the unit's own account: another account's log says nothing about this unit's last event.
    """
    measured = _quota_time(observation.get("source_time"))
    if measured is None:
        return False
    if measured >= finish:
        return True
    if not own_account:
        return False
    read = _quota_time(observation.get("read_at"))
    began = _quota_time(snapshot.get("started_at") or snapshot.get("created_at"))
    return read is not None and read >= finish and began is not None and measured >= began


def _quota_time(value):
    try:
        return parse_iso_utc(value)
    except ValueError:
        return None


def _window_reset(start, end):
    """Return True when a new quota period began between two observations.

    Providers recompute the reset time on every response, so the same period is
    reported with small differences. Only a larger move means a new period.
    """
    start_time = _quota_time(start.get("source_time"))
    end_time = _quota_time(end.get("source_time"))
    start_reset = _quota_time(start.get("resets_at"))
    end_reset = _quota_time(end.get("resets_at"))
    return bool(start_reset and (
        (end_reset is not None and abs(end_reset - start_reset) > RESET_TIME_JITTER)
        or (start_time is not None and end_time is not None and start_time < start_reset <= end_time)
    ))


def _finished_units(state):
    finished = state.get(FINISHED_UNITS_KEY, {})
    if not isinstance(finished, dict):
        raise ValueError(f"{FINISHED_UNITS_KEY} must be a JSON object keyed by unit ID.")
    return finished


def record_unit_status(state, unit_id, status):
    """Keep the terminal ID without retaining the released attempt snapshot."""
    finished = _finished_units(state)
    finished.setdefault(_validate_unit_id(unit_id), status)
    state[FINISHED_UNITS_KEY] = finished


def validate_pending_timestamps(pending):
    """Validate timestamps in both dispatch snapshots and legacy audit markers."""
    def _check_opt_ts(value, label, allow_empty=False):
        if value is None or (allow_empty and isinstance(value, str) and not value.strip()):
            return
        parse_iso_utc(value, label)

    def object_field(entry, field, label):
        value = entry.get(field, {})
        if not isinstance(value, dict):
            raise ValueError(f"{label}.{field} must be a JSON object.")
        return value

    def check_observation(observation, label, *, check_observed_at=False):
        if not isinstance(observation, dict):
            raise ValueError(f"{label} must be a JSON object.")
        _check_opt_ts(observation.get("source_time"), f"{label}.source_time")
        _check_opt_ts(observation.get("read_at"), f"{label}.read_at")
        _check_opt_ts(observation.get("resets_at"), f"{label}.resets_at", allow_empty=True)
        if check_observed_at:
            _check_opt_ts(observation.get("observed_at"), f"{label}.observed_at")

    if pending is None:
        return
    if not isinstance(pending, dict):
        raise ValueError(f"'{PENDING_KEY}' must be a JSON object keyed by unit ID.")
    for uid, entry in pending.items():
        if not isinstance(entry, dict):
            continue
        label = f"{PENDING_KEY}.{uid}"
        for field in ("created_at", "observed_at", "started_at", "finished_at"):
            _check_opt_ts(entry.get(field), f"{label}.{field}")
        for field in ("observations", "window_endpoints"):
            for window, observation in object_field(entry, field, label).items():
                check_observation(observation, f"{label}.{field}.{window}", check_observed_at=True)
        for scope, windows in object_field(entry, "reservations", label).items():
            scope_label = f"{label}.reservations.{scope}"
            if not isinstance(windows, dict):
                raise ValueError(f"{scope_label} must be a JSON object.")
            for window, reservation in windows.items():
                field = f"{scope_label}.{window}"
                check_observation(reservation, field)
                check_observation(object_field(reservation, "baseline", field), f"{field}.baseline")
                for source_time in object_field(reservation, "auto_credits", field):
                    parse_iso_utc(source_time, f"{field}.auto_credits key")
        groups = object_field(entry, "window_overlaps", label)
        overlaps = [(f"{label}.window_overlaps.{window}", group) for window, group in groups.items()]
        if "overlap" in entry:
            overlaps.append((f"{label}.overlap", object_field(entry, "overlap", label)))
        for field, group in overlaps:
            if not isinstance(group, dict):
                raise ValueError(f"{field} must be a JSON object.")
            for window, observation in object_field(group, "observations", field).items():
                check_observation(observation, f"{field}.observations.{window}")
            check_observation(object_field(group, "last_observation", field), f"{field}.last_observation")


def parse_pending(raw_state):
    """Extract and validate optional '_pending' unit snapshots from raw provider-state dict."""
    if raw_state is None:
        return {}
    if not isinstance(raw_state, dict):
        raise ValueError("provider-state.json must contain a JSON object.")
    _finished_units(raw_state)
    raw_pending = raw_state.get(PENDING_KEY)
    if raw_pending is None:
        return {}
    validate_pending_timestamps(raw_pending)

    out = {}
    for raw_uid, entry in raw_pending.items():
        uid = _validate_unit_id(raw_uid)
        if not isinstance(entry, dict):
            raise ValueError(f"Pending snapshot for unit {raw_uid!r} must be a JSON object.")
        if "account_unverified" in entry and type(entry["account_unverified"]) is not bool:
            raise ValueError(f"Invalid account_unverified flag for unit '{uid}'.")
        raw_pool = entry.get("pool")
        if not isinstance(raw_pool, str) or not raw_pool.strip():
            raise ValueError(f"Pending snapshot for unit '{uid}' is missing 'pool'.")
        pool = normalize_pool(raw_pool)
        if pool == "unknown" or not (POOL_ID.fullmatch(pool) or _is_codex_account(pool) or accounts.named(pool)):
            raise ValueError(f"Pending snapshot for unit '{uid}' has invalid pool {raw_pool!r}.")
        raw_model = entry.get("model")
        if not isinstance(raw_model, str) or not raw_model.strip() or any(
            ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in raw_model
        ):
            raise ValueError(f"Pending snapshot for unit '{uid}' has invalid model {raw_model!r}.")
        raw_effort = entry.get("effort")
        if not isinstance(raw_effort, str) or not raw_effort.strip() or any(
            ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in raw_effort
        ):
            raise ValueError(f"Pending snapshot for unit '{uid}' has invalid effort {raw_effort!r}.")
        norm_size = _validate_unit_size(entry.get("unit_size"))
        obs_raw = entry.get("observed_at")
        obs_iso = (
            format_iso_utc(parse_iso_utc(obs_raw, f"{PENDING_KEY}[{uid}].observed_at"))
            if obs_raw is not None
            else None
        )
        for field in ("request", "window_status"):
            if field in entry and not isinstance(entry[field], dict):
                raise ValueError(f"{PENDING_KEY}[{uid}].{field} must be a JSON object.")
        for window, endpoint in entry.get("window_endpoints", {}).items():
            if window not in QUOTA_WINDOWS:
                raise ValueError(f"Invalid saved observation for '{uid}'.")
            parse_iso_utc(endpoint.get("source_time"), f"{uid}.{window}.source_time")
            _validate_pct_value(endpoint.get("pct"), f"{uid}.{window}.pct")
        for scope, windows in entry.get("reservations", {}).items():
            for window in QUOTA_WINDOWS:
                if window not in windows:
                    continue
                observation = windows[window]
                _validate_pct_value(observation.get("pct"), "reserved observation")
                _validate_nonneg_float(observation.get("remaining"), "reservation remaining")
                if "settled" in observation and type(observation["settled"]) is not bool:
                    raise ValueError(f"Invalid settlement flag for '{uid}' in {scope!r}/{window}.")
                if "baseline" in observation:
                    _validate_pct_value(observation["baseline"].get("pct"), "reservation baseline")
                for amount in observation.get("auto_credits", {}).values():
                    _validate_nonneg_float(amount, "reservation credit amount")
        percentages = {}
        for window in QUOTA_WINDOWS:
            observation = entry.get("observations", {}).get(window, {})
            field = f"{window}_pct"
            baseline = entry.get(field, observation.get("pct"))
            percentages[field] = (
                _validate_pct_value(baseline, f"{PENDING_KEY}[{uid}].{field}") if baseline is not None else None
            )
            if entry.get("window_status", {}).get(window, "pending") not in (
                "pending", "learned", "skipped", "unmeasurable",
            ):
                raise ValueError(f"Invalid calibration status for unit '{uid}' in {window}.")
        groups = entry.get("window_overlaps", {})
        if any(window not in QUOTA_WINDOWS for window in groups):
            raise ValueError(f"Invalid window overlaps for unit '{uid}'.")
        overlap_groups = list(groups.values())
        if "overlap" in entry:
            overlap_groups.append(entry["overlap"])
        for overlap in overlap_groups:
            if (
                not isinstance(overlap.get("id"), str)
                or not isinstance(overlap.get("observations"), dict)
                or _validate_nonneg_float(overlap.get("weight"), "overlap weight") <= 0.0
            ):
                raise ValueError(f"Invalid overlap group for unit '{uid}'.")
            completed = overlap.get("completed_units", [])
            if not isinstance(completed, list) or any(not isinstance(value, str) for value in completed):
                raise ValueError(f"Invalid overlap completed_units for unit '{uid}'.")
            _validate_nonneg_float(overlap.get("completed_weight", 0.0), "overlap completed_weight")
            for flag in ("reset_occurred", "unverified"):
                if flag in overlap and type(overlap[flag]) is not bool:
                    raise ValueError(f"Invalid overlap {flag} flag for unit '{uid}'.")
            recorded = overlap.get("window_recorded", {})
            if not isinstance(recorded, dict) or any(
                window not in QUOTA_WINDOWS or type(value) is not bool for window, value in recorded.items()
            ):
                raise ValueError(f"Invalid overlap window_recorded flags for unit '{uid}'.")
        out[uid] = {
            **entry,
            "pool": pool,
            "model": raw_model.strip(),
            "effort": raw_effort.strip().lower(),
            "unit_size": norm_size,
            **percentages,
            "observed_at": obs_iso,
        }
    _restore_missing_overlaps(out)
    return out


def _burn_window_status(snapshot):
    status = snapshot.get("window_status", {})
    observations = snapshot.get("observations", {})
    return {
        window: "unmeasurable" if snapshot.get(f"{window}_pct", observations.get(window, {}).get("pct")) is None
        else status.get(window, "pending")
        for window in QUOTA_WINDOWS
    }


def _expired_pending(snapshot, now):
    created = _quota_time(snapshot.get("created_at"))
    return created is not None and now - created >= PENDING_TTL


def _apply_reservation_credit(item, amount, source_time=None):
    reflected = min(amount, item["remaining"])
    item["remaining"] = round(item["remaining"] - reflected, 4)
    if reflected and source_time is not None:
        credits = item.setdefault("auto_credits", {})
        credits[source_time] = round(credits.get(source_time, 0.0) + reflected, 4)
    return reflected


def _during_reservation(observed, start, created):
    return start is not None and start < observed and (created is None or created <= observed)


def _consume_auto_credit(credits, time, amount):
    balance = round(credits[time] - amount, 4)
    if balance:
        credits[time] = balance
    else:
        del credits[time]


def _claim_reservation_credit(item, siblings, start, created, latest, amount):
    """Settle a confirmed burn against quota use already reflected in the pool."""
    def eligible(source_time):
        observed = parse_iso_utc(source_time)
        return observed <= latest and _during_reservation(observed, start, created)

    left = amount
    own_credits = item.get("auto_credits", {})
    for time, used in list(own_credits.items()):
        if left and eligible(time):
            attributed = min(used, left)
            _consume_auto_credit(own_credits, time, attributed)
            left = round(left - attributed, 4)
    for sibling in siblings:
        credits = sibling.get("auto_credits", {})
        for time, used in list(credits.items()):
            if not left or not item["remaining"]:
                return left
            if eligible(time):
                restored = _apply_reservation_credit(item, min(used, left))
                sibling["remaining"] = round(sibling["remaining"] + restored, 4)
                left = round(left - restored, 4)
                _consume_auto_credit(credits, time, restored)
    return left


def _same_account(provider_states, pool, other):
    """True when both quota entries are known to be measured from one account."""
    accounts = [provider_states.get(name, {}).get("account") for name in (pool, other)]
    return accounts[0] is not None and accounts[0] == accounts[1]


def _reconcile_reservations(
    pending, provider_states, now, *, priority_unit=None, confirmed_windows=(), before_by_window=None,
    reset_windows=(), cancelled_unit=None,
):
    """Apply each newly observed increase once and return the outstanding quota."""
    groups = defaultdict(list)
    updated = {}
    for uid, snap in pending.items():
        if _expired_pending(snap, now):
            continue
        reservations = {}
        for pool, windows in snap.get("reservations", {}).items():
            reservations[pool] = {}
            for window, reading in windows.items():
                if window not in QUOTA_WINDOWS:
                    reservations[pool][window] = reading
                    continue
                item = dict(reading)
                if "auto_credits" in item:
                    item["auto_credits"] = dict(item["auto_credits"])
                reservations[pool][window] = item
                groups[(pool, window)].append((uid, item))
        if reservations:
            updated[uid] = {**snap, "reservations": reservations}

    totals = defaultdict(dict)
    for (pool, window), items in groups.items():
        current = provider_states.get(pool, {}).get("observations", {}).get(window)
        # All active reservations share the last reconciled quota observation.
        prior = items[-1][1]
        prior_time = _quota_time(prior.get("source_time"))
        current_time = _quota_time(current.get("source_time")) if current and current["pct"] is not None else None
        active = {uid: item for uid, item in items if uid != cancelled_unit}
        advanced = current_time is not None and current_time <= now and (prior_time is None or current_time > prior_time)
        used = 0.0
        if advanced and prior_time is not None:
            if window in reset_windows or _window_reset(prior, current):
                for _, item in items:
                    item.pop("auto_credits", None)
            else:
                used = max(0.0, round(current["pct"] - prior["pct"], 4))

        # A unit can only claim a reading taken after its baseline and during its attempt.
        # Preserve its original baseline when advancing the shared watermark.
        starts = {}
        for uid, item in active.items():
            baseline = item.get("baseline", item)
            start = _quota_time(baseline.get("source_time"))
            created = _quota_time(pending[uid].get("created_at"))
            starts[uid] = (start, created)
            if advanced and "baseline" not in item:
                item["baseline"] = {key: item.get(key) for key in ("pct", "source_time", "resets_at")}

        # A home measurement can finish calibration while a shared constraint
        # still has no post-dispatch reading. Settle that constraint only once
        # its own counter advances, even if the next operation is another gate.
        settling = {}
        if window in confirmed_windows and priority_unit in active:
            settling[priority_unit] = active[priority_unit]
        delayed = {
            uid: item for uid, item in active.items()
            if pool != pending[uid]["pool"] and not item.get("settled")
            and _burn_window_status(pending[uid])[window] != "pending"
            and current_time is not None and current_time <= now
            and pending[uid].get("finished_at") is not None
            and _covers_completion(
                pending[uid], current, parse_iso_utc(pending[uid]["finished_at"]),
                own_account=_same_account(provider_states, pool, pending[uid]["pool"]),
            )
            and (prior_time is None or prior_time <= current_time)
            and _during_reservation(current_time, *starts[uid])
        }
        settling.update(delayed)

        def distribute(amount, source_time):
            observed = parse_iso_utc(source_time)
            for uid, item in active.items():
                if uid not in settling and amount > 0.0 and _during_reservation(observed, *starts[uid]):
                    amount = round(amount - _apply_reservation_credit(item, amount, source_time), 4)

        if cancelled_unit is not None:
            cancelled = dict(items).get(cancelled_unit, {})
            for time, amount in cancelled.get("auto_credits", {}).items():
                distribute(amount, time)

        for finishing, priority in settling.items():
            if (
                window not in reset_windows and current_time is not None and current_time <= now
                and _during_reservation(current_time, *starts[finishing])
                and (prior_time is None or prior_time <= current_time)
            ):
                baseline = priority.get("baseline", priority)
                if not _window_reset(baseline, current):
                    before = baseline["pct"]
                    if pool == pending[finishing]["pool"] and finishing == priority_unit:
                        before = (before_by_window or {}).get(window, before)
                    amount = max(0.0, round(current["pct"] - before, 4))
                    siblings = [item for uid, item in active.items() if uid != finishing]
                    start, created = starts[finishing]
                    left = _claim_reservation_credit(priority, siblings, start, created, current_time, amount)
                    used = round(used - _apply_reservation_credit(priority, min(used, left)), 4)
                    for time, amount in priority.pop("auto_credits", {}).items():
                        distribute(amount, time)

            if finishing in delayed:
                priority["settled"] = True
                priority["remaining"] = 0.0
                priority.pop("auto_credits", None)

        if advanced:
            if used:
                distribute(used, current_time.isoformat())
            for item in active.values():
                item.update(current)
        totals[pool][window] = sum(item["remaining"] for item in active.values())
    return {**pending, **updated}, totals


def _burn_reconcile_stale_minutes(raw_state, now):
    # Burn recording accepts older post-unit observations. Keep the parser's
    # source-stale, future, reset and supported-window checks in effect.
    minutes = DEFAULT_STALE_MINUTES
    for entry in raw_state.values():
        for window in QUOTA_WINDOWS:
            origin = entry.get(f"{window}_origin", entry.get("origin"))
            stamp = _quota_observation(entry, window)["source_time"]
            if origin == "session_log":
                stamp = entry.get(f"{window}_observed_at", entry.get("observed_at"))
            observed = _quota_time(stamp)
            if observed is not None:
                minutes = max(minutes, math.ceil((now - observed).total_seconds() / 60))
    return minutes


def _update_burn_estimate(entry, field, observation, alpha, half_step):
    previous = entry.get(field)
    if previous is not None or observation > 0.0:
        value = observation if previous is None else alpha * observation + (1.0 - alpha) * previous
        if observation == 0.0:
            # Counters are whole percent and may lag, so zero means less than they show, not free.
            value = max(value, min(previous, half_step))
        entry[field] = round(value, 4)


def _update_max_ratio(entry, actual, expected):
    if expected is not None and expected > 0.0:
        ratio = min(MAX_RATIO_MAX, actual / expected)
        entry["max_ratio"] = round(max(entry.get("max_ratio", 1.0), ratio, MAX_RATIO_MIN), 4)


def _learn_window(entry, window, delta, weight, expected, cold_per_m, alpha, now, unit_size=None):
    """Fold one measured delta into a lane's or pool's estimate and confidence for a window."""
    per_m_field, pct_field = f"{window}_per_m", f"{window}_pct"
    if delta > 0.0:
        record = entry["windows"][window]
        trust = _calibration_trust(record["updated_at"], now)
        if trust < 1.0:
            # The new date applies to every stored value, so write down what their age has cost them.
            if entry.get(per_m_field) is not None:
                entry[per_m_field] = _aged(entry[per_m_field], cold_per_m, trust)
            for size, bucket in entry.get("by_size", {}).items():
                if bucket[pct_field] is not None:
                    bucket[pct_field] = round(
                        _aged(bucket[pct_field], cold_per_m * UNIT_SIZE_MULTIPLIERS[size], trust), 4)
        if trust <= 0.5:
            record.update(samples=0, max_ratio=1.0)
        record["samples"] += 1
        record["updated_at"] = format_iso_utc(now)
        _update_max_ratio(record, delta, expected)
        _update_max_ratio(entry, delta, expected)
    _update_burn_estimate(entry, per_m_field, delta / weight, alpha, HALF_COUNTER_STEP / weight)
    if unit_size is not None:
        _update_burn_estimate(entry["by_size"][unit_size], pct_field, delta, alpha, HALF_COUNTER_STEP)


def _evaluation_time(now):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        return parse_iso_utc(now, "now")
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    raise ValueError(f"Invalid now timestamp: {now!r}.")


def _completion_boundary(snapshot, finished_at, now):
    saved = _quota_time(snapshot.get("finished_at"))
    finish = parse_iso_utc(finished_at, "finished_at") if finished_at is not None else saved
    created = _quota_time(snapshot.get("created_at"))
    if finish is not None and (finish > now or (created is not None and finish < created)):
        raise ValueError("Completion must be between unit creation and burn recording.")
    if saved is not None and saved != finish:
        raise ValueError("Cannot change a recorded completion time.")
    return saved, finish


def _release_shared(path, unit_id):
    if path.parts[-2:] == WORKSPACE_STATE.parts:
        import shared_quota

        shared_quota.release(path.parent.parent, unit_id, cancelled=True)


def _finish_shared(path, unit_id, finished_at):
    if path.parts[-2:] == WORKSPACE_STATE.parts:
        import shared_quota

        shared_quota.update(path.parent.parent, unit_id, "finished", finished_at)


@serialized_write(lambda state_path, **kwargs: state_path)
def record_burn(
    state_path,
    *,
    workspace=None,
    unit=None,
    provider=None,
    model=None,
    effort=None,
    unit_size=None,
    before_5h=None,
    after_5h=None,
    before_weekly=None,
    after_weekly=None,
    reset_occurred=False,
    finished_at=None,
    now=None,
    alpha=None,
):
    """Record an observed post-unit burn sample into provider-state.json atomically."""
    if type(reset_occurred) is not bool:
        raise ValueError("reset_occurred must be a boolean.")

    unit_id = _validate_unit_id(unit) if unit is not None else None

    eval_now = _evaluation_time(now)
    now_iso = format_iso_precise(eval_now)

    s_path = Path(state_path)
    if s_path.is_symlink() or s_path.parent.is_symlink():
        raise ValueError(f"Refusing to read or write provider state through symlink: {s_path}")
    if s_path.exists():
        if s_path.is_dir():
            raise ValueError(f"Provider state path is a directory: {s_path}")
        try:
            raw_state = json.loads(s_path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, RecursionError) as err:
            raise ValueError(f"Invalid JSON in {s_path}: {err}") from err
        if not isinstance(raw_state, dict):
            raise ValueError("provider-state.json must contain a JSON object keyed by pool name.")
    else:
        if unit_id is not None:
            raise ValueError(f"Provider state file does not exist: {s_path}")
        raw_state = {}

    pending_map = parse_pending(raw_state)
    snap = None
    if unit_id is not None:
        snap = pending_map.get(unit_id)
        if snap is None:
            status = _finished_units(raw_state).get(unit_id)
            detail = f" Terminal status: {status}." if status is not None else ""
            raise ValueError(f"No pending burn snapshot found for unit '{unit_id}' in {s_path}.{detail}")
        eff_provider = provider if provider is not None else snap["pool"]
        eff_model = model if model is not None else snap["model"]
        eff_effort = effort if effort is not None else snap["effort"]
        eff_unit_size = unit_size if unit_size is not None else snap["unit_size"]
    else:
        eff_provider = provider
        eff_model = model
        eff_effort = effort if effort is not None else "medium"
        eff_unit_size = unit_size

    if not isinstance(eff_provider, str) or not eff_provider.strip():
        raise ValueError("provider must be a non-empty string.")
    pool = normalize_pool(eff_provider)
    if pool in accounts.POOLS:
        if snap and snap.get("route_pool") == pool:
            pool = snap["pool"]
        elif snap is None:
            if workspace is None and s_path.parts[-2:] == WORKSPACE_STATE.parts:
                workspace = s_path.parent.parent
            if workspace is not None:
                pool = accounts.selections(accounts.load(workspace)).get(pool, pool)
    if pool == "unknown" or not (POOL_ID.fullmatch(pool) or _is_codex_account(pool) or accounts.named(pool)):
        raise ValueError(f"Invalid provider ID: {eff_provider!r}.")

    if not isinstance(eff_model, str) or not eff_model.strip() or any(
        ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in eff_model
    ):
        raise ValueError(f"Invalid model ID: {eff_model!r}.")
    clean_model = eff_model.strip()

    if not isinstance(eff_effort, str) or not eff_effort.strip() or any(
        ord(ch) < 32 or ord(ch) == 127 or ch == "|" for ch in eff_effort
    ):
        raise ValueError(f"Invalid effort value: {eff_effort!r}.")
    norm_effort = eff_effort.strip().lower()

    norm_size = _validate_unit_size(eff_unit_size)
    if snap is not None and (
        pool, canonical_model_id(clean_model).lower(), norm_effort, norm_size
    ) != (
        snap["pool"], canonical_model_id(snap["model"]).lower(), snap["effort"], snap["unit_size"]
    ):
        raise ValueError(f"Unit '{unit_id}' identity mismatch for burn recording.")
    if snap is not None and _expired_pending(snap, eval_now):
        raise ValueError(f"Unit '{unit_id}' has expired.")
    if snap is not None:
        created = _quota_time(snap.get("created_at"))
        if created is not None and eval_now < created:
            raise ValueError(f"Burn recording time precedes creation of unit '{unit_id}'.")

    if finished_at is not None and snap is None:
        raise ValueError("--finished-at requires a pending unit.")
    if snap is not None:
        saved_finish, finish = _completion_boundary(snap, finished_at, eval_now)

    # Validate provider keys and find the entries relevant to this burn.
    reservation_scopes = snap.get("reservations", {}) if snap is not None else {}
    seen_keys = {}
    target_provider_key = None
    for raw_key, entry in raw_state.items():
        if raw_key in RESERVED_STATE_KEYS:
            continue
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ValueError(f"Invalid provider-state entry for key {raw_key!r}.")
        norm_key = normalize_state_key(raw_key)
        if not isinstance(entry, dict) and (snap is None or norm_key == pool or norm_key in reservation_scopes):
            raise ValueError(f"Invalid provider-state entry for key {raw_key!r}.")
        if norm_key in seen_keys:
            raise ValueError(
                f"Conflicting provider-state entries for '{norm_key}': "
                f"{seen_keys[norm_key]!r} and {raw_key!r} normalize to the same key."
            )
        seen_keys[norm_key] = raw_key
        if norm_key == pool:
            target_provider_key = raw_key

    cur_entry = raw_state[target_provider_key] if target_provider_key is not None else {}
    if snap is None:
        if (before_5h is None) != (after_5h is None):
            raise ValueError("Both before_5h and after_5h must be provided together.")
        if (before_weekly is None) != (after_weekly is None):
            raise ValueError("Both before_weekly and after_weekly must be provided together.")
        if before_5h is None and before_weekly is None:
            raise ValueError("At least one metric pair (before_5h/after_5h or before_weekly/after_weekly) is required.")

    cal = parse_calibration(raw_state)
    if alpha is not None:
        if type(alpha) not in (int, float) or not math.isfinite(float(alpha)):
            raise ValueError("alpha must be a finite number in (0, 1].")
        eff_alpha = float(alpha)
        if eff_alpha <= 0.0 or eff_alpha > 1.0:
            raise ValueError(f"alpha must be in (0, 1] (got {alpha!r}).")
        cal["alpha"] = eff_alpha
    else:
        eff_alpha = cal["alpha"]

    mult = UNIT_SIZE_MULTIPLIERS[norm_size]
    weight = model_burn_weight(clean_model, norm_effort)
    lkey = calibration_lane_key(pool, clean_model, norm_effort)
    if "/" in norm_effort or _parse_calibration_lane_key(lkey) != lkey:
        raise ValueError(f"Model {clean_model!r} and effort {norm_effort!r} cannot form a calibration key.")

    # Capture prior estimates before updating calibration so max_ratio compares actual vs prior.
    prev_lane_est = estimate_burn(pool, clean_model, norm_effort, norm_size, calibration=cal, now=eval_now)
    prev_pool_entry = cal["pools"].get(pool)
    defaults = DEFAULT_BURN_PER_M.get(pool.partition(":")[0], FALLBACK_BURN_PER_M)
    prev_pool_est = {}
    for pct_field, per_m_field in (
        ("five_hour_pct", "five_hour_per_m"),
        ("weekly_pct", "weekly_per_m"),
    ):
        if isinstance(prev_pool_entry, dict) and prev_pool_entry.get(per_m_field) is not None:
            record = prev_pool_entry["windows"][pct_field.replace("_pct", "")]
            trust = _calibration_trust(record["updated_at"], eval_now)
            prev_pool_est[pct_field] = _aged(prev_pool_entry[per_m_field], defaults[pct_field], trust) * weight * mult
        else:
            prev_pool_est[pct_field] = defaults[pct_field] * weight * mult

    warnings = []
    skipped_windows = []
    valid_deltas = {}
    deltas_report = {"five_hour_pct": None, "weekly_pct": None}
    confirmed_windows = set()
    manual_readings = {}
    window_status = _burn_window_status(snap) if snap is not None else {}
    # Windows learned from a zero delta, which counted no sample. Older snapshots counted every learned window.
    zero_windows = snap.get("zero_windows", []) if snap is not None else []
    if not isinstance(zero_windows, list):
        raise ValueError(f"{PENDING_KEY}[{unit_id}].zero_windows must be a JSON array.")
    counted_windows = {
        window for window, status in window_status.items() if status == "learned" and window not in zero_windows
    }
    overlaps = dict(_window_overlaps(snap)) if snap else {}
    # A peer's cancellation can record the pool sample after this unit confirms a window.
    prior_pool_learned = bool(counted_windows) or any(
        group.get("sample_recorded") and group.get("window_recorded", {}).get(window)
        for window, group in overlaps.items()
    )
    account_unverified = bool(snap and snap.get("account_unverified"))
    overlap_pending = set()
    deferred_overlaps = {}
    for window, group in list(overlaps.items()):
        expired_weight = 0.0
        has_peer = expired_started = False
        for uid, entry in pending_map.items():
            other = _window_overlaps(entry).get(window)
            if uid == unit_id or not other or other["id"] != group["id"]:
                continue
            if _expired_pending(entry, eval_now) and uid in group.get("completed_units", []):
                expired_started = True  # Its confirmed share of the reading keeps its weight.
            elif _expired_pending(entry, eval_now):
                expired_weight += _attempt_weight(entry)
                expired_started = expired_started or _was_started(entry)
            else:
                has_peer = True
                if _burn_window_status(entry)[window] == "pending":
                    overlap_pending.add(window)
        if expired_weight:
            # Pruning adjusts stored weights separately.
            group = _reduce_overlap_weight(group, expired_weight, mult * weight, solo=not (has_peer or expired_started))
            if group:
                overlaps[window] = group
            else:
                del overlaps[window]
    prior_lane_learned = any(window not in overlaps for window in counted_windows)
    prior_lane = cal["lanes"].get(lkey, {})

    readings = (
        ("five_hour", "5h", before_5h, after_5h),
        ("weekly", "weekly", before_weekly, after_weekly),
    )
    for window, option, explicit_before, explicit_after in readings:
        pct_field = f"{window}_pct"
        before_val, after_val = explicit_before, explicit_after
        endpoint = snap.get("window_endpoints", {}).get(window) if snap else None
        if snap is not None:
            if window_status[window] != "pending":
                continue
            if before_val is None:
                before_val = snap[pct_field]
            if after_val is None:
                after_val = endpoint["pct"] if endpoint else _optional_pct(cur_entry, pct_field)
            if after_val is None:
                if explicit_before is not None:
                    raise ValueError(
                        f"before_{pct_field} was provided without after_{pct_field} "
                        f"and no live {pct_field} reading exists for '{pool}'."
                    )
                warnings.append(
                    f"Pending snapshot '{unit_id}' had {pct_field}={_fmt_num(before_val)}%, "
                    f"but current provider state for '{pool}' has no live {pct_field} reading."
                )
                continue
        if before_val is None:
            continue
        before_val = _validate_pct_value(before_val, f"before_{option}")
        after_val = _validate_pct_value(after_val, f"after_{option}")
        start = {}
        end = dict(endpoint) if endpoint else _quota_observation(cur_entry, window)
        if explicit_after is not None:
            end["source_time"] = now_iso
            end["pct"] = after_val
            manual_readings[window] = after_val
        if snap is not None:
            start = snap.get("observations", {}).get(window) or _quota_observation(snap, window)
        is_reset = bool(reset_occurred or (start and _window_reset(start, end)))
        if snap is not None:
            if explicit_after is None:
                start_time = _quota_time(start.get("source_time"))
                end_time = _quota_time(end.get("source_time"))
                began = _quota_time(snap.get("started_at") or snap.get("created_at"))
                source_stale = False if endpoint else cur_entry.get(
                    f"{window}_source_stale", cur_entry.get("source_stale", False)
                )
                if (
                    end_time is None or start_time is None or not start_time < end_time <= eval_now
                    or (began is not None and end_time < began) or source_stale is not False
                    or (finish is not None and not _covers_completion(snap, end, finish))
                ):
                    warnings.append(f"Awaiting a new observation for {pct_field}.")
                    continue
                start_reset = _quota_time(start.get("resets_at"))
                real_reset = bool(
                    reset_occurred
                    or (start_reset is not None and end_time >= start_reset)
                    or after_val < before_val
                )
                if endpoint is None and finish is None and end_time < eval_now and not real_reset:
                    res_item = reservation_scopes.get(pool, {}).get(window)
                    res_remaining = res_item.get("remaining", 0.0) if isinstance(res_item, dict) else 0.0
                    res_baseline = res_item.get("baseline", res_item) if isinstance(res_item, dict) else None
                    baseline_pct = res_baseline.get("pct") if isinstance(res_baseline, dict) else None
                    if baseline_pct is None:
                        baseline_pct = before_val
                    observed_inc = max(0.0, round(after_val - baseline_pct, 4))
                    if res_remaining > 0.0 and observed_inc == 0.0:
                        warnings.append(
                            f"Awaiting a post-completion observation for {pct_field} "
                            "(pass --finished-at if the worker finished before the latest reading)."
                        )
                        continue
        confirmed_windows.add(window)
        if snap is not None:
            window_status[window] = "skipped"
        overlap = overlaps.get(window)
        if overlap is not None:
            # A drop below this unit's own baseline, or below a reading that a peer already
            # confirmed, is a reset even when it stays above the group's older baseline.
            last = overlap.get("last_observation", {})
            is_reset = is_reset or (before_val is not None and after_val < before_val) or (
                (_quota_time(last.get("source_time")) or eval_now) <= (_quota_time(end.get("source_time")) or eval_now)
                and last.get("pct") is not None and after_val < last["pct"]
            )
        if overlap is not None and (window in overlap_pending or account_unverified):
            deferred_reset = is_reset
            deferred_overlaps[window] = (end, deferred_reset)
        if account_unverified or (overlap is not None and overlap.get("unverified")):
            skipped_windows.append(pct_field)
            warnings.append(
                f"account attribution changed after unit start; skipped calibration update for {pct_field}."
            )
            continue
        if overlap is not None and window not in overlap_pending:
            start = overlap["observations"].get(window, start)
            before_val = start.get("pct")
            is_reset = is_reset or overlap.get("reset_occurred") or _window_reset(start, end)
        if is_reset:
            skipped_windows.append(pct_field)
            warnings.append(
                f"{'reset_occurred set' if reset_occurred else 'window reset detected'}; "
                f"skipped calibration update for {pct_field}."
            )
            continue
        if before_val is None or window in overlap_pending:
            continue
        if after_val < before_val:
            skipped_windows.append(pct_field)
            warnings.append(
                f"window reset detected; skipped calibration update for {pct_field} "
                f"(before={_fmt_num(before_val)}%, after={_fmt_num(after_val)}%; live state updated)."
            )
            continue
        delta = round(after_val - before_val, 4)
        if delta == 0.0:
            delta = 0.0
        deltas_report[pct_field] = delta
        per_m_field = f"{window}_per_m"
        prior = (prev_pool_entry or {}) if overlap is not None else prior_lane
        if delta > 0.0 or prior.get(per_m_field) is not None:
            valid_deltas[pct_field] = delta
            if snap is not None:
                window_status[window] = "learned"
                if delta == 0.0:
                    zero_windows = [*zero_windows, window]

    if overlap_pending & confirmed_windows:
        warnings.append("Consumption overlaps another unit with an unresolved window. Model calibration was skipped.")

    shared = {f"{window}_pct": group for window, group in overlaps.items()}
    lane_deltas = {field: delta for field, delta in valid_deltas.items() if field not in shared}
    if valid_deltas:
        pool_cal = cal["pools"].setdefault(pool, {
            "samples": 0, "five_hour_per_m": None, "weekly_per_m": None, "max_ratio": 1.0,
            "windows": _window_calibration(None, {}, CALIBRATION_KEY),
        })
        if not prior_pool_learned and any(
            delta > 0.0 and not shared.get(field, {}).get("sample_recorded") for field, delta in valid_deltas.items()
        ):
            pool_cal["samples"] += 1
        pool_cal["updated_at"] = now_iso
        for pct_field, delta in valid_deltas.items():
            pool_weight = shared[pct_field]["weight"] if pct_field in shared else mult * weight
            _learn_window(
                pool_cal, pct_field.replace("_pct", ""), delta, pool_weight,
                prev_pool_est[pct_field] * pool_weight / (mult * weight), defaults[pct_field], eff_alpha, eval_now,
            )
        if lane_deltas:
            lane = cal["lanes"].setdefault(lkey, {
                "samples": 0, "five_hour_per_m": None, "weekly_per_m": None, "max_ratio": 1.0, "by_size": {},
                "windows": _window_calibration(None, {}, CALIBRATION_KEY),
            })
            sampled = any(delta > 0.0 for delta in lane_deltas.values())
            if sampled and not prior_lane_learned:
                lane["samples"] += 1
            lane["updated_at"] = now_iso
            size_bucket = lane["by_size"].setdefault(norm_size, {"samples": 0, "five_hour_pct": None, "weekly_pct": None})
            if sampled and not prior_lane_learned:
                size_bucket["samples"] += 1
            for pct_field, delta in lane_deltas.items():
                _learn_window(
                    lane, pct_field.replace("_pct", ""), delta, mult, prev_lane_est[pct_field],
                    defaults[pct_field] * weight, eff_alpha, eval_now, norm_size,
                )

    updated_state = dict(raw_state)
    if target_provider_key is None:
        target_provider_key = pool
        live_entry = {
            "status": "up",
            "down_until": None,
            "limit": None,
            "five_hour_pct": None,
            "weekly_pct": None,
            "resets_at": None,
            "observed_at": now_iso,
        }
    else:
        live_entry = dict(raw_state[target_provider_key])

    for window in QUOTA_WINDOWS:
        preserve_window_metadata(live_entry, window)
        if window in manual_readings:
            stored = _quota_time(live_entry.get(f"{window}_source_time", live_entry.get("source_time")))
            read = _quota_time(live_entry.get(f"{window}_observed_at", live_entry.get("observed_at")))
            pct = live_entry.get(f"{window}_pct")
            conflict = stored == eval_now and isinstance(pct, (int, float)) and pct > manual_readings[window]
            if (stored is not None and (stored > eval_now or conflict) and (read is None or stored <= read)
                    and not live_entry.get(f"{window}_source_stale", live_entry.get("source_stale"))):
                # As in read_quota.py: a newer reading, or the higher one of the same time, stays.
                warnings.append(f"Kept the newer stored {window}_pct reading of '{pool}'.")
                del manual_readings[window]
                continue
            live_entry[f"{window}_pct"] = manual_readings[window]
            live_entry[f"{window}_observed_at"] = now_iso
            live_entry[f"{window}_source_time"] = now_iso
            live_entry[f"{window}_source_stale"] = False
            live_entry[f"{window}_origin"] = "manual"
    observation_written = bool(manual_readings)
    if observation_written:
        live_entry["observed_at"] = now_iso
    else:
        live_entry = cur_entry
    updated_state[target_provider_key] = live_entry

    if valid_deltas:
        updated_state[CALIBRATION_KEY] = cal

    pending_windows = [window for window, status in window_status.items() if status == "pending"]
    pending_scopes = {}
    pending_cleared = pending_changed = False
    if snap is not None:
        reconcile_raw = {target_provider_key: live_entry}
        for scope in reservation_scopes:
            if scope in seen_keys:
                raw_key = seen_keys[scope]
                reconcile_raw[raw_key] = updated_state[raw_key]
        stale_minutes = _burn_reconcile_stale_minutes(reconcile_raw, eval_now)
        parsed, _ = parse_provider_state(reconcile_raw, eval_now, stale_minutes)
        before_by_window = {window: before for window, _, before, _ in readings if before is not None}
        # Keep a stable completion boundary even when no window can be confirmed yet.
        save_finish = saved_finish is None
        pending_map[unit_id] = {**snap, "window_status": window_status}
        if zero_windows:
            pending_map[unit_id]["zero_windows"] = zero_windows
        recorded_finish = pending_map[unit_id].get("finished_at") or (
            format_iso_precise(finish if finish is not None else eval_now)
        )
        if save_finish:
            pending_map[unit_id]["finished_at"] = recorded_finish
        remaining_pending, _ = _reconcile_reservations(
            pending_map, parsed, eval_now, priority_unit=unit_id,
            confirmed_windows=confirmed_windows, before_by_window=before_by_window,
            reset_windows=confirmed_windows if reset_occurred else (),
        )
        recorded = remaining_pending[unit_id]
        for scope, windows in recorded.get("reservations", {}).items():
            for window, status in window_status.items():
                if window not in windows:
                    continue
                item = windows[window]
                if scope == pool and status != "pending":
                    item["remaining"] = 0.0
                    item.pop("auto_credits", None)
                elif scope != pool and not item.get("settled"):
                    pending_scopes.setdefault(scope, []).append(window)
        pending_cleared = not pending_windows and not pending_scopes
        pending_changed = (
            bool(confirmed_windows) or pending_cleared or recorded.get("reservations", {}) != reservation_scopes
            or (save_finish and saved_finish is None)
        )
        for window, (end, is_reset) in deferred_overlaps.items():
            for uid, entry in remaining_pending.items():
                if uid == unit_id and pending_cleared:
                    continue
                group = _window_overlaps(entry).get(window)
                if group is not None and group["id"] == overlaps[window]["id"]:
                    group = _retain_overlap_observation(
                        group, unit_id, mult * weight, end,
                        is_reset=is_reset, account_unverified=account_unverified,
                    )
                    _set_window_overlap(entry, window, group)
                    pending_changed = True
        if pending_cleared:
            del remaining_pending[unit_id]
            record_unit_status(updated_state, unit_id, "completed")
        elif pending_scopes:
            warnings.append("Refresh shared quota before completing this unit: " + ", ".join(sorted(pending_scopes)))
        sampled_windows = defaultdict(set)
        counted_groups = set()
        for window in QUOTA_WINDOWS:
            field = f"{window}_pct"
            if field in valid_deltas and field in shared:
                sampled_windows[shared[field]["id"]].add(window)
                if valid_deltas[field] > 0.0:
                    counted_groups.add(shared[field]["id"])
        if sampled_windows:
            _mark_overlap_samples(remaining_pending, sampled_windows, counted_groups)
        if remaining_pending:
            updated_state[PENDING_KEY] = remaining_pending
        else:
            updated_state.pop(PENDING_KEY, None)
        _finish_shared(s_path, unit_id, recorded_finish)

    if observation_written or pending_changed or valid_deltas:
        _write_json_atomic(s_path, updated_state)

    updated_est = estimate_burn(pool, clean_model, norm_effort, norm_size, calibration=cal, now=eval_now)
    summary = {
        "mode": "record_burn",
        "state_path": str(s_path),
        "provider": pool,
        "model": canonical_model_id(clean_model),
        "effort": norm_effort,
        "lane_key": lkey,
        "unit_size": norm_size,
        "recorded_at": now_iso,
        "calibration_updated": bool(valid_deltas),
        "deltas": deltas_report,
        "skipped_windows": skipped_windows,
        "warnings": warnings,
        "estimated_burn": updated_est,
        "lane_calibration": cal["lanes"].get(lkey),
        "pool_calibration": cal["pools"].get(pool),
        "provider_state": live_entry,
    }
    if unit_id is not None:
        summary["unit"] = unit_id
        summary["pending_cleared"] = pending_cleared
        summary["window_status"] = window_status
        summary["pending_windows"] = pending_windows
        summary["pending_scopes"] = pending_scopes
        summary["finished_at"] = recorded_finish
        summary["confirmed_windows"] = sorted(confirmed_windows)
        summary["pool_only"] = bool(overlaps) and not lane_deltas
        summary["shared_windows"] = sorted(overlaps)
    return summary


def render_record_burn_markdown(summary):
    """Render --record-burn output as concise GitHub-flavored Markdown."""
    deltas = summary["deltas"]
    est = summary["estimated_burn"]
    pstate = summary["provider_state"]
    delta_parts = []
    if deltas["five_hour_pct"] is not None:
        delta_parts.append(f"5h `+{_fmt_num(deltas['five_hour_pct'])}%`")
    if deltas["weekly_pct"] is not None:
        delta_parts.append(f"weekly `+{_fmt_num(deltas['weekly_pct'])}%`")
    delta_str = ", ".join(delta_parts) if delta_parts else "none"

    lines = [
        f"# Burn calibration recorded · `{_md_cell(summary['lane_key'])}`",
        "",
        f"- **State file:** `{summary['state_path']}`",
        f"- **Lane:** `{_md_cell(summary['lane_key'])}` (unit size `{summary['unit_size']}`)",
    ]
    if summary.get("unit"):
        lines.append(
            f"- **Unit:** `{_md_cell(summary['unit'])}` "
            f"(pending snapshot cleared: `{'yes' if summary.get('pending_cleared') else 'no'}`)"
        )
    lines.extend(
        [
            f"- **Recorded at:** `{summary['recorded_at']}`",
            f"- **Observed delta:** {delta_str}",
            f"- **Calibration updated:** `{'yes' if summary['calibration_updated'] else 'no'}`",
            (
                f"- **Updated estimate (`{est['unit_size']}`):** "
                f"5h `+{_fmt_num(est['five_hour_pct'])}%`, weekly `+{_fmt_num(est['weekly_pct'])}%` "
                f"(safety margin `{_fmt_num(est['safety_margin'])}x`, source `{est['source']}`, samples `{est['samples']}`)"
            ),
            (
                f"- **Updated provider state (`{summary['provider']}`):** "
                f"status `{_md_cell(pstate.get('status', 'up'))}`, "
                f"5h `{_fmt_num(pstate.get('five_hour_pct'))}%`, "
                f"weekly `{_fmt_num(pstate.get('weekly_pct'))}%`, "
                f"observed_at `{_md_cell(pstate.get('observed_at'))}`"
            ),
        ]
    )
    if summary["warnings"]:
        lines.extend(["", "## Warnings", ""])
        for warning in summary["warnings"]:
            clean_warning = str(warning).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
            lines.append(f"- {clean_warning}")
    return "\n".join(lines) + "\n"


def _evaluate_window(entry, observation, pool, window, now, stale_delta, active_outage):
    label = f"{pool}.{window}"
    observed_at = entry.get(f"{window}_observed_at", entry.get("observed_at"))
    origin = entry.get(f"{window}_origin", entry.get("origin"))
    if origin == "session_log":
        # Codex reads current availability from the latest local event and
        # separately rejects counters whose quota period has already reset.
        stamp = observed_at
    else:
        stamp = observation["source_time"]
    resets_at = observation["resets_at"]
    source_stale = entry.get(f"{window}_source_stale", entry.get("source_stale", False))
    try:
        when = parse_iso_utc(stamp, f"{label}.observed_at")
    except ValueError as err:
        when = None
        stamp_error = str(err)
    delta = now - when if when is not None else None
    age = round(delta.total_seconds() / 60.0, 1) if delta is not None else None
    if active_outage:
        return age, None
    if origin == "session_log":
        raw_source = observation["source_time"]
        if raw_source is not None:
            try:
                source_time = parse_iso_utc(raw_source, f"{label}.source_time")
            except ValueError as err:
                return age, f"invalid source_time: {err}"
            if source_time > now:
                return age, "source_time is in the future"
            if not resets_at and source_time + QUOTA_PERIODS[window] <= now:
                return age, "the log has no reset time and its quota period ended"
    elif observed_at is not None:
        try:
            parse_iso_utc(observed_at, f"{label}.observed_at")
        except ValueError as err:
            return age, f"invalid observed_at: {err}"
    if when is None:
        return age, stamp_error
    if source_stale is not False:
        return age, "source marked stale"
    if delta < timedelta(0):
        return age, "observed_at is in the future"
    if delta > stale_delta:
        return age, f"observed {age:.1f} min ago; TTL {stale_delta.total_seconds() / 60:g} min"
    if resets_at is not None and not (isinstance(resets_at, str) and not resets_at.strip()):
        try:
            reset = parse_iso_utc(resets_at, f"{label}.resets_at")
        except ValueError as err:
            return age, f"invalid resets_at: {err}"
        if when < reset <= now:
            return age, "quota reset after observed_at"
    return age, None


def account_scope(key, selected):
    if key in selected:
        return selected[key]
    if selected and not _is_codex_account(key) and not accounts.named(key):
        pool = normalize_pool(infer_provider_from_model(key))
        if pool in selected:
            return selected[pool] + "/" + key
    return key


def active_scope(key, selected):
    scope = key.split("/", 1)[0]
    if accounts.named(scope):
        return selected.get(scope.partition(":")[0]) == scope
    return account_scope(key, selected) == key


def parse_provider_state(raw_state, now, stale_minutes, *, selected_accounts=None):
    """Normalize and evaluate provider-state.json entries against now and stale TTL."""
    _validate_stale_minutes(stale_minutes)
    if not isinstance(raw_state, dict):
        raise ValueError("provider-state.json must contain a JSON object keyed by pool name.")

    if CALIBRATION_KEY in raw_state:
        parse_calibration(raw_state)
    if FINISHED_UNITS_KEY in raw_state:
        _finished_units(raw_state)
    if PENDING_KEY in raw_state:
        parse_pending(raw_state)

    normalized_entries = {}
    seen_raw_keys = {}
    for raw_key, entry in raw_state.items():
        if raw_key in RESERVED_STATE_KEYS:
            continue
        if not isinstance(raw_key, str) or not raw_key.strip() or not isinstance(entry, dict):
            raise ValueError(f"Invalid provider-state entry for key {raw_key!r}.")
        pool_key = normalize_state_key(raw_key)
        if selected_accounts is not None and not active_scope(pool_key, selected_accounts):
            continue
        if pool_key in normalized_entries:
            raise ValueError(
                f"Conflicting provider-state entries for '{pool_key}': "
                f"{seen_raw_keys[pool_key]!r} and {raw_key!r} normalize to the same key."
            )
        normalized_entries[pool_key] = entry
        seen_raw_keys[pool_key] = raw_key

    evaluated = {}
    warnings = []
    stale_delta = timedelta(minutes=stale_minutes)

    for pool, entry in sorted(normalized_entries.items()):
        status_raw = entry.get("status", "up")
        if not isinstance(status_raw, str):
            raise ValueError(f"Provider '{pool}' has unsupported status {status_raw!r}; expected 'up' or 'down'.")
        status = status_raw.strip().lower()
        if status not in ("up", "down"):
            raise ValueError(f"Provider '{pool}' has unsupported status {status!r}; expected 'up' or 'down'.")

        observations = {window: _quota_observation(entry, window) for window in QUOTA_WINDOWS}
        percentages = {window: observation["pct"] for window, observation in observations.items()}
        supported = entry.get("supported_windows", list(QUOTA_WINDOWS))
        if (
            not isinstance(supported, list)
            or not supported
            or any(window not in QUOTA_WINDOWS for window in supported)
            or len(set(supported)) != len(supported)
        ):
            raise ValueError(f"Pool '{pool}' requires a non-empty list of unique supported_windows.")
        limit_note = _optional_limit(entry, pool)
        resets_at_raw = entry.get("resets_at")
        if isinstance(resets_at_raw, str) and not resets_at_raw.strip():
            resets_at_raw = None
        down_until_raw = entry.get("down_until")
        if isinstance(down_until_raw, str) and not down_until_raw.strip():
            down_until_raw = None
        observed_at_raw = entry.get("observed_at")

        # Parse down_until early when status is 'down' so an active explicit outage cooldown
        # does not emit a spurious stale warning on observed_at.
        down_until_dt = None
        down_until_error = False
        active_outage = False
        if status == "down" and down_until_raw is not None:
            try:
                down_until_dt = parse_iso_utc(down_until_raw, f"{pool}.down_until")
                active_outage = down_until_dt > now
            except ValueError:
                down_until_error = True

        try:
            observed_at = format_iso_utc(parse_iso_utc(observed_at_raw, f"{pool}.observed_at"))
        except ValueError:
            observed_at = observed_at_raw

        # A stale or unsupported window cannot erase a stop from another window.
        usable = dict.fromkeys(QUOTA_WINDOWS)
        window_ages = []
        stale_reasons = []
        unknown_windows = []
        for window in supported:
            age, stale_reason = _evaluate_window(entry, observations[window], pool, window, now, stale_delta,
                                                 active_outage)
            if age is not None:
                window_ages.append(age)
            if stale_reason is not None:
                reason = f"{window} state is stale ({stale_reason})"
                stale_reasons.append(reason)
            elif not active_outage:
                usable[window] = percentages[window]
            if percentages[window] is None:
                unknown_windows.append(window)
        stale = bool(stale_reasons)
        if stale:
            warnings.append(f"Pool '{pool}' " + ", ".join(stale_reasons) + ".")
        quota_unknown = bool(unknown_windows)
        unknown_reason = (
            f"Quota is unknown for {', '.join(unknown_windows)}. Collect a small quota measurement before routing."
            if quota_unknown
            else None
        )

        windows = tuple(
            (field, pct, move, stop)
            for field, pct, move, stop in (
                ("weekly_pct", usable["weekly"], WEEKLY_MOVE_PCT, WEEKLY_STOP_PCT),
                ("five_hour_pct", usable["five_hour"], FIVE_HOUR_MOVE_PCT, FIVE_HOUR_STOP_PCT),
            )
            if pct is not None
        )
        headroom = min((round(100.0 - pct, 2) for _, pct, _, _ in windows), default=None)

        # Evaluate exclusion (down / stopped) and deprioritization (move threshold).
        excluded = False
        deprioritized = False
        probe_due = False
        reasons = []
        effective_state = "stale" if stale else "quota-unknown" if quota_unknown else "up"

        if status == "down":
            excluded = True
            effective_state = "down"
            headroom = None
            if down_until_raw is None:
                reasons.append("down (no down_until)" + (f": {limit_note}" if limit_note else ""))
            elif down_until_error:
                reasons.append(f"down (unparseable down_until: {down_until_raw!r})")
            elif down_until_dt > now:
                reasons.append(
                    f"down until {format_iso_utc(down_until_dt)}"
                    + (f" ({limit_note})" if limit_note else "")
                )
            else:
                probe_due = True
                effective_state = "probe-only"
                reasons.append("Cooldown expired. Confirm recovery with one probe before routing.")
        else:
            stop_reasons = [
                f"{field}={_fmt_pct(pct)}% >= {_fmt_pct(stop)}%"
                for field, pct, _, stop in windows
                if pct >= stop
            ]
            move_reasons = [
                f"{field}={_fmt_pct(pct)}% >= {_fmt_pct(move)}%"
                for field, pct, move, _ in windows
                if pct >= move
            ]
            if stop_reasons:
                excluded = True
                effective_state = "stopped"
                reasons.append("stopped (" + ", ".join(stop_reasons) + ")")
            elif move_reasons:
                deprioritized = True
                effective_state = "deprioritized"
                reasons.append("past move threshold (" + ", ".join(move_reasons) + ")")
            reasons.extend(stale_reasons)
            if unknown_reason is not None:
                reasons.append(unknown_reason)

        evaluated[pool] = {
            "scope": pool,
            "status": status,
            "effective_state": effective_state,
            "excluded": excluded,
            "deprioritized": deprioritized,
            "probe_due": probe_due,
            "stale": stale,
            "quota_unknown": quota_unknown,
            "age_minutes": max(window_ages, default=None),
            "headroom": None if stale or quota_unknown else headroom,
            "five_hour_pct": percentages["five_hour"],
            "weekly_pct": percentages["weekly"],
            "five_hour_usable_pct": usable["five_hour"],
            "weekly_usable_pct": usable["weekly"],
            "supported_windows": supported,
            "observations": {window: observation for window, observation in observations.items()
                             if usable[window] is not None},
            "down_until": down_until_raw,
            "resets_at": resets_at_raw,
            "limit": limit_note,
            "account": entry.get("account"),
            "observed_at": observed_at,
            "reasons": reasons,
        }

    return evaluated, warnings


def role_score(candidate, role, *, ignore_knowledge=False):
    """Compute the role score for a candidate, or None when required metrics are missing."""
    if role == "review":
        if candidate.get("review_override") is not None:
            return round(float(candidate["review_override"]), 2)
        acc = candidate["profiles"].get("accuracy")
        reas = candidate["profiles"].get("reasoning")
        know = None if ignore_knowledge else candidate["profiles"].get("knowledge")
        if acc is None or reas is None:
            return None
        if know is not None:
            return round(0.5 * acc + 0.3 * reas + 0.2 * know, 2)
        return round(0.6 * acc + 0.4 * reas, 2)
    val = candidate["profiles"].get(role)
    return round(float(val), 2) if val is not None else None


def scoring_description(role):
    """Human-readable description of the scoring formula for the selected role."""
    if role == "review":
        return (
            "direct review score when measured, otherwise 0.5*accuracy + 0.3*reasoning + 0.2*knowledge "
            "(or 0.6*accuracy + 0.4*reasoning when knowledge is absent; requires accuracy and reasoning)"
        )
    return f"{role} profile score"


def _is_unconfigured_placeholder(state):
    return (
        state["status"] == "up"
        and state["five_hour_pct"] is None
        and state["weekly_pct"] is None
        and (state["resets_at"] is None or (isinstance(state["resets_at"], str) and not state["resets_at"].strip()))
        and (state["down_until"] is None or (isinstance(state["down_until"], str) and not state["down_until"].strip()))
        and state["limit"] is None
        and (state["observed_at"] is None or (isinstance(state["observed_at"], str) and not state["observed_at"].strip()))
    )


NOT_AUTHORIZED = "model, effort and pool are not authorized for this role"
NOT_RESTRICTED = "lane is not authorized for restricted data"
NOT_ALLOWLISTED = "not in --providers allowlist"
PERMISSION_REASONS = frozenset({NOT_AUTHORIZED, NOT_RESTRICTED, NOT_ALLOWLISTED})
POOL_CLOSED = "the operator closed this pool for delegated work"
NOT_INDEPENDENT = "a high-stakes review needs a reviewer from another known model family; the operator decides"
TRIAL_REQUIRED = "run connect_ai.py trial for this model and current card"
RUNNER_MISMATCH = "profile runner does not match the connection"
EXCLUSION_CODES = {
    TRIAL_REQUIRED: "trial_required",
    RUNNER_MISMATCH: "runner_mismatch",
    NOT_AUTHORIZED: "not_authorized",
    NOT_RESTRICTED: "restricted_data",
    NOT_ALLOWLISTED: "pool_not_allowed",
    POOL_CLOSED: "pool_closed",
}


def _check_request(role, author_family, difficulty, high_stakes):
    if difficulty not in DIFFICULTIES:
        raise ValueError(f"difficulty must be one of {', '.join(DIFFICULTIES)} (got {difficulty!r}).")
    if high_stakes and difficulty == "easy":
        raise ValueError("--high-stakes cannot be combined with --difficulty easy.")
    if high_stakes and role == "review" and not author_family:
        raise ValueError("--high-stakes with --role review requires --author-family.")


def _evaluate_candidate(candidate_spec, candidate_pool, eligible, excluded, *, authorized_lanes, easy_trial=False):
    """Inspect a specific MODEL:EFFORT lane without altering the overall ranking."""
    req_model, req_effort = parse_candidate_spec(candidate_spec)
    target_model_key = canonical_model_id(req_model).lower()

    def matches(row):
        return (
            canonical_model_id(row["model"]).lower() == target_model_key
            and row["effort"].lower() == req_effort
            and (candidate_pool is None or row["pool"] == candidate_pool)
        )

    authorized = authorized_lanes is not None
    pools = sorted({row["pool"] for row in eligible + excluded if matches(row)})
    if authorized and len(pools) > 1:
        # Measurements can cover a pool that this request may not use. Only permitted lanes compete.
        allowed = sorted({row["pool"] for row in eligible + excluded
                          if matches(row) and PERMISSION_REASONS.isdisjoint(row.get("reasons", ()))})
        if len(allowed) == 1:
            candidate_pool, pools = allowed[0], allowed
    ambiguous = len(pools) > 1
    for row in eligible if not ambiguous else ():
        if matches(row):
            reasons = list(row["state_reasons"])
            if not authorized:
                reasons.append("advisory ranking only: no explicit authorized lanes")
            trial = row["score"] is None and "connection" in row and easy_trial and authorized
            if trial:
                reasons.append("no score, trial passed for an explicit easy candidate with publishable data")
            elif row["score"] is None and "connection" in row:
                reasons.append("no score, requires --candidate, easy difficulty, publishable data and no high stakes")
            elif row["score"] is None:
                reasons.append("no comparable score for this candidate")
            return {
                "requested": candidate_spec,
                "found": True,
                "eligible": not row["quota_unknown"],
                "model": row["model"],
                "effort": row["effort"],
                "pool": row["pool"],
                "account": row["account"],
                "family": row["family"],
                "cross_family": row["cross_family"],
                "runner": row.get("runner"),
                "rank": row["rank"],
                "score": row["score"],
                "tier": row["tier"],
                "pool_state": row["pool_state"],
                "deprioritized": bool(row["deprioritized"]),
                "projected_deprioritized": bool(row["projected_deprioritized"]),
                "projected_overflow": bool(row["projected_overflow"]),
                "stale": bool(row["stale"]),
                "quota_unknown": row["quota_unknown"],
                "headroom": row["headroom"],
                "projected_five_hour_pct": row["projected_five_hour_pct"],
                "projected_weekly_pct": row["projected_weekly_pct"],
                "projected_headroom_pct": row["projected_headroom_pct"],
                "estimated_burn": row["estimated_burn"],
                "reservation_budgets": row["reservation_budgets"],
                "flags": list(row["flags"]),
                "reasons": reasons,
                "dispatch_ok": dispatch_ok(row, authorized=authorized, easy_trial=trial),
                **({"connection": row["connection"]} if "connection" in row else {}),
            }

    for row in excluded if not ambiguous else ():
        if matches(row):
            flags = ["excluded"]
            if row.get("projected_overflow"):
                flags.append("projected-overflow")
            if row["deprioritized"]:
                flags.append("deprioritized")
            if row["stale"]:
                flags.append("stale")
            if row["quota_unknown"]:
                flags.append("quota-unknown")
            return {
                "requested": candidate_spec,
                "found": True,
                "eligible": False,
                "model": row["model"],
                "effort": row["effort"],
                "pool": row["pool"],
                "account": row["account"],
                "family": row["family"],
                "cross_family": row["cross_family"],
                "runner": None,
                "rank": None,
                "score": row["score"],
                "tier": None,
                "pool_state": row["pool_state"],
                "deprioritized": row["deprioritized"],
                "projected_deprioritized": bool(row.get("projected_deprioritized", False)),
                "projected_overflow": bool(row.get("projected_overflow", False)),
                "stale": row["stale"],
                "quota_unknown": row["quota_unknown"],
                "headroom": row["headroom"],
                "projected_five_hour_pct": row.get("projected_five_hour_pct"),
                "projected_weekly_pct": row.get("projected_weekly_pct"),
                "projected_headroom_pct": row.get("projected_headroom_pct"),
                "estimated_burn": row.get("estimated_burn"),
                "flags": flags,
                "reasons": list(row["reasons"]),
                "dispatch_ok": False,
            }

    return {
        "requested": candidate_spec,
        "found": False,
        "eligible": False,
        "model": req_model,
        "effort": req_effort,
        "pool": candidate_pool,
        "account": None,
        "family": None,
        "cross_family": False,
        "runner": None,
        "rank": None,
        "score": None,
        "tier": None,
        "pool_state": None,
        "deprioritized": False,
        "projected_deprioritized": False,
        "projected_overflow": False,
        "stale": False,
        "quota_unknown": False,
        "headroom": None,
        "projected_five_hour_pct": None,
        "projected_weekly_pct": None,
        "projected_headroom_pct": None,
        "estimated_burn": None,
        "flags": ["ambiguous" if ambiguous else "not-found"],
        "reasons": [
            f"candidate '{candidate_spec}' matches pools {', '.join(pools)}; specify --candidate-pool"
            if ambiguous
            else f"candidate '{candidate_spec}' not found in measurements"
        ],
        "dispatch_ok": False,
    }


def _project_window(quota_estimates, window, reservations):
    projected = []
    for state, estimate in quota_estimates:
        current = state[f"{window}_usable_pct"]
        if current is None:
            continue
        burn = estimate[f"{window}_pct"]
        margin = estimate[WINDOW_MARGINS[window]]
        outstanding = reservations.get(state["scope"], {}).get(window, 0)
        total = round(current + outstanding + burn * margin, 2)
        projected.append((total, current + outstanding, burn, margin))
    return max(projected, default=(None, None, None, None))


def _short_wait(quota_estimates, reservations, now):
    """Wait only when each blocking constraint is a five-hour window that will clear in time."""
    if any(state["stale"] or state["quota_unknown"] or state["status"] == "down"
           for state, _ in quota_estimates):
        return None
    weekly, *_ = _project_window(quota_estimates, "weekly", reservations)
    if weekly is not None and weekly >= WEEKLY_MOVE_PCT:
        return None
    wait = 0
    for state, estimate in quota_estimates:
        five, *_ = _project_window([(state, estimate)], "five_hour", reservations)
        if five is None or five < FIVE_HOUR_MOVE_PCT:
            continue
        obs = state["observations"]["five_hour"]
        reset = _quota_time(obs["resets_at"])
        if reset is None or not 0 < (reset - now).total_seconds() <= 600:
            return None
        if round(five - obs["pct"], 2) >= FIVE_HOUR_MOVE_PCT:
            return None
        wait = max(wait, math.ceil((reset - now).total_seconds()))
    return wait or None


def _prefer_expiring(eligible, provider_states, reservations, now, group):
    def expires(row):
        scope = row["account"] or row["pool"]
        obs = provider_states[scope]["observations"].get("weekly")
        if not obs or obs["pct"] + reservations.get(scope, {}).get("weekly", 0) > WEEKLY_MOVE_PCT - 15:
            return False
        reset = _quota_time(obs["resets_at"])
        return reset is not None and 0 < (reset - now).total_seconds() <= 48 * 3600

    prior = eligible[:]
    start = 0
    for band, rows in groupby(prior, group):
        rows = list(rows)
        if band is not None and len(rows) > 1:
            ordered = sorted(enumerate(rows), key=lambda entry: not expires(entry[1]))
            for index, (old, row) in enumerate(ordered, start):
                if index - start < old:
                    row["reason_codes"] = ["expires_soon"]
                    row["reason"] = "This pool has weekly quota to use before it resets."
                eligible[index] = row
        start += len(rows)
    if eligible != prior:
        return [{field: row[field] for field in ("model", "effort", "pool", "account")} for row in prior]
    return None


def resolve_lanes(
    candidates,
    provider_states,
    *,
    role="coding",
    author_family=None,
    allowed_providers=None,
    authorized_lanes=None,
    restricted_data=False,
    state_loaded=False,
    state_warnings=None,
    cohort=None,
    unit_size=None,
    safety_margin=None,
    calibration=None,
    candidate=None,
    candidate_pool=None,
    account=None,
    selected_accounts=None,
    reservations=None,
    pool_limits=None,
    connections=None,
    outcomes=None,
    easy_bounds=None,
    difficulty="normal",
    high_stakes=False,
    easy_floor=EASY_FLOOR,
    manager_pool=None,
    now=None,
):
    """Filter, score, classify (±3-pt equivalence), and deterministically rank lanes."""
    _check_request(role, author_family, difficulty, high_stakes)
    warnings = list(state_warnings or [])
    eligible = []
    excluded = []
    short_waits = {}
    eval_now = _evaluation_time(now)
    no_new_burn = {"five_hour_pct": 0.0, "weekly_pct": 0.0, **dict.fromkeys(WINDOW_MARGINS.values(), 1.0)}
    reservations = reservations or {}
    limits = pool_limits or {}
    outcomes = outcomes or {}

    if candidate is not None:
        parse_candidate_spec(candidate)
    if candidate_pool is not None:
        if candidate is None:
            raise ValueError("--candidate-pool requires --candidate.")
        candidate_pool = _parse_pool_id(candidate_pool, "--candidate-pool")
    if account is not None:
        account = _parse_account(account)

    norm_unit_size = _validate_unit_size(unit_size) if unit_size is not None else None
    norm_safety_margin = _validate_safety_margin(safety_margin) if safety_margin is not None else None
    if norm_safety_margin is not None and norm_unit_size is None:
        warnings.append("--safety-margin is ignored when --unit-size is not specified.")
    cal = parse_calibration({CALIBRATION_KEY: calibration}) if calibration is not None else empty_calibration()

    allowed_set = {normalize_pool(p) for p in allowed_providers} if allowed_providers is not None else None
    norm_author = normalize_family(author_family) if author_family else None
    if norm_author and role != "review":
        warnings.append(
            f"--author-family '{norm_author}' is ignored for role '{role}' (applies only to --role review)."
        )
    if high_stakes and role == "review":
        # Every lane would look independent of a mistyped family.
        families = {*AUTHOR_FAMILIES, *(cand["family"] for cand in candidates)}
        families.update(_validate_family(lane["family"]) for lane in (authorized_lanes or {}).values() if "family" in lane)
        if norm_author not in families - {"unknown"}:
            raise ValueError(
                f"--high-stakes needs a known --author-family ({', '.join(sorted(families - {'unknown'}))}); got {author_family!r}."
            )

    if authorized_lanes is None:
        warnings.append("No explicit authorized lanes found in the project profile; ranking is advisory.")
    matched_authorized_keys = set()

    for cand in candidates:
        pool = cand["pool"]
        score = role_score(cand, role)
        key = lane_key(cand["model"], cand["effort"], pool)
        lane = authorized_lanes.get(key) if authorized_lanes is not None else None
        if lane is not None:
            matched_authorized_keys.add(key)
        family = _validate_family(lane["family"]) if lane and "family" in lane else cand["family"]
        review_check = role == "review" and norm_author is not None
        same_family = review_check and family == norm_author
        cross_family = review_check and family not in (norm_author, "unknown")
        card = (connections or {}).get(pool)
        lane_account = account if pool == "codex" else (selected_accounts or {}).get(pool)
        if card:
            lane_account = None

        model_name = lane["model"] if lane else cand["model"]
        est = (
            estimate_burn(
                lane_account or pool,
                model_name,
                cand["effort"],
                norm_unit_size,
                calibration=cal,
                safety_margin=norm_safety_margin,
                now=now,
            )
            if norm_unit_size is not None
            else None
        )
        shared_est = (
            estimate_burn(
                pool,
                model_name,
                cand["effort"],
                norm_unit_size,
                calibration=cal,
                safety_margin=norm_safety_margin,
                now=now,
            )
            if pool == "codex" and lane_account is not None and est is not None and pool in provider_states
            else est
        )

        exclusion_reasons = []
        if authorized_lanes is not None and (lane is None or role not in lane["roles"]):
            exclusion_reasons.append(NOT_AUTHORIZED)
        if card:
            import connect_ai
            if not connect_ai.approved(card, model_name):
                exclusion_reasons.append(TRIAL_REQUIRED)
            if lane and lane["runner"].split()[0] != card["runner"]:
                exclusion_reasons.append(RUNNER_MISMATCH)
        if restricted_data and (lane is None or not lane["restricted_data"] or
                                (card and card["data_class"] != "restricted")):
            exclusion_reasons.append(NOT_RESTRICTED)
        if allowed_set is not None and pool not in allowed_set:
            exclusion_reasons.append(NOT_ALLOWLISTED)
        if limits.get(pool) == "close":
            exclusion_reasons.append(POOL_CLOSED)
        permitted = not exclusion_reasons

        pstate = provider_states.get(pool) if pool == "codex" or not lane_account else None
        if card:
            planned = reservations.get(pool, {}).get("api_budget", 0)
            pstate = connect_ai.budget_projection(card, model_name, norm_unit_size, pstate, planned)
        primary_state = pstate if lane_account is None else provider_states.get(lane_account)
        model_state_key = normalize_state_key(cand["model"])
        if lane_account and pool != "codex":
            model_state_key = lane_account + "/" + model_state_key
        mstate = provider_states.get(model_state_key) if model_state_key not in (pool, lane_account) else None
        if primary_state and not primary_state["stale"] and mstate and _is_unconfigured_placeholder(mstate):
            mstate = None

        constraints = [(pstate, ""), (mstate, "model ")]
        if lane_account is not None:
            constraints.insert(0, (primary_state, f"account '{lane_account}' "))
        constraints = [(state, prefix) for state, prefix in constraints if state is not None]

        stale = (primary_state is None and state_loaded) or any(st["stale"] for st, _ in constraints)
        quota_unknown = primary_state is None or any(st.get("quota_unknown", False) for st, _ in constraints)
        deprioritized = any(st["deprioritized"] for st, _ in constraints)
        state_reasons = [f"{prefix}{reason}" for st, prefix in constraints for reason in st["reasons"]]
        shared_reasons = [reason for st, _ in constraints for reason in st.get("shared_reasons", ())]
        state_reasons.extend(shared_reasons)
        if primary_state is None:
            state_reasons.append(f"Quota for '{lane_account or pool}' is missing from provider-state.json.")
        effective_state = primary_state["effective_state"] if primary_state is not None else "untracked"
        blocking_state = next((st for st, _ in constraints if st["excluded"]), None)
        if blocking_state is not None:
            effective_state = blocking_state["effective_state"]
            exclusion_reasons.extend(state_reasons)
        elif deprioritized:
            effective_state = "deprioritized"
        elif effective_state != "untracked":
            effective_state = "stale" if stale else "quota-unknown" if quota_unknown else "up"
        headroom = (
            min((st["headroom"] for st, _ in constraints if st["headroom"] is not None), default=None)
            if not stale and not quota_unknown
            else None
        )
        quota_fields = {
            "account": lane_account,
            "pool_state": effective_state,
            "deprioritized": deprioritized,
            "headroom": headroom,
            "stale": stale,
            "quota_unknown": quota_unknown,
        }

        quota_estimates = [(st, (shared_est if st is pstate else est) or no_new_burn) for st, _ in constraints]
        if permitted and not stale and not quota_unknown and any(
            st["observations"].get("five_hour", {}).get("resets_at") for st, _ in constraints
        ):
            wait = _short_wait(quota_estimates, reservations, eval_now)
            if wait is not None:
                short_waits[key] = wait
        if exclusion_reasons:
            excluded.append(
                {
                    "model": model_name,
                    "effort": cand["effort"],
                    "pool": pool,
                    **quota_fields,
                    "family": family,
                    "cross_family": cross_family,
                    "score": score,
                    "source": cand["source"],
                    "unit_size": norm_unit_size,
                    "estimated_burn": est,
                    "projected_five_hour_pct": None,
                    "projected_weekly_pct": None,
                    "projected_overflow": False,
                    "projected_deprioritized": False,
                    "projected_headroom_pct": None,
                    "reasons": exclusion_reasons,
                    "_candidate": cand,
                }
            )
            continue

        projected_five_hour_pct = None
        projected_weekly_pct = None
        projected_overflow = False
        projected_deprioritized = False
        projected_headroom_pct = None
        reservation_budgets = {}

        # A stale model must not suppress a fresh pool constraint (or vice versa).
        # Apply every valid account, pool and model constraint independently.
        has_reservations = any(
            any(reservations.get(st["scope"], {}).values()) for st, _ in constraints
        )
        if norm_unit_size is not None or has_reservations:
            for st, estimate in quota_estimates:
                reservation_budgets[st["scope"]] = {
                    window: {
                        **observation,
                        "remaining": round(estimate[f"{window}_pct"] * estimate[WINDOW_MARGINS[window]], 4),
                    }
                    for window, observation in st["observations"].items()
                }
            projected_five_hour_pct, current_5h, burn_5h, margin_5h = _project_window(
                quota_estimates, "five_hour", reservations
            )
            projected_weekly_pct, current_weekly, burn_weekly, margin_weekly = _project_window(
                quota_estimates, "weekly", reservations
            )

            projected_vals = [v for v in (projected_five_hour_pct, projected_weekly_pct) if v is not None]
            if projected_vals:
                proj_hr = max(0.0, round(100.0 - max(projected_vals), 2))
                projected_headroom_pct = 0.0 if proj_hr == 0.0 else proj_hr

            overflow_reasons = []
            if projected_five_hour_pct is not None and projected_five_hour_pct >= FIVE_HOUR_STOP_PCT:
                overflow_reasons.append(
                    f"projected five_hour_pct {_fmt_proj_num(projected_five_hour_pct)}% >= "
                    f"{_fmt_pct(FIVE_HOUR_STOP_PCT)}% stop "
                    f"({_fmt_proj_num(current_5h)}% + {_fmt_proj_num(burn_5h)}% x {_fmt_proj_num(margin_5h)})"
                )
            if projected_weekly_pct is not None and projected_weekly_pct >= WEEKLY_STOP_PCT:
                overflow_reasons.append(
                    f"projected weekly_pct {_fmt_proj_num(projected_weekly_pct)}% >= "
                    f"{_fmt_pct(WEEKLY_STOP_PCT)}% stop "
                    f"({_fmt_proj_num(current_weekly)}% + {_fmt_proj_num(burn_weekly)}% x {_fmt_proj_num(margin_weekly)})"
                )

            if overflow_reasons:
                overflow_reasons.extend(shared_reasons)
                excluded.append(
                    {
                        "model": model_name,
                        "effort": cand["effort"],
                        "pool": pool,
                        **quota_fields,
                        "family": family,
                        "cross_family": cross_family,
                        "score": score,
                        "source": cand["source"],
                        "status": "blocked",
                        "pool_state": "blocked",
                        "unit_size": norm_unit_size,
                        "estimated_burn": est,
                        "projected_five_hour_pct": projected_five_hour_pct,
                        "projected_weekly_pct": projected_weekly_pct,
                        "projected_overflow": True,
                        "projected_deprioritized": False,
                        "projected_headroom_pct": projected_headroom_pct,
                        "reasons": overflow_reasons,
                        "_candidate": cand,
                    }
                )
                continue

            proj_move_reasons = []
            if projected_five_hour_pct is not None and projected_five_hour_pct >= FIVE_HOUR_MOVE_PCT:
                proj_move_reasons.append(
                    f"projected five_hour_pct {_fmt_proj_num(projected_five_hour_pct)}% >= "
                    f"{_fmt_pct(FIVE_HOUR_MOVE_PCT)}% move "
                    f"({_fmt_proj_num(current_5h)}% + {_fmt_proj_num(burn_5h)}% x {_fmt_proj_num(margin_5h)})"
                )
            if projected_weekly_pct is not None and projected_weekly_pct >= WEEKLY_MOVE_PCT:
                proj_move_reasons.append(
                    f"projected weekly_pct {_fmt_proj_num(projected_weekly_pct)}% >= "
                    f"{_fmt_pct(WEEKLY_MOVE_PCT)}% move "
                    f"({_fmt_proj_num(current_weekly)}% + {_fmt_proj_num(burn_weekly)}% x {_fmt_proj_num(margin_weekly)})"
                )
            if proj_move_reasons:
                projected_deprioritized = True
                quota_fields["deprioritized"] = True
                if effective_state == "up":
                    quota_fields["pool_state"] = "deprioritized"
                state_reasons.extend(proj_move_reasons)

        eligible.append(
            {
                "model": model_name,
                "runner": lane["runner"] if lane else None,
                **({"connection": connect_ai.digest(card)} if card else {}),
                "effort": cand["effort"],
                "pool": pool,
                **quota_fields,
                "family": family,
                "score": score,
                "profiles": dict(cand["profiles"]),
                "latency_s": cand["latency_s"],
                "index": cand["index"],
                "source": cand["source"],
                "proxy_score": cand.get("proxy_score", frozenset()),
                "same_family": same_family,
                "cross_family": cross_family,
                "state_reasons": state_reasons,
                "unit_size": norm_unit_size,
                "estimated_burn": est,
                "projected_five_hour_pct": projected_five_hour_pct,
                "projected_weekly_pct": projected_weekly_pct,
                "projected_overflow": projected_overflow,
                "projected_deprioritized": projected_deprioritized,
                "protected": limits.get(pool) == "protect",
                "_preferred": bool(lane and role in lane.get("preferred_roles", ())),
                "local": outcomes.get((role, canonical_model_id(model_name).lower(), cand["effort"].lower())),
                "projected_headroom_pct": projected_headroom_pct,
                "reservation_budgets": reservation_budgets,
                "_candidate": cand,
            }
        )

    if authorized_lanes is not None:
        for key, lane in authorized_lanes.items():
            if key not in matched_authorized_keys:
                warnings.append(
                    f"Authorized lane '{lane['model']}' ({lane['effort']}) in pool '{lane['pool']}' "
                    "has no measurements in model-measurements.md."
                )

    if state_loaded:
        untracked_pools = sorted(
            {item["account"] or item["pool"] for item in eligible if item["pool_state"] == "untracked"}
        )
        for pool in untracked_pools:
            warnings.append(f"Pool '{pool}' is absent from provider-state.json (treated as stale/unknown headroom).")

    score_basis, score_cohort, score_meta = _score_candidates(
        eligible, role, cohort, warnings, norm_author=norm_author
    )
    _score_excluded(excluded, role, score_basis, score_cohort, score_meta)
    _shared_latencies(eligible)

    # Compute top score for the ±3-point equivalence rubric.
    # For cross-family review, anchor equivalence to the best eligible cross-family candidate
    # when at least one measured cross-family candidate exists.
    measured = [item for item in eligible if item["score"] is not None]
    cross_family_anchored = False
    has_cross_family = any(item["cross_family"] for item in eligible)
    cross_measured = [item for item in measured if item["cross_family"]]
    if has_cross_family:
        if cross_measured:
            anchor_pool = cross_measured
            cross_family_anchored = True
        else:
            anchor_pool = measured
    else:
        anchor_pool = measured

    unmeasured_cross_blocks_same_family = bool(has_cross_family and not cross_measured)
    top_score = max((item["score"] for item in anchor_pool), default=None)

    for item in eligible:
        flags = []
        if item["score"] is None:
            item["delta"] = None
            item["tier"] = "unmeasured"
            flags.append("unmeasured")
        else:
            delta = round(item["score"] - top_score, 2) if top_score is not None else 0.0
            item["delta"] = delta
            if top_score is not None and (top_score - item["score"]) <= EQUIVALENCE_POINTS + 1e-9:
                item["tier"] = "equivalent"
            else:
                item["tier"] = "below (+1 verification)"
                flags.append("below (+1 verification)")

        used = {"accuracy", "reasoning", "knowledge"} if role == "review" else {role}
        if item.pop("proxy_score") & used and item["score"] is not None and item["source"] == "historical":
            flags.append("proxy-score")
        if item["same_family"]:
            flags.append("same-family")
        elif role == "review" and norm_author and item["family"] == "unknown":
            flags.append("unknown-family")
        if item["deprioritized"]:
            flags.append("deprioritized")
        if item["projected_deprioritized"]:
            flags.append("projected-deprioritized")
        if item["stale"]:
            flags.append("stale")
        if item["quota_unknown"]:
            flags.append("quota-unknown")
        item["flags"] = flags

    def sort_key(item):
        is_unmeasured = item["score"] is None
        review_fallback = role == "review" and norm_author is not None and not item["cross_family"]
        is_below = item["tier"] != "equivalent"
        # Known positive headroom is preferred over unknown (conservative neutral tie-break: 0.0).
        eff_headroom = _effective_headroom(item)
        headroom_rank = eff_headroom if eff_headroom is not None else 0.0
        score_rank = item["score"] if item["score"] is not None else -1.0
        latency_rank = item["_comparable_latency"]

        if is_unmeasured:
            # When cross-family review has eligible cross-family lanes but none are measured,
            # keep cross-family candidates ahead of same-family candidates so a lone same-family
            # score cannot outrank healthy cross-family reviewers.
            primary = 0 if (unmeasured_cross_blocks_same_family and not review_fallback) else 2
            return (
                primary,
                1 if review_fallback else 0,
                1 if item["deprioritized"] else 0,
                1 if item["stale"] else 0,
                1 if item["quota_unknown"] else 0,
                -headroom_rank,
                0.0,
                latency_rank,
                item["model"].lower(),
                item["effort"].lower(),
            )

        if not is_below:
            # Shared defaults can prefer a pool among equivalent historical scores.
            healthy = not (item["deprioritized"] or item["stale"] or item["quota_unknown"])
            return (
                1 if review_fallback else 0,
                0,
                1 if item["deprioritized"] else 0,
                1 if item["stale"] else 0,
                1 if item["quota_unknown"] else 0,
                0 if healthy and score_basis == "historical" and item["_preferred"] else 1,
                -headroom_rank,
                -score_rank,
                latency_rank,
                item["model"].lower(),
                item["effort"].lower(),
            )

        # Below tier: stronger score first, then healthy before deprioritized, higher headroom, lower latency.
        return (
            1 if review_fallback else 0,
            1,
            -score_rank,
            1 if item["deprioritized"] else 0,
            1 if item["stale"] else 0,
            1 if item["quota_unknown"] else 0,
            -headroom_rank,
            latency_rank,
            item["model"].lower(),
            item["effort"].lower(),
        )

    eligible.sort(key=sort_key)

    def independent(item):
        return role != "review" or norm_author is None or item["cross_family"]

    # A lane that can do the work now without the protected pools. Independence of a review comes first.
    alternatives = [
        item for item in eligible
        if not item["protected"] and item["score"] is not None and not item["deprioritized"]
        and not item["stale"] and not item["quota_unknown"] and not _locally_weak(item)
    ]

    def has_alternative(item):
        return any(independent(other) or not independent(item) for other in alternatives)

    for item in eligible:
        item["protection_applies"] = item["protected"] and has_alternative(item)
        if item["protection_applies"]:
            item["flags"].append("protected")
            item["state_reasons"].append(f"pool '{item['pool']}' is protected and another lane can take this work")
        item["local_demotion"] = _locally_weak(item) and any(
            independent(other) or not independent(item) for other in alternatives
        )
        if item["local"] and item["local"]["verdict"] in ("weak", "proven"):
            item["flags"].append(f"local-{item['local']['verdict']} {item['local']['passed']}/{item['local']['total']}")
    if difficulty == "easy" and role == "review":
        warnings.append("--difficulty easy does not apply to role 'review'; ranked as normal.")
    elif difficulty == "easy":
        if manager_pool is None:
            warnings.append("No manager pool is set (--manager-pool or the project profile), so no pool is treated as the manager's own.")
        if easy_floor is not None and not _put_good_enough_first(eligible, easy_floor, manager_pool) and measured:
            warnings.append(f"No eligible lane reaches the easy floor of {_fmt_num(easy_floor)}; ranked as normal.")
    eligible.sort(key=lambda item: (item["protection_applies"], item["local_demotion"]))
    if difficulty == "easy" and role != "review" and easy_floor is not None and easy_bounds:
        _learn_easy_order(eligible, easy_floor, manager_pool, easy_bounds)

    def expiry_group(item):
        if item["tier"] != "equivalent" or not dispatch_ok(item, authorized=authorized_lanes is not None):
            return None
        easy = difficulty == "easy" and role != "review" and easy_floor is not None
        return (item["cross_family"], item["protected"], item["local_demotion"],
                (item["score"] >= easy_floor, _easy_group(item, manager_pool)) if easy else None)

    order_without_expiry = _prefer_expiring(eligible, provider_states, reservations, eval_now, expiry_group)
    for rank, item in enumerate(eligible, start=1):
        item["rank"] = rank
        del item["_comparable_latency"]
        del item["_preferred"]

    excluded.sort(
        key=lambda item: (
            item["score"] is None,
            -(item["score"] if item["score"] is not None else 0.0),
            item["model"].lower(),
            item["effort"].lower(),
        )
    )

    top_lane = (
        eligible[0]
        if eligible and score_basis != "unavailable" and eligible[0]["score"] is not None
        else None
    )
    if not eligible:
        warnings.append(f"No eligible lanes available for role '{role}'.")
    elif unmeasured_cross_blocks_same_family and measured:
        if not any("no measured cross-family reviewers" in w for w in warnings):
            warnings.append(
                f"No measured cross-family reviewers available for author family '{norm_author}'; "
                "same-family lane cannot be recommended ahead of unmeasured cross-family reviewers."
            )
    elif top_lane is None:
        warnings.append(f"No eligible lane has a comparable score for '{role}'.")
    elif top_lane["same_family"]:
        warnings.append(
            f"No cross-family reviewer available for author family '{norm_author}'; top lane is same-family."
        )
    elif role == "review" and norm_author and top_lane["family"] == "unknown":
        warnings.append("Top lane's model family is unknown. Its independence cannot be verified.")
    strict_review = high_stakes and role == "review"
    if strict_review and (top_lane is None or not top_lane["cross_family"]):
        top_lane = None
        warnings.append(f"No lane is recommended: {NOT_INDEPENDENT}.")
    if top_lane is not None and top_lane["stale"]:
        warnings.append("Top lane has stale or untracked quota state. Confirm live usage before routing.")
    elif top_lane is not None and top_lane["quota_unknown"] and (state_loaded or account is not None):
        warnings.extend(top_lane["state_reasons"])

    suggestions = []
    busy = {}
    for item in eligible:
        used = 100 - item["headroom"] if item["headroom"] is not None else 0
        if used >= SUGGEST_PROTECT_PCT and not item["stale"]:
            busy[item["pool"]] = (max(used, busy.get(item["pool"], (0,))[0]), item["protected"])
    for pool, (used, is_protected) in sorted(busy.items()):
        action = "close" if used >= SUGGEST_CLOSE_PCT else None if is_protected else "protect"
        if action and any(other["pool"] != pool for other in alternatives):
            suggestions.append(
                f"Pool '{pool}' is at {_fmt_pct(used)}%. "
                f"Suggest `/uos-{action} {'chatgpt' if pool == 'codex' else pool}` to the operator."
            )

    candidate_report = (
        _evaluate_candidate(candidate, candidate_pool, eligible, excluded, authorized_lanes=authorized_lanes,
                            easy_trial=difficulty == "easy" and not high_stakes and not restricted_data)
        if candidate is not None
        else None
    )
    if strict_review and candidate_report and candidate_report["found"] and not candidate_report["cross_family"]:
        candidate_report["dispatch_ok"] = False
        candidate_report["reasons"].append(NOT_INDEPENDENT)

    recommended = top_lane if authorized_lanes is not None else None
    author = recommended if candidate is None else candidate_report
    reviewer = None
    if high_stakes and role != "review" and author and author["family"]:
        # The same request as a review: every option that decides which lanes can start goes along.
        reviewers = resolve_lanes(
            candidates, provider_states, role="review", author_family=author["family"], cohort=cohort,
            allowed_providers=allowed_providers, authorized_lanes=authorized_lanes, restricted_data=restricted_data,
            state_loaded=state_loaded, account=account, reservations=reservations, pool_limits=pool_limits,
            selected_accounts=selected_accounts, connections=connections,
            outcomes=outcomes, unit_size=norm_unit_size, safety_margin=norm_safety_margin, calibration=calibration,
            now=now,
        )["ranked"]
        if author["family"] != "unknown":
            reviewer = next((row for row in reviewers
                             if row["cross_family"] and dispatch_ok(row, authorized=authorized_lanes is not None)), None)
        if reviewer is None:
            warnings.append(f"No independent reviewer lane could start now for work by model family '{author['family']}'.")

    wait_lane = None
    if short_waits and authorized_lanes is not None:
        considered = [item for item in eligible + excluded
                      if item["score"] is not None and (not strict_review or item["cross_family"])
                      and EXCLUSION_CODES.keys().isdisjoint(item.get("reasons", ()))
                      and not (limits.get(item["pool"]) == "protect" and has_alternative(item))]
        if candidate_report:
            considered = [item for item in considered if candidate_report["found"] and
                          lane_key(item["model"], item["effort"], item["pool"]) ==
                          lane_key(candidate_report["model"], candidate_report["effort"], candidate_report["pool"])]
        best = max(considered, key=lambda item: item["score"], default=None)
        if best and ("rank" not in best or not dispatch_ok(best)):
            wait = short_waits.get(lane_key(best["model"], best["effort"], best["pool"]))
            if wait is not None:
                wait_lane = best, wait

    return {
        "top_score": top_score,
        "score_basis": score_basis,
        "score_cohort": score_cohort,
        "cross_family_anchored": cross_family_anchored,
        "unit_size": norm_unit_size,
        "safety_margin": norm_safety_margin,
        "recommended": recommended,
        "score_rows": score_meta["rows"].get(
            lane_key(recommended["model"], recommended["effort"], recommended["pool"]), []
        ) if recommended else [],
        "sources_disagree": score_meta["sources_disagree"],
        "candidate": candidate_report,
        "wait_lane": wait_lane,
        "review_lane": reviewer,
        **({"order_without_expiry": order_without_expiry} if order_without_expiry else {}),
        "ranked": eligible,
        "excluded": excluded,
        "suggestions": suggestions,
        "warnings": warnings,
    }


def _fmt_num(val):
    if val is None:
        return "-"
    if float(val).is_integer():
        return str(int(val))
    return f"{val:.2f}".rstrip("0").rstrip(".")


def _fmt_delta(val):
    if val is None:
        return "-"
    if abs(val) < 1e-9:
        return "0"
    sign = "+" if val > 0 else ""
    return f"{sign}{_fmt_num(val)}"


def _md_cell(val):
    text = str(val).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return text.replace("|", "\\|")


def _fmt_projected_cell(row):
    parts = []
    if row.get("projected_five_hour_pct") is not None:
        parts.append(f"5h {_fmt_proj_num(row['projected_five_hour_pct'])}%")
    if row.get("projected_weekly_pct") is not None:
        parts.append(f"wk {_fmt_proj_num(row['projected_weekly_pct'])}%")
    return ", ".join(parts) if parts else "-"


def _fmt_burn_cell(row):
    est = row.get("estimated_burn")
    if not isinstance(est, dict):
        return "-"
    return (
        f"+{_fmt_num(est.get('five_hour_pct'))}% / +{_fmt_num(est.get('weekly_pct'))}% "
        f"(x{_fmt_num(est.get('safety_margin'))}, {est.get('source', '-')})"
    )


def _fmt_decision(decision):
    def name(lane):
        if not lane:
            return "none"
        text = f"`{_md_cell(lane['model'])}` (`{_md_cell(lane['effort'])}`)"
        for field in ("pool", "account"):  # The same model and effort can exist in two pools.
            if lane[field]:
                text += f" · {field} `{_md_cell(lane[field])}`"
        return text

    line = (
        f"- **Decision:** {'requested lane' if decision['requested'] else 'lane'} {name(decision['selected'])} · "
        f"can_start: {'true' if decision['can_start'] else 'false'} · "
        f"reserved: {'true' if decision['reserved'] else 'false'} · reasons: {', '.join(decision['reason_codes'])} · "
        f"best scored {name(decision['best_scored'])} · next startable {name(decision['next_startable'])} · "
        f"verification: {decision['required_verification']}"
    )
    if decision.get("reason"):
        line += " · " + decision["reason"]
    if "wait_seconds" in decision:
        line += f" · {name(decision['wait_lane'])} may start after a {decision['wait_seconds']}-second wait."
    if decision.get("review_lane"):
        line += f" · Review lane {name(decision['review_lane'])}."
    return line


def render_markdown(report):
    """Render lane resolution report as concise GitHub-flavored Markdown."""
    anchor_label = "top eligible cross-family score" if report.get("cross_family_anchored") else "top eligible score"
    unit_size = report.get("unit_size")
    lines = [
        f"# Lane resolution · {report['role']}",
        "",
        *([_fmt_decision(report["decision"])] if report.get("decision") else []),
        f"- **Role:** `{report['role']}` ({report['scoring_method']})",
        f"- **Equivalence band:** within ±{report['equivalence_threshold_points']:g} pts of {anchor_label} `{_fmt_num(report['top_score'])}`",
    ]
    if report.get("accounts"):
        lines.append("- **Accounts:** " + ", ".join(sorted(report["accounts"].values())))
    if unit_size:
        margin_note = (
            f"safety margin override `{_fmt_num(report['safety_margin'])}x`"
            if report.get("safety_margin") is not None
            else "auto safety margin"
        )
        lines.append(f"- **Unit size:** `{unit_size}` ({margin_note})")
    if report["score_basis"] == "workspace" and report["score_cohort"] is not None:
        lines.append(f"- **Score cohort:** live `{report['score_cohort']}` (matched normalized points)")
    elif report["score_basis"] == "historical":
        lines.append("- **Score cohort:** historical snapshot")
    elif report["score_cohort"] is not None:
        lines.append(f"- **Score cohort:** no comparable score available for `{report['score_cohort']}`")
    else:
        lines.append("- **Score cohort:** no comparable score available")
    if report["author_family"]:
        if report["role"] == "review":
            lines.append(
                f"- **Author family:** `{report['author_family']}` "
                "(cross-family lanes prioritized first; same-family marked `same-family`)"
            )
        else:
            lines.append(
                f"- **Author family:** `{report['author_family']}` "
                f"(ignored for role `{report['role']}`; applies only to `--role review`)"
            )
    if report["restricted_data"]:
        lines.append("- **Data scope:** `restricted` (requires explicit per-lane authorization)")
    if report["allowed_providers"] is not None:
        allowed_csv = ", ".join(f"`{p}`" for p in report["allowed_providers"])
        lines.append(f"- **Allowed pools:** {allowed_csv}")
    for suggestion in report.get("suggestions", ()):
        lines.append(f"- **Suggestion:** {suggestion}")
    if report.get("evidence"):
        lines.append(f"- **Evidence for the recommendation:** {report['evidence']['grade']} ({'; '.join(report['evidence']['reasons'])})")
    if report.get("closed_pools"):
        lines.append(f"- **Closed pools:** {', '.join(report['closed_pools'])} (no delegated work)")
    if report.get("protected_pools"):
        lines.append(f"- **Protected pools:** {', '.join(report['protected_pools'])} (used only when no other lane can do the work)")
    if report["profile_path"]:
        lines.append(f"- **Project profile:** `{report['profile_path']}`")

    counts = report["candidate_counts"]
    lines.append(
        f"- **Measurements:** `{report['measurements_path']}` "
        f"({counts['historical']} historical, {counts['workspace']} workspace)"
    )
    if report["state_path"]:
        lines.append(
            f"- **Provider state:** `{report['state_path']}` "
            f"(evaluated at `{report['evaluated_at']}`, stale TTL: {report['stale_minutes']} min)"
        )
    else:
        lines.append(
            f"- **Provider state:** none found (evaluated at `{report['evaluated_at']}`; "
            "live quotas unchecked)"
        )

    rec = report["recommended"]
    rec_dispatch_ok = bool(report.get("dispatch_ok", dispatch_ok(rec)))
    if rec:
        account_label = f" · account `{_md_cell(rec['account'])}`" if rec.get("account") else ""
        headroom_str = f"{_fmt_num(rec['headroom'])}%" if rec["headroom"] is not None else "unknown"
        flags_str = f" · flags: {', '.join(rec['flags'])}" if rec["flags"] else ""
        if unit_size:
            proj_hr = (
                f"{_fmt_num(rec['projected_headroom_pct'])}%"
                if rec.get("projected_headroom_pct") is not None
                else "unknown"
            )
            proj_summary = _fmt_projected_cell(rec)
            proj_extra = f" ({proj_summary})" if proj_summary != "-" else ""
            est = rec.get("estimated_burn")
            burn_extra = (
                f" · est burn `+{_fmt_num(est['five_hour_pct'])}%` 5h / `+{_fmt_num(est['weekly_pct'])}%` wk "
                f"× `{_fmt_num(est['safety_margin'])}` (`{est['source']}`)"
                if isinstance(est, dict)
                else ""
            )
            lines.append(
                f"- **Recommended lane:** `{rec['model']}` (`{rec['effort']}`) · "
                f"pool `{rec['pool']}`{account_label} · score `{_fmt_num(rec['score'])}` · "
                f"projected headroom `{proj_hr}`{proj_extra} (current `{headroom_str}`){burn_extra}{flags_str}"
            )
        else:
            lines.append(
                f"- **Recommended lane:** `{rec['model']}` (`{rec['effort']}`) · "
                f"pool `{rec['pool']}`{account_label} · score `{_fmt_num(rec['score'])}` · "
                f"headroom `{headroom_str}`{flags_str}"
            )
        lines.append(f"- **Authorized runner:** {_md_cell(rec['runner'])}")
        lines.append(f"- dispatch_ok: {'true' if rec_dispatch_ok else 'false'}")
        if not rec_dispatch_ok:
            lines.append(
                "- **Dispatch:** not OK. Do not send new units to this pool; "
                "take the next ladder step (below-tier, verification one step higher) or wait for the reset."
            )
    elif report["advisory"]:
        lines.append("- **Recommended lane:** none (advisory only)")
        lines.append("- dispatch_ok: false")
    else:
        lines.append("- **Recommended lane:** none")
        lines.append("- dispatch_ok: false")

    cand = report.get("candidate")
    if cand is not None:
        if cand["found"]:
            elig_str = "yes" if cand["eligible"] else "no"
            dep_str = "true" if cand["deprioritized"] else "false"
            pool_str = f"pool `{_md_cell(cand['pool'])}` (`{_md_cell(cand['pool_state'])}`)"
            if cand.get("account"):
                pool_str += f" · account `{_md_cell(cand['account'])}`"
            cur_hr = f"{_fmt_num(cand['headroom'])}%" if cand.get("headroom") is not None else "unknown"
            if unit_size:
                proj_hr = (
                    f"{_fmt_num(cand['projected_headroom_pct'])}%"
                    if cand.get("projected_headroom_pct") is not None
                    else "unknown"
                )
                proj_summary = _fmt_projected_cell(cand)
                proj_extra = f" ({proj_summary})" if proj_summary != "-" else ""
                hr_str = f"projected headroom `{proj_hr}`{proj_extra} (current `{cur_hr}`)"
            else:
                hr_str = f"headroom `{cur_hr}`"
            reason_str = (
                f" · reason: {_md_cell('; '.join(cand['reasons']))}"
                if (not cand["dispatch_ok"] or (cand.get("connection") and cand["score"] is None)) and cand.get("reasons")
                else ""
            )
            lines.append(
                f"- **Candidate lane:** `{_md_cell(cand['model'])}` (`{_md_cell(cand['effort'])}`) · "
                f"eligible `{elig_str}` · {pool_str} · deprioritized `{dep_str}` · {hr_str}{reason_str}"
            )
        else:
            lines.append(
                f"- **Candidate lane:** `{_md_cell(cand['model'])}` (`{_md_cell(cand['effort'])}`) · "
                f"eligible `no` · {_md_cell(cand['reasons'][0])}"
            )
        lines.append(f"- **Candidate** dispatch_ok: {'true' if cand['dispatch_ok'] else 'false'}")

    pending_info = report.get("pending_unit")
    if isinstance(pending_info, dict):
        if pending_info.get("stored"):
            snap = pending_info["snapshot"]
            five_s = f"{_fmt_num(snap['five_hour_pct'])}%" if snap.get("five_hour_pct") is not None else "unknown"
            wk_s = f"{_fmt_num(snap['weekly_pct'])}%" if snap.get("weekly_pct") is not None else "unknown"
            action = "reused" if pending_info.get("reused") else "saved"
            lines.append(
                f"- **Pending burn snapshot:** {action} unit `{_md_cell(pending_info['unit'])}` "
                f"(`{_md_cell(snap['pool'])}/{_md_cell(snap['model'])}/{_md_cell(snap['effort'])}`, "
                f"size `{snap['unit_size']}`, 5h `{five_s}`, wk `{wk_s}`)"
            )
        else:
            lines.append(
                f"- **Pending burn snapshot:** not saved for unit `{_md_cell(pending_info['unit'])}` "
                f"({_md_cell(pending_info.get('reason', 'skipped'))})"
            )

    if report["warnings"]:
        lines.extend(["", "## Warnings", ""])
        for warning in report["warnings"]:
            clean_warning = str(warning).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
            lines.append(f"- {clean_warning}")

    lines.extend(["", "## Advisory candidates" if report["advisory"] else "## Ranked eligible lanes", ""])
    if report["ranked"]:
        if unit_size:
            lines.extend(
                [
                    "| Rank | Model | Effort | Pool | Family | Score | Delta | Tier | Pool state | Headroom | Est. burn (5h / wk) | Projected | Proj. headroom | s/task | Flags | Source |",
                    "| ---: | --- | --- | --- | --- | ---: | ---: | --- | --- | ---: | --- | --- | ---: | ---: | --- | --- |",
                ]
            )
        else:
            lines.extend(
                [
                    "| Rank | Model | Effort | Pool | Family | Score | Delta | Tier | Pool state | Headroom | s/task | Flags | Source |",
                    "| ---: | --- | --- | --- | --- | ---: | ---: | --- | --- | ---: | ---: | --- | --- |",
                ]
            )
        for row in report["ranked"]:
            headroom_cell = f"{_fmt_num(row['headroom'])}%" if row["headroom"] is not None else "unknown"
            flags_cell = _md_cell(", ".join(row["flags"]) if row["flags"] else "-")
            latency = _fmt_num(row["latency_s"])
            if row["latency_s"] is not None and row["latency_kind"] == "estimate":
                latency += " (estimate)"
            if unit_size:
                proj_hr_cell = (
                    f"{_fmt_num(row['projected_headroom_pct'])}%"
                    if row.get("projected_headroom_pct") is not None
                    else "unknown"
                )
                lines.append(
                    f"| {row['rank']} | `{_md_cell(row['model'])}` | `{_md_cell(row['effort'])}` | "
                    f"`{_md_cell(row['pool'])}` | `{_md_cell(row['family'])}` | "
                    f"{_fmt_num(row['score'])} | {_fmt_delta(row['delta'])} | {_md_cell(row['tier'])} | "
                    f"{_md_cell(row['pool_state'])} | {headroom_cell} | {_md_cell(_fmt_burn_cell(row))} | "
                    f"{_md_cell(_fmt_projected_cell(row))} | {proj_hr_cell} | {latency} | {flags_cell} | "
                    f"{_md_cell(row['source'])} |"
                )
            else:
                lines.append(
                    f"| {row['rank']} | `{_md_cell(row['model'])}` | `{_md_cell(row['effort'])}` | "
                    f"`{_md_cell(row['pool'])}` | `{_md_cell(row['family'])}` | "
                    f"{_fmt_num(row['score'])} | {_fmt_delta(row['delta'])} | {_md_cell(row['tier'])} | "
                    f"{_md_cell(row['pool_state'])} | {headroom_cell} | {latency} | {flags_cell} | "
                    f"{_md_cell(row['source'])} |"
                )
    else:
        lines.append("_No ranked lanes._")

    if report["excluded"]:
        if unit_size:
            lines.extend(
                [
                    "",
                    "## Excluded lanes",
                    "",
                    "| Model | Effort | Pool | Family | Score | Projected | Reason |",
                    "| --- | --- | --- | --- | ---: | --- | --- |",
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    "## Excluded lanes",
                    "",
                    "| Model | Effort | Pool | Family | Score | Reason |",
                    "| --- | --- | --- | --- | ---: | --- |",
                ]
            )
        for row in report["excluded"]:
            reason_cell = _md_cell("; ".join(row["reasons"]))
            if unit_size:
                lines.append(
                    f"| `{_md_cell(row['model'])}` | `{_md_cell(row['effort'])}` | "
                    f"`{_md_cell(row['pool'])}` | `{_md_cell(row['family'])}` | "
                    f"{_fmt_num(row['score'])} | {_md_cell(_fmt_projected_cell(row))} | {reason_cell} |"
                )
            else:
                lines.append(
                    f"| `{_md_cell(row['model'])}` | `{_md_cell(row['effort'])}` | "
                    f"`{_md_cell(row['pool'])}` | `{_md_cell(row['family'])}` | "
                    f"{_fmt_num(row['score'])} | {reason_cell} |"
                )

    return "\n".join(lines) + "\n"


COMPACT_ROUTING_MAX_LINES = 12
COMPACT_RECORD_BURN_MAX_LINES = 10
_COMPACT_DISPATCH_RE = re.compile(r"^(?:Candidate )?dispatch_ok:\s*(?:true|false)$")
_COMPACT_DECISION_RE = re.compile(r"^(?:Decision|Accounts|Recommended lane|Candidate lane|Pending burn snapshot|Dispatch|Suggestion|Evidence for the recommendation):")
_COMPACT_BURN_RE = re.compile(
    r"^(?:# Burn calibration recorded\b|"
    r"(?:Lane|Unit|Recorded at|Observed delta|Calibration updated|"
    r"Updated estimate \(.+\)|Updated provider state \(.+\)):\s)"
)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s")
_MD_BULLET_RE = re.compile(r"^-\s+\S")


def _configure_stdio():
    """Ensure UTF-8 stdout/stderr on Windows consoles without crashing on custom streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def compact_markdown(markdown_text, *, record_burn=False):
    """Distill full routing or --record-burn Markdown into a concise bounded summary."""
    decisions = []
    warnings = []
    in_warnings = False

    for raw_line in str(markdown_text).splitlines():
        line = raw_line.strip()
        if _MD_HEADING_RE.match(line):
            in_warnings = line == "## Warnings"
            if not (record_burn and line.startswith("# Burn calibration recorded")):
                continue
        field = re.sub(r"^-\s+", "", line).replace("**", "")
        if in_warnings:
            if _MD_BULLET_RE.match(line):
                warnings.append(line)
        elif record_burn:
            if _COMPACT_BURN_RE.match(field):
                decisions.append(line)
        elif _COMPACT_DISPATCH_RE.match(field) or _COMPACT_DECISION_RE.match(field):
            decisions.append(line)

    combined = list(decisions)
    if warnings:
        combined.append("## Warnings")
        combined.extend(warnings)
    if not combined:
        return ""

    limit = COMPACT_RECORD_BURN_MAX_LINES if record_burn else COMPACT_ROUTING_MAX_LINES
    if len(combined) > limit:
        kept = combined[: limit - 1]
        omitted = len(combined) - len(kept)
        kept.append(f"- ... (+{omitted} additional lines omitted)")
    else:
        kept = combined
    return "\n".join(kept) + "\n"


def _parse_author_family_arg(raw):
    text = raw.strip() if isinstance(raw, str) else ""
    if not text or not POOL_ID.fullmatch(text):
        raise argparse.ArgumentTypeError(
            f"invalid author family {raw!r} (expected a provider family ID like claude, openai, google, deepseek)"
        )
    norm = normalize_family(text)
    if norm == "unknown" or not POOL_ID.fullmatch(norm):
        raise argparse.ArgumentTypeError(f"invalid author family {raw!r} (cannot be 'unknown')")
    return norm


def _parse_providers_arg(raw):
    tokens = [part.strip() for part in raw.split(",") if part.strip()]
    if not tokens:
        raise argparse.ArgumentTypeError("--providers must specify at least one provider.")
    seen = []
    for tok in tokens:
        pool = normalize_pool(tok)
        if pool not in seen:
            seen.append(pool)
    return seen


def _parse_non_negative_int(raw):
    try:
        value = int(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"invalid integer: {raw!r}") from err
    if value < 0:
        raise argparse.ArgumentTypeError("value must be >= 0")
    return value


def _parse_unit_size_arg(raw):
    try:
        return _validate_unit_size(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def _parse_safety_margin_arg(raw):
    try:
        value = float(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"invalid float: {raw!r}") from err
    try:
        return _validate_safety_margin(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def _parse_pct_arg(raw):
    try:
        value = float(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"invalid percentage: {raw!r}") from err
    try:
        return _validate_pct_value(value, "percentage")
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def _parse_candidate_arg(raw):
    try:
        parse_candidate_spec(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err
    return raw.strip()


def _parse_manager_pool_arg(raw):
    try:
        return _parse_pool_id(raw, "manager pool")
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def _parse_unit_id_arg(raw):
    try:
        return _validate_unit_id(raw)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def build_parser():
    parser = argparse.ArgumentParser(
        description=(
            "Deterministically rank eligible orchestration lanes from model measurements and "
            "live provider-state.json using the +/-3-point equivalence rubric, with optional "
            "pre-dispatch projected quota guard and self-calibrating burn recording. "
            "For --role review, candidates are scored by 0.5*accuracy + 0.3*reasoning + 0.2*knowledge "
            "(falling back to 0.6*accuracy + 0.4*reasoning when knowledge is absent; requires accuracy and reasoning), "
            "prioritizing cross-family reviewers first when --author-family is supplied."
        )
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path("."),
        help="Workspace directory used to locate default .orchestration/ files (default: '.').",
    )
    parser.add_argument(
        "--measurements",
        type=Path,
        default=None,
        help="Measurements Markdown file (default: <workspace>/.orchestration/model-measurements.md if present, else bundled reference).",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=None,
        help="Provider state JSON file (default: <workspace>/.orchestration/provider-state.json if present).",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        default=None,
        help="Project profile with explicit authorized lanes (default: <workspace>/.orchestration/project-profile.md).",
    )
    parser.add_argument(
        "--role",
        choices=ROLES,
        default="coding",
        help=(
            "Task profile role to rank (default: coding). "
            "'review' uses 0.5*accuracy + 0.3*reasoning + 0.2*knowledge "
            "(or 0.6*accuracy + 0.4*reasoning without knowledge)."
        ),
    )
    parser.add_argument(
        "--cohort",
        metavar="ID",
        help="Use only this live scoring cohort (default: the sole eligible live cohort, or historical evidence).",
    )
    parser.add_argument(
        "--author-family",
        type=_parse_author_family_arg,
        default=None,
        metavar="FAMILY",
        help="Author model family for --role review (e.g. claude, openai, google, deepseek); prioritizes known cross-family lanes and flags same-family lanes.",
    )
    parser.add_argument(
        "--difficulty",
        choices=DIFFICULTIES,
        help=(
            "easy: take a lane whose score reaches the easy floor, by quota room and speed instead of score. "
            "normal and hard rank by score (default: normal)."
        ),
    )
    parser.add_argument(
        "--manager-pool",
        type=_parse_manager_pool_arg,
        default=None,
        metavar="POOL",
        help="Pool of the coordinator's own session. Easy work uses it after the others. Overrides the project profile.",
    )
    parser.add_argument(
        "--high-stakes",
        action="store_true",
        help=(
            "Require independent review. With --role review, refuse a reviewer of the author's or an unknown family "
            "(needs --author-family). With other roles, warn when no independent reviewer could start now."
        ),
    )
    parser.add_argument(
        "--providers",
        type=_parse_providers_arg,
        default=None,
        metavar="CSV",
        help="Additional comma-separated provider/pool filter (e.g. claude,openai,google).",
    )
    parser.add_argument(
        "--list-lanes",
        action="store_true",
        help="Print the lanes that the project profile authorizes as a JSON array and stop.",
    )
    parser.add_argument(
        "--advisory",
        action="store_true",
        help="Rank every measured lane without the project profile. Nothing is dispatchable.",
    )
    parser.add_argument(
        "--restricted-data",
        action="store_true",
        help="Restrict eligible lanes to those explicitly authorized for restricted data in the project profile.",
    )
    parser.add_argument(
        "--candidate",
        type=_parse_candidate_arg,
        default=None,
        metavar="MODEL:EFFORT",
        help="Check a specific chosen lane (eligibility, pool state, deprioritized, projected headroom, dispatch_ok) without changing the ranking.",
    )
    parser.add_argument(
        "--candidate-pool",
        metavar="POOL",
        help="Pool for --candidate. Required when MODEL:EFFORT occurs in more than one pool.",
    )
    parser.add_argument(
        "--account",
        metavar="CODEX_ACCOUNT",
        help="Check Codex lanes against the selected codex-<name> account and any shared codex pool.",
    )
    parser.add_argument(
        "--unit",
        type=_parse_unit_id_arg,
        default=None,
        metavar="ID",
        help="Unique attempt ID for the quota reservation (with --unit-size) or for --record-burn.",
    )
    parser.add_argument(
        "--unit-size",
        type=_parse_unit_size_arg,
        default=None,
        metavar="SIZE",
        help=f"Work unit size ({'|'.join(UNIT_SIZES)}) for pre-dispatch projected quota guard or --record-burn.",
    )
    parser.add_argument(
        "--safety-margin",
        type=_parse_safety_margin_arg,
        default=None,
        metavar="FLOAT",
        help=(
            f"Override automatic burn safety margin ({SAFETY_MARGIN_MIN_OVERRIDE:g} to "
            f"{SAFETY_MARGIN_MAX_OVERRIDE:g}) when --unit-size is specified."
        ),
    )
    writes = parser.add_mutually_exclusive_group()
    writes.add_argument(
        "--record-burn",
        action="store_true",
        help="Record observed post-unit quota burn into provider-state.json (_calibration + live percentages).",
    )
    writes.add_argument(
        "--cancel-unit",
        type=_parse_unit_id_arg,
        metavar="ID",
        help="Cancel a pending attempt and release its quota reservations.",
    )
    writes.add_argument(
        "--finish-unit",
        type=_parse_unit_id_arg,
        metavar="ID",
        help="Record a pending attempt's completion time before quota readings arrive.",
    )
    parser.add_argument(
        "--unstarted",
        action="store_true",
        help="With --cancel-unit, declare that the cancelled worker never started.",
    )
    parser.add_argument(
        "--finished-at",
        metavar="UTC",
        help="Worker completion time for --finish-unit or --record-burn --unit.",
    )
    parser.add_argument(
        "--burn-provider",
        default=None,
        metavar="PROVIDER",
        help="Provider/pool for --record-burn (e.g. codex, claude, gemini, deepseek; optional when --unit is set).",
    )
    parser.add_argument(
        "--burn-model",
        default=None,
        metavar="MODEL",
        help="Model ID for --record-burn (e.g. gpt-6.2-sol, claude-opus-5-6; optional when --unit is set).",
    )
    parser.add_argument(
        "--burn-effort",
        default=None,
        metavar="EFFORT",
        help="Effort level for --record-burn (default: medium, or pending snapshot's effort when --unit is set).",
    )
    parser.add_argument(
        "--before-5h",
        type=_parse_pct_arg,
        default=None,
        metavar="PCT",
        help="Observed five_hour_pct before running the unit (paired with --after-5h).",
    )
    parser.add_argument(
        "--after-5h",
        type=_parse_pct_arg,
        default=None,
        metavar="PCT",
        help="Observed five_hour_pct after running the unit (paired with --before-5h).",
    )
    parser.add_argument(
        "--before-weekly",
        type=_parse_pct_arg,
        default=None,
        metavar="PCT",
        help="Observed weekly_pct before running the unit (paired with --after-weekly).",
    )
    parser.add_argument(
        "--after-weekly",
        type=_parse_pct_arg,
        default=None,
        metavar="PCT",
        help="Observed weekly_pct after running the unit (paired with --before-weekly).",
    )
    parser.add_argument(
        "--reset-occurred",
        action="store_true",
        help="Indicate a quota window reset occurred during the unit; skip EWMA update while still writing live after percentages.",
    )
    parser.add_argument(
        "--now",
        default=None,
        metavar="ISO_TIMESTAMP",
        help="Override current UTC time (ISO-8601, e.g. 2026-11-21T16:00:00Z) for deterministic TTL/cooldown checks.",
    )
    parser.add_argument(
        "--stale-minutes",
        type=_parse_non_negative_int,
        default=DEFAULT_STALE_MINUTES,
        metavar="INT",
        help=f"Maximum age in minutes before provider-state readings are flagged stale (default: {DEFAULT_STALE_MINUTES}).",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help=(
            f"Render concise decision-only Markdown (<={COMPACT_ROUTING_MAX_LINES} lines for routing, "
            f"<={COMPACT_RECORD_BURN_MAX_LINES} lines for --record-burn)."
        ),
    )
    return parser


def _locally_weak(item):
    return bool(item["local"]) and item["local"]["verdict"] == "weak"


def dispatch_ok(recommended, *, authorized=True, easy_trial=False):
    """Reject stale lanes and lanes past the observed or projected move mark.

    Overflowing lanes (projected >= 95%) never become the recommendation; they are excluded and
    reported as blocked. A recommendation that is `deprioritized` or `projected-deprioritized`
    means: do not dispatch new units to that pool (take the next ladder step or wait for the reset).
    """
    if not authorized or not isinstance(recommended, dict):
        return False
    return not (
        ("score" in recommended and recommended["score"] is None and not easy_trial)
        or recommended.get("stale")
        or recommended.get("quota_unknown")
        or recommended.get("pending_replay")
        or recommended.get("deprioritized")
        or recommended.get("projected_deprioritized")
        or recommended.get("projected_overflow")
        or recommended.get("protection_applies")
        or recommended.get("pool_state") == "blocked"
    )


def _reason_codes(row, *, advisory, strict_review):
    """Name everything that keeps this lane from starting."""
    if "reasons" in row:  # An excluded lane.
        codes = [EXCLUSION_CODES[reason] for reason in row["reasons"] if reason in EXCLUSION_CODES]
        if row["projected_overflow"]:
            codes.append("projected_overflow")
        elif len(codes) < len(row["reasons"]):
            codes.append(f"pool_{row['pool_state'].replace('-', '_')}")
    else:
        codes = [field for field in ("stale", "quota_unknown") if row[field]]
        if row["projected_deprioritized"]:
            codes.append("projected_deprioritized")
        elif row["deprioritized"]:
            codes.append("deprioritized")
        if row["protection_applies"]:
            codes.append("protected")
        if row["score"] is None:
            codes.append("no_score")
        if advisory:
            codes.append("advisory_only")
    if strict_review and not row["cross_family"]:
        codes.append("independence_required")
    return codes


def build_decision(result, pending_unit, *, role, difficulty, high_stakes, easy_floor, advisory):
    """Say which one lane this request is about and whether its worker may start. Callers read can_start."""
    strict_review = high_stakes and role == "review"
    candidate = result["candidate"]
    replay = bool(pending_unit and pending_unit.get("reused"))
    chosen = candidate or result["recommended"]
    if replay:  # The reservation names the lane, even if another one ranks first by now.
        snapshot = pending_unit["snapshot"]
        pool = snapshot["pool"]
        account = pool if _is_codex_account(pool) or accounts.named(pool) else None
        chosen = {**snapshot, "pool": snapshot.get("route_pool") or ("codex" if account else snapshot["pool"]), "account": account}

    def lane(row):
        return {field: row.get(field) for field in ("model", "effort", "pool", "account", "score")} if row else None

    def key(row):
        return lane_key(row["model"], row["effort"], row["pool"])

    row = next((row for row in result["ranked"] + result["excluded"] if chosen and key(row) == key(chosen)), None)
    selected = lane(chosen)
    if replay and row:
        selected["score"] = row["score"]

    codes = ["replay"] if replay else []
    if row:
        codes += _reason_codes(row, advisory=advisory, strict_review=strict_review)
    elif chosen and not replay:
        codes.append("ambiguous" if "ambiguous" in candidate["flags"] else "not_found")
    elif not chosen:
        codes.append("advisory_only" if advisory else "independence_required" if strict_review else "no_lane")
    if candidate and candidate["dispatch_ok"] and candidate["score"] is None:
        codes = ["easy_trial"]
    expiry_reason = row.get("reason") if row and not replay and candidate is None else None
    if expiry_reason:
        codes += row["reason_codes"]
    codes = codes or ["ready"]
    if difficulty == "easy" and role != "review":
        if easy_floor is None:
            codes.append("easy_floor_off")
        elif row and row["score"] is not None:
            codes.append("good_enough" if row["score"] >= easy_floor else "below_easy_floor")

    usable = [item for item in result["ranked"] if item["cross_family"] or not strict_review]
    decision = {
        "selected": selected,
        "requested": candidate is not None,
        "can_start": not replay and (candidate["dispatch_ok"] if candidate else dispatch_ok(result["recommended"])),
        "reserved": bool(pending_unit and pending_unit["stored"]),
        "reason_codes": codes,
        "best_scored": lane(max(
            (item for item in usable if item["score"] is not None), key=lambda item: item["score"], default=None
        )),
        # A replayed unit already has its lane; another one would do the same work twice.
        "next_startable": None if replay else lane(next(
            (item for item in usable if item is not row and dispatch_ok(item, authorized=not advisory)), None
        )),
        "required_verification": (
            "independent review" if high_stakes
            else "one step higher" if row and (row.get("tier") or "").startswith("below")
            else "normal"
        ),
    }
    if expiry_reason:
        decision["reason"] = expiry_reason
    if not replay and result.get("wait_lane"):
        waiting, seconds = result["wait_lane"]
        decision.update(wait_lane=lane(waiting), wait_seconds=seconds)
    if high_stakes and role != "review" and not replay:
        decision["review_lane"] = lane(result.get("review_lane"))
        if decision["review_lane"] is None:
            decision["warning_codes"] = ["no_review_capacity"]
    return decision


def _attempt_weight(snapshot):
    size = _validate_unit_size(snapshot.get("unit_size"))
    return UNIT_SIZE_MULTIPLIERS[size] * model_burn_weight(snapshot["model"], snapshot["effort"])


def _reduce_overlap_weight(overlap, removed_weight, remaining_weight, *, solo):
    weight = max(remaining_weight, overlap["weight"] - removed_weight)
    # Completed members can still account for weight before a sample is recorded.
    if (solo and not overlap.get("sample_recorded") and not overlap.get("completed_weight")
            and not overlap.get("unverified") and not overlap.get("started_peer")
            and math.isclose(weight, remaining_weight)):
        return None
    return {**overlap, "weight": weight}


def _window_overlaps(entry):
    """Read older whole-attempt groups as the same group in each window."""
    if "overlap" in entry:
        return dict.fromkeys(QUOTA_WINDOWS, entry["overlap"])
    return entry.get("window_overlaps", {})


def _set_window_overlap(entry, window, group):
    groups = dict(_window_overlaps(entry))
    entry.pop("overlap", None)
    if group:
        groups[window] = group
    else:
        groups.pop(window, None)
    if groups:
        entry["window_overlaps"] = groups
    else:
        entry.pop("window_overlaps", None)


def _mark_overlap_samples(pending, sampled_windows, counted_groups):
    """Count a group once across windows while recording which windows contributed.

    A group whose windows only showed zero deltas is not counted yet.
    """
    for entry in pending.values():
        for window, group in _window_overlaps(entry).items():
            windows = sampled_windows.get(group["id"])
            if not windows:
                continue
            group = dict(group)
            if group["id"] in counted_groups:
                group["sample_recorded"] = True
            if window in windows:
                group["window_recorded"] = {**group.get("window_recorded", {}), window: True}
            _set_window_overlap(entry, window, group)


def _retain_overlap_observation(group, unit_id, weight, end, *, is_reset, account_unverified):
    group = dict(group)
    completed_units = group.get("completed_units", [])
    if unit_id not in completed_units:
        group["completed_units"] = [*completed_units, unit_id]
        group["completed_weight"] = round(float(group.get("completed_weight", 0.0)) + weight, 8)
    if is_reset:
        group["reset_occurred"] = True
    if account_unverified:
        group["unverified"] = True
    if not is_reset and not account_unverified:
        previous = _quota_time(group.get("last_observation", {}).get("source_time"))
        if previous is None or parse_iso_utc(end["source_time"]) >= previous:
            group["last_observation"] = end
    return group


def _was_started(entry):
    return entry.get("started_at") is not None or entry.get("finished_at") is not None


def _dropped_below_baseline(entry, window, end):
    """True when a later reading is below the unit's own baseline, which only a quota reset explains."""
    start = entry.get("observations", {}).get(window) or _quota_observation(entry, window)
    began, ended = _quota_time(start.get("source_time")), _quota_time(end.get("source_time"))
    return _window_reset(start, end) or (
        None not in (began, ended, start.get("pct"), end.get("pct")) and began < ended and end["pct"] < start["pct"]
    )


def remove_overlap_peer(pending, unit_id, *, unstarted=False):
    """Drop a cancelled or pruned unit's weight and return eligible deferred samples."""
    deferred_samples = []
    removed = pending.pop(unit_id)
    if not isinstance(removed, dict):
        return deferred_samples
    if not all(isinstance(removed.get(key), str) for key in ("model", "effort", "unit_size")):
        return deferred_samples
    try:
        removed_weight = _attempt_weight(removed)
    except ValueError:
        return deferred_samples  # A legacy audit marker can have no model or unit size.
    groups = _window_overlaps(removed)
    if not isinstance(groups, dict):
        return deferred_samples
    started = _was_started(removed)
    for window, group in groups.items():
        if not isinstance(group, dict) or not isinstance(group.get("id"), str):
            continue
        all_peers = [
            entry for entry in pending.values()
            if isinstance(entry, dict) and _window_overlaps(entry).get(window, {}).get("id") == group["id"]
        ]
        pending_peers = [entry for entry in all_peers if _burn_window_status(entry)[window] == "pending"]
        if all_peers:
            peer_group = _window_overlaps(all_peers[0])[window]
            if removed.get("account_unverified") or group.get("unverified"):
                peer_group = {**peer_group, "unverified": True}
            if started:
                # It used quota too, so a unit that later remains alone cannot train its lane on the total.
                peer_group = {**peer_group, "started_peer": True}
            group = peer_group
            drop_weight = unstarted or unit_id not in group.get("completed_units", [])
            reduced = _reduce_overlap_weight(
                group, removed_weight if drop_weight else 0.0,
                sum(_attempt_weight(peer) for peer in all_peers),
                solo=len(all_peers) == 1,
            )
            for peer in all_peers:
                _set_window_overlap(peer, window, reduced)
        if (
            not pending_peers and not group.get("window_recorded", {}).get(window)
            and not group.get("reset_occurred") and not group.get("unverified")
            and not removed.get("account_unverified")
            and float(group.get("completed_weight", 0.0)) > 0.0 and isinstance(group.get("last_observation"), dict)
            and not _dropped_below_baseline(removed, window, group["last_observation"])
        ):
            deferred_samples.append((window, removed["pool"], group))
    return deferred_samples


def _restore_missing_overlaps(pending):
    """Older versions could leave a late counter and its peer ungrouped on disk."""
    buckets = defaultdict(dict)
    for uid, entry in pending.items():
        for window, status in _burn_window_status(entry).items():
            if status != "pending" or window in entry.get("window_endpoints", {}):
                continue
            start = entry.get("observations", {}).get(window) or _quota_observation(entry, window)
            stamp = _quota_time(start.get("source_time"))
            if stamp is not None:
                key = (entry["pool"], window, stamp, entry[f"{window}_pct"])
                buckets[key][uid] = entry
    for (_, window, _, _), peers in buckets.items():
        if len(peers) < 2:
            continue
        missing = [uid for uid, entry in peers.items() if window not in _window_overlaps(entry)]
        if not missing:
            continue
        existing = next((_window_overlaps(entry)[window] for entry in peers.values()
                         if window in _window_overlaps(entry)), None)
        if existing is None:
            first_id = min(peers, key=lambda uid: peers[uid].get("created_at") or "")
            first = peers[first_id]
            start = first.get("observations", {}).get(window) or _quota_observation(first, window)
            existing = {"id": first_id, "observations": {window: start}, "weight": 0.0}
        group = {**existing, "weight": existing["weight"] + sum(_attempt_weight(peers[k]) for k in missing)}
        if any(entry.get("account_unverified") for entry in peers.values()):
            group["unverified"] = True
        for entry in peers.values():
            _set_window_overlap(entry, window, group)


def _save_completed_windows(pending, snapshot, now):
    """Freeze a finished attempt's valid endpoint before a new job changes the counter."""
    for window, observation in snapshot["observations"].items():
        measured = _quota_time(observation.get("source_time"))
        if measured is None or measured > now:
            continue
        peers = [entry for entry in pending.values() if entry["pool"] == snapshot["pool"]
                 and not _expired_pending(entry, now) and _burn_window_status(entry)[window] == "pending"
                 and window not in entry.get("window_endpoints", {})]
        # An active peer could still contribute to this interval.
        if not peers or any(
            not entry.get("finished_at")
            or not _covers_completion(entry, observation, parse_iso_utc(entry["finished_at"])) for entry in peers
        ):
            continue
        for entry in peers:
            start = entry.get("observations", {}).get(window) or _quota_observation(entry, window)
            baseline = _quota_time(start.get("source_time"))
            if baseline is not None and measured > baseline:
                entry["window_endpoints"] = {**entry.get("window_endpoints", {}), window: observation}
                item = entry.get("reservations", {}).get(entry["pool"], {}).get(window)
                if item is not None:
                    item["remaining"] = 0.0
                    item.pop("auto_credits", None)


def _start_overlap(pending, snapshot, now):
    """A late weekly reading may still be shared after a five-hour sample closed."""
    _save_completed_windows(pending, snapshot, now)
    for window, status in _burn_window_status(snapshot).items():
        if status != "pending":
            continue
        peers = {
            uid: entry for uid, entry in pending.items()
            if entry["pool"] == snapshot["pool"] and not _expired_pending(entry, now)
            and _burn_window_status(entry)[window] == "pending"
            and window not in entry.get("window_endpoints", {})
        }
        if not peers:
            continue
        first_id = min(peers, key=lambda uid: peers[uid].get("created_at") or "")
        first = peers[first_id]
        group = _window_overlaps(first).get(window)
        if group is None:
            baseline = first.get("observations", {}).get(window) or _quota_observation(first, window)
            group = {
                "id": first_id,
                "observations": {window: baseline},
                "weight": sum(_attempt_weight(entry) for entry in peers.values()),
            }
        group = {**group, "weight": group["weight"] + _attempt_weight(snapshot)}
        if snapshot.get("account_unverified") or any(entry.get("account_unverified") for entry in peers.values()):
            group["unverified"] = True
        for entry in peers.values():
            _set_window_overlap(entry, window, group)
        _set_window_overlap(snapshot, window, group)


def _store_pending(result, unit_id, request, path, raw_state, pending, provider_states, now, shared_workspace,
                   selected):
    """Persist the selected baseline while the caller holds the state mutex."""
    if path is None:
        reason = "no provider-state.json found"
        result["warnings"].append(f"Cannot store pending snapshot for unit '{unit_id}': {reason}.")
        return {"unit": unit_id, "stored": False, "reason": reason}
    terminal = _finished_units(raw_state).get(unit_id)
    if terminal is not None:
        raise ValueError(f"Unit '{unit_id}' has terminal status '{terminal}'. Use a new unit ID.")

    chosen = result["candidate"]
    if chosen is None:
        chosen = result["recommended"]
        allowed = dispatch_ok(chosen)
    else:
        allowed = chosen["dispatch_ok"]
    prior = parse_pending(raw_state).get(unit_id)
    if prior is not None:
        usual = {"difficulty": "normal", "high_stakes": False}  # What a record from before these options means.
        if "request" in prior:
            same = {**usual, **prior["request"]} == request
        else:
            same = usual.items() <= request.items() and chosen is not None and (
                chosen.get("account") or chosen.get("pool"),
                canonical_model_id(chosen["model"]).lower(),
                chosen["effort"],
                request["unit_size"],
            ) == (
                prior["pool"], canonical_model_id(prior["model"]).lower(), prior["effort"], prior["unit_size"],
            )
        route = prior["pool"].partition(":")[0]
        if not same or (route in accounts.POOLS and selected.get(route, route) != prior["pool"]):
            raise ValueError(f"Unit '{unit_id}' identity conflict. Use a new unit ID for a different attempt.")
        if _expired_pending(prior, now):
            raise ValueError(f"Unit '{unit_id}' has expired. Use a new unit ID for a different attempt.")
        if result["candidate"] is not None:
            result["candidate"]["dispatch_ok"] = False
            result["candidate"]["flags"].append("pending-replay")
        if result["recommended"] is not None:
            result["recommended"]["pending_replay"] = True
        return {"unit": unit_id, "stored": True, "reused": True, "snapshot": prior}
    if not allowed:
        return {"unit": unit_id, "stored": False, "reason": "chosen lane is not dispatchable (dispatch_ok: false)"}

    pool = chosen.get("account") or chosen["pool"]
    pstate = provider_states[pool]
    snapshot = {
        "pool": pool,
        "route_pool": chosen["pool"],
        **({"connection": chosen["connection"]} if "connection" in chosen else {}),
        "model": chosen["model"],
        "effort": chosen["effort"],
        "unit_size": request["unit_size"],
        "five_hour_pct": pstate["five_hour_usable_pct"],
        "weekly_pct": pstate["weekly_usable_pct"],
        "observed_at": pstate["observed_at"],
        "created_at": format_iso_precise(now),
        "observations": pstate["observations"],
        "reservations": chosen["reservation_budgets"],
        "request": request,
    }
    snapshot["window_status"] = _burn_window_status(snapshot)
    _start_overlap(pending, snapshot, now)
    pending[unit_id] = snapshot
    if shared_workspace is not None:
        import shared_quota

        budgets = snapshot["reservations"][pool]
        amounts = [budgets.get(window, {}).get("remaining", 0) for window in QUOTA_WINDOWS]
        shared_quota.reserve(shared_workspace, pool, unit_id, *amounts, now=now)
    try:
        _write_json_atomic(path, {**raw_state, PENDING_KEY: pending})
    except Exception:
        if shared_workspace is not None:
            shared_quota.release(shared_workspace, unit_id)
        raise
    return {"unit": unit_id, "stored": True, "snapshot": snapshot}


@serialized_write(lambda state_path, **kwargs: state_path)
def mark_unit_finished(state_path, *, unit, finished_at=None, now=None):
    """Persist a pending worker's completion time without confirming any windows."""
    unit_id = _validate_unit_id(unit)
    path = Path(state_path)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"Refusing to read or write provider state through symlink: {path}")
    raw_state = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw_state, dict):
        raise ValueError("provider-state.json must contain a JSON object keyed by pool name.")
    pending = parse_pending(raw_state)
    snap = pending.get(unit_id)
    if snap is None:
        raise ValueError(f"No pending burn snapshot found for unit '{unit_id}' in {path}.")
    eval_now = _evaluation_time(now)
    if _expired_pending(snap, eval_now):
        raise ValueError(f"Unit '{unit_id}' has expired.")
    created = _quota_time(snap.get("created_at"))
    if created is not None and eval_now < created:
        raise ValueError(f"Completion time precedes creation of unit '{unit_id}'.")
    saved_finish, finish = _completion_boundary(snap, finished_at, eval_now)
    recorded_finish = snap.get("finished_at") or (
        format_iso_precise(finish if finish is not None else eval_now)
    )
    if saved_finish is None:
        raw_pending = raw_state[PENDING_KEY]
        stored_id = next(uid for uid in reversed(raw_pending) if uid.strip() == unit_id)
        raw_pending[stored_id]["finished_at"] = recorded_finish
        _write_json_atomic(path, raw_state)
    _finish_shared(path, unit_id, recorded_finish)
    return {"mode": "finish_unit", "unit": unit_id, "finished_at": recorded_finish}


def learn_deferred_samples(raw_state, pending, deferred_samples, eval_now):
    """Record the pool samples that waited for a unit which was cancelled or pruned."""
    if not deferred_samples:
        return
    cal = parse_calibration(raw_state)
    sampled_windows = defaultdict(set)
    counted_groups = set()
    for window, pool, group in deferred_samples:
        start = group["observations"].get(window)
        end = group["last_observation"]
        if not isinstance(start, dict):
            continue
        before, after = start.get("pct"), end.get("pct")
        if (type(before) not in (int, float) or type(after) not in (int, float)
                or not 0 <= before <= after <= 100 or _window_reset(start, end)):
            continue
        delta = round(float(after) - float(before), 4)
        pool_weight = float(group["completed_weight"])
        pool_cal = cal["pools"].setdefault(pool, {
            "samples": 0, "five_hour_per_m": None, "weekly_per_m": None, "max_ratio": 1.0,
            "windows": _window_calibration(None, {}, CALIBRATION_KEY),
        })
        per_m_field = f"{window}_per_m"
        prior_per_m = pool_cal.get(per_m_field)
        if delta == 0.0 and prior_per_m is None:
            continue
        if delta > 0.0 and group["id"] not in counted_groups and not group.get("sample_recorded"):
            pool_cal["samples"] += 1
        if delta > 0.0:
            counted_groups.add(group["id"])
        sampled_windows[group["id"]].add(window)
        pool_cal["updated_at"] = format_iso_utc(eval_now)
        cold_per_m = DEFAULT_BURN_PER_M.get(pool.partition(":")[0], FALLBACK_BURN_PER_M)[f"{window}_pct"]
        trust = _calibration_trust(pool_cal["windows"][window]["updated_at"], eval_now)
        expected = (_aged(prior_per_m, cold_per_m, trust) if prior_per_m is not None else cold_per_m) * pool_weight
        _learn_window(pool_cal, window, delta, pool_weight, expected, cold_per_m, cal["alpha"], eval_now)
    if sampled_windows:
        raw_state[CALIBRATION_KEY] = cal
        _mark_overlap_samples(pending, sampled_windows, counted_groups)


@serialized_write(lambda state_path, **kwargs: state_path)
def cancel_unit(state_path, *, unit, now=None, unstarted=False):
    """Release an attempt's reservations and finalize any deferred pool samples."""
    unit_id = _validate_unit_id(unit)
    path = Path(state_path)
    raw_state = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw_state, dict):
        raise ValueError("provider-state.json must contain a JSON object keyed by pool name.")
    pending = parse_pending(raw_state)
    if unit_id not in pending:
        cancelled = _finished_units(raw_state).get(unit_id) == "cancelled"
        return {"mode": "cancel_unit", "unit": unit_id, "cancelled": cancelled, "reused": cancelled}
    if unstarted:
        started = _was_started(pending[unit_id])
        if not started and path.parts[-2:] == WORKSPACE_STATE.parts:
            from unit import LOG, load_units
            started = "launched_at" in load_units(path.parent.parent / LOG).get(unit_id, {})
        if started:
            raise ValueError(f"Unit '{unit_id}' was started. Cancel it without --unstarted.")
    eval_now = _evaluation_time(now)
    states, _ = parse_provider_state(raw_state, eval_now, DEFAULT_STALE_MINUTES)
    pending, _ = _reconcile_reservations(pending, states, eval_now, cancelled_unit=unit_id)
    deferred_samples = remove_overlap_peer(pending, unit_id, unstarted=unstarted)
    learn_deferred_samples(raw_state, pending, deferred_samples, eval_now)
    if pending:
        raw_state[PENDING_KEY] = pending
    else:
        raw_state.pop(PENDING_KEY, None)
    record_unit_status(raw_state, unit_id, "cancelled")
    _write_json_atomic(path, raw_state)
    _release_shared(path, unit_id)
    return {"mode": "cancel_unit", "unit": unit_id, "cancelled": True}


def grade_evidence(lane, cohort, now, rows, sources_disagree):
    """Say how far the recommended lane's score can be trusted, from the rows behind it: strong, fair or weak."""
    if not lane or lane["score"] is None:
        return None
    reasons, points = [], 0
    local = lane["local"]
    if local and local["total"] >= 8:
        reasons.append(f"accepted first here {local['passed']} of {local['total']} times")
        points += 2 if local["verdict"] == "proven" else 0
    else:
        reasons.append("few or no results from this project")
    if lane["source"] == "historical" or cohort is None:
        reasons.append("bundled scores, run the benchmark update")
    else:
        sources = {row["source"].lower() for row in rows}
        old = any(now.date() - datetime.fromisoformat(row["date"]).date() > OLD_EVIDENCE for row in rows)
        if rows:
            reasons.append("scores older than 60 days" if old else "current scores")
        reasons.append(f"{len(sources)} benchmark source{'' if len(sources) == 1 else 's'}")
        points += (1 if rows and not old else 0) + (1 if len(sources) > 1 else 0)
        if sources_disagree:
            reasons.append("sources disagree")
            points -= 1
    return {"grade": "strong" if points >= 3 else "fair" if points > 0 else "weak", "reasons": reasons}


def routing_quota(raw, now, stale_minutes, selected, *, shared_workspace=None, writing=False, exclude_unit=None):
    """Resolve readings and outstanding reservations inside the caller's shared transaction."""
    import shared_quota

    routed = shared_quota.routing_state(shared_workspace, raw, now) if shared_workspace is not None else raw
    states, warnings = parse_provider_state(routed, now, stale_minutes, selected_accounts=selected)
    pending, reservations = _reconcile_reservations(parse_pending(raw), states, now, cancelled_unit=exclude_unit)
    if shared_workspace is not None:
        if writing:
            shared_quota.reconcile(shared_workspace, pending)
        for pool, state in states.items():
            if not (POOL_ID.fullmatch(pool) or _is_codex_account(pool) or accounts.named(pool)) or pool == "unknown":
                continue
            for window, observation in state["observations"].items():
                amount = shared_quota.others(shared_workspace, pool, now, source_time=observation["source_time"])[window]
                if amount:
                    totals = reservations[pool]
                    totals[window] = totals.get(window, 0) + amount
                    reason = f"another project reserved {amount:g}% ({pool}, {window})"
                    state.setdefault("shared_reasons", []).append(reason)
                    warnings.append(reason)
    return routed, states, warnings, pending, reservations


def routing_measurements(historical, text, now, warnings=None):
    observations = parse_workspace_observations(text, as_of=now.date().isoformat(), warnings=warnings)
    return observations, merge_candidates(historical, observations)


def require_reserved_start(ws, uid, snap):
    """Recheck the reserved lane, replacing its own hold with the current size estimate."""
    now = datetime.now(timezone.utc)
    if not snap or _was_started(snap) or _expired_pending(snap, now):
        raise ValueError("Use a fresh unit reservation.")
    request = snap.get("request", {})
    account = snap["pool"] if _is_codex_account(snap["pool"]) else None
    pool = snap.get("route_pool") or ("codex" if account else snap["pool"].partition(":")[0])
    options = {key: request[key] for key in ("role", "difficulty", "high_stakes", "restricted_data",
               "author_family", "allowed_providers", "cohort", "safety_margin") if key in request}
    if accounts.named(snap["pool"]):
        if not accounts.find(ws, snap["pool"]):
            raise ValueError("The reserved account is no longer configured.")
        options["selected_accounts"] = {**accounts.selections(accounts.load(ws)), pool: snap["pool"]}
    report = resolve_from_paths(workspace=ws, now=now, candidate=f"{snap['model']}:{snap['effort']}",
                                candidate_pool=pool, account=account, unit_size=snap["unit_size"],
                                exclude_unit=uid, **options)
    lane = report["candidate"]
    if not report["decision"]["can_start"]:
        raise ValueError("Cannot start: " + ", ".join(lane["reasons"] or report["decision"]["reason_codes"]))
    if ((lane["account"] or lane["pool"]) != snap["pool"] or lane.get("connection") != snap.get("connection")
            or (not request.get("candidate") and lane["score"] is None)):
        raise ValueError("Lane changed. Check the profile and reserve a new unit.")


def resolve_from_paths(
    *,
    workspace=Path("."),
    measurements_path=None,
    state_path=None,
    profile_path=None,
    role="coding",
    author_family=None,
    allowed_providers=None,
    restricted_data=False,
    now=None,
    stale_minutes=DEFAULT_STALE_MINUTES,
    cohort=None,
    unit_size=None,
    safety_margin=None,
    candidate=None,
    candidate_pool=None,
    account=None,
    unit=None,
    advisory=False,
    difficulty="normal",
    high_stakes=False,
    manager_pool=None,
    selected_accounts=None,
    exclude_unit=None,
):
    """Load files from disk and return the structured lane resolution report dict."""
    _validate_stale_minutes(stale_minutes)
    norm_unit_size = _validate_unit_size(unit_size) if unit_size is not None else None
    norm_safety_margin = _validate_safety_margin(safety_margin) if safety_margin is not None else None
    unit_id = _validate_unit_id(unit) if unit is not None else None
    if unit_id is not None and norm_unit_size is None:
        raise ValueError("unit requires unit_size.")
    if unit_id is not None and selected_accounts is not None:
        raise ValueError("selected_accounts is for a preview and cannot reserve a unit.")
    if unit_id is not None and exclude_unit is not None:
        raise ValueError("Cannot exclude reservations when reserving a unit.")
    ws = Path(workspace)
    if not ws.exists() or not ws.is_dir():
        raise ValueError(f"Workspace directory does not exist: {ws}")

    p_path = Path(profile_path) if profile_path is not None else ws / WORKSPACE_PROFILE
    if advisory and (profile_path is not None or unit_id is not None):
        raise ValueError("advisory ranking ignores the project profile and cannot reserve a unit.")
    if profile_path is not None and not p_path.is_file():
        raise ValueError(f"Project profile does not exist: {p_path}")
    profile = p_path.read_text(encoding="utf-8-sig") if p_path.is_file() and not advisory else ""
    authorized_lanes = parse_authorized_lanes(profile)
    routing = parse_routing(profile)
    if manager_pool is not None:
        routing["manager_pool"] = _parse_pool_id(manager_pool, "manager pool")

    if measurements_path is not None:
        m_path = Path(measurements_path)
        if not m_path.is_file():
            raise ValueError(f"Measurements file does not exist: {m_path}")
    else:
        ws_meas = ws / WORKSPACE_MEASUREMENTS
        m_path = ws_meas if ws_meas.is_file() else BUNDLED_MEASUREMENTS
        if not m_path.is_file():
            raise ValueError(f"Bundled measurements file not found: {m_path}")

    resolved_state_path = None
    if state_path is not None:
        s_path = Path(state_path)
        if not s_path.is_file():
            raise ValueError(f"Provider state file does not exist: {s_path}")
        resolved_state_path = s_path
    else:
        ws_state = ws / WORKSPACE_STATE
        if ws_state.is_file():
            resolved_state_path = ws_state

    meas_text = m_path.read_text(encoding="utf-8-sig")
    historical = parse_historical_candidates(meas_text)
    if (WORKSPACE_DELIMITER in meas_text or m_path.resolve() == BUNDLED_MEASUREMENTS) and BUNDLED_MEASUREMENTS.is_file():
        # The profile and the measurements can come from different releases. Fill only missing rows:
        # current reference models, and replaced ones that the profile still authorizes.
        bundled = BUNDLED_MEASUREMENTS.read_text(encoding="utf-8-sig")
        known = {lane_key(item["model"], item["effort"], item["pool"]) for item in historical}
        for item in parse_historical_candidates(bundled) + [
            item for item in parse_superseded_candidates(bundled)
            if lane_key(item["model"], item["effort"], item["pool"]) in (authorized_lanes or {})
        ]:
            key = lane_key(item["model"], item["effort"], item["pool"])
            if key not in known:
                known.add(key)
                historical.append(item)

    norm_allowed = (
        list(dict.fromkeys(normalize_pool(p) for p in allowed_providers))
        if allowed_providers is not None
        else None
    )

    # The profile and measurements are read-only. Serialize the actual decision
    # and snapshot against other writers, without creating a mutex for advisory calls.
    import connect_ai
    connections = connect_ai.load(ws)
    if connections and unit_id and resolved_state_path is None:
        resolved_state_path = ws / WORKSPACE_STATE
    writing = unit_id is not None and authorized_lanes is not None and resolved_state_path is not None
    import shared_quota

    project_lock = state_lock(resolved_state_path) if writing else nullcontext()
    with project_lock, shared_quota.transaction(ws) as sharing:
        eval_now = now if now is not None else datetime.now(timezone.utc)
        limits = read_limits(ws, eval_now)
        selected = accounts.selections(accounts.load(ws)) if selected_accounts is None else selected_accounts

        state_loaded = False
        raw_state = {}
        provider_states = {}
        state_warnings = []
        calibration = empty_calibration()
        pending = {}
        reservations = {}

        if resolved_state_path is not None and resolved_state_path.is_file():
            try:
                raw_state = json.loads(resolved_state_path.read_text(encoding="utf-8-sig"))
            except (json.JSONDecodeError, RecursionError) as err:
                raise ValueError(f"Invalid JSON in {resolved_state_path}: {err}") from err
            _, provider_states, state_warnings, pending, reservations = routing_quota(
                raw_state, eval_now, stale_minutes, selected, shared_workspace=ws if sharing else None, writing=writing,
                exclude_unit=exclude_unit,
            )
            calibration = parse_calibration(raw_state)
            state_loaded = True
        else:
            state_warnings.append(
                "No provider-state.json found. Availability is unverified and quota headroom is unknown."
            )

        workspace_obs, candidates = routing_measurements(historical, meas_text, eval_now, state_warnings)
        if connections:
            connect_ai.prepare(ws, connections, candidates, provider_states, authorized_lanes, candidate, eval_now)
        easy_learning = routing.pop("easy_learning")
        classes = by_class(load_outcomes(ws), canonical_model_id, warnings=state_warnings)
        bounds = {
            (model, effort): class_stats(rows)["wilson_low"]
            for (task, model, effort, size), rows in classes.items()
            if task == role and size == norm_unit_size and len(rows) >= MIN_UNITS
        } if easy_learning and difficulty == "easy" else {}
        result = resolve_lanes(
            candidates,
            provider_states,
            role=role,
            author_family=author_family,
            allowed_providers=norm_allowed,
            authorized_lanes=authorized_lanes,
            restricted_data=restricted_data,
            state_loaded=state_loaded,
            state_warnings=state_warnings,
            cohort=cohort,
            unit_size=norm_unit_size,
            safety_margin=norm_safety_margin,
            calibration=calibration,
            now=eval_now,
            candidate=candidate,
            candidate_pool=candidate_pool,
            account=account,
            selected_accounts=selected,
            reservations=reservations,
            pool_limits=limits,
            connections=connections,
            outcomes=verdicts(classes),
            easy_bounds=bounds,
            difficulty=difficulty,
            high_stakes=high_stakes,
            **routing,
        )

        pending_unit = None
        if unit_id is not None:
            model, effort = parse_candidate_spec(candidate) if candidate is not None else (None, None)
            request = {
                "candidate": [canonical_model_id(model).lower(), effort] if model is not None else None,
                "candidate_pool": normalize_pool(candidate_pool) if candidate_pool is not None else None,
                "account": _parse_account(account) if account is not None else None,
                "unit_size": norm_unit_size,
                "role": role,
                "cohort": cohort.lower() if cohort else None,
                "author_family": normalize_family(author_family) if author_family else None,
                "allowed_providers": sorted(norm_allowed) if norm_allowed is not None else None,
                "restricted_data": bool(restricted_data),
                "safety_margin": norm_safety_margin,
                "difficulty": difficulty,
                "high_stakes": bool(high_stakes),
            }
            pending_unit = _store_pending(
                result, unit_id, request, resolved_state_path, raw_state, pending, provider_states, eval_now,
                ws if sharing else None, selected,
            )

    return {
        "decision": build_decision(
            result, pending_unit, role=role, difficulty=difficulty, high_stakes=high_stakes,
            easy_floor=routing["easy_floor"], advisory=authorized_lanes is None,
        ),
        "difficulty": difficulty,
        "high_stakes": bool(high_stakes),
        **routing,
        **({"easy_learning": easy_learning} if difficulty == "easy" else {}),
        "role": role,
        "scoring_method": scoring_description(role),
        "equivalence_threshold_points": EQUIVALENCE_POINTS,
        "top_score": result["top_score"],
        "score_basis": result["score_basis"],
        "score_cohort": result["score_cohort"],
        "cross_family_anchored": result["cross_family_anchored"],
        "unit_size": result["unit_size"],
        "safety_margin": result["safety_margin"],
        "author_family": normalize_family(author_family) if author_family else None,
        "restricted_data": bool(restricted_data),
        "allowed_providers": norm_allowed,
        "evaluated_at": format_iso_utc(eval_now),
        "stale_minutes": stale_minutes,
        "measurements_path": str(m_path),
        "state_path": str(resolved_state_path) if resolved_state_path is not None else None,
        "profile_path": str(p_path) if p_path.is_file() else None,
        "advisory": authorized_lanes is None,
        "candidate_counts": {
            "historical": len(historical),
            "workspace": len(workspace_obs),
            "total": len(candidates),
        },
        "warnings": result["warnings"],
        "suggestions": result["suggestions"],
        "protected_pools": sorted(pool for pool, mode in limits.items() if mode == "protect"),
        "closed_pools": sorted(pool for pool, mode in limits.items() if mode == "close"),
        "evidence": grade_evidence(
            result["recommended"], result["score_cohort"], eval_now, result["score_rows"], result["sources_disagree"]
        ),
        **({"accounts": selected} if selected else {}),
        "providers": provider_states,
        "recommended": result["recommended"],
        "dispatch_ok": dispatch_ok(result["recommended"]),
        "candidate": result["candidate"],
        "pending_unit": pending_unit,
        **({"order_without_expiry": result["order_without_expiry"]} if "order_without_expiry" in result else {}),
        "ranked": result["ranked"],
        "excluded": result["excluded"],
    }


def main(argv=None):
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.difficulty is not None or args.high_stakes or args.manager_pool is not None:
        if args.list_lanes or args.record_burn or args.cancel_unit is not None or args.finish_unit is not None:
            parser.error(
                "--difficulty, --high-stakes and --manager-pool belong to a lane request and cannot be used with "
                "--list-lanes, --record-burn, --cancel-unit or --finish-unit."
            )
    args.difficulty = args.difficulty or "normal"

    if args.list_lanes:
        profile = args.profile or args.workspace / WORKSPACE_PROFILE
        try:
            lanes = parse_authorized_lanes(profile.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as err:
            print(f"Lane listing failed: {err}", file=sys.stderr)
            return 1
        print(json.dumps(list((lanes or {}).values()), indent=1))
        return 0

    if args.compact and args.format == "json":
        parser.error("--compact cannot be used with --format json.")

    eval_now = None
    if args.now is not None:
        try:
            eval_now = parse_iso_utc(args.now, "--now")
        except ValueError as err:
            parser.error(str(err))

    if args.unstarted and args.cancel_unit is None:
        parser.error("--unstarted requires --cancel-unit.")

    if args.cancel_unit is not None or args.finish_unit is not None:
        command = "--cancel-unit" if args.cancel_unit is not None else "--finish-unit"
        routing_or_burn = (
            args.unit, args.unit_size, args.candidate, args.candidate_pool, args.account, args.burn_provider,
            args.burn_model, args.burn_effort, args.before_5h, args.after_5h, args.before_weekly, args.after_weekly,
        )
        if (any(value is not None for value in routing_or_burn) or args.reset_occurred
                or (args.cancel_unit is not None and args.finished_at is not None)):
            parser.error(f"{command} selects its own pending ID and does not accept routing or burn arguments.")
        target = args.state if args.state is not None else args.workspace / WORKSPACE_STATE
        if args.finish_unit is not None:
            try:
                summary = mark_unit_finished(target, unit=args.finish_unit, finished_at=args.finished_at, now=eval_now)
            except (ValueError, OSError, OverflowError, RecursionError) as err:
                parser.exit(1, f"Completion recording failed: {err}\n")
            if args.format == "json":
                print(json.dumps(summary, indent=2, ensure_ascii=True))
            else:
                print(f"Unit {args.finish_unit!r} finished at {summary['finished_at']}.")
            return 0
        try:
            cancelled = cancel_unit(target, unit=args.cancel_unit, now=eval_now, unstarted=args.unstarted)
        except (ValueError, OSError, OverflowError, RecursionError) as err:
            parser.exit(1, f"Cancellation failed: {err}\n")
        if args.format == "json":
            print(json.dumps(cancelled, indent=2, ensure_ascii=True))
        else:
            status = "cancelled" if cancelled["cancelled"] else "not pending"
            print(f"Unit {args.cancel_unit!r} is {status}.")
        return 0

    if args.record_burn:
        if args.candidate is not None or args.candidate_pool is not None or args.account is not None:
            parser.error("--candidate, --candidate-pool and --account cannot be used with --record-burn.")
        if args.unit is None:
            if not args.burn_provider:
                parser.error("--burn-provider is required with --record-burn (unless --unit is given).")
            if not args.burn_model:
                parser.error("--burn-model is required with --record-burn (unless --unit is given).")
            if args.unit_size is None:
                parser.error("--unit-size is required with --record-burn (unless --unit is given).")
            if (args.before_5h is None) != (args.after_5h is None):
                parser.error("--before-5h and --after-5h must be provided together.")
            if (args.before_weekly is None) != (args.after_weekly is None):
                parser.error("--before-weekly and --after-weekly must be provided together.")
            if args.before_5h is None and args.before_weekly is None:
                parser.error(
                    "--record-burn requires at least one metric pair "
                    "(--before-5h/--after-5h or --before-weekly/--after-weekly)."
                )

        if args.state is not None:
            target_state = args.state
        else:
            ws = Path(args.workspace)
            if not ws.exists() or not ws.is_dir():
                parser.exit(1, f"Burn recording failed: Workspace directory does not exist: {ws}\n")
            target_state = ws / WORKSPACE_STATE

        try:
            summary = record_burn(
                target_state,
                workspace=args.workspace,
                unit=args.unit,
                provider=args.burn_provider,
                model=args.burn_model,
                effort=args.burn_effort,
                unit_size=args.unit_size,
                before_5h=args.before_5h,
                after_5h=args.after_5h,
                before_weekly=args.before_weekly,
                after_weekly=args.after_weekly,
                reset_occurred=args.reset_occurred,
                finished_at=args.finished_at,
                now=eval_now,
            )
        except (ValueError, OSError, OverflowError, RecursionError) as err:
            parser.exit(1, f"Burn recording failed: {err}\n")

        if args.format == "json":
            print(json.dumps(summary, indent=2, ensure_ascii=True))
        elif args.compact:
            print(compact_markdown(render_record_burn_markdown(summary), record_burn=True), end="")
        else:
            print(render_record_burn_markdown(summary), end="")
        return 0

    if (
        args.burn_provider is not None
        or args.burn_model is not None
        or args.burn_effort is not None
        or args.before_5h is not None
        or args.after_5h is not None
        or args.before_weekly is not None
        or args.after_weekly is not None
        or args.reset_occurred
    ):
        parser.error("--burn-provider, --burn-model, --burn-effort, --before-*, --after-*, and --reset-occurred require --record-burn.")
    if args.finished_at is not None:
        parser.error("--finished-at requires --finish-unit or --record-burn --unit.")

    if args.unit is not None and args.unit_size is None:
        parser.error("--unit requires --unit-size (for pre-dispatch snapshot) or --record-burn.")
    try:
        _check_request(args.role, args.author_family, args.difficulty, args.high_stakes)
    except ValueError as err:
        parser.error(str(err))

    try:
        report = resolve_from_paths(
            workspace=args.workspace,
            measurements_path=args.measurements,
            state_path=args.state,
            profile_path=args.profile,
            role=args.role,
            author_family=args.author_family,
            allowed_providers=args.providers,
            restricted_data=args.restricted_data,
            now=eval_now,
            stale_minutes=args.stale_minutes,
            cohort=args.cohort,
            unit_size=args.unit_size,
            safety_margin=args.safety_margin,
            candidate=args.candidate,
            candidate_pool=args.candidate_pool,
            account=args.account,
            unit=args.unit,
            advisory=args.advisory,
            difficulty=args.difficulty,
            high_stakes=args.high_stakes,
            manager_pool=args.manager_pool,
        )
    except (ValueError, OSError, OverflowError, RecursionError) as err:
        parser.exit(1, f"Lane resolution failed: {err}\n")

    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=True))
    elif args.compact:
        print(compact_markdown(render_markdown(report), record_burn=False), end="")
    else:
        print(render_markdown(report), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
