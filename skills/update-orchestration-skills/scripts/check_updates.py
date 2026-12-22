"""Throttled, fail-silent update checker for ultimate-orchestration-skills.

Checks the latest GitHub Release tag at most once per configured interval (default: 24h),
caching the timestamp and result in `.orchestration/update-check.json` (git-ignored).

Safety & ergonomics:
- Zero third-party dependencies (Python 3.9+ stdlib, safe under `python3 -I -B`).
- Short HTTPS timeout (default 3s); offline/network/rate-limit errors fail silently and
  record `last_attempt_at` so offline sessions never hang or retry every turn.
- Rejects HTTP redirects (`NoRedirect`), non-HTTPS URLs, unexpected hosts, and prereleases.
- Opt-out via `ORCHESTRATION_NO_UPDATE_CHECK=1`.
- Never modifies skill files automatically: in daytime sessions it prompts the coordinator
  to ask the operator; in `--autonomous` mode it directs the coordinator to defer the
  decision to the Morning Queue and morning briefing.
"""

import argparse
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from resolve_lanes import _write_json_atomic, format_iso_precise, parse_iso_utc  # noqa: E402
from state_lock import state_lock  # noqa: E402


CACHE_REL = Path(".orchestration") / "update-check.json"
DEFAULT_REPO = "ahmedkececi/ultimate-orchestration-skills"
DEFAULT_RELEASE_URL = f"https://api.github.com/repos/{DEFAULT_REPO}/releases/latest"
ALLOWED_HOSTS = frozenset({"api.github.com"})
DEFAULT_INTERVAL_HOURS = 24.0
DEFAULT_TIMEOUT_SECONDS = 3.0
SEMVER_RE = re.compile(r"^\s*v?(\d+)\.(\d+)\.(\d+)\s*$")


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


class NoRedirect(HTTPRedirectHandler):
    """HTTP redirect handler that refuses all redirects."""

    def _reject(self, req, fp, code, msg, headers, newurl=None):
        if fp is not None:
            try:
                fp.close()
            except OSError:
                pass
        target = f" to {newurl!r}" if newurl else ""
        raise ValueError(f"Refusing HTTP redirect ({code}){target} for {req.full_url!r}")

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._reject(req, fp, code, msg, headers, newurl)

    def http_error_301(self, req, fp, code, msg, headers):
        self._reject(req, fp, code, msg, headers, headers.get("Location") if headers else None)

    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


def parse_semver(raw):
    """Parse strict stable `vX.Y.Z` or `X.Y.Z` into an integer 3-tuple, or None if invalid."""
    if not isinstance(raw, str):
        return None
    match = SEMVER_RE.match(raw)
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
            text = version_file.read_text(encoding="utf-8-sig").strip()
            if parse_semver(text) is not None:
                return text.lstrip("v")
        except OSError:
            pass

    candidates = []
    if workspace:
        candidates.append(Path(workspace) / ".claude-plugin" / "plugin.json")
    if len(sdir.parents) > 2:
        candidates.append(sdir.parents[2] / ".claude-plugin" / "plugin.json")
    for plugin_json in candidates:
        if plugin_json.is_file() and not plugin_json.is_symlink():
            try:
                data = json.loads(plugin_json.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError, RecursionError):
                continue
            ver = data.get("version") if isinstance(data, dict) else None
            if parse_semver(ver) is not None:
                return str(ver).strip().lstrip("v")
    return None


def _validate_interval(value, label="interval_hours"):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number >= 0.")
    try:
        val = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number >= 0: {value!r}") from exc
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"{label} must be a finite number >= 0: {value!r}")
    try:
        delta = timedelta(hours=val)
    except OverflowError as exc:
        raise ValueError(f"{label} is too large: {value!r}") from exc
    return val, delta


def _env_interval_hours(default_value=DEFAULT_INTERVAL_HOURS):
    raw = os.environ.get("ORCHESTRATION_UPDATE_INTERVAL_HOURS")
    if not raw:
        return default_value
    try:
        val, _ = _validate_interval(raw.strip(), "ORCHESTRATION_UPDATE_INTERVAL_HOURS")
    except ValueError:
        return default_value
    return val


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
        data = json.loads(cache_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}, None
    return (data if isinstance(data, dict) else {}), None


def _save_cache(cache_path, data):
    orch_dir = cache_path.parent
    if orch_dir.is_symlink() or cache_path.is_symlink():
        return False
    if not orch_dir.is_dir():
        # Do not create `.orchestration/` in a workspace that has not initialized orchestration.
        return False
    try:
        _write_json_atomic(cache_path, data)
        return True
    except (OSError, ValueError):
        return False


