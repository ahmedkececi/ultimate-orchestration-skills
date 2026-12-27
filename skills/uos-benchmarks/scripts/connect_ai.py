"""Connect a pool, test one model or run a reserved unit."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import resolve_lanes as lanes
from catalogs import _configure_stdio, safe_output, workspace_path
from pool_limits import read_limits
from state_lock import state_lock


CARDS = ".orchestration/ai-connections.json"
LEDGER = ".orchestration/ai-spend.json"
PRICES = ("monthly_usd", "input_usd", "output_usd")
ESTIMATE = (10000, 2000)
SECRET = re.compile(r"(?i)(?:^|[./_-])(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AKIA|bearer[-_]|(?:hf|gsk)_[a-z0-9]{16})"
                    r"|[a-z0-9]{32}")
TRIAL_PROMPT = "Create uos.txt in the current directory containing only OK and a newline. Then stop."


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    return data


def pool_id(value):
    if not lanes.POOL_ID.fullmatch(value) or SECRET.search(value) or lanes.normalize_pool(value) == "unknown":
        raise ValueError("Use a pool name without credentials.")
    return lanes.normalize_pool(value)


def validate(card):
    fields = {"runner", "base_url", "key_env", "models", "limit", "data_class", "trials"}
    if card["limit"] == "money":
        fields.update(PRICES)
        if any(type(card.get(k)) not in (int, float) or not math.isfinite(card[k]) or card[k] <= 0 for k in PRICES):
            raise ValueError("Money needs a positive monthly budget and both prices in USD.")
    if (set(card) != fields or card["runner"] not in ("claude", "codex")
            or card["limit"] not in ("percent", "money", "local")
            or card["data_class"] not in ("publishable", "restricted")):
        raise ValueError("Check the runner, limit and data class.")
    models = card["models"]
    if (not isinstance(models, list) or not models or len(set(models)) != len(models)
            or any(not lanes.LANE_ID.fullmatch(m) or SECRET.search(m) for m in models)):
        raise ValueError("Use distinct model IDs without credentials.")
    name = card["key_env"]
    if name is not None and (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name)
                             or SECRET.search(name) or name in ("PATH", "HOME", "TMPDIR")):
        raise ValueError("Give the environment variable name only. Never supply a key.")
    url = card["base_url"]
    if SECRET.search(url) or not re.fullmatch(
            r"https?://(?:[a-zA-Z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?(?:/[a-zA-Z0-9._~/-]*)?", url):
        raise ValueError("Use a base URL without credentials, query or fragment.")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host or parsed.port == 0:
            raise ValueError
    except ValueError:
        raise ValueError("Check the server address and port.") from None
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if not local and (parsed.scheme != "https" or not name or card["limit"] == "local"):
        raise ValueError("Remote pools need HTTPS, a key variable and a money or percent limit.")
    if name and os.getenv(name) and any(os.environ[name] in value for value in [url, name, *models]):
        raise ValueError("Remove credentials from the card.")
    for model, trial in card["trials"].items():
        if (not lanes.LANE_ID.fullmatch(model) or SECRET.search(model) or set(trial) != {"passed", "date", "digest"}
                or type(trial["passed"]) is not bool or not re.fullmatch(r"[a-f0-9]{64}", trial["digest"])
                or not re.fullmatch(r"\d{4}-\d\d-\d\d", trial["date"])):
            raise ValueError("Invalid trial record. Check ai-connections.json.")


def load(ws):
    path = ws / CARDS
    if not path.exists() and not path.is_symlink():
        return {}
    try:
        cards = read(safe_output(ws, CARDS))
        for pool, card in cards.items():
            if pool_id(pool) != pool:
                raise ValueError("Use the canonical pool name.")
            validate(card)
        return cards
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        raise ValueError("Invalid ai-connections.json. Check the card fields.") from error


def digest(card):
    config = {k: v for k, v in card.items() if k != "trials"}
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def approved(card, model):
    trial = card["trials"].get(model, {})
    return model in card["models"] and trial.get("passed") is True and trial["digest"] == digest(card)


@contextmanager
def without_keys(ws, lane, checks):
    names = {card["key_env"] for card in load(ws).values()} | {lane.get("key_env")}
    values = {os.environ[name] for name in names if name and os.getenv(name)}
    if any(value in arg for value in values for check in checks for arg in shlex.split(check)):
        raise ValueError("Remove the key from the check command.")
    hidden = {name: value for name, value in os.environ.items() if value in values}
    try:
        for name in hidden:
            del os.environ[name]
        yield
    finally:
        os.environ.update(hidden)


def cost(card, usage):
    inputs, outputs = usage
    return (Decimal(str(card["input_usd"])) * inputs + Decimal(str(card["output_usd"])) * outputs) / 1000000


def spent(ledger, pool, month):
    if not isinstance(ledger.get(month, {}), dict):
        raise ValueError("Check the spending ledger.")
    value = ledger.get(month, {}).get(pool, "0")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError("Check the spending ledger.")
    return Decimal(value)


def fits(card, used):
    return used + cost(card, ESTIMATE) <= Decimal(str(card["monthly_usd"]))


def charge(ws, pool, card, month, usage=None):
    """Charge the estimate first. A crash or missing usage leaves it in place."""
    path = safe_output(ws, LEDGER)
    with state_lock(path):
        ledger = read(path)
        total = spent(ledger, pool, month)
        if usage is None:
            if not fits(card, total):
                raise ValueError("Monthly budget too low for the estimate. Check spending or wait for reset.")
            total += cost(card, ESTIMATE)
        else:
            total += cost(card, usage) - cost(card, ESTIMATE)
        ledger.setdefault(month, {})[pool] = format(total, "f")
        lanes._write_json_atomic(path, ledger)


def prepare(ws, cards, candidates, states, authorized, candidate, now):
    """Keep the resolver's permission, quota and ranking checks for connected lanes."""
    if candidate:
        model, effort = lanes.parse_candidate_spec(candidate)
        known = {lanes.lane_key(c["model"], c["effort"], c["pool"]) for c in candidates}
        for key, lane in (authorized or {}).items():
            pool = key[2]
            if pool in cards and key not in known and key == lanes.lane_key(model, effort, pool):
                candidates.append(dict(model=lane["model"], effort=effort, pool=pool, source="connection",
                                       profiles={}, family=lanes._infer_model_family(model), index=None, latency_s=None))
    for pool, card in cards.items():
        if card["limit"] == "percent":
            continue
        if states.get(pool, {}).get("status") == "down":
            continue
        states[pool] = dict(scope=pool, status="up", effective_state="up", excluded=False, stale=False,
                            quota_unknown=False, deprioritized=False, reasons=[], headroom=None,
                            observations={}, supported_windows=[], observed_at=None, five_hour_usable_pct=None,
                            weekly_usable_pct=None, five_hour_pct=None, weekly_pct=None)
        if card["limit"] == "money":
            used = spent(read(safe_output(ws, LEDGER)), pool, now.strftime("%Y-%m"))
            if not fits(card, used):
                states[pool].update(excluded=True, effective_state="budget", reasons=["monthly budget too low"])


