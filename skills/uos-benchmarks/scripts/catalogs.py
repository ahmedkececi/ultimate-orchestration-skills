"""Plan and validate model catalog checks, or register a workspace provider."""

import argparse
from datetime import date
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

# Isolated mode (python3 -I) leaves the script directory off sys.path; add it for sibling imports.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from state_lock import state_lock  # noqa: E402


BUILTIN = Path(__file__).resolve().parents[1] / "references" / "provider-catalogs.json"
REGISTRY = Path(".orchestration/provider-catalogs.json")
PRICE_FILE = Path(".orchestration/api-prices.json")
MEASUREMENTS = PRICE_FILE.with_name("model-measurements.md")
PRICE_UNIT = "USD per million tokens"
RATE_FIELDS = ("input", "output", "cache_read", "cache_write", "cache_write_1h")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}")
CLIENT_NAME = re.compile(r"(?=.{1,128}\Z)[A-Za-z0-9][A-Za-z0-9._:/+-]*(?: [A-Za-z0-9._:/+-]+)*")
SLUG = re.compile(r"(?=.{1,128}\Z)[a-z0-9]+(?:-[a-z0-9]+)*")
ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{2,63}")
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
TLD_LABEL = re.compile(r"(?:[a-z]{2,63}|xn--[a-z0-9](?:[a-z0-9-]{0,57}[a-z0-9])?)")
RESERVED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
SOURCE_STATES = {"read", "partial", "unavailable"}
PROVIDER_ALIASES = {
    "chatgpt": "openai",
    "codex": "openai",
    "claude": "anthropic",
    "gemini": "google",
    "agy": "google",
    "antigravity": "google",
}