def fetch_latest_release(
    url=DEFAULT_RELEASE_URL,
    timeout=DEFAULT_TIMEOUT_SECONDS,
    allowed_hosts=ALLOWED_HOSTS,
):
    """Fetch latest stable GitHub Release tag and URL over HTTPS without redirects."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError(f"Refusing non-HTTPS update URL: {url!r}")
    norm_allowed = {h.lower() for h in allowed_hosts}
    if host not in norm_allowed:
        raise ValueError(f"Refusing unexpected update host: {host!r}")
    if isinstance(timeout, bool) or not math.isfinite(float(timeout)) or float(timeout) <= 0:
        raise ValueError(f"Invalid timeout: {timeout!r}")

    req = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ultimate-orchestration-skills-update-check",
        },
    )
    opener = build_opener(NoRedirect())
    with opener.open(req, timeout=float(timeout)) as resp:
        final_url = resp.geturl() if hasattr(resp, "geturl") else url
        if isinstance(final_url, str) and final_url:
            final_parsed = urlparse(final_url)
            final_host = (final_parsed.hostname or "").lower()
            if final_parsed.scheme != "https" or final_host not in norm_allowed:
                raise ValueError(f"Refusing unexpected redirect destination: {final_url!r}")
        body = resp.read(256 * 1024).decode("utf-8", errors="replace")

    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("Unexpected GitHub release payload")
    if data.get("prerelease") is True or data.get("draft") is True:
        raise ValueError("Ignoring prerelease or draft GitHub release")
    tag = data.get("tag_name")
    if parse_semver(tag) is None:
        raise ValueError(f"Invalid or non-stable release tag_name: {tag!r}")
    clean_tag = str(tag).strip().lstrip("v")
    html_url = data.get("html_url")
    if isinstance(html_url, str):
        hp = urlparse(html_url)
        if hp.scheme != "https" or (hp.hostname or "").lower() != "github.com":
            html_url = f"https://github.com/{DEFAULT_REPO}/releases/tag/v{clean_tag}"
    else:
        html_url = f"https://github.com/{DEFAULT_REPO}/releases/tag/v{clean_tag}"
    return clean_tag, html_url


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


def _within_cooldown(cache, now, cooldown):
    raw = cache.get("last_attempt_at") or cache.get("checked_at")
    try:
        return timedelta(0) <= now - parse_iso_utc(raw) < cooldown
    except ValueError:
        return False


def _update_cache(cache_path, change):
    """Apply change(cache) under a lock and return the resulting cache."""
    if not cache_path.parent.is_dir():
        cache = {}
        change(cache)
        return cache
    try:
        guard = state_lock(cache_path)
        with guard:
            cache = _load_cache(cache_path)[0] or {}
            if change(cache) is not False:
                _save_cache(cache_path, cache)
            return cache
    except (OSError, ValueError):
        cache = _load_cache(cache_path)[0] or {}
        change(cache)
        return cache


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
    if interval_hours is None:
        interval, cooldown_delta = _validate_interval(_env_interval_hours(), "interval_hours")
    else:
        interval, cooldown_delta = _validate_interval(interval_hours, "interval_hours")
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

    # Without `.orchestration/` there is no place to record the check, so every start would repeat it.
    if not force and not cache_path.parent.is_dir():
        cached_only = True

    cached_latest = cache.get("latest_version")
    cached_url = cache.get("release_url")
    claimed = False

    def claim_attempt(current):
        # Claim the check before the request, so that a parallel session does not repeat it.
        nonlocal claimed, now_dt
        if now is None:
            now_dt = datetime.now(timezone.utc)  # Another check can finish while this one waits for the lock.
        if not force and _within_cooldown(current, now_dt, cooldown_delta):
            return False
        claimed = True
        current["last_attempt_at"] = format_iso_precise(now_dt)

    if not cached_only:
        cache = _update_cache(cache_path, claim_attempt)
        cached_latest = cache.get("latest_version")
        cached_url = cache.get("release_url")

    checked_network = False
    latest = cached_latest
    release_url = cached_url
    status = "cached"

    if claimed:
        fetch_fn = fetcher or (lambda: fetch_latest_release(timeout=timeout))
        checked_network = True
        result = {}
        try:
            fetched_ver, fetched_url = fetch_fn()
            if parse_semver(fetched_ver) is None:
                raise ValueError(f"Invalid or non-stable fetched version: {fetched_ver!r}")
            latest = str(fetched_ver).strip().lstrip("v")
            release_url = fetched_url
            result = {"latest_version": latest, "release_url": release_url, "checked_at": format_iso_precise(now_dt)}
            status = "checked"
        except (URLError, HTTPException, OSError, ValueError) as exc:
            result = {"last_error": str(exc)[:160]}
            status = "offline"

        def store_result(current):
            checked_at = current.get("checked_at")
            try:
                if checked_at is not None and parse_iso_utc(checked_at) > now_dt:
                    return False  # A later check already saved its result.
            except ValueError:
                pass
            if "last_error" not in result:
                current.pop("last_error", None)
            current.update(result)

        stored = _update_cache(cache_path, store_result)
        if status == "offline":
            latest, release_url = stored.get("latest_version"), stored.get("release_url")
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
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.interval_hours is not None:
        try:
            _validate_interval(args.interval_hours, "--interval-hours")
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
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