def percent_ready(state):
    return state and not state["excluded"] and lanes.dispatch_ok(state)


def check_limit(ws, pool, card, now):
    if read_limits(ws, now).get(pool) == "close":
        raise ValueError("Pool closed. Check pool limits.")
    if card["limit"] == "percent":
        states, _ = lanes.parse_provider_state(read(safe_output(ws, lanes.WORKSPACE_STATE)), now,
                                               lanes.DEFAULT_STALE_MINUTES)
        if not percent_ready(states.get(pool)):
            raise ValueError("Quota unavailable or used up. Refresh with read_quota.py --source manual.")
        full = dict(five_hour_pct=100, weekly_pct=100, observed_at=now.isoformat())
        simulated, _ = lanes.parse_provider_state({pool: full}, now, lanes.DEFAULT_STALE_MINUTES)
        stopped = not percent_ready(simulated[pool])
    else:
        prices = card if card["limit"] == "money" else dict(monthly_usd=1, input_usd=1, output_usd=1)
        stopped = not fits(prices, Decimal(str(prices["monthly_usd"])))
    if not stopped:
        raise ValueError("Limit check failed. Stop and check quota settings.")


def client(card, model, home, key, effort):
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home / "tmp")}
    (home / "tmp").mkdir()
    url = card["base_url"]
    if card["runner"] == "claude":
        env.update(CLAUDE_CONFIG_DIR=str(home), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                   ANTHROPIC_BASE_URL=url, ANTHROPIC_AUTH_TOKEN=key or "local", ANTHROPIC_MODEL=model,
                   ANTHROPIC_SMALL_FAST_MODEL=model, CLAUDE_CODE_SUBAGENT_MODEL=model,
                   ANTHROPIC_DEFAULT_OPUS_MODEL=model, ANTHROPIC_DEFAULT_SONNET_MODEL=model,
                   ANTHROPIC_DEFAULT_HAIKU_MODEL=model)
        cmd = ["claude", "-p", "--bare", "--restricted", "--strict-mcp-config", "--no-session-persistence",
               "--tools", "Read,Edit,Write,Glob,Grep", "--allowedTools", "Read,Edit,Write,Glob,Grep",
               "--model", model, "--output-format", "json"]
        if effort in ("low", "medium", "high", "xhigh", "max"):
            cmd.extend(["--effort", effort])
    else:
        env["CODEX_HOME"] = str(home)
        cmd = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--json", "-s", "workspace-write", "-m", model]
        settings = {"model_provider": "uos", "model_providers.uos.name": "UOS",
                    "model_providers.uos.base_url": url, "model_providers.uos.wire_api": "responses",
                    "review_model": model, "shell_environment_policy.inherit": "none", "allow_login_shell": False,
                    "web_search": "disabled", "analytics.enabled": False, "check_for_update_on_startup": False}
        if key:
            env["UOS_API_KEY"] = key
            settings["model_providers.uos.env_key"] = "UOS_API_KEY"
        if effort in ("none", "minimal", "low", "medium", "high", "xhigh"):
            settings["model_reasoning_effort"] = effort
        for name, value in settings.items():
            cmd.extend(["-c", f"{name}={json.dumps(value)}"])
        cmd.append("-")
    return cmd, env


