#!/usr/bin/env python3
"""What a chat still has to know after a refresh. Reads the panel chat only, and no model runs here."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import relay_state as store

USER, MANAGER = 10 * 1024, 4 * 1024  # Each side has room of its own, so long answers never push out what the user said.


def size(value):
    return len(json.dumps(value, ensure_ascii=False).encode()) + 2


def cut(text, head, tail=0):
    """Keep the start and the end within so many bytes."""
    raw = text.encode()
    if len(raw) <= head + tail + 40:
        return text
    end = raw[len(raw) - tail:].decode("utf-8", "ignore") if tail else ""
    return f'{raw[:head].decode("utf-8", "ignore")} … [cut] … {end}'.rstrip()


def standing(rows):
    """The rows that still count, by the rule of messageRows in web_panel.html: an edit takes the place of all since the old one."""
    by_id, kept, last = {row["id"]: row for row in rows}, [], float("inf")

    def start(row):
        while "after" not in row:  # An edit of an edit goes back to the first version.
            old = by_id.get(row["edit"], {})
            if not old.get("edit") or old["id"] >= row["id"]:
                break
            row = old
        return row["edit"]

    for row in reversed(rows):
        if row["id"] < last:
            kept.append(row)
            if row.get("edit"):
                last = min(row["id"], start(row))
    return kept[::-1]


def conversation(rows, delivered=None, keep=()):
    """Only what the user and the manager said and what still counts. Permissions and approvals never come back."""
    private = {row["id"] for row in rows if row.get("approve") or row.get("permission")}
    # A quote can keep a message for longer than 30 days. That alone does not make it a decision again.
    old = datetime.now(timezone.utc) - timedelta(days=31)
    return [row for row in standing(rows)
            if row["from"] in ("user", "manager") and row["kind"] in ("message", "question", "answer")
            and row["id"] not in private and row.get("to") not in private
            and (row["id"] in keep or (store.lanes._quota_time(row.get("at")) or old) >= old)
            and not (delivered is not None and row["from"] == "user" and row.get("place") in ("panel", "waiting")
                     and row["id"] > delivered)]


def entry(row, rows, room=None):
    """One message as the manager reads it. A short yes means nothing without its question, so that goes along."""
    room = room or ((2700, 1300) if row["from"] == "user" else (600, 400))
    found = dict(id=row["id"], at=row["at"][:16], **{"from": row["from"]}, text=cut(row["text"], *room))
    asked = rows.get(row.get("to"))
    if asked:
        found["answers"] = dict(question=cut(asked["text"], 600), **({"options": [cut(text, 160) for text in asked["options"][:8]]}
                                                                     if asked.get("options") else {}))
    elif row.get("options"):
        found["options"] = [cut(text, 160) for text in row["options"][:8]]
    cited = [cut(quote["text"], 400) for quote in store.quotes(row)][:5]
    if cited:
        found["quotes"] = cited
    return found


def newest(talk, rows, budget):
    """The newest messages that fit, whole ones first. The last answer of the manager gets more room: a yes can mean it."""
    chosen, last = [], next((row["id"] for row in reversed(talk) if row["from"] == "manager"), None)
    for row in reversed(talk):
        item = entry(row, rows, (1600, 800) if row["id"] == last else None)
        budget -= size(item)
        if budget < 0:
            break
        chosen.append(item)
    return chosen


def recent(rows, delivered=None, skip=(), user=USER, manager=MANAGER):
    """The last part of the talk in the order of time, and how many older messages of the user stay out."""
    talk, by_id = conversation(rows, delivered), {row["id"]: row for row in rows}
    talk = [row for row in talk if row["id"] not in skip]
    said = [row for row in talk if row["from"] == "user"]
    mine = newest(said, by_id, user)
    answers = newest([row for row in talk if row["from"] == "manager"], by_id, manager)
    return sorted(mine + answers, key=lambda item: item["id"]), len(said) - len(mine)
