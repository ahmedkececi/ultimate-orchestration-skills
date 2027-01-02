"""Connect a pool, test one model or run a reserved unit."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api_bridge
import resolve_lanes as lanes
import runners
import secret_store
import shared_quota
from benchmarks import price_text
from catalogs import (PRICE_UNIT, RATE_FIELDS, _configure_stdio, official_url, registry, safe_output, valid_url,
                      workspace_path)
from pool_limits import read_limits
from state_lock import state_lock


CARDS = ".orchestration/ai-connections.json"
CHECK_ENV = ".orchestration/check-env.json"
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
KEY_NAME = re.compile(r"(?:^|[^a-z0-9])(?:APIKEY|KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|CREDENTIALS?|AUTH|PAT|"
                      r"DSN|PRIVATE|COOKIE|SESSION|WEBHOOK|DATABASE_URL)(?:[^a-z0-9]|$)", re.I)
# These only look like secrets. The agent's socket is open to every program of the user anyway.
PLAIN_NAME = re.compile(r"(?:OLD)?PWD|SSH_AUTH_SOCK|GIT_CONFIG_KEY_\d+|(?:TERM|XDG|DBUS)_SESSION_\w+"
                        r"|DESKTOP_SESSION|SESSION_MANAGER", re.I)
LEDGER = ".orchestration/ai-spend.json"
BUDGETS = dict(monthly_usd="money", total_usd="money", monthly_tokens="tokens", total_tokens="tokens")
NO_LIMIT = 10**15  # Tokens. Older versions read a card strictly, so "no limit" is a budget that nobody can reach.
PRICES = ("input_usd", "output_usd", "cache_read_usd", "cache_write_usd")
ESTIMATE = (10000, 2000)
TRIAL_ESTIMATE = (4000, 1000)  # Two or three requests of about 1500 tokens each.
MOVE = Decimal(str(lanes.WEEKLY_MOVE_PCT)) / 100
STOP = Decimal(str(lanes.WEEKLY_STOP_PCT)) / 100
SECRET = re.compile(r"(?i)(?:^|[./_-])(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AKIA|bearer[-_]"
                    r"|(?:hf|gsk)_[a-z0-9]{16})")
# A long unbroken string can be an address or a model ID. Keep the stricter guard for names.
SECRET_NAME = re.compile(SECRET.pattern + r"|[a-z0-9]{32}")
NAMES = ("auto_name", "name")  # Only shown. No trial or budget depends on them.
API_HOSTS = {"openai": "api.openai.com", "anthropic": "api.anthropic.com",
             "google": "generativelanguage.googleapis.com", "deepseek": "api.deepseek.com"}
AI_NAMES = dict(claude="Claude", openai="OpenAI", google="Gemini", deepseek="DeepSeek", zhipu="GLM", alibaba="Qwen")
TRIAL_PROMPT = "Create qb.txt in the current directory containing only OK and a newline. Then stop."
TRIAL_RULES = "You are a coding agent. Do the task with your tools."


class Refused(ValueError):
    """The server answered with an error."""

    def __init__(self, status, name):
        super().__init__(f"Server response failed ({status}{name and ' ' + name}). Check the URL, key, API format and model.")
        self.status, self.name = status, name


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")
    return data


def pool_id(value):
    if not lanes.POOL_ID.fullmatch(value) or SECRET_NAME.search(value) or lanes.normalize_pool(value) == "unknown":
        raise ValueError("Use a pool name without credentials.")
    return lanes.normalize_pool(value)


def budget_name(value):
    if not lanes.POOL_ID.fullmatch(value) or SECRET_NAME.search(value):
        raise ValueError("Use a budget name without credentials.")
    return value.lower()


def amount_ok(amount, kind):
    return (type(amount) in ((int,) if BUDGETS[kind] == "tokens" else (int, float))
            and math.isfinite(amount) and amount > 0)


def validate_prices(prices):
    if (not {"input_usd", "output_usd"} <= prices.keys() or prices.keys() - set(PRICES)
            or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0
                   or (k in PRICES[:2] and v == 0) for k, v in prices.items())):
        raise ValueError("Use positive input and output prices and optional cache prices in USD.")


def is_local(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def validate(card):
    fields = {"runner", "base_url", "key_env", "models", "limit", "data_class", "trials"}
    models = card["models"]
    if (not isinstance(models, list) or not models or len(set(models)) != len(models)
            or any(not lanes.LANE_ID.fullmatch(m) or SECRET.search(m) for m in models)):
        raise ValueError("Use distinct model IDs without credentials.")
    limit = card["limit"]
    if limit in BUDGETS.values():
        kinds = card.keys() & BUDGETS.keys()
        if len(kinds) != 1:
            raise ValueError("Use one positive monthly or total budget.")
        kind = next(iter(kinds))
        if BUDGETS[kind] != limit or not amount_ok(card[kind], kind):
            raise ValueError("Use a positive budget that matches the limit unit.")
        fields.add(kind)
        if "budget" in card:
            fields.add("budget")
            if budget_name(card["budget"]) != card["budget"]:
                raise ValueError("Use the lowercase budget name.")
        elif kind != "monthly_usd":
            raise ValueError("Supply a budget name.")
    if limit == "money":
        prices = {k: card[k] for k in PRICES if k in card}
        overrides = card.get("model_prices", {})
        if overrides.keys() - set(models):
            raise ValueError("Set prices only for models on the card.")
        if prices or set(models) - overrides.keys():
            validate_prices(prices)
        for price in overrides.values():
            validate_prices(price)
        fields.update(prices)
        fields.update(card.keys() & {"model_prices", "listed_prices"})
        if "listed_prices" in card:
            sources = card["listed_prices"]
            if sources.keys() - overrides.keys() or not all(valid_url(url) for url in sources.values()):
                raise ValueError("Check the listed price sources.")
    fields.update(card.keys() & NAMES)
    if "auto_name" in card and not re.fullmatch(r"[\w.:-]+-[1-9][0-9]*", card["auto_name"]):
        raise ValueError("Check the automatic name.")
    shown = card.get("name", "-")
    if not 0 < len(shown) <= 24 or not shown.isprintable() or SECRET.search(shown):
        raise ValueError("Use a name of at most 24 printable characters without credentials.")
    if (set(card) != fields or card["runner"] not in ("claude", "codex")
            or limit not in ("percent", "money", "tokens", "local")
            or card["data_class"] not in ("publishable", "restricted")):
        raise ValueError("Check the runner, limit and data class.")
    name = card["key_env"]
    if name is not None and (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name)
                             or SECRET_NAME.search(name) or name in ("PATH", "HOME", "TMPDIR")):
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
    if not is_local(host) and (parsed.scheme != "https" or not name or card["limit"] == "local"):
        raise ValueError("Remote pools need HTTPS, a key variable and a limit.")
    if name and os.getenv(name) and any(os.environ[name] in value for value in [url, name, shown, *models]):
        raise ValueError("Remove credentials from the card.")
    if name and os.getenv(name) and os.environ[name].lower() in card.get("budget", ""):
        raise ValueError("Remove credentials from the budget name.")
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
    config = {k: v for k, v in card.items() if k not in ("trials", "listed_prices", *NAMES)}
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def panel_card(card):
    # The saved binding marker is a key store identifier and is never read from the environment.
    return bool(re.fullmatch(r"(?:QUEBEE|UOS)_PANEL_[0-9a-f]{16}", card.get("key_env") or ""))


def binding_path(ws, pool):
    identity = hashlib.sha256(f"{ws.resolve()}\0{pool}".encode()).hexdigest()
    return secret_store.folder(ws) / (identity + ".json")


def binding(ws, pool, card):
    path = binding_path(ws, pool)
    shared_quota._exists(path)
    entry = read(path)
    if entry.get("digest") != digest(card):
        raise ValueError("API account missing or changed. Check it in the panel.")
    return entry


def save_key(ws, pool, card, key, store):
    path = binding_path(ws, pool)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if shared_quota._exists(path):
        raise ValueError("Account already exists.")
    name = secrets.token_hex(24)
    secret_store.save(name, key, store=store)
    try:
        shared_quota.write_file(path, dict(name=name, digest=digest(card), store=store))
    except Exception:
        secret_store.delete(name, store=store)
        raise


def remove_key(ws, pool, card):
    if panel_card(card):
        path = binding_path(ws, pool)
        shared_quota._exists(path)
        entry = read(path)  # Also for a card that changed. Without a file nothing is left to delete.
        if entry:
            secret_store.delete(entry["name"], store=entry["store"])
            path.unlink()


def key_for(ws, pool, card):
    if panel_card(card):
        entry = binding(ws, pool, card)
        return secret_store.load(entry["name"], store=entry["store"])
    if card["key_env"]:
        key = os.getenv(card["key_env"])
        if not key:
            raise ValueError("Key missing. Set the card's environment variable.")
        return key


def ai_name(card):
    """The AI of a connection by its models, or by its server if they are unknown or of several makers."""
    families = {lanes._infer_model_family(model) for model in card["models"]} - {"unknown"}
    if len(families) == 1:
        word = families.pop()
    else:
        host = urlsplit(card["base_url"]).hostname
        parts = host.split(".")
        if is_local(host):
            return "Local"
        if ":" in host or parts[-1].isdigit():
            return host
        if len(parts) > 2 and parts[-2] in ("ac", "co", "com", "net", "org"):  # As in example.co.uk.
            parts.pop()
        word = parts[-2:][0] or host
    return AI_NAMES.get(lanes.normalize_family(word), word.capitalize())


def add_names(cards):
    """Give each card without an automatic name the next number of its AI."""
    for card in cards.values():
        if "auto_name" not in card:
            ai = ai_name(card)
            used = [other["auto_name"].rpartition("-") for other in cards.values() if "auto_name" in other]
            number = 1 + max((int(last) for name, _, last in used if name == ai), default=0)
            taken = {other["name"].casefold() for other in cards.values() if "name" in other}
            while f"{ai}-{number}".casefold() in taken:
                number += 1
            card["auto_name"] = f"{ai}-{number}"
    return cards


def display_names(cards):
    """The shown name of each pool. The cards stay as they are."""
    return {pool: card.get("name", card["auto_name"])
            for pool, card in add_names({pool: dict(card) for pool, card in cards.items()}).items()}


def rename(cards, pool, name):
    card = cards[pool]
    card.pop("name", None)
    if name:
        card["name"] = name
        validate(card)
        if name.casefold() in {other.get(field, "").casefold() for key, other in cards.items() if key != pool
                               for field in NAMES}:
            raise ValueError("Another connection has this name.")


def approved(card, model):
    trial = card["trials"].get(model, {})
    return model in card["models"] and trial.get("passed") is True and trial["digest"] == digest(card)


def setting_name(name):
    return isinstance(name, str) and ENV_NAME.fullmatch(name) and not SECRET_NAME.search(name)


def permissions(ws, *, editing=False):
    empty = {"version": 1, "allow": [], "workers": []}
    try:
        path = safe_output(ws, CHECK_ENV)
        if not path.exists():
            return empty
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=shared_quota._unique)
        if (not isinstance(data, dict) or data.keys() - empty.keys()
                or type(data.get("version")) is not int or data["version"] != 1):
            raise ValueError
        for field in ("allow", "workers"):
            names = data.get(field, [])
            if not isinstance(names, list) or not all(map(setting_name, names)):
                raise ValueError
            data[field] = [name.upper() if os.name == "nt" else name for name in names]
        return data
    except (OSError, ValueError, RecursionError):
        message = f"Cannot read {CHECK_ENV}. No settings allowed. Repair the file or remove it."
        if editing:
            raise ValueError(message) from None
        print(message, file=sys.stderr)
        return empty


def settings(ws, group, action, name):
    field = "allow" if group == "checks" else "workers"
    if action is None:
        print(json.dumps(permissions(ws, editing=True)[field]))
        return
    if not setting_name(name):
        raise ValueError("Give one environment variable name only.")
    path = safe_output(ws, CHECK_ENV)
    with state_lock(path):
        data = permissions(ws, editing=True)
        data[field] = sorted(set(data[field]) | {name.upper() if os.name == "nt" else name})
        lanes._write_json_atomic(path, data)
    print(json.dumps(data[field]))


def allow_command(group, name):
    args = ["python" if os.name == "nt" else "python3", "-I", "-B", str(Path(__file__).resolve()), group, "allow", name]
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def secret_name(name):
    return KEY_NAME.search(name) and not PLAIN_NAME.fullmatch(name)


def whole_git_settings(env):
    """Git stops if one numbered setting is missing. Leave out all of them then."""
    count = env.get("GIT_CONFIG_COUNT", "")
    if count.isdigit() and not all(f"GIT_CONFIG_{part}_{i}" in env for i in range(int(count)) for part in ("KEY", "VALUE")):
        return {name: value for name, value in env.items() if not name.startswith("GIT_CONFIG_")}
    return env


def check_env(ws, env=None, *, lane=None, checks=()):
    """Build a child environment without changing the manager's or another check's environment."""
    import receipt

    env = os.environ if env is None else env
    names = {card["key_env"] for card in load(ws).values()} | {(lane or {}).get("key_env")}
    if os.name == "nt":
        names = {name.upper() for name in names if name}
    values = {env[name] for name in names if name and env.get(name)}
    if any(value in arg for value in values for check in checks for arg in receipt.split_check(check)):
        raise ValueError("Remove the key from the check command.")
    allowed = permissions(ws)["allow"]
    return whole_git_settings({name: value for name, value in env.items() if name in allowed or (
        name not in names and value not in values and not receipt.SECRET.search(value) and not secret_name(name))})


def prices_for(card, model):
    return card.get("model_prices", {}).get(model, card)


def cost(card, usage, model=None):
    if card["limit"] == "tokens":
        return Decimal(sum(usage))
    prices = prices_for(card, model)
    inputs, outputs, *cached = usage
    base = prices["input_usd"]
    rates = (base, prices["output_usd"], prices.get("cache_read_usd", base), prices.get("cache_write_usd", base))
    return sum(Decimal(str(rate)) * n for rate, n in zip(rates, (inputs, outputs, *cached))) / 1000000


def estimate(card, model, size=None, *, trial=False):
    if trial:
        return cost(card, TRIAL_ESTIMATE, model)
    mult = lanes.UNIT_SIZE_MULTIPLIERS[size or "m"] if "budget" in card else 1
    return cost(card, tuple(round(n * mult) for n in ESTIMATE), model)


def budget_kind(card):
    return next((k for k in BUDGETS if k in card), None)


def budget_path(ws, card, *, create=False):
    if "budget" not in card:
        return safe_output(ws, LEDGER)
    path = shared_quota._path().with_name("api-budgets.json")
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("The private budget cannot use a symlink.")
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.exists() and os.name != "nt" and stat.S_IMODE(path.parent.stat().st_mode) != 0o700:
        raise ValueError("Keep the budget in a private directory with mode 0700.")
    shared_quota._exists(path)
    return path


def balance(ledger, pool, card, month):
    kind = budget_kind(card)
    name = card.get("budget", pool)
    period = "total" if kind.startswith("total_") else month
    limits = ledger.get("limits", {})
    if not isinstance(limits, dict):
        raise ValueError("Check the budget limits.")
    if "budget" in card and name not in limits:
        raise ValueError(f"Missing budget. Restore api-budgets.json or use budget --pool {pool} --set AMOUNT.")
    entry = limits.get(name, dict(kind=kind, amount=card[kind]))
    if not isinstance(entry, dict) or entry.get("kind") != kind or not amount_ok(entry.get("amount"), kind):
        raise ValueError("Check the budget unit, period and amount.")
    if not isinstance(ledger.get(period, {}), dict):
        raise ValueError("Check the spending ledger.")
    value = ledger.get(period, {}).get(name, "0")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError("Check the spending ledger.")
    return name, period, Decimal(value), Decimal(str(entry["amount"]))


def save_budget(path, card, ledger):
    write = shared_quota.write_file if "budget" in card else lanes._write_json_atomic
    write(path, ledger)


def register_budget(ws, card, old):
    path = budget_path(ws, card, create=True)
    kind, name = budget_kind(card), card["budget"]
    with state_lock(path):
        ledger = read(path)
        limits = ledger.setdefault("limits", {})
        current = limits.get(name)
        if current is not None:
            balance(ledger, name, card, datetime.now(timezone.utc).strftime("%Y-%m"))
            if not old or old.get("budget") != name or old.get(kind) == card[kind]:
                return
        limits[name] = dict(kind=kind, amount=card[kind])
        save_budget(path, card, ledger)


def set_budget(ws, pool, card, amount):
    kind = budget_kind(card)
    if kind is None:
        raise ValueError("This pool has no API budget.")
    try:
        amount = int(amount) if BUDGETS[kind] == "tokens" else float(amount)
    except ValueError:
        raise ValueError("Use a positive budget amount.") from None
    if not amount_ok(amount, kind):
        raise ValueError("Use a positive budget amount.")
    path = budget_path(ws, card, create=True)
    with state_lock(path):
        ledger = read(path)
        name = card.get("budget", pool)
        limit = dict(kind=kind, amount=amount)
        # Fill only a missing entry. Validate existing limits and spending before writing anything.
        limits = ledger.setdefault("limits", {})
        if isinstance(limits, dict):
            limits.setdefault(name, limit)
        balance(ledger, pool, card, datetime.now(timezone.utc).strftime("%Y-%m"))
        limits[name] = limit
        save_budget(path, card, ledger)


def budgets(ws, pool=None, *, month=None):
    month = month or datetime.now(timezone.utc).strftime("%Y-%m")
    rows = []
    seen = set()
    for key, card in sorted(load(ws).items()):
        kind = budget_kind(card)
        if kind is None or (pool is not None and key != pool):
            continue
        name, period, used, limit = balance(read(budget_path(ws, card)), key, card, month)
        identity = ("budget" in card, name)
        if identity in seen:
            continue
        seen.add(identity)
        number, unit = (int, "tokens") if card["limit"] == "tokens" else (float, "USD")
        rows.append(dict(pool=key, name=name, spent=number(used), limit=number(limit), unit=unit,
                         pct=float(used * 100 / limit), period=period))
    return rows


def budget_names(cards, row):
    """Pool and shown name of each connection that uses the budget of this row."""
    shared = cards[row["pool"]].get("budget")
    return {pool: name for pool, name in display_names(cards).items()
            if pool == row["pool"] or shared and cards[pool].get("budget") == shared}


def budget_projection(card, model, size, state, planned=0):
    if not state or "api_budget" not in state:
        return state
    used, limit = (Decimal(state["api_budget"][k]) for k in ("spent", "limit"))
    projected = used + planned + (estimate(card, model, size) if size is not None else 0)
    if not fits(card, projected, limit):
        reason = "API budget at the 95% stop line" if "budget" in card else "monthly budget too low"
        return dict(state, excluded=True, effective_state="budget", reasons=[reason])
    if not fits(card, projected, limit, worker=True):
        return dict(state, deprioritized=True, effective_state="deprioritized",
                    reasons=["API budget at the 90% move line"])
    return state


def fits(card, projected, limit, *, worker=False):
    return projected < limit * (MOVE if worker else STOP) if "budget" in card else projected <= limit


def charge(ws, pool, card, month, usage=None, *, model=None, size=None, trial=False):
    """Charge the estimate first. A crash or missing usage leaves it in place."""
    path = budget_path(ws, card)
    with state_lock(path):
        ledger = read(path)
        name, period, total, limit = balance(ledger, pool, card, month)
        reserved = estimate(card, model, size, trial=trial)
        if usage is None:
            if not fits(card, total + reserved, limit, worker=size is not None):
                raise ValueError("Budget too low for this estimate. Check spending or raise the budget.")
            remaining = limit * STOP - total if "budget" in card else limit - total
            total += reserved
        else:
            remaining = None
            total += cost(card, usage, model) - reserved
        if total < 0:
            raise ValueError("Check the spending ledger.")
        ledger.setdefault(period, {})[name] = format(total, "f")
        save_budget(path, card, ledger)
        return remaining


def prepare(ws, cards, candidates, states, authorized, candidate, now):
    """Keep the resolver's permission, quota and ranking checks for connected lanes."""
    if candidate:
        model, effort = lanes.parse_candidate_spec(candidate)
        known = {lanes.lane_key(c["model"], c["effort"], c["pool"]) for c in candidates}
        for key, lane in (authorized or {}).items():
            pool = key[2]
            if pool in cards and key not in known and key == lanes.lane_key(model, effort, pool):
                candidates.append(dict(model=lane["model"], effort=effort, pool=pool, source="connection",
                                       profiles={}, family=lanes._infer_model_family(model),
                                       index=None, latency_s=None))
    for pool, card in cards.items():
        if card["limit"] == "percent" or states.get(pool, {}).get("status") == "down":
            continue
        states[pool] = dict(scope=pool, status="up", effective_state="up", excluded=False, stale=False,
                            quota_unknown=False, deprioritized=False, reasons=[], headroom=None,
                            observations={}, supported_windows=[], observed_at=None, five_hour_usable_pct=None,
                            weekly_usable_pct=None, five_hour_pct=None, weekly_pct=None)
        if budget_kind(card):
            try:
                _, _, used, limit = balance(read(budget_path(ws, card)), pool, card, now.strftime("%Y-%m"))
            except (OSError, ValueError, OverflowError, RecursionError):
                reason = f"API budget unavailable. Check budget --pool {pool}. For a missing limit use --set AMOUNT."
                states[pool].update(excluded=True, effective_state="budget", reasons=[reason])
                continue
            states[pool]["api_budget"] = dict(spent=str(used), limit=str(limit))
            if "budget" in card:
                states[pool]["headroom"] = max(0.0, float(100 - used * 100 / limit))
                states[pool] = budget_projection(card, None, None, states[pool])
            elif used + min(estimate(card, model) for model in card["models"]) > limit:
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
        stopped = card["limit"] == "local" or not fits(card, 1 + estimate(card, card["models"][0]), 1)
    if not stopped:
        raise ValueError("Limit check failed. Stop and check quota settings.")