def result(runner, output):
    if runner == "claude":
        data = json.loads(output)
        ok = data.get("type") == "result" and not data.get("is_error") and data.get("subtype") == "success"
        message = data.get("result")
    else:
        events = [json.loads(line) for line in output.splitlines() if line.strip()]
        data = next((e for e in reversed(events) if e.get("type") == "turn.completed"), {})
        ok = bool(data)
        message = next((e["item"]["text"] for e in reversed(events) if e.get("type") == "item.completed"
                        and e["item"].get("type") == "agent_message"), "")
    usage = data.get("usage") or {}
    counts = [usage.get("input_tokens"), usage.get("output_tokens"),
              usage.get("cache_creation_input_tokens", 0), usage.get("cache_read_input_tokens", 0)]
    tokens = None
    if all(type(n) is int and n >= 0 for n in counts) and sum(counts):
        tokens = (counts[0] + counts[2] + counts[3], counts[1])
    return ok, message if isinstance(message, str) else "", tokens


def launch(ws, pool, card, model, prompt, effort=None, unit=None):
    now = datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")
    key = os.getenv(card["key_env"]) if card["key_env"] else None
    if card["key_env"] and not key:
        raise ValueError("Key missing. Set the card's environment variable.")
    check_limit(ws, pool, card, now)
    with TemporaryDirectory(dir=ws / ".orchestration") as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        cmd, env = client(card, model, home, key, effort)
        clean = {"PATH": env["PATH"], "HOME": str(home)}
        cwd = ws
        if unit is None:
            cwd = Path(tmp) / "project"
            cwd.mkdir()
            if subprocess.run(["git", "init", "-q"], env=clean, cwd=cwd, capture_output=True).returncode:
                raise ValueError("Git setup failed. Check git init.")
        if card["limit"] == "money":
            charge(ws, pool, card, month)
        try:
            proc = subprocess.run(cmd, input=prompt.encode(), env=env, cwd=cwd, capture_output=True,
                                  timeout=90 if unit is None else None)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Client launch failed or timed out. Check the installation and server.") from error
        if key:
            secret = key.encode()
            if secret in proc.stdout or secret in proc.stderr:
                raise ValueError("Key found in client output. Rotate it and check the server.")
            if unit is None and any(secret in path.read_bytes() for path in Path(tmp).rglob("*")
                                    if not path.is_symlink() and path.is_file()):
                raise ValueError("Key found in trial files. Rotate it and check the client and server.")
        try:
            ok, message, tokens = result(card["runner"], proc.stdout)
        except (ValueError, TypeError, AttributeError, KeyError):
            ok, message, tokens = False, "", None
        if key and key in message:
            raise ValueError("Key found in the reply. Rotate it and check the server.")
        if card["limit"] == "money" and tokens:
            charge(ws, pool, card, month, tokens)
        if proc.returncode or not ok:
            raise ValueError("Server response failed. Check the URL, key, API format and model.")
        if unit is not None:
            print(message)
            return
        target = cwd / "uos.txt"
        if target.is_symlink() or not target.is_file():
            raise ValueError("File missing. Check that the model can use file tools.")
        check = [sys.executable, "-I", "-B", "-c",
                 "import sys; sys.exit(open('uos.txt','rb').read(16) not in (b'OK', b'OK\\n', b'OK\\r\\n'))"]
        if subprocess.run(check, cwd=cwd, env=clean, capture_output=True).returncode:
            raise ValueError("Content check failed. Choose a model that follows the file request.")


