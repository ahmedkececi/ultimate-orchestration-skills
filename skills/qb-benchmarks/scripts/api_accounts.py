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
    "EVREN": ("claude", "https://evren-llmapi.ssyz.org.tr", "/v1/models"),
}
UNPRICED = ("custom", "EVREN")  # Quebee cannot know what these cost, so it asks for a token limit only.


class Problem(ValueError):
    """What went wrong, in both languages. It never holds words of the provider or the client."""

    def __init__(self, en, tr):
        super().__init__(en)
        self.texts = en, tr


EXPIRED = ("Too much time has passed. Start again.", "Çok zaman geçti. Baştan başla.")
ADDRESS = ("Check the server address, for example https://api.example.com.",
           "Sunucu adresini kontrol et, örneğin https://api.example.com.")
KEY = ("Check the API key. It has no spaces and is not part of the address or a model name.",
       "API anahtarını kontrol et. İçinde boşluk olmaz, adresin veya model adının parçası da olamaz.")
MODELS = ("Check the model names. They have no spaces, for example deepseek-v4.1-flash.",
          "Model adlarını kontrol et. İçlerinde boşluk olmaz, örneğin deepseek-v4.1-flash.")
NAME = ("Choose another name for the account. It is already used or has characters that Quebee cannot show.",
        "Hesap için başka bir ad seç. Bu ad kullanılıyor veya Quebee'nin gösteremediği karakterler içeriyor.")
TRIAL = {  # By the start of the reason in connect_ai.py.
    "File missing": ("The model answered but did not use the file tools. Choose another model.",
                     "Model cevap verdi ama dosya araçlarını kullanmadı. Başka bir model seç."),
    "Content check": ("The model answered but did not follow the request. Choose another model.",
                      "Model cevap verdi ama isteğe uymadı. Başka bir model seç."),
    "Client launch": ("Claude Code or Codex did not start, or the answer took more than 90 seconds.",
                      "Claude Code veya Codex açılmadı ya da cevap 90 saniyeden uzun sürdü."),
}


def explain(error):
    """The reason of a failed trial, if Quebee knows it."""
    if isinstance(error, ai.Refused):
        status, name = error.status, error.name
        if "terms" in name:
            return Problem("The provider wants you to accept its terms of use first. Do this on its site and try again.",
                           "Sağlayıcı önce kullanım şartlarını kabul etmeni istiyor. Bunu kendi sitesinde yap ve yeniden dene.")
        en, tr = {401: ("The provider did not accept the key.", "Sağlayıcı anahtarı kabul etmedi."),
                  402: ("The account has no credit left.", "Hesapta kredi kalmamış."),
                  403: ("The provider does not allow this key or model.", "Sağlayıcı bu anahtara veya modele izin vermiyor."),
                  404: ("The address or the model name is unknown to the provider.",
                        "Sağlayıcı bu adresi veya model adını tanımıyor."),
                  429: ("The provider allows no more requests now. Try again later.",
                        "Sağlayıcı şu an daha fazla isteğe izin vermiyor. Sonra yeniden dene.")}.get(status) or (
            ("The provider's server does not answer now. Try again later.",
             "Sağlayıcının sunucusu şu an cevap vermiyor. Sonra yeniden dene.") if status >= 500 else
            ("The provider refused the request. Try the other app under Another address.",
             "Sağlayıcı isteği reddetti. Başka adres altındaki diğer uygulamayı dene."))
        shown = f" ({status}{name and ' ' + name})"
        return Problem(en + shown, tr + shown)
    return next((Problem(*texts) for start, texts in TRIAL.items() if str(error).startswith(start)), None)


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
        raise Problem(*KEY)