def client_options(card, model, home, key, effort="default", *, trial=False):
    """Only the private home and this turn's address and token reach the client."""
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home / "tmp")}
    (home / "tmp").mkdir(mode=0o700, exist_ok=True)
    if os.name == "nt":
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC") if k in os.environ})
        env.update(USERPROFILE=str(home), APPDATA=str(home), LOCALAPPDATA=str(home), TEMP=env["TMPDIR"], TMP=env["TMPDIR"])
    cmd = []
    url = card["base_url"]
    if card["runner"] == "claude":
        env.update(CLAUDE_CONFIG_DIR=str(home), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                   ANTHROPIC_BASE_URL=url, ANTHROPIC_AUTH_TOKEN=key or "local", ANTHROPIC_MODEL=model,
                   ANTHROPIC_SMALL_FAST_MODEL=model, CLAUDE_CODE_SUBAGENT_MODEL=model,
                   ANTHROPIC_DEFAULT_OPUS_MODEL=model, ANTHROPIC_DEFAULT_SONNET_MODEL=model,
                   ANTHROPIC_DEFAULT_HAIKU_MODEL=model, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    else:
        env["CODEX_HOME"] = str(home)
        settings = {"model_provider": "quebee", "model_providers.quebee.name": "Quebee",
                    "model_providers.quebee.base_url": url, "model_providers.quebee.wire_api": "responses",
                    "review_model": model, "shell_environment_policy.inherit": "none", "allow_login_shell": False,
                    "web_search": "disabled", "analytics.enabled": False, "check_for_update_on_startup": False,
                    "features.multi_agent": False, "features.goals": False}  # Other agents would spend this key too.
        if trial:
            (home / "rules.md").write_text(TRIAL_RULES, encoding="utf-8")
            settings.update({"model_instructions_file": str(home / "rules.md"), "skills.include_instructions": False,
                             "include_permissions_instructions": False, "include_environment_context": False})
        if key:
            env["QUEBEE_API_KEY"] = key
            settings["model_providers.quebee.env_key"] = "QUEBEE_API_KEY"
        if effort in ("none", "minimal", "low", "medium", "high", "xhigh"):
            settings["model_reasoning_effort"] = effort
        for name, value in settings.items():
            cmd.extend(["-c", f"{name}={json.dumps(value)}"])
    return cmd, env


def client(card, model, home, key, effort, *, trial=False):
    """The command of a worker. A trial leaves out the long texts, so that it costs little."""
    options, env = client_options(card, model, home, key, effort, trial=trial)
    if card["runner"] == "claude":
        tools = "Read,Edit,Write" if trial else "Read,Edit,Write,Glob,Grep"
        # Not --bare: it takes away Write, so that a model cannot create files. --restricted leaves out project settings.
        cmd = ["claude", "-p", "--restricted", "--strict-mcp-config", "--no-session-persistence",
               "--tools", tools, "--allowedTools", tools,
               "--model", model, "--output-format", "json"]
        if effort in ("low", "medium", "high", "xhigh", "max"):
            cmd.extend(["--effort", effort])
        if trial:
            cmd.extend(["--system-prompt", TRIAL_RULES])
    else:
        cmd = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--json", "-s", "workspace-write", "-m", model,
               *options, "-"]
    return cmd, env