def trial(ws, pool, card, model, yes):
    if model not in card["models"]:
        raise ValueError("Add the exact model ID to the card first.")
    if card["limit"] == "money":
        print(f"Trial estimate: USD {cost(card, ESTIMATE):f}. Set a spending limit at the provider.", flush=True)
        if not yes:
            raise ValueError("Review the estimate and repeat with --yes.")
    record = dict(date=datetime.now(timezone.utc).date().isoformat(), digest=digest(card), passed=False)
    try:
        launch(ws, pool, card, model, TRIAL_PROMPT)
        record["passed"] = True
    finally:
        path = safe_output(ws, CARDS)
        with state_lock(path):
            cards = load(ws)
            if pool not in cards or digest(cards[pool]) != record["digest"]:
                raise ValueError("Card changed. Repeat the trial.")
            cards[pool]["trials"][model] = record
            lanes._write_json_atomic(path, cards)
    print("Trial passed. The profile still controls access.")


def run(ws, uid, prompt):
    path = safe_output(ws, lanes.WORKSPACE_STATE)
    with state_lock(path):
        state = read(path)
        snap = lanes.parse_pending(state).get(uid)
        now = datetime.now(timezone.utc)
        if not snap or snap.get("started_at") or snap.get("finished_at") or lanes._expired_pending(snap, now):
            raise ValueError("Use a fresh unit reservation.")
        pool, model = snap["pool"], snap["model"]
        card = load(ws).get(pool)
        if not card or digest(card) != snap.get("connection") or not approved(card, model):
            raise ValueError("Card or trial changed. Repeat the trial and reserve a new unit.")
        request = snap["request"]
        report = lanes.resolve_from_paths(
            workspace=ws, candidate=f"{model}:{snap['effort']}", candidate_pool=pool,
            role=request["role"], difficulty=request["difficulty"], high_stakes=request["high_stakes"],
            restricted_data=request["restricted_data"], author_family=request["author_family"],
            allowed_providers=request["allowed_providers"], cohort=request["cohort"])
        if (not report["decision"]["can_start"] or report["candidate"].get("connection") != snap["connection"]
                or (not request["candidate"] and report["candidate"]["score"] is None)):
            raise ValueError("Lane no longer available. Check the profile, trial and limits.")
        if card["key_env"] and not os.getenv(card["key_env"]):
            raise ValueError("Set the key variable before starting.")
        state[lanes.PENDING_KEY][uid]["started_at"] = lanes.format_iso_precise(now)
        lanes._write_json_atomic(path, state)
    try:
        launch(ws, pool, card, model, prompt, snap["effort"], uid)
    finally:
        lanes.mark_unit_finished(path, unit=uid)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See --help. Supply a variable name only.\n")