def model_list(base, path, key):
    """The model names, and the status of an answer without them. 0 means that no server answered."""
    if not path:
        return [], None
    client, status = api_bridge.connection(base, 10), 0
    try:
        client.request("GET", path, headers={"Authorization": "Bearer " + key})
        with client.getresponse() as response:
            status = response.status
            if status != 200:
                return [], status
            data = json.loads(response.read(4 * 1024 * 1024))
        models = [item["id"] for item in data["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)]
        return sorted({m for m in models if ai.lanes.LANE_ID.fullmatch(m) and not ai.SECRET.search(m) and key not in m}), None
    except (OSError, HTTPException, ValueError, KeyError, TypeError, RecursionError):
        return [], status
    finally:
        client.close()


def tidy(address, runner):
    """People copy the address in many forms. The apps add the end of the path themselves."""
    address = address.strip().rstrip("/")
    if "://" not in address:
        address = ("http://" if ai.is_local(urlsplit("//" + address).hostname or "") else "https://") + address
    address = re.sub(r"/(?:chat/completions|responses|messages|models)$", "", address)
    return re.sub(r"/v1$", "", address) if runner == "claude" else address


def start(ws, fields, drafts):
    key, provider = fields["key"], fields["provider"]
    custom = provider == "custom"
    if custom:
        runner, path = fields["runner"], None
        base = tidy(fields["address"], runner)
    else:
        runner, base, path = PROVIDERS[provider]
    suffix = secrets.token_hex(8)
    pool = ai.pool_id("api-" + suffix)
    card = dict(base_url=base, runner=runner, key_env="QUEBEE_PANEL_" + suffix, data_class="publishable",
                models=["pending"], limit="tokens", total_tokens=1, budget=pool, trials={})
    check_key(key, card)
    try:
        ai.validate(card)
    except ValueError:
        raise Problem(*ADDRESS) from None
    if custom:
        path = urlsplit(base).path + ("/v1/models" if runner == "claude" else "/models")
    secret_store.folder(ws)
    models, status = model_list(base, path, key)
    if custom and runner == "codex" and status == 404 and not urlsplit(base).path:  # Codex needs the /v1 in the address.
        models, status = model_list(base, "/v1/models", key)
        if status != 404:
            card["base_url"] = base + "/v1"
    token = secrets.token_urlsafe(32)
    drafts[token] = dict(workspace=ws, card=card, key=key, listed=models, expires=time.monotonic() + 600)
    return dict(draft=token, models=models, status=status, unit="tokens" if provider in UNPRICED else "USD")


def nickname(ws, card, name):
    """The user's own name for the account. Without one, Quebee shows names such as DeepSeek-1."""
    pool = card["budget"]
    if name:
        try:
            ai.rename({**ai.load(ws), pool: card}, pool, name)
        except ValueError:
            raise Problem(*NAME) from None


def plain(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def review(ws, draft, fields):
    draft["expires"] = time.monotonic() + 600
    listed = {plain(name): name for name in draft["listed"]}  # People type "DeepSeek V4.1 Flash" for deepseek-v4.1-flash.
    models = [name if name in draft["listed"] else listed.get(plain(name), name) for name in fields["models"]]
    card = dict(draft["card"], models=list(dict.fromkeys(models)))
    check_key(draft["key"], card)
    try:
        ai.validate(card)
    except ValueError:
        raise Problem(*MODELS) from None
    nickname(ws, card, fields.get("name", "").strip())  # Before anything costs money.
    check_key(draft["key"], card)
    if fields["unit"] == "tokens":
        card["total_tokens"] = ai.NO_LIMIT if fields["limit"] is None else fields["limit"]
    elif fields["unit"] == "USD":
        del card["total_tokens"]
        card.update(limit="money", total_usd=fields["limit"])
        ai.use_listed_prices(ws, card, partial=True)
        missing = [model for model in card["models"] if model not in card.get("model_prices", {})]
        if missing:
            return dict(missing=missing)
    else:
        raise ValueError
    ai.validate(card)
    check_key(draft["key"], card)
    estimate = sum(ai.estimate(card, model, trial=True) for model in card["models"])
    least = max(estimate, *(ai.estimate(card, model) for model in card["models"]))  # A job must fit after the trials.
    if not ai.fits(card, least, Decimal(str(card.get("total_tokens") or card.get("total_usd")))):
        return dict(low=True, estimate=format(least, "f"))
    quote = secrets.token_urlsafe(24)
    draft["review"] = quote, card
    return dict(quote=quote, estimate=format(estimate, "f"), models=card["models"], name=card.get("name", ""),
                unlisted=[name for name in card["models"] if listed and name not in draft["listed"]])


def publish(ws, card, key, store):
    pool = card["budget"]
    if store != secret_store.backend():
        raise ValueError
    path = ai.safe_output(ws, ai.CARDS)
    path.parent.mkdir(exist_ok=True)
    ai.register_budget(ws, card, {})
    ai.save_key(ws, pool, card, key, store)  # Before anything costs money.
    failed = {}
    try:
        for model in card["models"]:
            try:
                ai.trial(ws, pool, card, model, True, trial_key=key)
            except ValueError as error:
                reason = explain(error)
                if not reason or getattr(error, "status", None) in (401, 402):  # Not about this model alone.
                    raise
                failed[model] = reason
        if len(failed) == len(card["models"]):
            raise Problem(*(" ".join(f"{model}: {reason.texts[i]}" for model, reason in failed.items()) for i in (0, 1)))
        if failed:  # Keep the models that work. The key and the trials belong to the exact card.
            card["models"] = [model for model in card["models"] if model not in failed]
            if "model_prices" in card:
                card["model_prices"] = {model: row for model, row in card["model_prices"].items() if model not in failed}
            if "listed_prices" in card:
                card["listed_prices"] = {model: row for model, row in card["listed_prices"].items() if model not in failed}
            ai.remove_key(ws, pool, card)
            ai.save_key(ws, pool, card, key, store)
            for record in card["trials"].values():
                record["digest"] = ai.digest(card)
        with state_lock(path):
            cards = ai.add_names(ai.load(ws))
            if pool in cards:
                raise ValueError
            cards[pool] = card
            ai.add_names(cards)
            ai.validate(card)
            ai.lanes._write_json_atomic(path, cards)
    except BaseException as error:
        ai.remove_key(ws, pool, card)
        raise explain(error) or error
    return dict(pool=pool, models=card["models"], failed=[dict(model=model, en=reason.texts[0], tr=reason.texts[1])
                                                          for model, reason in failed.items()])


def change(ws, fields):
    pool = ai.pool_id(fields["pool"])
    path = ai.safe_output(ws, ai.CARDS)
    with state_lock(path):
        cards = ai.load(ws)
        card = cards[pool]
        if not ai.panel_card(card):
            raise ValueError
        if fields["action"] == "limit":
            if type(fields["amount"]) not in (int, float):
                raise ValueError
            ai.set_budget(ws, pool, card, fields["amount"])
        elif fields["action"] == "remove":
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
    if kind in ("replace", "remove", "limit"):
        return change(ws, fields)
    token = fields["draft"]
    draft = drafts.get(token)
    if not draft or draft["workspace"] != ws or time.monotonic() >= draft["expires"]:
        raise Problem(*EXPIRED)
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