def valid_date(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _has_unsafe_url_chars(value):
    for ch in value:
        code = ord(ch)
        if (
            code < 32
            or 0x7F <= code <= 0x9F
            or 0x202A <= code <= 0x202E
            or 0x2066 <= code <= 0x2069
            or code in (0x061C, 0x200E, 0x200F)
        ):
            return True
    return False


def _is_public_ip(ip):
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not _is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None:
            server, client = ip.teredo
            if not (_is_public_ip(server) and _is_public_ip(client)):
                return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _public_host(host):
    if not host or any(ch in "\u3002\uff0e\uff61" or 0xFF00 <= ord(ch) <= 0xFFEF for ch in host):
        return False
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return False
    if not ascii_host or len(ascii_host) > 253 or ascii_host.startswith(".") or ascii_host.endswith("."):
        return False
    try:
        ip = ipaddress.ip_address(ascii_host)
    except ValueError:
        if ascii_host in ("localhost", "home.arpa") or ascii_host.endswith(RESERVED_SUFFIXES):
            return False
        labels = ascii_host.split(".")
        if len(labels) < 2:
            return False
        if not all(HOST_LABEL.fullmatch(label) for label in labels):
            return False
        return bool(TLD_LABEL.fullmatch(labels[-1]))
    return _is_public_ip(ip)


def valid_url(value):
    if not isinstance(value, str) or re.search(r"[\s<>|\\]", value):
        return False
    if _has_unsafe_url_chars(value):
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    if port == 0 or url.scheme != "https" or not url.hostname:
        return False
    if url.username is not None or url.password is not None or "@" in url.netloc:
        return False
    return _public_host(url.hostname)


def read_json(path):
    return json.loads(sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig"))


def workspace_path(path):
    root = path.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("The workspace must be a directory.")
    return root


def safe_output(workspace, relative):
    output = workspace / relative
    if output.is_symlink() or output.parent.is_symlink():
        raise ValueError(f"{relative} may not use symlinks.")
    return output


def _default_file_mode():
    mask = os.umask(0o022)
    os.umask(mask)
    return 0o666 & ~mask


def write_atomic(path, contents, newline=None):
    path.parent.mkdir(exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else _default_file_mode()
    file = NamedTemporaryFile(mode="w", encoding="utf-8", newline=newline, dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:  # Windows can neither replace nor delete a file that is still open.
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def fields(value, expected, context):
    if not isinstance(value, dict) or value.keys() != set(expected.split()):
        raise ValueError(f"{context} requires: {expected}.")


def rows(value, context):
    if not isinstance(value, list):
        raise ValueError(f"{context} must be a list.")
    return value


def validate_rates(row, required, optional):
    if (not isinstance(row, dict) or not required <= row.keys() <= required | optional
            or any(type(v) not in (int, float) or not 0 <= v <= sys.float_info.max
                   or (k in required and v == 0) for k, v in row.items() if k != "long")):
        raise ValueError("Use finite positive input and output prices and optional nonnegative cache prices.")


def price_rows(value):
    prices = {}
    for row in rows(value, "prices"):
        if not isinstance(row, dict):
            raise ValueError("Each price must be an object.")
        model = identifier(row.get("model"), "price model ID").lower()
        if model in prices or not valid_date(row.get("date")) or not valid_url(row.get("url")):
            raise ValueError(f"{model} needs one price with an ISO date and HTTPS source.")
        rates = {k: v for k, v in row.items() if k not in ("model", "date", "url")}
        if "unavailable" in rates:
            reason = rates["unavailable"]
            if len(rates) != 1 or not isinstance(reason, str) or not reason.strip() or not reason.isprintable():
                raise ValueError(f"{model} needs a short reason in unavailable in place of prices.")
        else:
            required, cache = set(RATE_FIELDS[:2]), set(RATE_FIELDS[2:])
            validate_rates(rates, required, cache | {"long"})
            if "long" in rates:
                validate_rates(rates["long"], required | {"over"}, cache)
                if type(rates["long"]["over"]) is not int:
                    raise ValueError("The long price threshold must be a positive token count.")
        prices[model] = {k: v for k, v in row.items() if k != "model"}
    return prices


def price_state(path, *, repair=False):
    pending = safe_output(path.parent.parent, PRICE_FILE.with_suffix(".pending"))
    raw = path.read_text(encoding="utf-8-sig") if path.exists() else None
    if pending.exists():
        marker, before = read_json(pending)
        output = path.with_name(MEASUREMENTS.name)
        if not output.exists() or marker not in output.read_text(encoding="utf-8-sig"):
            raw = before
            if repair:
                if raw is None:
                    path.unlink(missing_ok=True)
                else:
                    write_atomic(path, raw)
        if repair:
            pending.unlink()
    return raw


def stored_prices(raw):
    if raw is None:
        return {}
    data = json.loads(raw)
    fields(data, "checked unit sources models", "Project price list")
    if data["unit"] != PRICE_UNIT or not valid_date(data["checked"]) or not isinstance(data["models"], dict):
        raise ValueError("Invalid project price list.")
    https_urls(data["sources"], "Price sources")
    if any(not isinstance(row, dict) or "model" in row for row in data["models"].values()):
        raise ValueError("Invalid project price row.")
    return price_rows([dict(row, model=model) for model, row in data["models"].items()])


def merge_prices(prices, incoming):
    return {**prices, **{model: row for model, row in incoming.items()
                         if row["date"] >= prices.get(model, {}).get("date", "")}}


def identifier(value, context, pattern=IDENTIFIER):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {context}: {value!r}.")
    return value


def https_urls(value, context):
    if not rows(value, context) or not all(valid_url(url) for url in value):
        raise ValueError(f"{context} requires public HTTPS documentation URLs.")
    if len(set(value)) != len(value):
        raise ValueError(f"{context} contains duplicate URLs.")
    return value


def validate_provider(entry):
    fields(entry, "id catalogs release_notes usage_docs since runtime", "Provider")
    identifier(entry["id"], "provider ID", SLUG)
    for key in ("catalogs", "release_notes", "usage_docs"):
        https_urls(entry[key], key)
    if not valid_date(entry["since"]):
        raise ValueError("The provider requires an ISO date in since.")
    runtime = entry["runtime"]
    fields(runtime, "mode entrypoint auth credential_env model", "Provider runtime")
    mode = runtime["mode"]
    identifier(runtime["model"], "documented example model ID")
    if mode == "api":
        if not valid_url(runtime["entrypoint"]):
            raise ValueError("An API entry point requires a public HTTPS URL.")
    elif mode == "cli":
        identifier(runtime["entrypoint"], "runner name")
    elif mode == "managed-client":
        identifier(runtime["entrypoint"], "client name", CLIENT_NAME)
    else:
        raise ValueError("Use api, cli or managed-client for runtime.mode.")
    if runtime["auth"] not in ("api-key", "oauth", "account-session", "platform-managed", "none"):
        raise ValueError("Use a documented runtime authentication mode.")
    if runtime["credential_env"] is not None:
        identifier(runtime["credential_env"], "credential environment variable name", ENV_NAME)
    return entry


def registry(workspace):
    builtin = read_json(BUILTIN)
    providers = {
        entry["id"]: {**entry, "since": builtin["baseline_date"]}
        for entry in builtin["providers"]
    }
    path = safe_output(workspace, REGISTRY)
    local = []
    if path.exists():
        stored = read_json(path)
        fields(stored, "version providers", "Provider registry")
        if type(stored["version"]) is not int or stored["version"] != 1:
            raise ValueError("Unsupported provider registry version.")
        for entry in rows(stored["providers"], "Workspace providers"):
            validate_provider(entry)
            if entry["id"] in providers or entry["id"] in PROVIDER_ALIASES:
                raise ValueError(f"Duplicate or built-in provider: {entry['id']}.")
            local.append(entry)
            providers[entry["id"]] = {**entry, "anchors": {}}
    return providers, local


def official_url(url, provider):
    if not valid_url(url):
        return False
    urls = provider["catalogs"] + provider["release_notes"] + provider.get("usage_docs", [])
    hosts = {
        urlsplit(u).hostname.rstrip(".").lower()
        for u in urls
        if urlsplit(u).hostname
    } | {
        host.rstrip(".").lower() for host in provider.get("official_hosts", [])
    }
    return urlsplit(url).hostname.rstrip(".").lower() in hosts


def verify_scan(report, providers):
    fields(report, "checked_on providers", "Catalog report")
    as_of = report["checked_on"]
    if not valid_date(as_of):
        raise ValueError("checked_on must be an ISO date.")
    scanned = {}
    selected = {}
    for scan in rows(report["providers"], "Provider reports"):
        fields(scan, "id sources anchors releases", "Provider report")
        pid = identifier(scan["id"], "provider ID", SLUG)
        if pid not in providers or pid in scanned:
            raise ValueError(f"Unknown or duplicated scan provider: {pid}.")
        provider = providers[pid]
        expected_urls = set(provider["catalogs"] + provider["release_notes"])
        expected_anchors = provider["anchors"]
        baseline_ids = set(expected_anchors.values())
        baseline_keys = {model.lower() for model in baseline_ids}
        sources = {}
        seen = set()
        for source in rows(scan["sources"], "Sources"):
            fields(source, "url status seen", "Source audit")
            url, status = source["url"], source["status"]
            if (
                not isinstance(url, str)
                or not isinstance(status, str)
                or url not in expected_urls
                or url in sources
                or status not in SOURCE_STATES
            ):
                raise ValueError(f"Unknown, invalid or duplicated source audit for {pid}.")
            ids = {identifier(model, "model ID") for model in rows(source["seen"], "Seen model IDs")}
            if status == "unavailable" and ids:
                raise ValueError(f"Unavailable source {url} cannot report observed IDs.")
            sources[url] = status
            seen.update(model for model in ids if model.lower() not in baseline_keys)

        anchors = {}
        anchor_evidence = []
        for row in rows(scan["anchors"], "Anchors"):
            fields(row, "family model released url", "Anchor")
            family = identifier(row["family"], "model family", SLUG)
            if family in anchors or expected_anchors.get(family) != row["model"]:
                raise ValueError(f"Unexpected or duplicated release anchor {pid}/{family}.")
            if not valid_date(row["released"]) or row["released"] > as_of or not official_url(row["url"], provider):
                raise ValueError(f"Invalid date or source for anchor {pid}/{family}.")
            anchors[family] = row["released"]
            anchor_evidence.append(row)

        releases = {}
        unresolved = set()
        count = 0
        for row in rows(scan["releases"], "Releases"):
            fields(row, "model family released url", "Release")
            model = identifier(row["model"], "model ID")
            family = identifier(row["family"], "model family", SLUG)
            if family not in expected_anchors and family not in ("other", "unknown"):
                raise ValueError(f"Unrecognized model family {pid}/{family}. Use other or unknown.")
            if not official_url(row["url"], provider) or model.lower() in {known.lower() for known in releases}:
                raise ValueError(f"Release {model} needs a unique record and an official source.")
            released = row["released"]
            if released is not None and (not valid_date(released) or released > as_of):
                raise ValueError(f"Invalid release date for {model}.")
            releases[model] = row
            if model.lower() in baseline_keys:
                continue
            cutoff = anchors.get(family) if family in expected_anchors else provider["since"]
            if model.lower() not in {known.lower() for known in seen} or family == "unknown" or cutoff is None or released is None:
                unresolved.add(model)
                continue
            if released == cutoff:
                unresolved.add(model)
                continue
            if released < cutoff:
                continue
            if model.lower() in {known.lower() for known in selected}:
                raise ValueError(f"Ambiguous model ID across providers: {model}. Use qualified IDs.")
            selected[model] = {"model": model, "provider": pid, "released": released, "url": row["url"]}
            count += 1

        missing_sources = sorted(url for url in expected_urls if sources.get(url) != "read")
        missing_anchors = sorted(baseline_ids - {expected_anchors[family] for family in anchors})
        released_keys = {model.lower() for model in releases}
        unresolved.update(model for model in seen if model.lower() not in released_keys)
        scanned[pid] = {
            "id": pid,
            "complete": not (missing_sources or missing_anchors or unresolved),
            "sources": {url: sources.get(url, "unchecked") for url in sorted(expected_urls)},
            "anchors": sorted(anchor_evidence, key=lambda row: row["family"]),
            "missing_anchors": missing_anchors,
            "unresolved": sorted(unresolved),
            "newer_releases": count,
        }

    missing_providers = sorted(providers.keys() - scanned.keys())
    audit = {
        "checked_on": as_of,
        "complete": not missing_providers and all(row["complete"] for row in scanned.values()),
        "missing_providers": missing_providers,
        "providers": [scanned[pid] for pid in sorted(scanned)],
    }
    return {"models": list(selected.values()), "audit": audit}


def register(workspace, entry):
    validate_provider(entry)
    path = safe_output(workspace, REGISTRY)
    with state_lock(path):
        providers, local = registry(workspace)
        if entry["id"] in providers or entry["id"] in PROVIDER_ALIASES:
            if entry in local:
                return
            raise ValueError(f"{entry['id']} is already registered.")
        write_atomic(path, json.dumps({"version": 1, "providers": local + [entry]}, indent=2) + "\n")


def _configure_stdio():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main():
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "verify", "register"))
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--input", default=None, help="JSON document or - for stdin.")
    args = parser.parse_args()
    if args.action == "plan" and args.input is not None:
        parser.error("plan does not accept --input.")
    try:
        workspace = workspace_path(args.workspace)
        if args.action == "register":
            entry = read_json(args.input or "-")
            register(workspace, entry)
            print(f"Registered {entry['id']} in {workspace / REGISTRY}.")
            return
        providers, _ = registry(workspace)
        data = (
            list(providers.values())
            if args.action == "plan"
            else verify_scan(read_json(args.input or "-"), providers)
        )
        print(json.dumps(data, indent=2))
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError) as error:
        parser.exit(1, f"Catalog operation failed: {error}\n")


if __name__ == "__main__":
    main()
