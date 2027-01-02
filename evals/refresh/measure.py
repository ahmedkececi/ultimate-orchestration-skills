"""Compare Codex's own compaction with the refresh of Quebee on the same chat. It spends quota of the login in CODEX_HOME.

python3 measure.py [seed ...]   With WAYS=refresh only that way. One line of JSON for each seed and way. One after the other, or the provider slows down.
"""

import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/qb-benchmarks/scripts"))
MODEL, EFFORT = os.environ.get("MODEL", "gpt-6.3-astra"), "low"
AREAS = ("login", "billing", "search", "export", "mail", "calendar", "upload", "report", "backup", "profile", "invoice", "archive")
WORDS = "cache token route worker index batch label query cursor event queue shard lease retry stream field merge patch scope trace".split()


def chat(seed):
    """Invented work: what the user decided, long command output, what the manager reported. Every fact occurs once."""
    rnd, rows, decided, printed = random.Random(seed), [], {}, {}
    for number, area in enumerate(AREAS):
        port, limit, line = rnd.randint(2000, 9999), rnd.randint(11, 99), rnd.randint(100, 999)
        decided[f"Which port did the user choose for the {area} service?"] = str(port)
        printed[f"In which line did the {area} test fail in the first test run?"] = str(line)
        noise = [f"{rnd.randint(0, 99999):05d} {area}/{rnd.choice(WORDS)}_{rnd.choice(WORDS)}.py ok in {rnd.randint(1, 900)} ms"
                 for _ in range(650)]
        noise.insert(rnd.randrange(650), f"FAIL {area}/test_{area}.py line {line}: unexpected value")
        rows += [("user", f"Now the {area} service. Use port {port} and at most {limit} retries."),
                 ("tool", f"run_{number}", "\n".join(noise)),
                 ("manager", f"The {area} service runs on port {port} with {limit} retries. One test failed first, now all pass.")]
    return rows, decided, printed


def items(rows):
    for row in rows:
        if row[0] == "tool":
            yield {"type": "function_call", "name": "shell", "call_id": row[1], "arguments": json.dumps({"command": "run tests"})}
            yield {"type": "function_call_output", "call_id": row[1], "output": row[2]}
        else:
            user = row[0] == "user"
            yield {"type": "message", "role": "user" if user else "assistant",
                   "content": [{"type": "input_text" if user else "output_text", "text": row[1]}]}


def used(path):
    """Tokens of every model call in this chat."""
    total = dict(calls=0, input=0, cached=0, output=0)
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        call = {}
        if row["type"] == "compacted":  # Codex leaves this call out of its running count.
            call = (row["payload"].get("latest_token_usage_record") or {}).get("usage") or {}
        elif row["type"] == "event_msg" and row["payload"].get("type") == "token_count":
            call = (row["payload"].get("info") or {}).get("last_token_usage") or {}
        if call.get("input_tokens"):
            total = dict(calls=total["calls"] + 1, input=total["input"] + call["input_tokens"],
                         cached=total["cached"] + call["cached_input_tokens"], output=total["output"] + call["output_tokens"])
    return total


def main(seeds):
    import live_quota
    import relay
    import relay_state as store

    home = os.environ["CODEX_HOME"]

    def ask(chat_id, text):
        return live_quota.codex_request(home, "turn/start", {"threadId": chat_id, "input": [{"type": "text", "text": text}]},
                                        experimental=True, first=("thread/resume", {"threadId": chat_id}), until="turn/completed")

    def answer(path):
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
        return next(row["payload"]["content"][0]["text"] for row in reversed(rows) if row["type"] == "response_item"
                    and row["payload"].get("type") == "message" and row["payload"]["role"] == "assistant")

    def one(seed, way, root):
        ws = root / f"{way}-{seed}"
        (ws / ".orchestration").mkdir(parents=True)
        (ws / ".orchestration/project-profile.md").write_text("# Sample\n", encoding="utf-8")
        os.system(f'git init -q "{ws}"')
        rows, decided, printed = chat(seed)
        old = live_quota.codex_request(home, "thread/inject_items", {"items": list(items(rows))}, experimental=True, first=("thread/start", {
            "cwd": str(ws), "model": MODEL, "sandbox": "read-only", "approvalPolicy": "never",
            "config": {"model_reasoning_effort": EFFORT}}))
        ask(old["id"], "Reply only ok.")  # As in a real chat, the provider has the old text in its cache now.
        start, path, begun = used(old["path"]), old["path"], time.monotonic()
        if way == "compact":
            live_quota.codex_request(home, "thread/compact/start", {}, experimental=True,
                                     first=("thread/resume", {"threadId": old["id"]}), until="turn/completed")
        else:
            for row in rows:
                if row[0] != "tool":
                    store.post(ws, row[0], "message", row[1], place="chat")
            watcher = relay.Watcher(ws, "en")
            fresh = watcher.new_codex(dict(client="codex", home=home, session=old["id"], transcript=old["path"], model=MODEL,
                                           effort=EFFORT, sandbox="read-only", policy="never"))
            with store._locked(ws):
                store.write_file(store._path(ws, "interactive.json"), store.moved(ws, dict(
                    client="codex", home=home, session=old["id"], transcript=old["path"]), fresh["id"], transcript=fresh["path"]))
            path, start, old = fresh["path"], dict(calls=0, input=0, cached=0, output=0), fresh
        seconds = round(time.monotonic() - begun, 1)
        spent = [{key: value - start[key] for key, value in used(path).items()}]
        result = dict(seed=seed, way=way, before=start["input"] or None, seconds=seconds)
        for name, questions in (("decided", decided), ("printed", printed)):
            before = used(path)
            ask(old["id"], "Answer each question with its number and only the value, or \"unknown\". Never guess, look it up if you can.\n"
                + "\n".join(f"{n}. {q}" for n, q in enumerate(questions, 1)))
            found = dict(re.findall(r"(\d+)\.\s*(\w+)", answer(path)))
            result[name] = sum(found.get(str(n)) == value for n, value in enumerate(questions.values(), 1))
            spent.append({key: value - before[key] for key, value in used(path).items()})
        print(json.dumps(dict(result, switch=spent[0], first=spent[1], details=spent[2])), flush=True)

    with tempfile.TemporaryDirectory() as folder:
        os.environ["XDG_CONFIG_HOME"] = str(Path(folder).resolve() / "config")
        for seed in seeds:
            for way in os.environ.get("WAYS", "compact refresh").split():
                one(seed, way, Path(folder).resolve())


if __name__ == "__main__":
    main([int(seed) for seed in sys.argv[1:]] or [1, 2, 3])
