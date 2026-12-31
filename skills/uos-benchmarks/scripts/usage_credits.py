"""Models that a Claude plan bills to usage credits, and whether UOS may use them. Off by default."""
from contextlib import suppress
import json
import os
from pathlib import Path
import re

FAMILY = re.compile(r"(?:^|[^a-z0-9])(fable|mythos|opus|sonnet|haiku)(?=$|[^a-z0-9])")
WINDOW = "weekly_"  # A model's own weekly quota, for example weekly_fable.
PLANS = ("pro", "team")  # They include Fable only where Claude names a separate quota for it.


def family(model):
    found = FAMILY.search(str(model).lower())
    return found and found[1]


def model_windows(limits):
    """Claude lists a model's own quota as "weekly_scoped". The scope names the model in one of its fields."""
    def names(value):
        if isinstance(value, dict):
            return [name for part in value.values() for name in names(part)]
        return [value] if isinstance(value, str) else []

    found = {}
    for row in limits if isinstance(limits, list) else ():
        if isinstance(row, dict) and row.get("kind") == "weekly_scoped":
            for name in {family(name) for name in names(row.get("scope"))} - {None}:
                pct = row.get("percent_precise")
                found[WINDOW + name] = {"utilization": row.get("percent") if pct is None else pct, "resets_at": row.get("resets_at")}
    return found


def path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser() / "uos/credits.json"


def allowed():
    with suppress(OSError, ValueError, AttributeError):
        return json.loads(path().read_text(encoding="utf-8")).get("spend") is True
    return False


def allow(on):
    from catalogs import write_atomic

    path().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_atomic(path(), json.dumps({"spend": on}) + "\n")


def own_quotas(windows):
    """The separate weekly quotas of single models in a Claude reading, by family."""
    found = {}
    for name, row in windows.items():
        if name.startswith((WINDOW, "seven_day_")) and family(name.replace("_", " ")):
            found[family(name.replace("_", " "))] = {"pct": row["pct"], "resets_at": row["resets_at"]}
    return found


def model_entry(entry, name):
    """A model's own quota in the form of an account's entry in provider-state.json."""
    row = (entry.get("models") or {}).get(name)
    if not row:
        return {}
    about = {key: value for key, value in entry.items()
             if key in ("observed_at", "source_time", "source_stale", "origin") or key.startswith("weekly_")}
    return dict(about, supported_windows=["weekly"], weekly_pct=row["pct"], weekly_resets_at=row["resets_at"],
                resets_at=row["resets_at"])


def needed(entry, model):
    """Does this model spend usage credits on the account of this quota reading?"""
    name = family(model)
    return (name in ("fable", "mythos") and str(entry.get("plan")).lower() in PLANS
            and name not in (entry.get("models") or {}))


def blocked(entry, model):
    return needed(entry, model) and not allowed()