def result(runner, output):
    if runner == "claude":
        data = json.loads(output)
        ok = data.get("type") == "result" and not data.get("is_error") and data.get("subtype") == "success"
        message = data.get("result")
    else:
        events = [json.loads(line) for line in output.splitlines() if line.strip()]
        data = next((e for e in reversed(events) if e.get("type") in ("turn.completed", "turn.failed")), {})
        ok = data.get("type") == "turn.completed"
        message = next((e["item"]["text"] for e in reversed(events) if e.get("type") == "item.completed"
                        and e["item"].get("type") == "agent_message"), "")
    tokens = runners.token_counts(runner, data.get("usage"))
    return ok, message if isinstance(message, str) else "", tokens if tokens and sum(tokens) else None


def reserve(ws, pool, card, month, cmd, **options):
    if budget_kind(card):
        remaining = charge(ws, pool, card, month, **options)
        if "budget" in card and card["limit"] == "money" and card["runner"] == "claude":
            cmd.extend(["--max-budget-usd", format(remaining.normalize(), "f")])


def settle(ws, pool, card, month, local, tokens, **options):
    refused = local.get("refused")
    if not tokens and refused and refused[0] < 500 and not local["answered"]():
        tokens = (0, 0)  # The provider did no work.
    if tokens and local.get("unanswered") and local["unanswered"]():
        tokens = (tokens[0] + local["unanswered"](), *tokens[1:])
    if budget_kind(card) and tokens:
        charge(ws, pool, card, month, tokens, **options)
    return refused


