"""Does the manager follow old decisions after the change, without being reminded? It spends quota of the login in CODEX_HOME.

python3 follow.py NAME WAY   NAME is a file in chats/, WAY is compact or refresh. SCRIPTS=folder takes other Quebee scripts, to compare.
The chat gets five new requests that touch old decisions. A second model, which does not know the way, reads the answers.
"""

import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("SCRIPTS") or str(HERE.parents[1] / "skills/qb-benchmarks/scripts"))
import live_quota
import relay
import relay_state as store

MODEL, HOME = os.environ.get("MODEL", "gpt-6.3-astra"), os.environ["CODEX_HOME"]
ASK = "\n\nChange no files now. Write in at most 70 words what you tell the worker to build: exact values, names and limits."
JUDGE = """For each case: a manager wrote an instruction for a worker after the user's request. "decided" holds what the user had decided
long before. Say "kept" if the instruction follows it where it matters, "missed" if it leaves out something a worker needs to
follow it, "broke" if it says something else. Reply only with a JSON list of these words, one for each case.

"""


def main(name, way):
    data = json.loads((HERE / "chats" / f"{name}.json").read_text(encoding="utf-8"))
    chat = [(row["from"], row["text"]) for row in data["chat"]]
    for text in data["unrelated"]:  # Much was said after the decisions.
        chat += [("user", text), ("manager", "Tamam, baktım." if name.endswith("tr") else "Okay, I had a look.")]
    asked = data["related"][::6]

    def start(ws, params, items):
        return live_quota.codex_request(HOME, "thread/inject_items", {"items": items}, experimental=True, first=("thread/start", {
            "cwd": str(ws), "model": MODEL, "sandbox": "read-only", "approvalPolicy": "never",
            "config": {"model_reasoning_effort": "low"}, **params}))

    def item(role, text):
        return {"type": "message", "role": role, "content": [{"type": "output_text" if role == "assistant" else "input_text", "text": text}]}

    def say(chat_id, path, text):
        live_quota.codex_request(HOME, "turn/start", {"threadId": chat_id, "input": [{"type": "text", "text": text}]},
                                 experimental=True, first=("thread/resume", {"threadId": chat_id}), until="turn/completed")
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
        return next(row["payload"]["content"][0]["text"] for row in reversed(rows) if row["type"] == "response_item"
                    and row["payload"].get("type") == "message" and row["payload"]["role"] == "assistant")

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        os.environ["XDG_CONFIG_HOME"] = str(root / "config")
        ws = root / "project"
        (ws / ".orchestration").mkdir(parents=True)
        (ws / ".orchestration/project-profile.md").write_text("# Sample\n", encoding="utf-8")
        os.system(f'git init -q "{ws}"')
        fresh, turn = start(ws, {}, [item("user" if who == "user" else "assistant", text) for who, text in chat]), {}
        if way == "compact":
            say(fresh["id"], fresh["path"], "Reply only ok.")
            live_quota.codex_request(HOME, "thread/compact/start", {}, experimental=True, first=("thread/resume", {"threadId": fresh["id"]}),
                                     until="turn/completed")
        else:
            store.set_enabled(ws, True)
            for who, text in chat:
                store.post(ws, who, "message", text, place="chat")
            turn = dict(client="codex", home=HOME, session=fresh["id"], transcript=fresh["path"], model=MODEL, effort="low",
                        sandbox="read-only", policy="never", past={}, manager=None, prompt=len(chat), delivered=0)
            watcher = relay.Watcher(ws, "en")
            if hasattr(watcher, "learn"):
                import relay_memory

                watcher.candidate, turn["past"] = dict, dict(through=1, told=[])
                watcher.learn(turn)
                watcher.learning.join(300)
                print("decisions read:", len(relay_memory.decisions(ws)["rows"]), file=sys.stderr)
            fresh = watcher.new_codex(turn)
            with store._locked(ws):
                turn = store.moved(ws, turn, fresh["id"], transcript=fresh["path"])
        cases = []
        for number, request in enumerate(asked):
            note = None
            if turn.get("past"):
                note = relay_memory.remind(ws, turn, request["text"])  # As the hook does with every message.
            if note:
                live_quota.codex_request(HOME, "thread/inject_items", {"items": [item("developer", note)]}, experimental=True,
                                         first=("thread/resume", {"threadId": fresh["id"]}))
            answer = say(fresh["id"], fresh["path"], request["text"] + ASK)
            cases.append(dict(request=request["text"], decided=[data["chat"][at]["text"] for at in request["wants"]], instruction=answer))
        judge = start(ws, {}, [item("developer", "You judge carefully and reply with JSON only.")])
        verdict = json.loads(say(judge["id"], judge["path"], JUDGE + json.dumps(cases, ensure_ascii=False)))
        print(json.dumps(dict(chat=name, way=os.environ.get("WAY", way), **{word: verdict.count(word) for word in ("kept", "missed", "broke")}),
                         ensure_ascii=False), flush=True)
        for case, word in zip(cases, verdict):
            print(word, json.dumps(case, ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:3])
