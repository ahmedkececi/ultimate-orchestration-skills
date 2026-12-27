#!/usr/bin/env python3
"""Add up the tokens in local client logs and price them as API calls. Asks no model and uses no network."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
from catalogs import _configure_stdio
import codex_pool
import shared_quota


PRICES = Path(__file__).resolve().parents[1] / "references" / "api-prices.json"
PROVIDERS = ("claude", "codex", "gemini")
DAYS = 30
CACHE_VERSION = 1
SEARCH_PRICE = 0.01  # Anthropic web search, USD per request.
SUFFIX = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2}|latest|preview|low|medium|high|xhigh|max)")


def load_prices(path=PRICES):
    return json.loads(path.read_text(encoding="utf-8"))["models"]


def price_of(prices, model):
    name = re.sub(r"\[.*?\]$", "", model.lower()).rpartition("/")[2]
    while name not in prices:
        shorter = SUFFIX.sub("", name) if SUFFIX.search(name) else name
        if shorter == name:
            return None, name
        name = shorter
    return prices[name], name


def cost(price, tokens):
    """Tokens: input, output, cache read, cache write, one-hour cache write. Long prompts can cost more."""
    fresh, output, read, write, hour = tokens
    if "long" in price and fresh + read + write + hour > price["long"]["over"]:
        price = price["long"]
    return (fresh * price["input"] + output * price["output"] + read * price["cache_read"]
            + write * price["cache_write"] + hour * price.get("cache_write_1h", price["cache_write"])) / 1e6


def _count(value):
    return value if type(value) is int and value > 0 else 0


def _time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


class NeedsZstd(Exception):
    """Codex compresses logs after some days. Python reads them itself from version 3.14."""


@contextmanager
def open_log(path):
    if path.suffix != ".zst":
        with path.open("rb") as stream:
            yield stream
        return
    try:
        from compression import zstd
    except ImportError:
        tool = shutil.which("zstd")
        if not tool:
            raise NeedsZstd from None
        with subprocess.Popen([tool, "-dcq", "--", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            yield process.stdout
        if process.returncode:
            raise OSError(f"zstd cannot read {path.name}")
    else:
        with zstd.open(path) as stream:
            yield stream


def read_claude(path):
    """Each reply is logged several times while it grows. The largest one counts."""
    rows, about = {}, {}
    with path.open("rb") as stream:
        for line in stream:
            if b'"timestamp"' in line and "cwd" not in about or b'"usage"' in line:
                try:
                    data = json.loads(line)
                    stamp = _time(data["timestamp"])
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    continue
                about.setdefault("start", stamp)
                if data.get("cwd"):
                    about.setdefault("cwd", data["cwd"])
                message = data.get("message")
                use = message.get("usage") if isinstance(message, dict) else None
                if data.get("type") != "assistant" or not isinstance(use, dict):
                    continue
                cached = use.get("cache_creation") or {}
                hour = _count(cached.get("ephemeral_1h_input_tokens"))
                tokens = (_count(use.get("input_tokens")), _count(use.get("output_tokens")),
                          _count(use.get("cache_read_input_tokens")),
                          max(0, _count(use.get("cache_creation_input_tokens")) - hour), hour)
                key = "claude", message.get("id"), data.get("requestId")
                if key in rows and rows[key][2][1] >= tokens[1]:
                    continue
                extra = SEARCH_PRICE * _count((use.get("server_tool_use") or {}).get("web_search_requests"))
                rows[key] = stamp, str(message.get("model")), tokens, 2 if use.get("speed") == "fast" else 1, extra
    return rows, about


def read_codex(path):
    rows, about, model, last = {}, {}, "", None
    with open_log(path) as stream:
        for line in stream:
            head = line[:300]
            if b'"token_count"' not in head and b'"turn_context"' not in head and b'"session_meta"' not in head:
                continue
            try:
                data = json.loads(line)
                stamp, body = _time(data["timestamp"]), data["payload"]
                about.setdefault("start", stamp)
                if data["type"] in ("turn_context", "session_meta"):
                    model = body.get("model") or model
                    if body.get("cwd"):
                        about.setdefault("cwd", body["cwd"])
                    continue
                total, use = body["info"]["total_token_usage"], body["info"]["last_token_usage"]
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue
            total = json.dumps(total, sort_keys=True)
            if total == last:  # The same total is repeated with each new quota reading.
                continue
            last = total
            read, write = _count(use.get("cached_input_tokens")), _count(use.get("cache_write_input_tokens"))
            tokens = (max(0, _count(use.get("input_tokens")) - read - write), _count(use.get("output_tokens")), read, write, 0)
            rows["codex", data["timestamp"], total] = stamp, model, tokens, 1, 0
    return rows, about


def _fields(blob, path=(), depth=0):
    """The numbers and short texts of a protobuf message. Google does not document the format."""
    at = 0

    def number():
        nonlocal at
        value = shift = 0
        while shift < 70:
            byte = blob[at]
            at += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
            shift += 7
        raise ValueError

    found = {}
    while at < len(blob):
        tag = number()
        key, kind = (*path, tag >> 3), tag & 7
        if kind == 0:
            found.setdefault(key, number())
        elif kind == 2:
            size = number()
            part = blob[at:at + size]
            if len(part) < size:
                raise ValueError
            at += size
            if depth < 3:
                try:
                    for name, value in _fields(part, key, depth + 1).items():
                        found.setdefault(name, value)
                except (ValueError, IndexError):
                    pass
            if 0 < size < 300 and part.isascii():
                found.setdefault(key, part.decode("ascii"))
        elif kind in (1, 5):
            at += 8 if kind == 1 else 4
        else:
            raise ValueError
    return found


def read_gemini(path):
    """Counts stand per reply, times stand per step. Replies are spread over the steps."""
    rows, about = {}, {}
    # immutable: no lock and no journal file beside a database that agy may be writing.
    base = sqlite3.connect(path.resolve().as_uri() + "?immutable=1", uri=True)
    try:
        times = []
        for (blob,) in base.execute("SELECT metadata FROM steps ORDER BY idx"):
            try:
                stamp = _fields(blob or b"").get((1, 1))
            except (ValueError, IndexError):
                continue
            if type(stamp) is int:
                times.append(stamp)
        replies = base.execute("SELECT idx, data FROM gen_metadata ORDER BY idx").fetchall()
        for (blob,) in base.execute("SELECT data FROM trajectory_metadata_blob"):
            found = re.search(rb"file://([\w/.%:-]+)", blob or b"")
            if found:
                from urllib.parse import unquote
                about["cwd"] = unquote(found[1].decode("ascii"))
                break
    finally:
        base.close()
    if not times:
        times = [path.stat().st_mtime]
    about["start"] = times[0]
    for at, (index, blob) in enumerate(replies):
        try:
            data = _fields(blob or b"")
        except (ValueError, IndexError):
            continue
        tokens = tuple(_count(data.get((1, 4, field))) for field in (2, 3, 5))
        if any(tokens):
            stamp = times[at * len(times) // len(replies)]
            rows["gemini", path.stem, index] = stamp, str(data.get((1, 19)) or ""), (*tokens, 0, 0), 1, 0
    return rows, about


READERS = {"claude": read_claude, "codex": read_codex, "gemini": read_gemini}


def _claude_files(home):
    return (home / "projects").rglob("*.jsonl")


def _codex_files(home):
    for folder in ("sessions", "archived_sessions"):
        yield from (home / folder).rglob("*.jsonl")
        yield from (home / folder).rglob("*.jsonl.zst")


def _gemini_files(home):
    return (home / ".gemini" / "antigravity-cli" / "conversations").glob("*.db")


FILES = {"claude": _claude_files, "codex": _codex_files, "gemini": _gemini_files}


def logins(workspaces):
    """(provider, login folder) -> account name. An unnamed default login has an empty name."""
    home = Path.home()
    found = {("claude", Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")): "",
             ("codex", Path(os.environ.get("CODEX_HOME") or home / ".codex")): "",
             ("gemini", home): ""}
    defaults = {pool: folder for pool, folder in found}
    for folder in sorted(home.glob(".codex-*")):
        if (folder / "sessions").is_dir():
            found["codex", folder] = folder.name[len(".codex-"):]
    for ws in workspaces:
        for pool, entries in accounts.load_all(ws).items():
            for entry in entries:
                found[pool, accounts.home_of(ws, entry) or defaults[pool]] = entry["name"]
        path = codex_pool.resolve_config_path(ws)
        if Path(path).is_file():
            for seat in codex_pool.load_config(path)["homes"]:
                found["codex", Path(seat["path"])] = seat["name"].lower()
    return found


def cache_path():
    return shared_quota._path().with_name("spend-cache.json")


def load_cache():
    """File -> size and time, replies, session. It holds counts and folder names, no conversation text."""
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
        return data["files"] if data["version"] == CACHE_VERSION else {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def save_cache(files):
    path = cache_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".spend-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"version": CACHE_VERSION, "files": files}, stream, separators=(",", ":"))
            os.replace(name, path)
        except OSError:
            os.unlink(name)
            raise
    except OSError:
        pass  # The next scan only takes longer.


def _read(job):
    provider, path = job
    try:
        rows, about = READERS[provider](Path(path))
    except NeedsZstd:
        return None
    except (OSError, EOFError, sqlite3.Error):
        return [], {}
    return [[hashlib.sha256(repr(key).encode()).hexdigest()[:20], *row] for key, row in rows.items()], about


def scan(workspaces, days=DAYS, now=None, prices=None):
    """Price every reply of the last days. Files that did not change come from the cache."""
    now = now or datetime.now().astimezone()
    prices = load_prices() if prices is None else prices
    first = datetime.combine(now.date() - timedelta(days=days - 1), datetime.min.time()).astimezone().timestamp()
    cache, seen, owners, jobs = load_cache(), {}, {}, []
    for (provider, folder), account in logins(workspaces).items():
        try:
            found = [(path, path.stat()) for path in FILES[provider](folder)]
        except OSError:
            continue
        for path, info in found:
            name = str(path)
            sign = [info.st_size, info.st_mtime_ns]
            if name in cache and cache[name][0] == sign:
                seen[name] = cache[name]
            elif info.st_mtime >= first:
                seen[name] = [sign, [], {}]
                jobs.append((provider, name))
            if info.st_mtime >= first:
                owners[name] = provider, account
    if len(jobs) > 40:
        with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
            results = list(pool.map(_read, jobs, chunksize=4))
    else:
        results = map(_read, jobs)
    unread = 0
    for (_, name), result in zip(jobs, results):
        if result is None:
            unread += 1
            del seen[name], owners[name]
        else:
            seen[name][1:] = result
    if jobs or seen.keys() != cache.keys():
        save_cache(seen)
    return _report({name: (*seen[name][1:], *owner) for name, owner in owners.items()}, first, now, days, prices, unread)


def _report(files, first, now, days, prices, unread):
    best = {}  # A resumed or forked session repeats the replies of the first one.
    for name in sorted(files, key=lambda item: files[item][1].get("start", 0)):
        for key, *row in files[name][0]:
            if row[0] >= first and (key not in best or best[key][0][2][1] < row[2][1]):
                best[key] = row, best[key][1] if key in best else name
    entries, unpriced = defaultdict(lambda: [0.0, 0]), Counter()
    sessions = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    for (stamp, model, tokens, factor, extra), name in best.values():
        if not sum(tokens):
            continue
        price, clean = price_of(prices, model)
        if price is None:
            unpriced[model or "unknown"] += sum(tokens)
            continue
        usd = cost(price, tokens) * factor + extra
        _, _, provider, account = files[name]
        day = datetime.fromtimestamp(stamp).date().isoformat()
        for total in (entries[day, provider, account, clean], sessions[name][clean]):
            total[0] += usd
            total[1] += sum(tokens)
    return {
        "today": now.date().isoformat(), "days": days, "unpriced": dict(unpriced), "unread": unread,
        "entries": [[*key, *total] for key, total in sorted(entries.items())],
        "sessions": [{"provider": files[name][2], "account": files[name][3], "start": files[name][1].get("start"),
                      "cwd": files[name][1].get("cwd"), "models": models} for name, models in sessions.items()],
    }


def since(report, days):
    first = (date.fromisoformat(report["today"]) - timedelta(days=days - 1)).isoformat()
    return [entry for entry in report["entries"] if entry[0] >= first]


def totals(entries, field):
    """Dollars per provider (1), account (2) or model (3), the largest first."""
    found = Counter()
    for entry in entries:
        key = (entry[1], entry[field]) if field != 1 else entry[1]
        found[key] += entry[4]
    return found.most_common()


def by_day(report):
    days = {}
    for back in range(report["days"] - 1, -1, -1):
        days[(date.fromisoformat(report["today"]) - timedelta(days=back)).isoformat()] = Counter()
    for day, provider, _, _, usd, _ in report["entries"]:
        if day in days:
            days[day][provider] += usd
    return days


def _belongs(cwd, ws, known):
    """True if the folder is in this repository or in one of its worktrees."""
    if cwd not in known:
        path, inside = Path(cwd), False
        for folder in (path, *path.parents):
            if folder == ws:
                inside = True
                break
            link = folder / ".git"
            if link.is_file():
                try:
                    target = link.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
                    inside = (folder / target).resolve().is_relative_to((ws / ".git").resolve())
                except (OSError, ValueError):
                    pass
                break
        known[cwd] = inside
    return known[cwd]


def unit_costs(report, ws, units, now):
    """Match worker sessions to units by model, folder and start time.

    Units of the same model that ran at the same time share their sessions, so their numbers are shares.
    """
    spans = {}
    for uid, item in units.items():
        _, model = price_of({}, item["lane"]["model"])
        start = _time(item["started_at"])
        end = _time(item["finished_at"]) if item.get("finished_at") else now.timestamp()
        spans[uid] = model, start, end
    found, known = {}, {}
    for session in report["sessions"]:
        if not session["start"] or not session["cwd"]:
            continue
        for name, (usd, tokens) in session["models"].items():
            owners = [uid for uid, (model, start, end) in spans.items()
                      if same_model(model, name) and start <= session["start"] <= end]
            if not owners or not _belongs(session["cwd"], ws, known):
                continue
            for uid in owners:
                entry = found.setdefault(uid, {"usd": 0.0, "tokens": 0, "shared": False})
                entry["usd"] += usd / len(owners)
                entry["tokens"] += tokens // len(owners)
                entry["shared"] |= len(owners) > 1
    return found


def same_model(left, right):
    from resolve_lanes import canonical_model_id

    return canonical_model_id(left).lower() == canonical_model_id(right).lower()


def scorecard(rows, units, costs):
    """Averages per model: accepted on first delivery, dollars and minutes per unit."""
    from outcomes import by_class
    from resolve_lanes import canonical_model_id

    cards = defaultdict(lambda: {"passed": 0, "total": 0, "usd": [], "seconds": []})
    for (_, model, _, _), group in by_class(rows, canonical_model_id, []).items():
        cards[model]["total"] += len(group)
        cards[model]["passed"] += sum(row["result"] == "pass" for row in group)
    for uid, item in units.items():
        if item.get("result") not in ("accepted", "rejected"):
            continue
        card = cards[canonical_model_id(item["lane"]["model"]).lower()]
        if uid in costs:
            card["usd"].append(costs[uid]["usd"])
        if item.get("finished_at"):
            card["seconds"].append(_time(item["finished_at"]) - _time(item["started_at"]))

    def mean(values):
        return sum(values) / len(values) if values else None

    return {model: {"passed": card["passed"], "total": card["total"], "usd": mean(card["usd"]),
                    "seconds": mean(card["seconds"])} for model, card in cards.items()}


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, action="append", default=[])
    parser.add_argument("--days", type=int, default=DAYS)
    parser.add_argument("--format", choices=("text", "json", "report"), default="text")
    args = parser.parse_args(argv)
    if not 1 <= args.days <= 365:
        parser.error("--days must be between 1 and 365")
    try:
        report = scan([path.resolve() for path in args.workspace] or [Path.cwd()], args.days)
    except (OSError, ValueError, codex_pool.PoolError) as error:
        parser.exit(1, f"Spend failed: {error}\n")
    if args.format == "report":  # For the panel.
        print(json.dumps(report))
        return 0
    tables = {str(days): {name: [[*(key if isinstance(key, tuple) else (key,)), round(usd, 2)]
                                 for key, usd in totals(since(report, days), field)]
                          for name, field in (("providers", 1), ("accounts", 2), ("models", 3))}
              for days in sorted({1, min(7, args.days), args.days})}
    if args.format == "json":
        print(json.dumps({"currency": "USD", "days": tables, "unpriced_tokens": report["unpriced"],
                          "unread_logs": report["unread"],
                          "daily": {day: {k: round(v, 2) for k, v in row.items()}
                                    for day, row in by_day(report).items()}}, indent=2))
        return 0
    print("What the tokens in the local logs would cost as API calls, in US dollars.")
    for days, table in tables.items():
        print(f"\nLast {days} days" if days != "1" else "\nToday")
        for name, rows in table.items():
            print("  " + name)
            for *key, usd in rows:
                print(f"    {' '.join(filter(None, key)):<32}{usd:>10,.2f}")
    for model, tokens in sorted(report["unpriced"].items()):
        print(f"\nNo price for {model}: {tokens:,} tokens are left out.")
    if report["unread"]:
        print(f"\n{report['unread']} compressed Codex logs are left out. Install zstd to include them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
