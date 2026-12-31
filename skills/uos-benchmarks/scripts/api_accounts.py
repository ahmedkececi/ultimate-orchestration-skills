"""Computer panel actions for API accounts. Only a paid trial can publish a card."""

from decimal import Decimal
from http.client import HTTPException
import json
import os
import re
import secrets
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api_bridge
import connect_ai as ai
import secret_store
from state_lock import state_lock


PROVIDERS = {
    "DeepSeek": ("claude", "https://api.deepseek.com/anthropic", "/models"),
    "Kimi": ("claude", "https://api.moonshot.ai/anthropic", "/v1/models"),
    "GLM": ("claude", "https://api.z.ai/api/anthropic", None),
    "MiniMax": ("claude", "https://api.minimax.io/anthropic", "/v1/models"),
    "Qwen": ("claude", "https://dashscope-intl.aliyuncs.com/apps/anthropic", "/compatible-mode/v1/models"),
    "OpenRouter": ("claude", "https://openrouter.ai/api", "/api/v1/models"),
    "Mistral": ("codex", "https://api.mistral.ai/v1", "/v1/models"),
    "xAI": ("codex", "https://api.x.ai/v1", "/v1/models"),
}


def snapshot(ws):
    rows = []
    cards = ai.load(ws)
    names = ai.display_names(cards)
    for pool, card in cards.items():
        if not ai.panel_card(card):
            continue
        row = dict(pool=pool, name=names[pool], address=card["base_url"], models=card["models"])
        try:
            row["store"] = ai.binding(ws, pool, card)["store"]
            budget, = ai.budgets(ws, pool)
            row.update(spent=budget["spent"], limit=budget["limit"], unit=budget["unit"])
        except (ValueError, KeyError, OSError):
            pass
        rows.append(row)
    return dict(store=secret_store.backend(), providers={k: v[1] for k, v in PROVIDERS.items()}, accounts=rows)


def check_key(key, public):
    if not re.fullmatch(r"[!-~]{5,1024}", key) or key in str(public) or key in json.dumps(public):
        raise ValueError


def model_list(base, path, key):
    if not path:
        return []
    client = api_bridge.connection(base, 10)
    try:
        client.request("GET", path, headers={"Authorization": "Bearer " + key})
        with client.getresponse() as response:
            if response.status != 200:
                return []
            data = json.loads(response.read(4 * 1024 * 1024))
        models = [item["id"] for item in data["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)]
        return sorted({m for m in models if ai.lanes.LANE_ID.fullmatch(m) and not ai.SECRET.search(m) and key not in m})
    except (OSError, HTTPException, ValueError, KeyError, TypeError, RecursionError):
        return []
    finally:
        client.close()


def start(ws, fields, drafts):
    key, provider = fields["key"], fields["provider"]
    if provider == "custom":
        runner, base = fields["runner"], fields["address"].rstrip("/")
    else:
        runner, base, path = PROVIDERS[provider]
    suffix = secrets.token_hex(8)
    pool = ai.pool_id("api-" + suffix)
    card = dict(base_url=base, runner=runner, key_env="UOS_PANEL_" + suffix, data_class="publishable",
                models=["pending"], limit="tokens", total_tokens=1, budget=pool, trials={})
    check_key(key, card)
    ai.validate(card)
    if provider == "custom":
        path = urlsplit(base).path + ("/v1/models" if runner == "claude" else "/models")
    secret_store.folder(ws)
    models = model_list(base, path, key)
    token = secrets.token_urlsafe(32)
    drafts[token] = dict(workspace=ws, card=card, key=key, expires=time.monotonic() + 600)
    return dict(draft=token, models=models)


def review(ws, draft, fields):
    card = dict(draft["card"], models=fields["models"])
    check_key(draft["key"], card)
    ai.validate(card)
    if fields["unit"] == "tokens":
        card["total_tokens"] = fields["limit"]
    elif fields["unit"] == "USD":
        del card["total_tokens"]
        card.update(limit="money", total_usd=fields["limit"])
        ai.use_listed_prices(ws, card, partial=True)
        prices = card.setdefault("model_prices", {})
        for model, rates in fields.get("prices", {}).items():
            prices.setdefault(model, rates)
        missing = [model for model in card["models"] if model not in prices]
        if missing:
            return dict(missing=missing)
    else:
        raise ValueError
    ai.validate(card)
    check_key(draft["key"], card)
    estimate = sum(ai.estimate(card, model) for model in card["models"])
    if not ai.fits(card, estimate, Decimal(str(fields["limit"]))):
        return dict(low=True, estimate=format(estimate, "f"))
    quote = secrets.token_urlsafe(24)
    draft["review"] = quote, card
    return dict(quote=quote, estimate=format(estimate, "f"))


def publish(ws, card, key, store):
    pool = card["budget"]
    if store != secret_store.backend():
        raise ValueError
    path = ai.safe_output(ws, ai.CARDS)
    path.parent.mkdir(exist_ok=True)
    ai.register_budget(ws, card, {})
    ai.save_key(ws, pool, card, key, store)  # Before anything costs money.
    try:
        for model in card["models"]:
            ai.trial(ws, pool, card, model, True, trial_key=key)
        with state_lock(path):
            cards = ai.add_names(ai.load(ws))
            if pool in cards:
                raise ValueError
            cards[pool] = card
            ai.add_names(cards)
            ai.validate(card)
            ai.lanes._write_json_atomic(path, cards)
    except BaseException:
        ai.remove_key(ws, pool, card)
        raise
    return dict(pool=pool)


def change(ws, fields):
    pool = ai.pool_id(fields["pool"])
    path = ai.safe_output(ws, ai.CARDS)
    with state_lock(path):
        cards = ai.load(ws)
        card = cards[pool]
        if not ai.panel_card(card):
            raise ValueError
        if fields["action"] == "remove":
            ai.remove_key(ws, pool, card)
            del cards[pool]
            ai.lanes._write_json_atomic(path, cards)
        else:
            entry = ai.binding(ws, pool, card)
            if fields["store"] != entry["store"]:
                raise ValueError
            check_key(fields["key"], card)
            secret_store.save(entry["name"], fields["key"], store=entry["store"])
    return {}


def action(ws, fields, drafts):
    kind = fields["action"]
    if kind == "models":
        return start(ws, fields, drafts)
    if kind in ("replace", "remove"):
        return change(ws, fields)
    token = fields["draft"]
    draft = drafts[token]
    if draft["workspace"] != ws or time.monotonic() >= draft["expires"]:
        raise ValueError
    if kind == "review":
        return review(ws, draft, fields)
    if kind == "cancel":
        del drafts[token]
        return {}
    if kind == "try":
        quote, card = draft["review"]
        if fields["quote"] == quote:
            return publish(ws, card, drafts.pop(token)["key"], fields["store"])
    raise ValueError