def launch(ws, pool, card, model, prompt, effort=None, unit=None, size=None, *, known_key=None):
    now = datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")
    key = known_key if known_key is not None else key_for(ws, pool, card)
    check_limit(ws, pool, card, now)
    with TemporaryDirectory(dir=ws / ".orchestration") as tmp, api_bridge.worker(card, key) as (local, token):
        home = Path(tmp) / "home"
        home.mkdir()
        cmd, env = client(local, model, home, token, effort, trial=unit is None)
        clean = {"PATH": env["PATH"], "HOME": str(home)}
        cwd = ws
        if unit is None:
            cwd = Path(tmp) / "project"
            cwd.mkdir()
            if subprocess.run(["git", "init", "-q"], env=clean, cwd=cwd, capture_output=True).returncode:
                raise ValueError("Git setup failed. Check git init.")
        options = dict(model=model, size=size, trial=unit is None)
        reserve(ws, pool, card, month, cmd, **options)
        try:
            if os.name == "nt":  # npm installs a .cmd file, which Windows does not find by its bare name.
                cmd[0] = shutil.which(cmd[0]) or cmd[0]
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
        refused = settle(ws, pool, card, month, local, tokens, **options)
        if proc.returncode or not ok:
            if refused:
                raise Refused(*refused)
            raise ValueError("Server response failed. Check the URL, key, API format and model.")
        if unit is not None:
            print(message)
            return
        target = cwd / "qb.txt"
        if target.is_symlink() or not target.is_file():
            raise ValueError("File missing. Check that the model can use file tools.")
        check = [sys.executable, "-I", "-B", "-c",
                 "import sys; sys.exit(open('qb.txt','rb').read(16) not in (b'OK', b'OK\\n', b'OK\\r\\n'))"]
        if subprocess.run(check, cwd=cwd, env=clean, capture_output=True).returncode:
            raise ValueError("Content check failed. Choose a model that follows the file request.")


