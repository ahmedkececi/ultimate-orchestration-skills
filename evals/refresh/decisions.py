"""How many old decisions reach the manager when nothing of the old chat is left? Four invented chats of 150 messages.

python3 decisions.py                              The search alone. No model runs.
python3 decisions.py codex|claude|antigravity     A small model reads the chats first, with your own login. Costs quota.
"""

import json
from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "skills/uos-benchmarks/scripts"))
import relay_memory as memory
import runners

NONE = dict(read=None, rows=[])


def read(rows, client):
    """Read the user's messages in parts, as the watcher does."""
    known, by_id = NONE, {row["id"]: row for row in rows}
    talk = [memory.entry(row, by_id) for row in rows if row["from"] == "user"]
    for start in range(0, len(talk), 45):  # Later parts can change what an earlier one found.
        batch = talk[start:start + 45]
        spec = runners.command("agy" if client == "antigravity" else client, memory.SMALL[client], "low", memory.lesson(batch, known), HERE,
                               write=False, look=True)
        result = runners.run(spec, timeout=300)
        try:
            known = memory.learned(known, batch, result.message)
        except ValueError:
            print("no answer:", runners.classify(result), result.message[:200], file=sys.stderr)
    return known


def one(path, client):
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = [{"id": number, "at": memory.store.utc_now(), "kind": "message", **row} for number, row in enumerate(data["chat"], 1)]
    begun = time.monotonic()
    known = read(rows, client) if client else NONE
    seconds, listed = round(time.monotonic() - begun, 1), {item["id"] for item in memory.listed(rows, known)[0]}

    def search(text):
        return {row["id"] for row in memory.related(rows, text, len(rows), listed) if not memory.ended(row, known)}

    asked = [({number + 1 for number in item["wants"]}, search(item["text"])) for item in data["related"]]
    begun = time.perf_counter()
    quiet = sum(not search(text) for text in data["unrelated"])
    return dict(chat=path.stem, client=client or None, decisions=len(listed), bytes=memory.size(memory.listed(rows, known)[0]) if listed else 0,
                seconds=seconds, asked=len(asked), by_list=sum(want <= listed for want, _ in asked),
                by_search=sum(want <= found for want, found in asked), together=sum(want <= listed | found for want, found in asked),
                unrelated=len(data["unrelated"]), quiet=quiet, ms=round((time.perf_counter() - begun) * 1000 / len(data["unrelated"]), 1))


if __name__ == "__main__":
    way = sys.argv[1] if len(sys.argv) > 1 else ""
    with ThreadPoolExecutor(4 if way else 1) as pool:
        for row in pool.map(lambda path: one(path, way), sorted((HERE / "chats").glob("*.json"))):
            print(json.dumps(row), flush=True)