def main(argv=None):
    _configure_stdio()
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", allow_abbrev=False)
    add.add_argument("--runner", choices=("claude", "codex"), required=True)
    add.add_argument("--base-url", required=True)
    add.add_argument("--key-env", default="none")
    add.add_argument("--model", action="append", required=True)
    add.add_argument("--limit", choices=("percent", "money", "local"), required=True)
    add.add_argument("--data-class", choices=("publishable", "restricted"), default="publishable")
    for name in PRICES:
        add.add_argument("--" + name.replace("_", "-"), type=float)
    commands.add_parser("list")
    commands.add_parser("show")
    commands.add_parser("remove")
    test = commands.add_parser("trial")
    test.add_argument("--model", required=True)
    test.add_argument("--yes", action="store_true")
    worker = commands.add_parser("run")
    worker.add_argument("--unit", required=True)
    worker.add_argument("--prompt", help="Read from standard input if omitted.")
    for name, command in commands.choices.items():
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        if name not in ("list", "run"):
            command.add_argument("--pool", required=True)
    args = parser.parse_args(argv)
    try:
        ws = workspace_path(args.workspace)
        path = safe_output(ws, CARDS)
        if args.command == "run":
            prompt = args.prompt if args.prompt is not None else sys.stdin.read()
            if not prompt.strip():
                raise ValueError("Supply a unit prompt.")
            run(ws, args.unit, prompt)
            return 0
        if args.command == "list":
            print(json.dumps(sorted(load(ws))))
            return 0
        pool = pool_id(args.pool)
        if args.command in ("add", "remove"):
            with state_lock(path):
                cards = load(ws)
                if args.command == "remove":
                    del cards[pool]
                else:
                    card = dict(runner=args.runner, base_url=args.base_url.rstrip("/"), models=args.model,
                                key_env=None if args.key_env == "none" else args.key_env, data_class=args.data_class,
                                limit=args.limit, trials={})
                    card.update({k: vars(args)[k] for k in PRICES if vars(args)[k] is not None})
                    validate(card)
                    if card["key_env"] and os.getenv(card["key_env"]) == pool:
                        raise ValueError("Remove the key from the pool name.")
                    if pool in cards and digest(cards[pool]) == digest(card):
                        card["trials"] = cards[pool]["trials"]
                    cards[pool] = card
                lanes._write_json_atomic(path, cards)
        else:
            card = load(ws)[pool]
            if args.command == "trial":
                trial(ws, pool, card, args.model, args.yes)
            else:
                print(json.dumps(card, indent=2))
                if card["limit"] == "money":
                    month = datetime.now(timezone.utc).strftime("%Y-%m")
                    print(f"Estimated USD this month: {spent(read(safe_output(ws, LEDGER)), pool, month):f}")
    except (OSError, KeyError, TypeError, RecursionError, OverflowError, AttributeError):
        print("Connection failed. Check the pool, local files and client installation.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"Connection failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
