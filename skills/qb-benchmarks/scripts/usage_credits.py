"""Which models a Claude plan includes, and whether Quebee may spend usage credits. Off by default.

Claude Code spends them without a question in print mode, which Quebee uses. No option of Claude Code stops that.
"""
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_folder import config_dir

FAMILY = re.compile(r"(?:^|[^a-z0-9])(fable|mythos|opus|sonnet|haiku)(?=$|[^a-z0-9])")
WINDOW = "weekly_"  # A model's own weekly quota, for example weekly_fable.
COMMON = ("opus", "sonnet", "haiku")  # In every paid plan. Any other model, also a new one, needs proof.
EVERY = timedelta(minutes=15)  # How often a plan with such a quota is read in full.
FRESH = timedelta(hours=2)  # An older answer no longer proves that the plan includes a model.
STREAM = "seven_day_overage_included"  # The same quota in Claude Code's stream.


def family(model):
    text = str(model).lower()
    found = FAMILY.search(text) or re.search(r"claude[ -]([a-z]+)[ -]\d", text)
    return found and found[1]


def model_windows(limits):
    """Claude lists a model's own quota as "weekly_scoped" and names the model there, usually as "Fable"."""
    found = {}
    for row in limits if isinstance(limits, list) else ():
        model = row.get("scope") if isinstance(row, dict) and row.get("kind") == "weekly_scoped" else None
        model = model.get("model") if isinstance(model, dict) else None
        names = [model.get("id"), model.get("display_name")] if isinstance(model, dict) else [model]
        for name in names:
            word = isinstance(name, str) and re.match(r"[a-z]+", name.strip().lower())
            if word:
                pct = row.get("percent_precise")
                found[WINDOW + (family(name) or word[0])] = {"utilization": row.get("percent") if pct is None else pct,
                                                             "resets_at": row.get("resets_at")}
    return found


def path():
    return config_dir() / "credits.json"


def allowed():
    with suppress(OSError, ValueError, AttributeError):
        return json.loads(path().read_text(encoding="utf-8")).get("spend") is True
    return False


def allow(on):
    from catalogs import write_atomic

    path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_atomic(path(), json.dumps({"spend": on}) + "\n")


def answer(usage, windows, at):
    """What a complete answer of Claude's usage page says about single models. Without its list nothing is known.

    A listed model belongs to the plan, also at 0%. Plan names decide nothing: seats, promotions and rules change.
    """
    if not isinstance(usage.get("limits"), list):
        return {}
    extra = usage.get("extra_usage")
    models = {name[len(WINDOW):]: {"pct": row["pct"], "resets_at": row["resets_at"], "at": at}
              for name, row in windows.items() if name.startswith(WINDOW)}
    return {"models": models, "models_at": at, "credits_on": isinstance(extra, dict) and extra.get("is_enabled") is True}


KEPT = ("models", "models_at", "credits_on")


def heard(known, windows, at):
    """Keep the last complete answer beside a newer partial reading. Only the percentages can be newer, never the proof."""
    kept = {key: known[key] for key in KEPT if key in known}
    row = (windows or {}).get(STREAM)
    gated = [name for name in kept.get("models") or () if name not in COMMON]
    if row and len(gated) == 1:
        kept["models"] = {**kept["models"], gated[0]: {"pct": row["pct"], "resets_at": row["resets_at"], "at": at}}
    return kept


def ask(known, now=None):
    """Is a complete answer due? Partial readings do not say whether the plan still includes a model."""
    age = _age(known, now)
    return age is None or age > (EVERY if known.get("models") else 4 * EVERY)


def _age(entry, now=None):
    from resolve_lanes import _quota_time

    at = _quota_time(entry.get("models_at"))
    now = now or datetime.now(timezone.utc)
    return now - at if at and at <= now + timedelta(minutes=5) else None


def model_entry(entry, name):
    """A model's own quota in the form of an account's entry in provider-state.json."""
    row = (entry.get("models") or {}).get(name)
    if not row:
        return {}
    at, account = row["at"], entry.get("observed_at")
    from resolve_lanes import _quota_time

    own, newer = _quota_time(at), _quota_time(account)
    if own and newer and own < newer <= own + EVERY:  # Only this model fills the quota, so it ages with the account's reading.
        at = account
    return {"supported_windows": ["weekly"], "weekly_pct": row["pct"], "weekly_resets_at": row["resets_at"], "resets_at": row["resets_at"],
            "observed_at": at, "source_time": at, "origin": entry.get("origin", "oauth_api")}


def cover(entry, model, now=None):
    """Who pays for this model on this account? "plan", "credits" or "unknown", None for models of every plan."""
    name = family(model)
    if name is None or name in COMMON:
        return None
    age = _age(entry, now)
    if age is None:
        return "unknown"
    if name not in (entry.get("models") or {}):
        return "credits"
    return "plan" if age <= FRESH else "unknown"


def blocked(entry, model, now=None):
    """Why Quebee must not use this model here: "credits" or "unknown". Nothing is blocked once the user allows credits."""
    found = cover(entry, model, now)
    return found if found in ("credits", "unknown") and not allowed() else None


def charges(entry):
    """Would Claude go on with credits after the quota ends, although the user has not allowed that to Quebee?"""
    return entry.get("credits_on") is True and not allowed()