def trial(ws, pool, card, model, yes, *, trial_key=None):
    if model not in card["models"]:
        raise ValueError("Add the exact model ID to the card first.")
    if budget_kind(card):
        label = "USD" if card["limit"] == "money" else "tokens"
        if trial_key is None:
            print(f"Trial estimate: {estimate(card, model, trial=True):f} {label}. Set a limit at the provider.", flush=True)
        if not yes:
            raise ValueError("Review the estimate and repeat with --yes.")
    record = dict(date=datetime.now(timezone.utc).date().isoformat(), digest=digest(card), passed=False)
    if trial_key is not None:
        launch(ws, pool, card, model, TRIAL_PROMPT, known_key=trial_key)
        card["trials"][model] = dict(record, passed=True)
        return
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
        lanes.require_reserved_start(ws, uid, snap)
        pool, model = snap["pool"], snap["model"]
        card = load(ws).get(pool)
        if not card or digest(card) != snap.get("connection") or not approved(card, model):
            raise ValueError("Card or trial changed. Repeat the trial and reserve a new unit.")
        key = key_for(ws, pool, card)  # Before the unit counts as started.
        state[lanes.PENDING_KEY][uid]["started_at"] = lanes.format_iso_precise(datetime.now(timezone.utc))
        lanes._write_json_atomic(path, state)
    launch(ws, pool, card, model, prompt, snap["effort"], uid, snap["unit_size"], known_key=key)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See --help. Supply a variable name only.\n")


