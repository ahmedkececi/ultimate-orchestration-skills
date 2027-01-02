"""The Managers and Chat screens of the browser panel."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_web_panel as web  # noqa: E402
from test_web_panel import base, web_panel

REAL = web_panel.relay_state
PAGE = Path(web_panel.__file__).with_suffix(".html")

# Just enough of a browser for the script of the page.
BROWSER = r"""
class Node {
  constructor(name) { this.nodeName=name.toUpperCase(); this.nodeType=1; this.childNodes=[]; this.attrs={}; this.parent=null;
    this.style={props:{}, setProperty(k,v) {this.props[k]=v}, set cssText(v) {}}; this.shown=""; }
  get attributes() { return Object.entries(this.attrs).map(([name,value])=>({name,value})) }
  getAttributeNames() { return Object.keys(this.attrs) }
  getAttribute(k) { return this.attrs[k] ?? null }
  hasAttribute(k) { return k in this.attrs }
  setAttribute(k,v) { this.attrs[k]=String(v) }
  removeAttribute(k) { delete this.attrs[k] }
  get className() { return this.attrs.class || "" }
  set className(v) { this.attrs.class=v }
  get hidden() { return "hidden" in this.attrs }
  set hidden(v) { if (v) this.attrs.hidden=""; else delete this.attrs.hidden }
  get textContent() { return this.nodeType===3 ? this.data : this.childNodes.map(n=>n.textContent).join("") }
  set textContent(v) { if (this.nodeType===3) this.data=v; else { this.childNodes=[]; if (v) this.append(document.createTextNode(v)) } }
  get value() { return this.shown }
  set value(v) { this.shown=v }
  get firstChild() { return this.childNodes[0] }
  get lastChild() { return this.childNodes[this.childNodes.length-1] }
  get parentElement() { return this.parent }
  get offsetWidth() { return 100 } get offsetHeight() { return 44 }
  append(...nodes) { for (const n of nodes) { n.remove(); n.parent=this; this.childNodes.push(n) } }
  prepend(...nodes) { const old=this.childNodes[0]; for (const n of nodes) this.insertBefore(n,old) }
  replaceChildren(...nodes) { for (const n of [...this.childNodes]) n.remove(); this.append(...nodes) }
  get children() { return this.childNodes.filter(n=>n.nodeType===1) }
  get classList() { return {add:(...names)=>{ this.className=[...new Set([...this.className.split(" ").filter(Boolean),...names])].join(" ") }} }
  insertBefore(n,old) { n.remove(); n.parent=this; this.childNodes.splice(old ? this.childNodes.indexOf(old) : this.childNodes.length,0,n) }
  remove() { if (this.parent) this.parent.childNodes.splice(this.parent.childNodes.indexOf(this),1); this.parent=null }
  replaceWith(n) { n.remove(); this.parent.childNodes[this.parent.childNodes.indexOf(this)]=n; n.parent=this.parent; this.parent=null }
  all() { return this.childNodes.flatMap(n=>n.nodeType===1 ? [n,...n.all()] : []) }
  matches(list) { return list.split(",").some(path=>{
    const parts=path.trim().split(/\s+/), fits=(n,p)=>(p.match(/[.#]?[\w-]+|\[[^\]]+\]/g)||[]).every(x=>
      x[0]==="." ? n.className.split(" ").includes(x.slice(1)) : x[0]==="#" ? n.id===x.slice(1)
      : x[0]==="[" ? x.slice(1,-1) in n.attrs : n.nodeName===x.toUpperCase());
    if (!fits(this,parts.pop())) return false;
    for (let n=this.parent; parts.length && n; n=n.parent) if (fits(n,parts[parts.length-1])) parts.pop();
    return !parts.length }) }
  closest(list) { for (let n=this; n; n=n.parent) if (n.matches(list)) return n; return null }
  querySelector(s) { return this.all().find(n=>n.matches(s)) || null }
  querySelectorAll(s) { return this.all().filter(n=>n.matches(s)) }
  getBoundingClientRect() { const list=body.all().filter(n=>n.matches(".message"));
    return {left:0,width:375,top:this.matches("body,.flow") ? 0 : this.matches(".composer") ? 520 : list.indexOf(this.closest(".message"))*100-flowTop} }
  get scrollHeight() { return flowHeight } get clientHeight() { return 600 }
  get scrollTop() { return flowTop }
  set scrollTop(v) { if (this.matches(".flow")) { flowTop=Math.max(0,Math.min(v,flowHeight-600)); scrolls.push(flowTop) } }
  focus() { document.activeElement=this }
  click() { this.onclick?.({currentTarget:this}) }
  setPointerCapture() {}
  blur() { document.activeElement=body }
  scrollIntoView() { jumped=this }
  setSelectionRange() {}
}
Node.TEXT_NODE=3;
const body=new Node("body"), listeners={};
const document={body, activeElement:body, cookie:"", documentElement:new Node("html"), createElement:n=>new Node(n),
  createElementNS:(ns,n)=>new Node(n),
  createTextNode:data=>{const n=new Node("#text"); n.nodeType=3; n.data=data; return n},
  querySelector:s=>s==="body" ? body : body.all().find(n=>n.matches(s)) || null, querySelectorAll:s=>body.all().filter(n=>n.matches(s)),
  addEventListener:(name,f)=>{listeners[name]=f}};
for (const id of ["project","demo","status","settings","theme-color","alert","toast"]) { const n=new Node("div"); n.id=id; body.append(n) }
body.append(new Node("header"),new Node("main"));
for (const name of ["brand","settings-label","dock","preview"]) { const n=new Node("div"); n.className=name; (name==="preview" ? body.lastChild : body).append(n) }
body.lastChild.append(new Node("nav"));
let scrollY=0, innerHeight=600, flowTop=0, flowHeight=600, scrolls=[];
let innerWidth=800, selected, jumped, fine=true;
const window={scrollTo() {},getSelection:()=>selected};
const select=(from,text,to=from)=>{
  selected=from && {rangeCount:1,anchorNode:from,focusNode:to,toString:()=>text,removeAllRanges(){selected=null},
    getRangeAt:()=>({cloneRange(){return this},getBoundingClientRect:()=>({left:220,width:100,top:180,bottom:200})})};
  listeners.selectionchange();
};
let visualViewport=null;
const addEventListener=(name,f)=>{listeners[name]=f}, matchMedia=q=>({matches:q!=="(pointer:fine)" || fine}), setTimeout=()=>1, clearTimeout=()=>{};
const stored={}, sessionStorage={getItem:k=>stored[k] ?? null, setItem:(k,v)=>{stored[k]=v}, removeItem:k=>{delete stored[k]}};
const location={hash:"#"+LANG,pathname:"/token/"}, navigator={language:LANG};
let sent=[], answer=null, pages=[], reads=[];
const fetch=async(route,options)=>{
  if (route==="data" && options.headers["X-Quebee-Chat"]) {
    reads.push(options.headers["X-Quebee-Chat"]);
    return {ok:true,status:200,headers:{get:()=>"application/json"},json:async()=>pages.shift()};
  }
  if (route==="data") return {ok:true,status:200,headers:{get:()=>"application/json"},json:async()=>structuredClone(DATA)};
  if (route.startsWith("history?")) {
    reads.push(route);
    return {ok:true,status:200,headers:{get:()=>"application/json"},json:async()=>pages.shift()};
  }
  sent.push([route,JSON.parse(options.body)]);
  if (!answer) throw new Error("offline");
  return {ok:answer[0],status:answer[0] ? 200 : 400,headers:{get:()=>"application/json"},json:async()=>answer[1]};
};
const tick=()=>new Promise(done=>setImmediate(done));
const find=key=>body.all().find(n=>n.key===key), press=async key=>{const node=find(key); node.onclick({currentTarget:node}); await tick(); await tick()};
const addPassage=async(node,words,reply="")=>{
  select(node,words); await press("relay-quote");
  find("quote-reply").value=reply; await press("quote-add");
};
const text=()=>document.querySelector("main").textContent;
"""


class RelayPanelTests(unittest.TestCase):
    log_unit = base.PanelTests.log_unit
    serve = web.WebPanelTests.serve
    request = web.WebPanelTests.request
    post = web.WebPanelTests.post

    def setUp(self):
        base.PanelTests.setUp(self)
        # The stand-in of the demo has the functions of relay_state, so it also takes its place here.
        self.relay = web_panel.DemoRelay()
        for change in (patch.object(web_panel, "relay_state", self.relay), patch.object(web_panel.Reader, "branch", return_value="main"),
                       patch.object(web_panel.Reader, "start_relay")):
            started = change.start()
            self.addCleanup(change.stop)
        self.start = started

    def act(self, action, **fields):
        status, _, body = self.post(dict(fields, action=action), path="relay")
        reply = json.loads(body)
        return status, reply["message"], reply.get("relay")

    def test_rejects_other_origins_and_wrong_fields(self):
        self.serve(False)
        before = json.dumps(self.relay.snapshot(None))
        good = {"action": "say", "text": "Hello", "now": False}
        for body, options in (
                (good, {"hosts": ("outside.invalid",)}), (good, {"origin": ""}), (good, {"origin": "null"}),
                (good, {"origin": f"http://localhost:{self.server.server_port}"}), (good, {"media": "text/plain"}),
                (good, {"path": "relay?other"}), (good, {"path": "relay/"}), (b"x" * 20481, {}), (b"[]", {}), (b"{", {}),
                (b'{"action":"off","action":"on"}', {}), (dict(good, project="other"), {}), (dict(good, now=1), {}),
                (dict(good, text="  "), {}), ({"action": "say", "text": "Hello"}, {}), ({"action": "_watch"}, {}),
                ({"action": ["on"]}, {}), ({"action": "move", "pool": "codex:work", "step": 5}, {}),
                ({"action": "move", "pool": "codex:work", "step": True}, {}), ({"action": "use", "pool": "nobody", "on": True}, {}),
                ({"action": "mode", "mode": "full", "branch": "other"}, {}), ({"action": "mode", "mode": "full"}, {}),
                ({"action": "mode", "mode": "everything", "branch": "main"}, {}),
                ({"action": "control", "text": "rm"}, {}), ({"action": "answer", "to": 99, "text": "Both"}, {})):
            with self.subTest(body=body, options=options):
                status, headers, reply = self.post(body, **{"path": "relay", **options})
                self.assertGreaterEqual(status, 400)
                self.assertEqual(headers.get_content_type(), "application/json")
                self.assertNotIn(self.path, reply)
        self.assertEqual(self.request(self.path + "relay")[0], 404)
        self.assertEqual(self.request("/wrong/relay", "POST")[0], 405)
        self.assertEqual(json.dumps(self.relay.snapshot(None)), before)
        self.start.assert_not_called()

    def test_settings_change_and_the_reply_has_the_new_state(self):
        self.serve(False)
        status, message, relay = self.act("move", pool="claude:second", step=-1)
        self.assertEqual((status, message), (200, "Saved."))
        self.assertEqual([row["label"] for row in relay["candidates"]][:2], ["Second account", "Work"])
        self.assertFalse(self.act("use", pool="codex:work", on=False)[2]["candidates"][1]["on"])
        self.assertEqual(self.act("model", pool="codex:work", model="gpt-6.2-sol")[2]["candidates"][1]["model"], "gpt-6.2-sol")
        relay = self.act("mode", mode="auto", branch="")[2]
        self.assertEqual((relay["mode"], relay["until_full"]), ("auto", None))
        self.assertIsNotNone(self.act("mode", mode="full", branch="main")[2]["until_full"])
        status, message, relay = self.act("chat")
        self.assertEqual((message, relay["enabled"], relay["handover"]), ("Turned off. No other AI takes over now.", True, False))
        self.start.reset_mock()
        self.assertFalse(self.act("off")[2]["enabled"])
        self.start.assert_not_called()
        self.assertEqual(self.act("say", text="Hello", now=False)[:2], (400, "Turn this on under Managers first."))
        self.assertEqual(self.act("chat")[1], "Turned on. You can write to your chat here.")
        self.start.assert_called_once()
        self.assertTrue(self.act("on")[2]["handover"])

    def test_automatic_and_limits_in_the_demo(self):
        self.serve()
        first, second, third = self.reader.relay.rows[:3]
        third.update(status="ready", pct=48)
        relay = self.act("automatic", on=True)[2]
        self.assertTrue(relay["automatic"])
        self.assertEqual([r["pool"] for r in relay["candidates"][:3]], [second["pool"], first["pool"], third["pool"]])
        self.assertFalse(relay["candidates"][-1]["on"])
        relay = self.act("automatic", on=False)[2]
        self.assertEqual([r["pool"] for r in relay["candidates"][:3]], [first["pool"], second["pool"], third["pool"]])
        self.assertEqual(self.act("automatic")[0], 400)
        fields = dict(pool=first["pool"], limit=15, target=third["pool"])
        relay = self.act("limit", **fields)[2]
        self.assertEqual({k: relay["candidates"][0][k] for k in fields}, fields)
        self.assertEqual(relay["following"], third["pool"])
        for change in (dict(limit=True), dict(limit=7), dict(target=first["pool"]), dict(target="other"), dict(limit=-1)):
            self.assertEqual(self.act("limit", **{**fields, **change})[0], 400)
        relay = self.act("limit", pool=first["pool"], limit=5, target="")[2]
        self.assertEqual(relay["following"], second["pool"])

    def test_messages_controls_and_one_answer(self):
        self.serve(False)
        with patch.object(self.relay, "post", wraps=self.relay.post) as post:
            question = self.act("say", text=" <b>Hi</b> ", now=True)[2]["question"]
            self.assertEqual(post.call_args.args[1:], ("user", "message", "<b>Hi</b>"))
            self.assertEqual(post.call_args.kwargs, {"place": "panel", "now": True})
            self.assertIsNone(self.act("answer", to=question["id"], text="Both")[2]["question"])
            self.assertEqual(self.act("answer", to=question["id"], text="Both")[:2], (400, "This question is already answered."))
            approval = self.reader.relay_snapshot()["approval"]
            self.assertEqual((approval["approve"]["do"], approval["tr"]["Allow"]), ("push", "İzin ver"))
            self.assertIsNone(self.act("answer", to=approval["id"], text="Allow")[2]["approval"])
            self.assertEqual(self.act("control", text="handover")[0], 200)
            self.assertEqual([call.args[2] for call in post.call_args_list], ["message", "answer", "answer", "control"])
        self.relay.add("user", "control", "pause")
        with patch.object(self.relay, "state", return_value={"read": 0, "beat": web_panel.utc(web_panel.datetime.now().astimezone())}):
            self.assertEqual(self.act("control", text="pause")[:2], (400, "You asked for this a moment ago."))
        # The relay has not seen this answer yet, but nobody can give a second one.
        self.relay.add("manager", "question", "Again?")
        self.relay.question = self.relay.chat[-1]
        self.relay.add("user", "answer", "Yes", to=self.relay.question["id"])
        self.assertIsNone(self.reader.relay_snapshot()["question"])

    def test_say_posts_before_reading_account_status(self):
        reader = web_panel.Reader(self.ws, False)
        with patch.object(self.relay, "snapshot", side_effect=AssertionError):
            reader.relay_action("say", text="Hello", now=False)
        self.assertEqual(self.relay.chat[-2]["text"], "Hello")

    def test_permission_uses_existing_authenticated_answer_path(self):
        import orchestration_hook as hook
        import web_push

        self.serve(False)
        seen = []

        def respond(*args, question):
            card = self.reader.relay_snapshot()["approval"]
            notice = {}
            seen.append((web_push._question(self.ws, notice, question), notice))
            data = dict(action="answer", text="Allow", to=question, request=card["approve"]["request"])
            seen.append(self.post(data, origin="null", path="relay")[0])
            seen.append(self.act("answer", text="Allow", to=question)[0])
            seen.append(self.act(**dict(data, request="wrong"))[0])
            seen.append(self.act(**data)[0])
            seen.append(self.act(**data)[0])
        with patch.dict(os.environ, QUEBEE_RELAY_HOME=str(self.root / "relay"), CI="", CLAUDE_CODE_ENTRYPOINT="cli"), \
                patch.object(self.reader, "relay", REAL), patch.object(REAL, "candidates", return_value=[]), \
                patch("notify.send", side_effect=respond), patch.object(hook, "PERMISSION_WAIT", 5):
            (self.ws / ".orchestration/project-profile.md").touch()
            REAL.set_enabled(self.ws, True)
            REAL.save_state(self.ws, phase="watching", beat=REAL.utc_now())
            payload = dict(cwd=str(self.ws), session_id="desk", permission_mode="default",
                           tool_name="Bash", tool_input={"command": "echo test"}, hook_event_name="PermissionRequest")
            hook._relay_event("claude", "user-prompt-submit", dict(payload, prompt="start"), self.ws)
            REAL.post(self.ws, "user", "message", "go", place="panel")
            hook._relay_event("claude", "pre-tool-use", payload, self.ws, send=lambda *_: None)
            self.assertTrue(hook._permission_request("claude", payload, self.ws, self.ws, None))
            self.assertEqual(seen, [(True, {}), 403, 400, 400, 200, 400])
            self.assertEqual(sum(row["kind"] == "answer" for row in REAL.chat(self.ws)), 1)

    def test_waiting_page_gets_the_answer_ahead_of_the_dashboard(self):
        self.serve(False)
        with patch.dict(os.environ, QUEBEE_RELAY_HOME=str(self.root / "relay")), \
                patch.object(self.reader, "relay", REAL), patch.object(REAL, "candidates", return_value=[]):
            (self.ws / ".orchestration/project-profile.md").touch()
            REAL.set_enabled(self.ws, True)
            REAL.save_state(self.ws, phase="watching", beat=REAL.utc_now())
            row = REAL.post(self.ws, "user", "message", "go", place="panel")
            def get(after):
                return self.request(self.path + "data", headers=[("X-Quebee-Chat", str(after))])
            self.assertEqual(get("bad")[0], 400)
            def reply(_):
                REAL.post(self.ws, "manager", "message", "yes", _source="private")
            with patch.object(REAL.time, "sleep", side_effect=reply) as sleep:
                status, _, body = get(row["id"])
            sleep.assert_called_once()
            self.assertEqual(status, 200)
            self.assertNotIn("private", body)
            answer = json.loads(body)["relay"]["chat"][-1]
            self.assertEqual(answer["text"], "yes")
            with patch.object(self.reader, "relay_snapshot", side_effect=AssertionError):
                headers = [("X-Quebee-Chat", str(row["id"])), ("X-Quebee-Chat-Only", "1")]
                status, _, body = self.request(self.path + "data", headers=headers)
                self.assertEqual((status, json.loads(body)["chat"][-1]), (200, answer))
                self.assertNotIn("private", body)
            with patch.object(REAL, "wait_for_change", return_value=False) as wait:
                self.assertEqual(json.loads(get(row["id"])[2])["relay"]["chat"][-1], answer)
                wait.assert_not_called()
                self.assertEqual(json.loads(get(answer["id"])[2]), {})
                wait.assert_called_once()
            question = REAL.post(self.ws, "manager", "question", "Which?", options=["A", "B"])
            REAL.save_state(self.ws, question=question["id"])
            headers = [("X-Quebee-Chat", str(answer["id"])), ("X-Quebee-Chat-Only", "1")]
            status, _, body = self.request(self.path + "data", headers=headers)
            self.assertEqual((status, json.loads(body)["relay"]["question"]["id"]), (200, question["id"]))

    def test_phone_wait_uses_only_the_selected_project_reader(self):
        import phone_server

        handler = unittest.mock.Mock(headers={"X-Quebee-Chat": "7", "X-Quebee-Page": "new"})
        key = "a" * 16
        reader = web_panel.Reader(self.ws, False)
        handler.project = lambda *args: web_panel.Handler.project(handler, *args)
        handler.server.lock = web_panel.threading.Lock()
        handler.server.readers = {self.ws: reader}
        with patch.object(phone_server, "projects", return_value={key: self.ws}):
            phone_server.Handler.private(handler, "/p/" + "b" * 16 + "/data", False, "phone")
            handler.reply.assert_called_once_with(404)
            handler.wait_chat.assert_not_called()
            phone_server.Handler.private(handler, "/p/" + key + "/data", False, "phone")
            handler.wait_chat.assert_called_once_with(reader)

    def test_messages_and_answers_accept_only_valid_quotes(self):
        self.serve(False)
        quote = dict(id=2, text="The checkout page")
        for bad in (None, [], dict(quote, id=99), dict(quote, id=5), dict(quote, id=True),
                    dict(quote, text=" "), dict(quote, who="Me"), dict(quote, text="a" * 1001),
                    [quote], [quote] * 11, [quote, dict(quote, id=99)], [quote, [quote, quote]], [quote, None]):
            with self.subTest(quote=bad):
                self.assertEqual(self.act("say", text="Hello", now=False, quote=bad)[0], 400)
        self.assertEqual(self.act("say", text=" ", now=True, quote=quote)[0], 400)
        self.assertEqual(self.act("control", text="pause", quote=quote)[0], 400)
        for i in range(201):
            self.relay.add("manager", "message", str(i))
        for kind, fields in (("say", dict(now=False)), ("say", dict(now=True)), ("answer", dict(to=10))):
            status, _, relay = self.act(kind, text="Why?", quote=quote, **fields)
            self.assertEqual(status, 200)
            row = relay["chat"][-2]
            self.assertEqual(row["quote"], quote)
            self.assertEqual(row["source"], {"from": "manager", "at": self.relay.chat[1]["at"]})
        full = [dict(quote, text="ğ" * 1000)] * 10
        status, _, relay = self.act("say", text="Both?", now=False, quote=full)
        self.assertEqual((status, [part["text"] for part in relay["chat"][-2]["quote"]]), (200, ["ğ" * 1000] * 10))

    def test_only_an_own_message_can_be_edited(self):
        self.serve(False)
        for bad in (None, "3", True, 0, 2, 99):
            with self.subTest(edit=bad):
                self.assertEqual(self.act("say", text="Hello", now=False, edit=bad)[0], 400)
        self.assertEqual(self.act("answer", text="Hello", to=10, edit=3)[0], 400)
        status, _, relay = self.act("say", text="Hello", now=False, edit=3)
        self.assertEqual((status, relay["chat"][-2]["edit"]), (200, 3))

    def test_faults_are_shown_and_do_not_stop_the_panel(self):
        reader = web_panel.Reader(self.ws, False)
        self.relay.WORDS = {"Broken: {0}.": "Bozuk: {0}."}
        with patch.object(self.relay, "snapshot", side_effect=self.relay.RelayError("Broken: {0}.", "order")):
            self.assertEqual(reader.snapshot(base.NOW)["relay"]["error"], {"en": "Broken: order.", "tr": "Bozuk: order."})
        with patch.object(self.relay, "snapshot", side_effect=OSError("/private/path")):
            self.assertEqual(reader.snapshot(base.NOW)["relay"]["error"]["en"], "The settings cannot be read.")
        self.serve(False)
        with patch.object(self.relay, "move", side_effect=OSError("/private/path")):
            self.assertEqual(self.act("move", pool="codex:work", step=1)[:2], (400, "This did not work. Try again."))
        with patch.object(web_panel, "relay_state", None):
            self.assertIsNone(web_panel.Reader(self.ws, False).snapshot(base.NOW)["relay"])

    def test_a_missing_watcher_is_started_but_never_after_off(self):
        reader = web_panel.Reader(self.ws, False)
        reader.starter = unittest.mock.Mock(**{"poll.return_value": 0})
        old, now = "2026-12-20T11:57:00Z", web_panel.utc(web_panel.datetime.now().astimezone())
        self.assertEqual(reader.relay_health(now), "")
        self.start.assert_not_called()
        reader.started = -1000
        self.assertEqual(reader.relay_health(old), "starting")
        self.start.assert_called_once()
        self.start.reset_mock()
        quiet = web_panel.utc(web_panel.datetime.now().astimezone() - web_panel.timedelta(seconds=60))
        self.assertEqual(reader.relay_health(quiet), "")
        self.start.assert_not_called()
        self.assertEqual(reader.relay_health(quiet, web_panel.SOON), "starting")  # The user has just written.
        self.start.assert_called_once()
        reader.started = web_panel.time.monotonic()  # As the real start does. The next try is a minute later.
        reader.starter.poll.return_value = 2
        self.assertEqual(reader.relay_health(None), "failed")
        reader.relay_action("off")
        reader.starter.wait.assert_called_once()
        self.assertEqual(reader.relay_health(None), "")
        self.start.assert_called_once()

    def test_the_watcher_starts_detached_in_the_project(self):
        patch.stopall()
        with patch("subprocess.Popen") as start:
            web_panel.Reader(None, True).start_relay()
        self.assertEqual(start.call_args.args[0][1:], ["-I", "-B", str(web_panel.RELAY), "on"])
        self.assertTrue(start.call_args.kwargs.get("start_new_session") or start.call_args.kwargs.get("creationflags"))

    def test_the_page_gets_names_and_no_unknown_fields(self):
        self.relay.rows[0]["token"] = self.relay.chat[0]["secret"] = "private-field"
        body = json.dumps(web_panel.Reader(self.ws, False).snapshot(base.NOW)["relay"])
        self.assertNotIn("private-field", body)
        self.assertEqual([web_panel.model_name(m) for m in ("gemini-4-neon-high", "claude-opus-5-6", "new-model-2")],
                         ["Neon 4 (high)", "Opus 5.6", "New model 2"])

    def test_api_rows_reach_the_panel(self):
        row = self.relay.rows[0]
        row.update(pool="api:lab", api=True, model="deepseek-one", models=["deepseek-one"], effort="default",
                   efforts=["default"], on=False, recommended="default")
        found = web_panel.Reader(self.ws, False).relay_snapshot()
        choice = next(r for r in found["candidates"] if r["pool"] == "api:lab")
        self.assertTrue(choice["api"])
        self.assertFalse(choice["on"])
        self.assertEqual(choice["models"], [["deepseek-one", "Deepseek one"]])
        view = self.relay.snapshot(self.ws)
        for i, account in enumerate(view["candidates"], 1):
            account["place"] = i
        for lang, warning in (("en", "Costs money"), ("tr", "API hesabının")):
            screen = web_panel.dashboard.Dashboard([self.ws], lang)
            screen.width = 80
            lines = screen.relay_project(self.ws, view, base.NOW, "")
            text = "".join(part[0] for line, _ in lines for part in line)
            self.assertIn("API · Work", text)
            self.assertIn(warning, text)

    def test_demo_uses_only_memory(self):
        with patch("subprocess.Popen", side_effect=AssertionError):
            self.serve()
            relay = self.reader.snapshot(base.NOW)["relay"]
            self.assertEqual([row["label"] for row in relay["candidates"]][:2], ["Work", "Second account"])
            self.assertIn("notice", [row["kind"] for row in relay["chat"]])
            self.assertEqual(self.act("answer", to=relay["question"]["id"], text="Both")[0], 200)
            for action in ("off", "on"):
                self.assertEqual(self.act(action)[0], 200)
        self.start.assert_not_called()

    def test_the_real_relay_state_keeps_the_contract(self):
        with tempfile.TemporaryDirectory() as home, patch.object(web_panel, "relay_state", REAL), \
                patch.dict(os.environ, HOME=home, USERPROFILE=home, QUEBEE_RELAY_HOME=str(Path(home).resolve() / "relay")):
            reader = web_panel.Reader(self.ws, False)
            reader.starter = subprocess.Popen([sys.executable, "-c", ""])  # start_relay is replaced in these tests.
            reader.starter.wait()
            self.assertNotIn("error", reader.relay_snapshot())
            (self.ws / ".orchestration").mkdir(exist_ok=True)
            (self.ws / ".orchestration/project-profile.md").touch()
            reader.relay_action("on")
            reader.relay_action("say", text="Hello", now=False)
            relay = reader.relay_snapshot()
            self.assertTrue(relay["enabled"])
            self.assertEqual((relay["chat"][-1]["text"], relay["chat"][-1]["place"]), ("Hello", "panel"))
            first = relay["chat"][-1]
            quote = dict(id=first["id"], text="Hello")
            reader.relay_action("say", text="Again", now=True, quote=quote)
            reply = reader.relay_snapshot()["chat"][-1]
            self.assertEqual(reply["quote"], quote)
            self.assertEqual(reply["source"], {"from": "user", "at": first["at"]})

    # The page

    def run_page(self, script, lang="en", change=None, approval=False):
        data = web_panel.Reader(None, True).snapshot(base.NOW)
        if not approval:
            data["relay"]["approval"] = None
            data["relay"]["chat"].pop()
        if change:
            change(data["relay"])
        code = re.search(r"<script[^>]*>(.*)</script>", PAGE.read_text(encoding="utf-8"), re.S)[1]
        program = (f"const LANG={json.dumps(lang)}, DATA={json.dumps(data)};\n{BROWSER}\n(async()=>{{\n{code}\n"
                   f"await tick(); await tick();\nconst out=[];\n{script}\nconsole.log(JSON.stringify(out));\n}})();")
        done = subprocess.run(["node", "-"], input=program, capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_permission_card_shows_command_and_returns_ticket(self):
        def change(relay):
            relay["approval"].update(text="Claude Code · Bash", tr={}, options=["Allow", "Deny"],
                                     approve=dict(do="permission", request="one", message="echo  '<test>'"))
        for lang, label, deny in (("en", "Allow", "Deny"), ("tr", "İzin ver", "Reddet")):
            screen, sent = self.run_page('''
                go("chat"); out.push(text());
                await press("approve-"+data.relay.approval.id+"-no"); out.push(sent[0][1]);
                ''', lang, change, approval=True)
            for word in (label, deny, "Claude Code · Bash", "echo  '<test>'"):
                self.assertIn(word, screen)
            self.assertEqual((sent["action"], sent["request"], sent["text"]), ("answer", "one", "Deny"))

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_navigation_and_shortcuts_include_accounts_without_crowding_the_bar(self):
        out = self.run_page('''
            const nav=()=>document.querySelectorAll("nav button").map(n=>n.key);
            out.push(nav());
            for (let i=1;i<=9;i++) {
              listeners.keydown({key:String(i),target:body});
              out.push(tab);
            }
            listeners.keydown({key:"Escape",target:body});
            listeners.keydown({key:"ArrowLeft",target:find("tab-general"),preventDefault(){}});
            out.push(tab);
            location.hash="#units"; listeners.hashchange(); out.push(tab);
            data.relay=null; go("chat"); out.push(nav(),tab);
            go("codex"); out.push(tab);
            data.groups={}; render(); out.push(tab,!!find("todo-input"));''')
        self.assertEqual(out[0], ["tab-general", "tab-chat", "tab-managers", "tab-jobs", "tab-spend"])
        self.assertEqual(out[1:10], ["general", "chat", "managers", "jobs", "spend", "claude", "codex", "gemini", "todo"])
        self.assertEqual(out[10:], ["spend", "jobs", ["tab-general", "tab-jobs", "tab-spend"], "general", "codex", "general", True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_remaining_bars_use_known_readings_and_open_to_every_account(self):
        out = self.run_page('''
            const parts=n=>n.querySelector(".track").childNodes.map(s=>[parseFloat(s.style.width),s.style.props["--c"]]);
            const closed=find("general-codex");
            out.push(parts(find("general-claude"))[0][0],closed.textContent.includes("desk-2 · 60% expires in 18h"),
              closed.textContent.includes("1/6 full"),closed.querySelectorAll(".signals span").length,!!closed.querySelector(".readings"));
            await press("expand-general-codex");
            out.push(find("general-codex").querySelectorAll(".readings .provider").length);
            await press("fold-general-codex"); out.push(!!find("general-codex").querySelector(".readings"));
            go("claude");
            const rows=document.querySelectorAll(".readings .provider");
            out.push(rows.map(n=>parts(n)[0][0]),$(".quota-toggle").textContent.includes("72%"));
            const group=data.groups.claude;
            group[0].windows.five_hour.pct=null;
            group[1].windows.five_hour.held=90;
            const meter=windowMeter(group,"five_hour");
            out.push(parts(meter).map(p=>p[0]),meter.textContent);
            group[1].windows.five_hour.pct=null;
            out.push(windowMeter(group,"five_hour").textContent);
            go("jobs"); out.push(text().includes("$"),!!$(".job .track"),text().includes("late"));
            await press("view-board"); out.push(!!$(".board"),text().includes("expected"));
            await press("job-login"); out.push(text().includes("$1.42"));
            await press("back"); out.push(!!$(".board"));''')
        self.assertEqual(out[:10], [72, True, True, 12, False, 6, False, [92, 52], True, [0]])
        self.assertIn("1/2 read", out[10])
        self.assertIn("no reading", out[11])
        self.assertEqual(out[12:], [False, True, True, True, True, True, True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_every_page_opens_with_its_answer(self):
        script = '''const top=()=>$("h1").textContent;
            go("jobs"); out.push(top());
            data.jobs=data.jobs.filter(j=>j.kind!=="waiting"); for (const j of data.jobs) j.elapsed=1; render(); out.push(top());
            data.jobs=[]; render(); out.push(top());
            go("spend"); out.push(top().includes("510"));
            data.spend=null; render(); out.push(top());
            go("general"); out.push(top());
            for (const a of data.groups.codex) for (const w of Object.values(a.windows)) w.pct=100;
            data.groups.codex.forEach((a,i)=>{ a.windows.five_hour.reset=600*(i+1); a.windows.weekly.reset=7200*(9-i) });
            render(); out.push(find("pool-codex").textContent);
            for (const a of Object.values(data.groups).flat()) for (const w of Object.values(a.windows)) Object.assign(w,{pct:20,age:99999});
            render(); out.push(top());
            data.groups={}; render(); out.push(top(),!!find("read-quota"));'''
        english, turkish = self.run_page(script), self.run_page(script, "tr")
        self.assertEqual(english[:6], ["1 job waits for you and 2 are late.", "Everything is on time.", "Jobs", True, "Spend",
                                       "8 of 9 accounts have room."])
        self.assertEqual(turkish[:6], ["1 iş seni bekliyor, 2 iş gecikti.", "Her şey zamanında.", "İşler", True, "Harcama",
                                       "9 hesaptan 8 tanesinde yer var."])
        # An account works again when both of its used-up windows have opened, here the last one after 7200*4 seconds.
        self.assertIn("Opens in 8h", english[6])
        self.assertIn("8 sa sonra açılır", turkish[6])
        self.assertEqual(english[7:], ["The readings are old. Update the quotas.", "No quota accounts yet", True])
        self.assertEqual(turkish[7:], ["Ölçümler eski. Kotaları güncelle.", "Henüz kota hesabı yok", True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_quota_button_asks_once_and_shows_what_changed(self):
        out = self.run_page('''data.demo=false; answer=[true,{message:"Reading the quota of every account."}];
            const asker=()=>find("read-quota");
            const firstTap=readQuota(), secondTap=readQuota(); out.push(asker().getAttribute("aria-busy"),asker().textContent);
            await firstTap; await secondTap; out.push(sent.map(([route])=>route),$("#toast").textContent);
            DATA.reading=true; await load(); out.push(asker().getAttribute("aria-busy"));
            DATA.reading=false; for (const a of DATA.groups.claude) a.windows.five_hour.pct+=10;
            await load(); out.push(asker().getAttribute("aria-busy"),$(".read-status").textContent.includes("Checked just now"),
              find("general-claude").textContent.includes("−10"));
            answer=[false,{message:"Not now."}]; await readQuota(); out.push(asker().getAttribute("aria-busy"),$("#toast").textContent);
            go("claude"); out.push(!!asker()); go("chat"); sheet("quota"); out.push(!!asker());''')
        self.assertEqual(out, ["true", "Reading…All accounts", ["quota"], "Reading the quota of every account.", "true",
                               "false", True, True, "false", "Not now.", True, True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_missing_readings_promise_nothing(self):
        out = self.run_page('''const top=()=>$("h1").textContent, all=()=>Object.values(data.groups).flat();
            go("general"); data.advice.en.general=""; data.groups.claude[0].windows.weekly=null; data.groups.claude[0].ending=true;
            data.groups.claude[1].windows.five_hour.pct=null; render();
            out.push(top(),find("general-claude").textContent.includes("expires"));
            go("claude"); out.push(!!$(".readings .expiry")); go("general");
            for (const a of data.groups.codex) { a.full=true; for (const w of Object.values(a.windows)) Object.assign(w,{pct:100,reset:1800}) }
            render(); out.push(find("pool-codex").textContent.includes("Opens in 30m"),find("pool-codex").getAttribute("aria-label").includes("Opens in 30m"));
            data.groups.codex[3].windows.weekly.reset=null; render(); out.push(find("pool-codex").textContent.includes("Opens in"));
            for (const a of all()) for (const w of Object.values(a.windows)) if (w) Object.assign(w,{pct:20,age:99999});
            data.groups.claude[1].windows.weekly.age=1; render(); out.push(top());
            data.jobs=data.jobs.filter(j=>j.kind==="running").slice(0,1); data.jobs[0].expected=null; go("jobs"); out.push(top());''')
        self.assertEqual(out, ["At least 6 of 9 accounts have room.", False, False, True, True, False,
                               "The readings are old or incomplete. Update the quotas.", "1 job is running."])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_quick_reading_or_an_older_server_does_not_keep_the_button_busy(self):
        out = self.run_page('''data.demo=false; answer=[true,{message:"ok"}]; delete DATA.reading; delete data.reading;
            const busy=()=>find("read-quota").getAttribute("aria-busy");
            await readQuota(); out.push(busy()); await load(); out.push(busy());
            comparisonTimer=null; askedRead=Date.parse(data.time); await load(); out.push(busy());
            DATA.time=new Date(Date.parse(data.time)+3000).toISOString(); await load(); out.push(busy());''')
        self.assertEqual(out, ["true", "false", "true", "false"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_focus_returns_after_a_choice(self):
        out = self.run_page('''go("chat"); const at=()=>document.activeElement.key;
            await press("relay-asks"); find("mode-ask").focus(); await press("mode-ask"); out.push(at());
            answer=[true,{message:"ok"}]; await press("relay-asks"); find("mode-auto").focus(); await press("mode-auto"); out.push(at());
            go("managers"); find("mode-auto").focus(); await press("mode-auto"); out.push(at());
            data.demo=false; data.api={accounts:[]}; go("api"); out.push(at());''')
        self.assertEqual(out, ["relay-asks", "relay-asks", "mode-auto", "accounts-back"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_clock_runs_while_selected_and_only_a_new_snapshot_restarts_it(self):
        out = self.run_page('''
            go("chat");
            const word=$(".ask p"), start=received, first=reading;
            select(word,"invoice");
            const at=ms=>new Date(first+ms).toLocaleTimeString(lang,{hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
            const check=(elapsed,expected,live=true)=>{
              Date.now=()=>start+elapsed;
              tickClock();
              const text=(live ? "live " : "Last update ")+at(expected);
              out.push($("#status").textContent===text && $(".chat-clock").textContent===text);
            };
            check(1000,1000); check(7900,7900); await load(); check(8000,0,false);
            DATA.time=new Date(first+10000).toISOString(); Date.now=()=>start+10000;
            DATA.relay.question=null; await load(); check(11000,11000);
            listeners.offline(); check(12000,10000,false);
            out.push(word===$(".ask p"),selected.anchorNode===word);''')
        self.assertEqual(out, [True] * 7)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_overview_question_and_disclosures_survive_a_refresh(self):
        out = self.run_page('''
            out.push($(".question").textContent);
            await press("relay-hint"); out.push(tab,$(".ask p").textContent,$(".log").textContent.includes("Sonuç"));
            go("managers"); const arrows=()=>!!find("up-claude:second");
            out.push(arrows()); await press("reorder"); await load(); out.push(arrows()); await press("reorder"); out.push(arrows());
            go("general"); const task=()=>!!find("todo-1-done");
            out.push(!!find("todo-1-start"),task()); await press("todo-1-more"); await load(); out.push(task());
            await press("todo-1-more"); out.push(task());''', "tr",
                            change=lambda r: r["question"].update(text="Sonuç hazır.\n**Devam edeyim mi?**", tr={}))
        self.assertEqual(out, ["Devam edeyim mi?", "chat", "Devam edeyim mi?", True,
                               False, True, False, True, False, True, False])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_order_note_and_account_controls_in_both_languages(self):
        page = '''
            innerWidth=375; go("managers");
            answer=[true,{message:"Saved."}]; await press("automatic");
            out.push(text().includes(lang==="tr" ? "Otomatik" : "Automatic"),!!find("reorder"));
            data.relay.automatic=true; go("managers");
            out.push(find("automatic").getAttribute("aria-checked")==="true",!!find("reorder"),text().includes(lang==="tr" ? "o an en uygun hesaba" : "to the best account"));
            data.relay.automatic=false; go("managers");
            await press("edit-codex:work");
            const limit=find("limit-codex:work");
            out.push(limit.childNodes.map(n=>n.value));
            const row=data.relay.candidates[0];
            row.limit=15;
            await limit.oninput({target:{value:"15"}});
            await find("target-codex:work").oninput({target:{value:"claude:second"}});
            await find("limit-codex:work").oninput({target:{value:"0"}});
            out.push(sent.map(pair=>pair[1]));'''
        for lang in ("en", "tr"):
            *seen, limits, actions = self.run_page(page, lang)
            self.assertEqual(seen, [True, True, True, False, True])
            self.assertEqual(limits, [0, 5, 10, 15, 20, 30, 50])
            self.assertEqual(actions, [dict(action="automatic", on=True), dict(action="limit", pool="codex:work", limit=15, target=""),
                                       dict(action="limit", pool="codex:work", limit=15, target="claude:second"),
                                       dict(action="limit", pool="codex:work", limit=0, target="")])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_managers_name_both_quotas(self):
        page = """
            go("managers");
            const note=pool=>find("manager-"+pool).textContent;
            out.push(note("codex:work"),note("claude:main"),find("route-current").textContent);
            const row=data.relay.candidates[0];
            row.windows=[{window:"five_hour",own:false,pct:null,reset:null},{window:"weekly",own:false,pct:20,reset:null},
              {window:"weekly",own:true,pct:90,reset:null}];
            render();
            out.push(note("codex:work"));
            row.windows=[]; render();
            out.push(note("codex:work"));
        """
        for lang, (five, week, left, one) in {"en": ("5h", "Week", "left:", "66% left"),
                                              "tr": ("5 saat", "Hafta", "kalan:", "%66 kaldı")}.items():
            pct = (lambda n: f"%{n}") if lang == "tr" else (lambda n: f"{n}%")
            work, full, route, own, single = self.run_page(page, lang)
            self.assertIn(f"{left}{five}{pct(82)}{week}{pct(66)}", work)
            self.assertNotIn(one, work)
            self.assertIn(f"{left}{five}{pct(3)}{week}{pct(39)}", full)
            for words in (five + pct(82), week + pct(66)):
                self.assertIn(words, route)
            self.assertIn(f"{left}{five}–{week}{pct(80)}Astra 6.3 · {week}{pct(10)}", own)
            self.assertIn(one, single)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_project_list_is_as_wide_as_the_chosen_name(self):
        page = """
            choices={a:"Quebee",b:"a-much-longer-project-name"}; current="a"; render();
            const shown=()=>$("#project").childNodes[0].getAttribute("data-name");
            out.push(shown()); current="b"; render(); out.push(shown());
            choices={a:"Quebee"}; render(); out.push($("#project").childNodes[0].getAttribute("data-name") ?? null);
        """
        self.assertEqual(self.run_page(page), ["Quebee", "a-much-longer-project-name", None])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_api_manager_controls_and_cost(self):
        page = """
            data.demo=false;
            data.api={accounts:[],store:"file",providers:{DeepSeek:"example.invalid"}};
            const row=data.relay.candidates[0];
            Object.assign(row,{api:true,on:false,model:"one",models:[["one","One"]],effort:"default",efforts:["default"]});
            go("managers");
            const account=()=>find("manager-"+row.pool);
            const note=lang==="tr" ? "API hesabının parasını" : "Costs money";
            out.push(account().textContent.includes(note),account().textContent.includes("API"),!!find("add-api"),
              !find("model-"+row.pool),!find("effort-"+row.pool));
            row.on=true;
            row.models.push(["two","Two"]);
            render();
            out.push(!account().textContent.includes(note),!!find("model-"+row.pool));
            await press("add-api");
            out.push(tab==="api",!!find("api-next"));
        """
        for lang in ("en", "tr"):
            self.assertEqual(self.run_page(page, lang), [True]*9)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_both_screens_in_both_languages(self):
        script = 'for (const tab of ["managers","chat"]) { go(tab); out.push(text()); }'
        managers, chat = self.run_page(script)
        for words in ("Hand over automatically when quota runs out", "Hand over now", "Second account", "Astra 6.3", "full until",
                      "sign in needed", "Ask me", "Approve for me", "Full access", "Next"):
            self.assertIn(words, managers)
        for words in ("Work manages now", "How should customers get their invoice?", "As a download", "4 steps", "Started a job", "+148", "Only four fields", "Avg. quota left", "Reply needed.",
                      "search-index"):
            self.assertIn(words, chat)
        turkish = self.run_page(script, "tr")
        for words in ("Kota bitince otomatik devret", "Şimdi devret", "giriş gerekli", "Bana sor", "Benim yerime onayla", "Tam yetki", "Sıradaki"):
            self.assertIn(words, turkish[0])
        for words in ("Müşteriler faturalarını nasıl alsın?", "İndirerek", "4 adım", "İş verdi", "Ort. kalan kota", "Bana sor", "Yalnızca dört alan"):
            self.assertIn(words, turkish[1])
        for page in (managers, chat, *turkish):
            self.assertNotRegex(page, r"undefined|null|NaN|\[object|gpt-|claude-|gemini-|codex:")

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_visible_chat_follows_the_new_message_and_ignores_older_snapshots(self):
        out = self.run_page('''go("chat"); data.demo=false;
            const pending={...data.relay,phase:"watching",question:null,read:0,at:data.relay.at+1,
              chat:[{id:42,at:data.time,text:"go",place:"panel",kind:"message",from:"user"}]};
            const reply={...pending,at:pending.at+1,chat:[...pending.chat,{id:43,at:data.time,text:"early",from:"manager",kind:"message"}]};
            answer=[true,{relay:pending,message:"Sent."}];
            pages.push({at:reply.at,chat:reply.chat});
            await changeRelay({action:"say",text:"go",now:false}); await tick();
            await followReply(); await load();
            out.push(text().includes("early"),transcript.map(r=>r.id));
            await changeRelay({action:"say",text:"go",now:false});
            out.push(transcript.map(r=>r.id));
            data.relay=pending; data.demo=false; document.hidden=true; await followReply();
            document.hidden=false; pending.chat[0].at=new Date(Date.parse(data.time)-65000).toISOString();
            await followReply(); out.push(reads);''')
        self.assertEqual(out, [True, [42, 43], [42, 43], ["42"]])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_account_in_use_stands_above_the_order_and_comes_back(self):
        out = self.run_page('''data.demo=false; data.relay.automatic=false;
            const rows=data.relay.candidates, second=rows[1]; data.relay.manager.pool=second.pool;
            const steps=[]; go("managers"); reordering=true; render();
            const list=()=>rows.map(r=>[r,find("manager-"+r.pool)]);
            out.push(list().filter(([r,n])=>n).length===rows.length, !find("use-"+second.pool), !!find("use-"+rows[0].pool),
              !find("up-"+second.pool), find("manager-"+rows[0].pool).textContent.startsWith("1"),
              find("manager-"+rows[2].pool).textContent.startsWith(rows[2].on ? "2" : "–"));
            await press("down-"+rows[0].pool); out.push(sent.at(-1)[1].step);
            data.relay.manager.pool=rows[0].pool; render();
            out.push(!!find("use-"+second.pool), !find("use-"+rows[0].pool));''')
        self.assertEqual(out, [True, True, True, True, True, True, 2, True, True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_manager_can_be_left_and_refreshed_after_its_work(self):
        out = self.run_page('''go("chat"); relayMore=true; render(); out.push(text());
            for (const client of ["claude","codex"]) {
              data.relay.candidates.find(r=>r.pool===data.relay.manager.pool).client=client;
              data.relay.context={used:9000,window:1000000,limit:300000};
              const drawn=quotaSheet().filter(Boolean).map(n=>n.textContent).join(" "); out.push(drawn);
            }''', change=lambda relay: relay.update(phase="finished", question=None))
        self.assertIn("Hand over now", out[0])
        for sheet in out[1:]:
            for words in ("Manager", "My own chat", "Refresh now"):
                self.assertIn(words, sheet)
        self.assertIn("Compact", out[1])
        self.assertNotIn("Compact", out[2])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_own_chat_delivery_changes_without_a_new_row(self):
        def own(relay):
            relay.update(phase="watching", question=None, read=0, chat=[
                dict(id=42, at=base.READ, text="Hello", place="panel", kind="message", **{"from": "user"})],
                delivery=dict(client="claude", delivered=0, wait="busy"))
        script = '''go("chat"); out.push(text());
            DATA.relay.at++; DATA.relay.delivery.delivered=42; await load(); out.push(text(),find("relay-asks").hidden);'''
        for lang, title, wait, done in (("en", "Your chat in Claude Code", "waiting · the chat is working", "delivered"),
                                        ("tr", "Claude Code'daki sohbetin yönetiyor", "bekliyor · sohbet çalışıyor", "iletildi")):
            first, second, hidden = self.run_page(script, lang, own)
            self.assertTrue(hidden)
            self.assertIn(title, first)
            self.assertIn(wait, first)
            self.assertNotIn(wait, second)
            self.assertIn(done, second)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_panel_says_when_claude_takes_no_approval_from_it(self):
        script = '''go("chat"); out.push(text());
            DATA.relay.at++; DATA.relay.delivery.note=false; await load(); out.push(text());'''
        for lang, note in (("en", "give approvals in Claude Code"), ("tr", "onayları Claude Code'da ver")):
            first, second = self.run_page(script, lang, lambda relay: relay.update(
                phase="watching", question=None, chat=[], delivery=dict(client="claude", delivered=0, wait="wake", note=True)))
            self.assertIn(note, first)
            self.assertNotIn(note, second)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_no_open_work_is_not_announced_as_finished_work(self):
        script = '''go("chat"); out.push(text());'''
        for lang, quiet, done in (("en", "No work is open", "The work is finished"), ("tr", "Açık iş yok", "İş bitti")):
            shown, = self.run_page(script, lang, lambda relay: relay.update(phase="finished", question=None, chat=[]))
            self.assertIn(quiet, shown)
            self.assertNotIn(done, shown)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_first_use_has_one_button(self):
        out = self.run_page('''go("managers"); out.push(text().includes("When your quota ends"),Boolean(find("mode-ask")));
            answer=[true,{message:"Turned on."}]; await press("relay-on"); out.push(sent,$("#toast").textContent);
            go("chat"); out.push(find("relay-text").closest(".composer").hidden,Boolean(find("relay-open")));''',
                            change=lambda relay: relay.update(enabled=False, handover=False, phase="off", question=None))
        self.assertEqual(out, [True, False, [["relay", {"action": "on"}]], "Turned on.", True, True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_chat_and_the_handover_have_their_own_switch(self):
        steps = '''answer=[true,{message:"Saved."}];
            const shown=()=>["relay-chat","relay-off","relay-on","handover-off"].filter(key=>find(key)); go("managers"); out.push(shown());
            await press("handover-off"); data.relay.handover=false; render(); out.push(shown());
            await press("relay-off"); data.relay.enabled=false; data.relay.phase="off"; render(); out.push(shown());
            await press("relay-chat"); go("chat"); await press("relay-open"); out.push(sent.map(row=>row[1].action));'''
        self.assertEqual(self.run_page(steps), [["relay-off", "handover-off"], ["relay-off", "relay-on"], ["relay-chat", "relay-on"],
                                                ["chat", "off", "chat", "chat"]])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_every_state_of_the_relay_can_be_shown(self):
        for phase in ("watching", "running", "waiting", "stopped", "finished"):
            with self.subTest(phase=phase):
                managers, chat = self.run_page(
                    'for (const tab of ["managers","chat"]) { go(tab); out.push(text()); }',
                    change=lambda relay: relay.update(phase=phase, question=None, chat=[], manager=None, first=None, until=None,
                                                      health="failed", candidates=[]))
                self.assertIn("cannot reach your chat", chat)
                self.assertIn("No AI account was found", managers)
                self.assertNotRegex(managers + chat, r"undefined|null|NaN|\[object")

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_typing_survives_a_refresh_and_a_failure(self):
        out = self.run_page('''go("chat"); const field=find("relay-text"); field.focus();
            field.value="My own answer"; field.oninput({target:field});
            DATA.relay.at+=1; DATA.relay.question=null; DATA.relay.chat.push({id:90,at:DATA.time,from:"manager",kind:"message",text:"New"});
            await load(); out.push(find("relay-text")===field,document.activeElement===field,field.value,text().includes("New"));
            await press("relay-send"); out.push(sent.length,$("#toast").textContent);
            await press("relay-send"); out.push(field.value,$("#toast").className);
            answer=[false,{message:"No."}]; await press("relay-send"); out.push(field.value,$("#toast").textContent);
            answer=[true,{message:"Sent."}]; await press("relay-now"); out.push(field.value,sent.map(row=>row[1]));''')
        # An answer to a question that has closed is not sent as something else without a word.
        self.assertEqual(out[:6], [True, True, "My own answer", True, 0,
                                   "The question is closed. Send again to send this as a message."])
        self.assertEqual(out[6:11], ["My own answer", "bad", "My own answer", "No.", ""])
        self.assertEqual(out[11], [{"action": "say", "text": "My own answer", "now": now} for now in (False, False, True)])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_editing_a_message_folds_what_came_after_it(self):
        out = self.run_page('''go("chat"); const field=find("relay-text");
            field.value="Half a thought"; field.oninput({target:field});
            await press("edit-3"); out.push(field.value,draftQuotes[0].id,document.activeElement===field);
            await press("remove-edit"); out.push(field.value,draftQuotes.length);
            await press("edit-3"); draftEdit=null; readDraft(); out.push(draftEdit.id,draftBefore);
            field.value="Please keep it short."; field.oninput({target:field});
            answer=[false,{message:"No."}]; await press("relay-send"); out.push(draftEdit.id,field.value);
            answer=[true,{message:"Sent."}]; await press("relay-send"); out.push(sent.at(-1)[1],draftEdit,field.value);
            DATA.relay.at++; DATA.relay.question=null;
            DATA.relay.chat.push({id:11,at:DATA.time,from:"user",kind:"message",text:"Please keep it short.",edit:3,place:"panel"});
            await load(); const rows=$(".log").childNodes, fold=find("edited-11");
            out.push(rows.indexOf(fold),rows.indexOf(find("message-11")),fold.textContent.includes("I will. Only the fields"),
              Boolean(find("message-2").closest(".edited")));
            DATA.relay.at++; DATA.relay.chat.push({id:12,at:DATA.time,from:"user",kind:"message",text:"Shorter.",edit:11,place:"panel"});
            await load(); out.push(document.querySelectorAll(".edited").length,find("edited-12").textContent.includes("Please keep it short."));''')
        self.assertEqual(out[:9], ["Please keep the page simple.", 2, True, "Half a thought", 0, 3, "Half a thought", 3,
                                   "Please keep it short."])
        self.assertEqual(out[9], {"action": "say", "text": "Please keep it short.", "now": True, "edit": 3,
                                  "quote": {"id": 2, "text": "The checkout page is being built now."}})
        self.assertEqual(out[10:12], [None, "Half a thought"])
        self.assertEqual(out[12:], [2, 3, True, False, 1, True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_question_takes_one_tap_or_free_text(self):
        out = self.run_page('''go("chat"); answer=[true,{message:"Answer sent."}]; await press("option-10-1");
            const field=find("relay-text"); field.value="Neither"; field.oninput({target:field}); await press("relay-send");
            out.push(...sent.map(row=>row[1]));''', "tr")
        self.assertEqual(out, [{"action": "answer", "to": 10, "text": "As a download"}, {"action": "answer", "to": 10, "text": "Neither"}])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_selection_survives_updates_and_the_phone_losing_it_on_tap(self):
        out = self.run_page('''flowHeight=2000; go("chat");
            const original=find("message-2"), part=original.all().find(n=>n.matches("p")).firstChild;
            const pill=find("relay-quote"), field=find("relay-text");
            select(part,"checkout page");
            out.push(pill.textContent,pill.hidden,pill.closest(".chat")===field.closest(".chat"),!pill.closest(".flow"));
            select(part,"two messages",find("message-4").lastChild);
            out.push(pill.hidden);
            select($(".steps pre"),"not a message"); out.push(pill.hidden);
            fine=false; select(part,"checkout page"); out.push(!pill.hidden,pill.parent.parent.childNodes.indexOf(pill.parent));
            scrolls=[]; flowHeight+=250; DATA.relay.at++; DATA.relay.chat.shift();
            DATA.relay.chat.push({id:11,at:DATA.time,from:"manager",kind:"message",text:"News"});
            await load(); fit(); render(); fit();
            out.push([...scrolls],selected.anchorNode===part,find("message-2")===original,pill.hidden);
            pill.onpointerdown({preventDefault(){}}); select(null); await press("relay-quote");
            out.push(document.activeElement===find("quote-reply"),$(".quote-editor .quote").textContent);
            await press("quote-add");
            out.push(pill.hidden,document.activeElement===field,$(".box .quote").textContent);
            await press("relay-send"); out.push(sent.length);
            field.value="Which one?"; field.oninput({target:field});
            draftQuotes=[]; readDraft(); render(); out.push($(".box .quote").textContent);
            answer=[false,{message:"No"}]; await press("relay-send"); out.push(Boolean($(".box .quote")));
            answer=[true,{message:"Sent"}]; await press("relay-send");
            out.push(sent.at(-1)[1],Boolean($(".box .quote")),field.value,Object.keys(stored).length);''')
        self.assertEqual(out[:12], ["Quote", False, True, True, True, True, True, 2, [], True, True, False])
        self.assertTrue(out[12])
        self.assertRegex(out[13], r"Manager · .*\d\d:\d\dcheckout page")
        self.assertEqual(out[14:20], [True, True, "“checkout page”×", 0, "“checkout page”×", True])
        self.assertEqual(out[20:], [dict(action="answer", text="Which one?", to=10, quote=dict(id=2, text="checkout page")),
                                    False, "", 0])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_an_answer_can_hold_a_table(self):
        out = self.run_page(r'''const nodes=markdown("Quota\n| Pool | Week |\n|---|:-:|\n| **Claude** | 5 \\| 6 |\n| Codex | |\nDone **`a` b** [a.txt](a.txt) [b](c)\n| no table |");
            out.push(nodes.map(node=>node.nodeName), nodes[1].firstChild.childNodes.map(row=>row.childNodes.map(cell=>cell.nodeName+":"+cell.textContent)),
              nodes[2].textContent);''')
        self.assertEqual(out, [["P", "DIV", "P"], [["TH:Pool", "TH:Week"], ["TD:Claude", "TD:5 | 6"], ["TD:Codex", "TD:"]],
                               "Done a b a.txt [b](c)\n| no table |"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_chat_shows_what_the_app_shows_after_an_undone_rewind(self):
        out = self.run_page('''const rows=[1,2,3,4,5,6,7,8].map(id=>({id,at:DATA.time,from:id%2 ? "user" : "manager",kind:"message",text:"t"+id,place:"chat"}));
            const shown=count=>messageRows(rows.slice(0,count)).map(node=>node.number || node.lastChild.childNodes.length+" folded");
            Object.assign(rows[4],{edit:1,after:0}); out.push(shown(6));
            Object.assign(rows[6],{edit:5,after:4}); out.push(shown(8));
            rows.push({...rows[0],id:9,edit:7,place:"panel"}); out.push(shown(9));''')
        self.assertEqual(out, [["4 folded", 5, 6], [1, 2, 3, 4, "2 folded", 7, 8], [1, 2, 3, 4, "4 folded", 9]])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_every_quote_joins_the_ones_before_it(self):
        out = self.run_page('''go("chat"); const field=find("relay-text"), shown=()=>document.querySelectorAll(".box .quote").length;
            const mine=find("message-3").all().find(n=>n.hasAttribute("data-message"));
            const theirs=find("message-2").all().find(n=>n.matches("p")).firstChild;
            field.value="Bunlar?"; field.oninput({target:field});
            await addPassage(mine,"Please"); await addPassage(theirs,"checkout page"); await addPassage(mine,"keep"); await addPassage(mine,"keep");
            out.push(shown(),field.value);
            await press("remove-quote-1"); out.push(draftQuotes.map(quote=>quote.text));
            draftQuotes=[]; readDraft(); render(); out.push(shown());
            listeners.keydown({key:"Escape",target:field}); out.push(draftQuotes.map(quote=>quote.text));
            await addPassage(theirs,"checkout page");
            stored[Object.keys(stored)[0]]=JSON.stringify(["Eski",null,{id:3,text:"keep"}]); readDraft(); out.push(draftQuotes.length);
            draftQuotes=Array.from({length:10},(_,i)=>({id:2,text:"part "+i})); render();
            select(mine,"Please"); await press("relay-quote"); out.push(shown());
            draftQuotes=[]; readDraft(); render(); await addPassage(theirs,"checkout page");
            DATA.relay.at++; DATA.relay.question=null;
            DATA.relay.chat.push({id:11,at:DATA.time,from:"user",kind:"message",text:"Two",place:"panel",
              quote:[{id:2,text:"checkout",from:"manager",at:DATA.time},{id:3,text:"Please",from:"user",at:DATA.time}]});
            await load(); out.push(find("message-11").all().filter(n=>n.matches(".quote")).length,Boolean(find("quote-11-1")));
            answer=[true,{message:"Ok"}]; await press("edit-11"); out.push(shown());
            await press("relay-send"); out.push(sent.at(-1)[1].quote,shown());''', "tr")
        self.assertEqual(out[:6], [3, "Bunlar?", ["Please", "keep"], 2, ["Please"], 1])
        self.assertEqual(out[6:10], [10, 2, True, 3])  # With the card about the edit.
        self.assertEqual(out[10:], [[dict(id=2, text="checkout"), dict(id=3, text="Please")], 0])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_reply_draft_and_general_message(self):
        out = self.run_page('''go("chat"); const field=find("relay-text");
            await addPassage(find("message-2").querySelector("p"),"checkout page","  Keep it  ");
            field.value="Thanks"; field.oninput({target:field});
            draftQuotes=[]; relayDraft=""; readDraft(); render();
            out.push(find("quote-draft").textContent,relayDraft);
            await press("quote-draft"); out.push(find("quote-reply").value);
            await press("quote-add"); answer=[true,{message:"Sent"}]; await press("relay-send");
            out.push(sent[0][1],Object.keys(stored).length);
            DATA.relay.at++; DATA.relay.chat.push({id:11,at:DATA.time,from:"user",kind:"message",text:"Thanks",
              quote:[sent[0][1].quote,{id:3,text:"simple",reply:"I agree"}]});
            await load(); const parts=find("message-11").querySelector(".text").childNodes;
            out.push(parts.map(n=>n.textContent),parts[1].getAttribute("data-message"));
            await addPassage(parts[1],"Keep it"); out.push(draftQuotes[0].id);
            await press("edit-11"); await press("quote-draft-1"); out.push(find("quote-reply").value);
            await press("quote-add"); await press("relay-send"); out.push(sent[1][1].quote);''',
                            change=lambda relay: relay.update(question=None))
        quote = dict(id=2, text="checkout page", reply="Keep it")
        self.assertEqual(out[:5], ["“checkout page”Replied", "Thanks", "Keep it",
                                   dict(action="say", text="Thanks", now=False, quote=quote), 0])
        self.assertEqual(out[5:], [["Quotecheckout page", "Keep it", "Quotesimple", "I agree", "Thanks"],
                                   "11", 11, "I agree", [quote, dict(id=3, text="simple", reply="I agree")]])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_only_replies_answer_a_question_without_changing_the_draft_on_failure(self):
        out = self.run_page('''go("chat"); const part=$(".ask p");
            await addPassage(part,"first","One"); await addPassage(part,"second","Two");
            await addPassage(part,"third","  ");
            out.push($(".composer").matches(".typed"));
            answer=[false,{message:"No"}]; await press("relay-send");
            out.push(draftQuotes.map(q=>[q.text,q.reply]),sent[0][1]);
            answer=[true,{message:"Ok"}]; await press("relay-send");
            out.push(sent[1][1],draftQuotes.length,$(".composer").matches(".typed"));
            await addPassage(part,"last","Only one"); await press("relay-send"); out.push(sent[2][1]);''')
        payload = dict(action="answer", to=10, text="Two", quote=[
            dict(id=10, text="first", reply="One"), dict(id=10, text="third"), dict(id=10, text="second")])
        self.assertEqual(out, [True, [["first", "One"], ["second", "Two"], ["third", None]], payload, payload, 0, False,
                               dict(action="answer", to=10, text="Only one", quote=dict(id=10, text="last"))])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_reply_editor_survives_a_refresh_and_handles_enter_escape_and_taps(self):
        out = self.run_page('''go("chat"); const part=$(".ask p"), field=find("relay-text");
            window.CSS={highlights:new Map()}; window.Highlight=class {};
            innerWidth=320; select(part,"invoice"); out.push(find("relay-quote").style.left);
            await press("relay-quote"); const input=find("quote-reply"), card=input.closest(".quote-editor");
            out.push(card.getAttribute("role"),input.placeholder,window.CSS.highlights.size,find("quote-remove").hidden);
            input.value="First line"; input.oninput(); DATA.relay.at++;
            DATA.relay.question={...DATA.relay.question,id:77}; await load(); render();
            listeners.click({target:field});
            out.push(find("quote-reply")===input,input.value,document.activeElement===input,card.hidden);
            const enter=shiftKey=>listeners.keydown({target:input,key:"Enter",shiftKey,preventDefault(){}});
            enter(true); fine=false; enter(false); out.push(draftQuotes.length);
            visualViewport={width:320,height:200,offsetTop:10}; keyboard();
            out.push(card.style.maxWidth,parseFloat(card.style.top)+card.offsetHeight<=210);
            fine=true; enter(false); out.push(draftQuotes[0].reply,card.hidden,window.CSS.highlights.size,document.activeElement===field);
            await press("relay-send"); out.push(sent.length);
            await press("quote-draft"); input.value="Change"; listeners.keydown({target:input,key:"Escape"});
            out.push(draftQuotes[0].reply,card.hidden);
            select($(".ask p"),"other"); await press("relay-quote"); listeners.click({target:field}); out.push(card.hidden);''')
        self.assertEqual(out, ["212px", "dialog", "Reply to this", 1, True, True, "First line", True, False, 0,
                               "304px", True, "First line", True, 0, True, 0, "First line", True, True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_edit_and_remove_at_the_quote_and_reply_limits(self):
        out = self.run_page('''go("chat"); const part=$(".ask p");
            for (let i=0;i<10;i++) await addPassage(part,"part "+i,"old");
            select(part,"extra"); await press("relay-quote"); out.push($(".quote-editor").hidden,draftQuotes.length);
            select(part,"part 1"); await press("relay-quote"); const input=find("quote-reply");
            out.push(input.placeholder,input.value,find("quote-add").getAttribute("aria-label"),find("quote-remove").hidden);
            input.value="😀".repeat(2001); await press("quote-add"); out.push($(".quote-editor").hidden,draftQuotes[1].reply);
            input.value="😀".repeat(2000); await press("quote-add");
            out.push(draftQuotes.length,Array.from(draftQuotes[1].reply).length,find("quote-draft-1").textContent);
            await press("quote-draft-1"); input.value=" "; await press("quote-add"); out.push("reply" in draftQuotes[1]);
            await press("quote-draft"); await press("quote-remove"); out.push(draftQuotes.length,draftQuotes[0].text);
            await press("remove-quote-1"); out.push(draftQuotes[1].text);''', "tr")
        self.assertEqual(out, [True, 10, "Bu bölüme yanıt yaz", "old", "Ekle", False, False, "old", 10, 2000,
                               "“part 1”Yanıtlı", False, 9, "part 1", "part 3"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_question_and_user_quotes_draft_close_and_now(self):
        out = self.run_page('''go("chat"); const pill=find("relay-quote"), field=find("relay-text");
            select($(".ask p").firstChild,"faturalarını"); out.push(pill.textContent); select(null); out.push(pill.hidden);
            select($(".ask p").firstChild,"faturalarını"); await press("relay-quote");
            const heading=$(".quote-editor b").textContent; await press("quote-add"); out.push(draftQuotes[0].id,heading);
            listeners.keydown({key:"Escape",target:field}); out.push(draftQuotes.length,Object.keys(stored).length);
            const mine=find("message-3").all().find(n=>n.hasAttribute("data-message"));
            select(mine,"Please"); await press("relay-quote"); out.push($(".quote-editor b").textContent); await press("quote-add");
            await press("remove-quote"); out.push(draftQuotes.length);
            await addPassage(mine,"Please");
            await addPassage($(".ask p"),"😀 ".repeat(499)+"word");
            const long=draftQuotes.at(-1).text;
            out.push(document.querySelectorAll(".box .quote").length,Array.from(long).length,long.slice(-1));
            answer=[true,{message:"Ok"}]; await press("option-10-0"); out.push(sent[0][1].quote.map(quote=>quote.id));
            DATA.relay.at++; DATA.relay.question=null; await load();
            for (const key of ["relay-send","relay-now"]) {
              await addPassage(mine,"Please");
              field.value="Bak"; field.oninput({target:field}); await press(key);
            }
            out.push(sent.slice(1).map(pair=>pair[1]));''', "tr")
        self.assertEqual(out[:3], ["Alıntıla", True, 10])
        self.assertTrue(out[3].startswith("Yönetici · "))
        self.assertEqual(out[4:6], [0, 0])
        self.assertTrue(out[6].startswith("Sen · "))
        self.assertEqual(out[7:12], [0, 2, 998, "…", [3, 10]])
        self.assertEqual(out[12], [dict(action="say", text="Bak", now=now, quote=dict(id=3, text="Please"))
                                   for now in (False, True)])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_history_keeps_the_top_row_and_jumps_to_an_unloaded_original(self):
        out = self.run_page('''const row=id=>({id,from:"manager",at:DATA.time,kind:"message",text:"Line "+id});
            DATA.relay.question=null; DATA.relay.at++;
            DATA.relay.chat=Array.from({length:200},(_,i)=>row(i+204));
            const reply={...row(404),from:"user",text:"Explain",quote:{id:1,text:"Line 1"},source:row(1)};
            pages=[{chat:Array.from({length:200},(_,i)=>row(i+4)),more:true},{chat:[row(1),row(2),row(3)],more:false}];
            await load(); flowHeight=50000; go("chat");
            const first=find("message-204"); flowTop=0; scrolls=[];
            listeners.scroll({target:$(".flow")}); listeners.scroll({target:$(".flow")}); await tick();
            out.push([...reads],first===find("message-204"),flowTop,first.getBoundingClientRect().top);
            DATA.relay.chat.shift(); DATA.relay.chat.push(reply); DATA.relay.at++; await load();
            out.push(first===find("message-204"),Boolean(find("message-4")),flowTop,find("message-404").textContent);
            await press("quote-404"); out.push(jumped.getAttribute("data-message"),find("message-1").hasAttribute("data-marked"));
            flowTop=0; listeners.scroll({target:$(".flow")}); await tick(); out.push(reads,document.querySelectorAll(".message").length);''',
                            change=lambda relay: relay.update(chat=[]))
        self.assertEqual(out[:7], [["history?before=204"], True, 20000, 0, True, True, 20000])
        self.assertRegex(out[7], r"Manager · .*Line 1Explain")
        self.assertEqual(out[8:], ["1", True, ["history?before=204", "history?before=4"], 404])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_only_fresh_context_and_takeover_notices_become_dividers(self):
        script = '''go("chat"); out.push(document.querySelectorAll(".divider").map(n=>n.textContent),$(".message.notice").textContent);'''

        def notices(relay):
            for i, text in enumerate(("Context refreshed. The manager goes on from its handover note.",
                                      "Second account is managing the project now.")):
                relay["chat"].append(dict(relay["chat"][0], id=20 + i, text=text))

        for lang, title in (("en", "Context refreshed"), ("tr", "Bağlam tazelendi")):
            dividers, other = self.run_page(script, lang, notices)
            self.assertEqual(len(dividers), 2)
            self.assertTrue(dividers[0].startswith(title + " · "))
            self.assertTrue(dividers[1].startswith("Second account · "))
            self.assertIn("Astra 6.3", other)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_new_messages_scroll_only_a_reader_at_the_end(self):
        out = self.run_page('''flowHeight=2000; go("chat"); out.push(flowTop);
            const add=async()=>{DATA.relay.at+=1;
              DATA.relay.chat.push({id:DATA.relay.chat.length+50,at:DATA.time,from:"manager",kind:"message",text:"New"}); await load()};
            const real=patch; patch=(parent,children)=>{real(parent,children); if (parent===$("main")) flowHeight+=grow};
            let grow=200; flowHeight=1900; flowTop=1300; await add(); out.push(flowTop); grow=0;
            flowTop=150; await add(); out.push(flowTop);
            const kept=document.querySelectorAll(".message").slice(1);
            DATA.relay.chat.shift(); await add(); out.push(flowTop);
            out.push(kept.every((node,i)=>document.querySelectorAll(".message")[i]===node));
            scrolls=[]; flowTop=flowHeight-630; await load(); await load(); out.push(scrolls);''')
        # The oldest message is gone, so the text that the reader sees moves up by its height. The others stay the same nodes.
        # At last, a finger that is a little above the end is left alone while nothing is new.
        self.assertEqual(out, [1400, 1500, 150, 50, True, []])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_steps_report_and_choice_in_chat(self):
        report = "# Done\n1. One\n2. Two\n```\n**raw**\n```\nShall I go on?"
        out = self.run_page('''go("chat"); const all=s=>document.querySelectorAll(s);
            out.push(all(".steps").map(n=>n.textContent),all("ol li").length,all(".text pre")[0].textContent,$(".ask p").textContent);
            answer=[true,{message:"Saved."}]; find("relay-asks").onclick(); await press("mode-auto"); await press("relay-hold"); out.push(sent.map(row=>row[1]));
            const closed=()=>$(".sheet").hidden; out.push(closed()); find("relay-models").onclick(); out.push(closed());
            listeners.click({target:$("nav")}); out.push(closed());''',
                            change=lambda relay: (relay["question"].update(text=report, tr={}), relay.update(chat=[
                                dict(relay["chat"][4], ok=False, detail="It failed.")])))
        self.assertEqual(out[0], ["×Started a jobcheckout-pagedid not work›It failed."])
        self.assertEqual(out[1:4], [2, "**raw**", "Shall I go on?"])
        self.assertEqual(out[4], [{"action": "mode", "mode": "auto", "branch": "main"}, {"action": "control", "text": "pause"}])
        self.assertEqual(out[5:], [True, False, True])

    def test_model_level_speed_and_context_settings(self):
        self.serve(False)
        for fields in (dict(action="effort", pool="codex:work", effort="max"), dict(action="fast", pool="codex:work", on=True),
                       dict(action="adapt", on=True)):
            status, message, relay = self.act(**fields)
            self.assertEqual((status, message), (200, "Saved."))
        row = relay["candidates"][0]
        self.assertEqual((row["effort"], row["recommended"], row["fast"], relay["adapt"]), ("max", "high", True, True))
        self.assertEqual(relay["context"], {"used": 61_000, "window": 258_400, "limit": 206_720})
        for fields in (dict(action="effort", pool="codex:work"), dict(action="fast", pool="codex:work", on=1),
                       dict(action="adapt", on="yes")):
            self.assertEqual(self.act(**fields)[0], 400)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_full_access_is_confirmed_and_shows_its_time(self):
        out = self.run_page('''go("chat"); find("relay-asks").onclick(); find("mode-full").onclick(); out.push(sent.length,$(".confirm").textContent);
            answer=[true,{message:"Saved."}]; await press("mode-confirm"); out.push(sent[0][1],$(".sheet").hidden);
            DATA.relay.at+=1; DATA.relay.mode="full"; DATA.relay.until_full=new Date(Date.now()+7*3600000-60000).toISOString();
            await load(); out.push(find("relay-asks").textContent);''', "tr")
        self.assertEqual(out[0], 0)
        self.assertIn("8 saat boyunca sana sormadan", out[1])
        self.assertEqual(out[2:], [{"action": "mode", "mode": "full", "branch": "main"}, True, "Tam · 7 sa"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_permission_comes_before_the_question_and_only_its_buttons_answer_it(self):
        out = self.run_page('''go("chat"); out.push($(".ask").textContent,$("h1").textContent+$(".head small").textContent,$("nav .warn").textContent);
            answer=[true,{message:"Sent."}]; const field=find("relay-text"); field.value="Wait"; field.oninput({target:field});
            await press("relay-send"); await press("approve-11-yes"); out.push(sent.map(row=>row[1]));
            problem="offline"; render(); out.push($(".head small").textContent.slice(0,14),$(".live").hidden);''', "tr", approval=True)
        for words in ("GitHub'a yükleyeyim mi?", "sample/shop · main", "1 commit, 3 dosya", "+148", "geçti", "Hayır", "İzin ver"):
            self.assertIn(words, out[0])
        self.assertNotIn("fatura", out[0])
        self.assertIn("İznini bekliyor", out[1])
        self.assertEqual(out[2:], ["2", [{"action": "say", "text": "Wait", "now": False}, {"action": "answer", "to": 11, "text": "Allow"}],
                                   "Bağlantı yok. ", True])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_a_draft_never_answers_a_question_that_came_later(self):
        out = self.run_page('''go("chat"); const field=find("relay-text"); field.value="Yes"; field.oninput({target:field});
            DATA.relay.at+=1; DATA.relay.question={...DATA.relay.question,id:77}; await load(); answer=[true,{message:"Sent."}];
            await press("relay-send"); out.push(sent.length,$("#toast").textContent,JSON.parse(stored["quebee-draft-/token/"])); await press("relay-send");
            out.push(sent[0][1],Object.keys(stored).length);''')
        # A page that loads again in the same window gets the text back with its question.
        self.assertEqual(out, [0, "There is a new question. Read it, then send again.", ["Yes", 77],
                               {"action": "answer", "to": 77, "text": "Yes"}, 0])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_model_and_menus_with_a_quote_and_no_text(self):
        out = self.run_page('''innerWidth=375; fine=false; go("chat");
            await addPassage($(".ask p"),"invoice");
            out.push(find("relay-models").textContent);
            DATA.relay.at++; Object.assign(DATA.relay.manager,{model:"Opus 5.6",effort:"xhigh"}); await load();
            out.push(find("relay-models").textContent);
            for (const key of ["relay-models","relay-asks"]) {
              await press(key); fit(); out.push($(".sheet").hidden,document.documentElement.style.props["--room"]);
              listeners.keydown({key:"Escape",target:document.activeElement}); out.push($(".sheet").hidden,draftQuotes[0].text);
            }''')
        self.assertEqual(out, ["Astra 6.3 · High", "Opus 5.6 · X High"] + [False, "504px", True, "invoice"] * 2)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_sheet_changes_the_manager(self):
        page = '''go("chat"); find("relay-models").onclick(); answer=[true,{message:"Saved."}];
            for (const key of ["pick-model-gpt-6.2-sol","pick-effort-low","pick-effort-high","relay-adapt","pick-speed-fast","relay-fresh"])
              if (find(key)) await press(key);
            out.push(find("relay-models").textContent,sent.map(row=>row[1]),$(".choices")?.textContent || "");'''
        chip, sent, words = self.run_page(page)
        self.assertEqual(chip, "Astra 6.3 · High")
        pool = {"pool": "codex:work"}
        self.assertEqual(sent, [{"action": "model", **pool, "model": "gpt-6.2-sol"}, {"action": "effort", **pool, "effort": "low"},
                                {"action": "adapt", "on": True}, {"action": "fast", **pool, "on": True},
                                {"action": "control", "text": "fresh"}])  # The present level sends nothing.
        self.assertIn("61K / 258K · 24%", words)
        self.assertNotIn("Counts from", words)
        later = self.run_page(page, change=lambda relay: relay["candidates"][0].update(effort="max", client="agy"))
        self.assertIn("Counts from", later[2])
        self.assertNotIn("Speed", later[2])
        back = self.run_page(page, change=lambda relay: relay["manager"].update(effort="xhigh"))
        self.assertIn({"action": "effort", **pool, "effort": "high"}, back[1])  # The manager had raised it by itself.
        watching = self.run_page(page, change=lambda relay: relay.update(phase="watching"))
        self.assertEqual(watching[1:], [[], "Context61K / 258K · 24%"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_the_sheet_changes_the_users_own_chat(self):
        page = '''go("chat"); find("relay-models").onclick(); answer=[true,{message:"Saved."}];
            for (const key of ["chat-model-gpt-6.3-astra","chat-model-gpt-6.2-sol","chat-effort-high","chat-effort-low","chat-speed-fast","chat-refresh","chat-fresh","chat-compact"]) if (find(key)) await press(key);
            out.push(sent.map(row=>row[1]),$(".choices").textContent);'''

        def own(**more):
            return lambda relay: relay.update(phase="watching", delivery=dict(dict(
                client="codex", delivered=0, wait=None, model="gpt-6.3-astra", effort="high", want={}, tunable=True, freshable=True, compactable=True, fast=False, refreshing=False,
                models=[["gpt-6.3-astra", "Astra 6.3"], ["gpt-6.2-sol", "Sol 6.2"]]), **more))
        sent, words = self.run_page(page, change=own())
        self.assertEqual(sent, [{"action": "tune", "name": "model", "value": "gpt-6.2-sol"},
                                {"action": "tune", "name": "effort", "value": "low"},
                                {"action": "tune", "name": "speed", "value": "fast"}, {"action": "refresh", "on": True},
                                {"action": "tune", "name": "fresh", "value": "now"},
                                {"action": "tune", "name": "compact", "value": "now"}])
        self.assertNotIn("Counts", words)
        self.assertIn("Telling Codex", self.run_page(page, change=own(want={"effort": "low"}))[1])
        self.assertIn("Counts from the next message", self.run_page(page, change=own(want={"effort": "low"}, client="antigravity"))[1])
        self.assertIn("On it", self.run_page(page, change=own(refreshing=True))[1])
        for client, why in (("codex", "Change this in the app"), ("claude", "Restart Claude Code"), ("antigravity", "in the chat itself")):
            sent, words = self.run_page(page, change=own(tunable=False, freshable=False, compactable=False, client=client))
            self.assertEqual(sent, [])
            self.assertIn("Astra 6.3 · High", words)
            self.assertIn(why, words)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_text_of_an_ai_is_text_and_an_old_reading_is_ignored(self):
        out = self.run_page('''go("chat"); out.push(text().includes("<img src=x>"),document.querySelectorAll("img").length);
            DATA.relay.at-=5; DATA.relay.chat=[]; await load(); out.push(text().includes("<img src=x>"));''',
                            change=lambda relay: relay["chat"][1].update(text="<img src=x>"))
        self.assertEqual(out, [True, 0, True])


if __name__ == "__main__":
    unittest.main()
