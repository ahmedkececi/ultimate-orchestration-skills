"""Throttled, fail-silent update checker for ultimate-orchestration-skills.

Checks the latest GitHub Release tag at most once per configured interval (default: 24h),
caching the timestamp and result in `.orchestration/update-check.json` (git-ignored).

Safety & ergonomics:
- Zero third-party dependencies (Python 3.9+ stdlib, safe under `python3 -I -B`).
- Short HTTPS timeout (default 3s); offline/network/rate-limit errors fail silently and
  record `last_attempt_at` so offline sessions never hang or retry every turn.
- Opt-out via `ORCHESTRATION_NO_UPDATE_CHECK=1`.
- Never modifies skill files automatically: in daytime sessions it prompts the coordinator
  to ask the operator; in `--autonomous` mode it directs the coordinator to defer the
  decision to the Morning Queue and morning briefing.
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from resolve_lanes import parse_iso_utc  # noqa: E402


CACHE_REL = Path(".orchestration") / "update-check.json"
DEFAULT_REPO = "ahmedkececi/ultimate-orchestration-skills"
DEFAULT_RELEASE_URL = f"https://api.github.com/repos/{DEFAULT_REPO}/releases/latest"
DEFAULT_INTERVAL_HOURS = 24.0
DEFAULT_TIMEOUT_SECONDS = 3.0
SEMVER_RE = re.compile(r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")


def parse_semver(raw):
    """Parse `vX.Y.Z` or `X.Y.Z` into an integer 3-tuple, or None if invalid."""
    if not isinstance(raw, str):
        return None
    match = SEMVER_RE.match(raw.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def format_iso_utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_installed_version(script_dir=None, workspace=None):
    """Read the installed package version from sibling VERSION file (fallback: plugin.json)."""
    sdir = Path(script_dir) if script_dir else Path(__file__).resolve().parent
    version_file = sdir.parent / "VERSION"
    if version_file.is_file() and not version_file.is_symlink():
        try:
            text = version_file.read_text(encoding="utf-8").strip()
            if parse_semver(text) is not None:
                return text.lstrip("v")
        except OSError:
            pass

    candidates = [sdir.parents[2] / ".claude-plugin" / "plugin.json"]
    if workspace:
        candidates.insert(0, Path(workspace) / ".claude-plugin" / "plugin.json")
    for plugin_json in candidates:
        if plugin_json.is_file() and not plugin_json.is_symlink():
            try:
                data = json.loads(plugin_json.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, RecursionError):
                continue
            ver = data.get("version") if isinstance(data, dict) else None
            if parse_semver(ver) is not None:
                return str(ver).strip().lstrip("v")
    return None


def _env_interval_hours(default_value=DEFAULT_INTERVAL_HOURS):
    raw = os.environ.get("ORCHESTRATION_UPDATE_INTERVAL_HOURS")
    if not raw:
        return default_value
    try:
        val = float(raw.strip())
    except ValueError:
        return default_value
    return val if val >= 0 else default_value


def _is_disabled():
    return os.environ.get("ORCHESTRATION_NO_UPDATE_CHECK", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _load_cache(cache_path):
    if cache_path.is_symlink() or cache_path.parent.is_symlink():
        return None, "symlink"
    if not cache_path.is_file():
        return {}, None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, RecursionError):
        return {}, None
    return (data if isinstance(data, dict) else {}), None


def _save_cache(cache_path, data):
    orch_dir = cache_path.parent
    if orch_dir.is_symlink() or cache_path.is_symlink():
        return False
    if not orch_dir.is_dir():
        # Do not create `.orchestration/` in a workspace that has not initialized orchestration.
        return False
    payload = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".update-check.", suffix=".tmp", dir=str(orch_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, cache_path)
        return True
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False


def fetch_latest_release(url=DEFAULT_RELEASE_URL, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Fetch latest GitHub Release tag and URL over HTTPS; return (tag, html_url) or raise."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Refusing non-HTTPS update URL: {url!r}")

    req = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ultimate-orchestration-skills-update-check",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        body = resp.read(256 * 1024).decode("utf-8", errors="replace")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("Unexpected GitHub release payload")
    tag = data.get("tag_name")
    if parse_semver(tag) is None:
        raise ValueError(f"Invalid release tag_name: {tag!r}")
    html_url = data.get("html_url")
    if not isinstance(html_url, str) or not html_url.startswith("https://"):
        html_url = f"https://github.com/{DEFAULT_REPO}/releases/tag/{tag}"
    return str(tag).strip().lstrip("v"), html_url


def build_notice(installed, latest, *, autonomous=False):
    if not installed or not latest:
        return None
    if autonomous:
        return (
            f"[Update available — Morning Queue] ultimate-orchestration-skills v{latest} is available "
            f"(installed: v{installed}). Do NOT auto-update during autonomous mode; record in Morning "
            "Queue and ask the operator in the morning briefing."
        )
    return (
        f"[Update available] ultimate-orchestration-skills v{latest} is available "
        f"(installed: v{installed}). Ask the operator if they want to run "
        "/update-ultimate-orchestration-skills (or $update-ultimate-orchestration-skills in Codex)."
    )


def check_for_updates(
    workspace=".",
    *,
    interval_hours=None,
    force=False,
    cached_only=False,
    autonomous=False,
    installed_version=None,
    now=None,
    fetcher=None,
    timeout=DEFAULT_TIMEOUT_SECONDS,
):
    """Check whether a newer upstream release is available, honoring cooldown and opt-out."""
    ws = Path(workspace)
    now_dt = now or datetime.now(timezone.utc)
    interval = _env_interval_hours() if interval_hours is None else float(interval_hours)
    installed = installed_version or read_installed_version(workspace=ws)
    installed_tuple = parse_semver(installed)

    cache_path = ws / CACHE_REL
    cache, cache_err = _load_cache(cache_path)
    if cache_err == "symlink":
        return {
            "status": "error",
            "reason": "update-check.json or .orchestration is a symlink",
            "installed_version": installed,
            "latest_version": None,
            "update_available": False,
            "checked_network": False,
            "notice": None,
        }

    if _is_disabled() and not force:
        return {
            "status": "disabled",
            "installed_version": installed,
            "latest_version": cache.get("latest_version"),
            "update_available": False,
            "checked_network": False,
            "notice": None,
        }

    cached_latest = cache.get("latest_version")
    cached_url = cache.get("release_url")
    last_attempt_raw = cache.get("last_attempt_at") or cache.get("checked_at")
    last_attempt_dt = parse_iso_utc(last_attempt_raw) if isinstance(last_attempt_raw, str) else None

    within_cooldown = (
        not force
        and last_attempt_dt is not None
        and (now_dt - last_attempt_dt) < timedelta(hours=interval)
    )

    checked_network = False
    latest = cached_latest
    release_url = cached_url
    status = "cached"

    if not cached_only and not within_cooldown:
        fetch_fn = fetcher or (lambda: fetch_latest_release(timeout=timeout))
        checked_network = True
        updated_cache = dict(cache)
        updated_cache["last_attempt_at"] = format_iso_utc(now_dt)
        try:
            fetched_ver, fetched_url = fetch_fn()
            latest = fetched_ver
            release_url = fetched_url
            updated_cache["latest_version"] = latest
            updated_cache["release_url"] = release_url
            updated_cache["checked_at"] = format_iso_utc(now_dt)
            updated_cache.pop("last_error", None)
            status = "checked"
        except (URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            updated_cache["last_error"] = str(exc)[:160]
            status = "offline"
        _save_cache(cache_path, updated_cache)
    elif cached_only:
        status = "cached" if cached_latest else "uncached"

    latest_tuple = parse_semver(latest)
    update_available = bool(
        installed_tuple is not None
        and latest_tuple is not None
        and latest_tuple > installed_tuple
    )
    notice = build_notice(installed, latest, autonomous=autonomous) if update_available else None

    return {
        "status": status,
        "installed_version": installed,
        "latest_version": latest,
        "release_url": release_url,
        "update_available": update_available,
        "checked_network": checked_network,
        "interval_hours": interval,
        "notice": notice,
    }


def build_parser():
    parser = argparse.ArgumentParser(
        description="Throttled, fail-silent update checker for ultimate-orchestration-skills."
    )
    parser.add_argument("--workspace", default=".", help="Repository workspace root (default: .)")
    parser.add_argument(
        "--interval-hours",
        type=float,
        default=None,
        help="Minimum hours between upstream checks (default: 24 or ORCHESTRATION_UPDATE_INTERVAL_HOURS).",
    )
    parser.add_argument("--force", action="store_true", help="Ignore cooldown interval and query upstream now.")
    parser.add_argument("--cached-only", action="store_true", help="Read cached status only; never access network.")
    parser.add_argument(
        "--autonomous",
        action="store_true",
        help="Format update notice for autonomous mode (defer to Morning Queue; never auto-update).",
    )
    parser.add_argument("--quiet", action="store_true", help="Print output only when an update is available.")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format.")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.interval_hours is not None and args.interval_hours < 0:
        print("ERROR: --interval-hours must be >= 0.", file=sys.stderr)
        return 2

    res = check_for_updates(
        args.workspace,
        interval_hours=args.interval_hours,
        force=args.force,
        cached_only=args.cached_only,
        autonomous=args.autonomous,
    )
    if args.format == "json":
        print(json.dumps(res, indent=2, ensure_ascii=True))
        return 0

    if res["notice"]:
        print(res["notice"])
    elif not args.quiet:
        inst = res["installed_version"] or "unknown"
        lat = res["latest_version"] or "unknown"
        print(f"Skills version: installed=v{inst} · latest=v{lat} · status={res['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