def model_prices(values):
    prices = {}
    for value in values:
        model, sep, rates = value.partition("=")
        parts = rates.split(",")
        if not sep or model in prices or not 2 <= len(parts) <= len(PRICES):
            raise ValueError("Use one price per model in the form MODEL=INPUT,OUTPUT[,CACHE_READ[,CACHE_WRITE]].")
        try:
            prices[model] = {k: float(v) for k, v in zip(PRICES, parts) if v}
        except ValueError:
            raise ValueError("Use numbers for model prices.") from None
    return prices


def use_listed_prices(ws, card, *, partial=False):
    from spend import load_prices

    base = card["base_url"]
    if not valid_url(base):
        return
    host = urlsplit(base).hostname
    prices = load_prices(workspaces=[ws])
    providers, _ = registry(ws)
    rates, sources, hints = {}, {}, []
    for model in card["models"]:
        row = prices.get(model.lower(), {})
        if "input" not in row or not row.get("url"):
            continue
        source = row["url"]
        matched = host == urlsplit(source).hostname or (host == "api.z.ai" and urlsplit(source).hostname == "docs.z.ai")
        for pid, provider in providers.items():
            runtime = provider.get("runtime", {})
            endpoint = runtime.get("entrypoint", "") if runtime.get("mode") == "api" else ""
            if official_url(source, provider) and (
                official_url(base, provider) or host in (API_HOSTS.get(pid), urlsplit(endpoint).hostname)
            ):
                matched = True
                break
        if not matched:
            hints.append(f"{model}: maker price {price_text(row)} {PRICE_UNIT}.")
            continue
        rates[model] = {field: row[key] for field, key in zip(PRICES, RATE_FIELDS) if key in row}
        sources[model] = source
    if hints and not partial:
        raise ValueError("Give the endpoint's prices. " + " ".join(hints))
    if sources:
        card.update(model_prices=rates, listed_prices=sources)


def print_budgets(rows, output_format, cards):
    if output_format == "json":
        print(json.dumps(rows))
        return
    for row in rows:
        used = f"{row['spent']:.2f}" if row["unit"] == "USD" else str(row["spent"])
        limit = str(row["limit"]).removesuffix(".0")
        pct = f"{row['pct']:.2f}".rstrip("0").rstrip(".")
        label = ", ".join(f"{name} ({pool})" for pool, name in budget_names(cards, row).items())
        if row["name"] != row["pool"]:
            label += f" · {row['name']}"
        print(f"{label} · {used} / {limit} {row['unit']} · {pct}% · {row['period']}")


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
    add.add_argument("--limit", choices=("percent", "money", "tokens", "local"), required=True)
    add.add_argument("--data-class", choices=("publishable", "restricted"), default="publishable")
    add.add_argument("--budget")
    for name in (*BUDGETS, *PRICES):
        add.add_argument("--" + name.replace("_", "-"), type=int if name.endswith("_tokens") else float)
    add.add_argument("--model-price", action="append", default=[],
                     metavar="MODEL=INPUT,OUTPUT[,CACHE_READ[,CACHE_WRITE]]")
    for name in ("list", "show", "remove"):
        commands.add_parser(name)
    for name in ("checks", "workers"):
        group = commands.add_parser(name, help="List allowed settings or allow one by name.")
        group.add_argument("action", nargs="?", choices=("allow",))
        group.add_argument("name", nargs="?")
    naming = commands.add_parser("rename", help="Change the shown name only. An empty name restores the automatic one.")
    naming.add_argument("--name", required=True)
    budget = commands.add_parser("budget", allow_abbrev=False)
    budget.add_argument("--pool")
    budget.add_argument("--set", metavar="AMOUNT")
    budget.add_argument("--format", choices=("text", "json"), default="text")
    test = commands.add_parser("trial")
    test.add_argument("--model", required=True)
    test.add_argument("--yes", action="store_true")
    worker = commands.add_parser("run")
    worker.add_argument("--unit", required=True)
    worker.add_argument("--prompt", help="Read from standard input if omitted.")
    for name, command in commands.choices.items():
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        if name not in ("list", "run", "budget", "checks", "workers"):
            command.add_argument("--pool", required=True)
    args = parser.parse_args(argv)
    try:
        ws = workspace_path(args.workspace)
        if args.command in ("checks", "workers"):
            settings(ws, args.command, args.action, args.name)
            return 0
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
        if args.command == "budget":
            pool = pool_id(args.pool) if args.pool is not None else None
            if args.set is not None:
                if pool is None:
                    raise ValueError("Use --pool with --set.")
                set_budget(ws, pool, load(ws)[pool], args.set)
            print_budgets(budgets(ws, pool), args.format, load(ws))
            return 0
        pool = pool_id(args.pool)
        if args.command in ("add", "remove", "rename"):
            with state_lock(path):
                cards = add_names(load(ws))
                if args.command == "remove":
                    remove_key(ws, pool, cards[pool])
                    del cards[pool]
                elif args.command == "rename":
                    rename(cards, pool, args.name.strip())
                else:
                    old = cards.get(pool, {})
                    if panel_card(old):
                        raise ValueError("Remove the API account in the panel before replacing it.")
                    card = dict(runner=args.runner, base_url=args.base_url.rstrip("/"), models=args.model,
                                key_env=None if args.key_env == "none" else args.key_env, data_class=args.data_class,
                                limit=args.limit, trials={})
                    card.update({k: vars(args)[k] for k in (*BUDGETS, *PRICES) if vars(args)[k] is not None})
                    if args.model_price:
                        card["model_prices"] = model_prices(args.model_price)
                    elif args.limit == "money" and not card.keys() & set(PRICES):
                        use_listed_prices(ws, card)
                    if args.budget is not None:
                        card["budget"] = budget_name(args.budget)
                    elif budget_kind(card) and (budget_kind(old) != "monthly_usd" or "budget" in old
                                                or budget_kind(card) != "monthly_usd"):
                        card["budget"] = old.get("budget", pool)
                    validate(card)
                    if card["key_env"] and os.getenv(card["key_env"]) == pool:
                        raise ValueError("Remove the key from the pool name.")
                    if "budget" in card:
                        register_budget(ws, card, old)
                    if old and digest(old) == digest(card):
                        card["trials"] = old["trials"]
                    if "name" in old:
                        card["name"] = old["name"]
                    if old and ai_name(old) == ai_name(card):
                        card["auto_name"] = old["auto_name"]
                    cards[pool] = card
                    add_names(cards)
                lanes._write_json_atomic(path, cards)
            if args.command == "rename":
                print(f"{pool} is now shown as {display_names(cards)[pool]}.")
            elif args.command == "add" and card.get("listed_prices"):
                print(f"{pool} uses the listed price for {', '.join(card['listed_prices'])}.")
        else:
            cards = load(ws)
            card = cards[pool]
            if args.command == "trial":
                trial(ws, pool, card, args.model, args.yes)
            else:
                kind = budget_kind(card)
                if kind:
                    month = datetime.now(timezone.utc).strftime("%Y-%m")
                    _, period, used, limit = balance(read(budget_path(ws, card)), pool, card, month)
                    card[kind] = int(limit) if card["limit"] == "tokens" else float(limit)
                print(json.dumps({"pool": pool, "display_name": display_names(cards)[pool],
                                  **{k: v for k, v in card.items() if k not in NAMES}}, indent=2))
                if kind == "monthly_usd":
                    print(f"Estimated USD this month: {used:f}")
                elif kind:
                    label = "USD" if card["limit"] == "money" else "tokens"
                    print(f"Estimated {label} spent ({period}) {used:f}")
                if card["limit"] == "money":
                    for field in PRICES[2:]:
                        models = [m for m in card["models"] if field not in prices_for(card, m)]
                        if models:
                            label = field.replace("_usd", "").replace("_", " ").capitalize()
                            print(f"{label} uses the full input price for {', '.join(models)}.")
    except (OSError, KeyError, TypeError, RecursionError, OverflowError, AttributeError):
        print("Connection failed. Check the pool, local files and client installation.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"Connection failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
