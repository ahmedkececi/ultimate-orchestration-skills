"""Open, finish or resume a delegated unit from the project root."""

import argparse
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import accounts
import brief_lint
import codex_pool
import connect_ai
import live_quota
import outcomes
import read_quota
import receipt
import reject_tracker
import resolve_lanes as lanes
import shared_quota
import team_work
from catalogs import _configure_stdio, safe_output, write_atomic
from state_lock import state_lock


REQUEST = ("role", "unit_size", "difficulty", "high_stakes", "restricted_data", "author_family", "candidate", "account")
LOG = ".orchestration/units.jsonl"
REVIEW_MODE = ".orchestration/review-mode.json"
FRESH_READING = timedelta(minutes=5)
SENSITIVE_PARTS = {".githooks", ".husky", "supabase", "database", "prisma", "migrations"}
SENSITIVE_WORDS = {"login", "logins", "logout", "signin", "signup", "signout", "auth", "oauth", "authn", "authz",
                   "authentication", "authenticate", "authenticator", "authorization", "authorize", "sso",
                   "jwt", "rbac", "password", "passwords", "passwd", "credential", "credentials", "security",
                   "permission", "permissions", "payment", "payments", "checkout", "billing", "refund", "refunds",
                   "session", "sessions", "token", "tokens", "crypto", "secret", "secrets", "apikey", "apikeys",
                   "middleware", "stripe", "webhook", "webhooks", "csrf", "2fa", "cookie", "cookies",
                   "migrate", "migration", "migrations"}
SENSITIVE_FILES = {"firestore.rules", "schema.prisma", "dockerfile", "compose.yaml", "compose.yml", ".gitlab-ci.yml",
                   "fly.toml", "vercel.json", "netlify.toml", ".npmrc", ".yarnrc.yml", "pnpm-workspace.yaml",
                   "release.config.js", ".releaserc", ".releaserc.json"}
MANIFESTS = {"package.json", "pyproject.toml"}
ASSETS = {".css", ".scss", ".sass", ".less", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".avif"}
SENSITIVE_PATHS = {(".github", "workflows"), (".claude", "settings.json"), (".claude", "settings.local.json"),
                   (".codex", "config.toml"), (".gemini", "settings.json"), (".agents", "settings.json"),
                   (".orchestration", "action-gate.json"), (".git", "hooks"), (".claude", "hooks"),
                   (".codex", "hooks"), (".agents", "hooks"), (".gemini", "hooks")}
PATH_WORD = re.compile(r"A?a+|A+(?!a)|0+")
# Another account cannot help with these.
NOT_QUOTA = {"not_authorized", "restricted_data", "pool_not_allowed", "pool_closed", "credits_off", "pool_up", "protected", "no_score"}


def load_units(path, *, repair=False, only=None):
    units = {}
    if not path.exists():
        return units
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            if line == b"\t\n":
                continue
            try:
                row = json.loads(line) if line.endswith(b"\n") else None
            except ValueError:
                # Only a torn tail or a previously marked cut can be skipped.
                following = stream.peek(1)
                if following and not (line.endswith(b"\t\n") or following.startswith(b"\t\n")):
                    raise
                if repair and not following and not line.endswith(b"\t\n"):
                    with path.open("ab") as writer:
                        writer.write(b"\t\n")
                row = None
            if row is None or line.endswith(b"\t\n"):
                print(f"Warning: ignored cut unit event at line {number}.", file=sys.stderr)
                continue
            if only is not None and row.get("id") != only:
                continue
            if row["schema_version"] != 1:
                raise ValueError(f"Unknown unit schema at line {number}.")
            item = units.setdefault(row["id"], {})
            item.update(row)
            event = row["event"]
            if event in ("started", "launched", "finished", "review"):
                item["reviewed_at" if event == "review" else event + "_at"] = row["time"]
    return units


def append_event(path, uid, event, **fields):
    """The caller holds the log lock."""
    row = {"schema_version": 1, "id": uid, "event": event, "time": receipt.utc_now(), **fields}
    with path.open("a+b") as stream:
        prefix = b""
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                prefix = b"\t\n"
        stream.write(prefix + json.dumps(row).encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    return row


def describe_start(ws, item):
    lane = item["lane"]
    card = connect_ai.load(ws).get(lane["pool"])
    if card or "connection" in lane:
        if (not card or lane.get("connection") != connect_ai.digest(card)
                or not connect_ai.approved(card, lane["model"])):
            raise ValueError("Connection changed. Repeat the trial and reserve a new unit.")
        runner = f"connect_ai.py run --unit {item['id']}"
    else:
        runner = lane["runner"]
    print(f"Can start: yes ({item['id']})")
    print(f"Lane: {lane['model']}:{lane['effort']} ({lane['pool']})")
    print(f"Account: {item['account']}")
    if accounts.named(item["account"]):
        entry = accounts.find(ws, item["account"]) or {}
        for name, value in accounts.login_env(ws, lane["pool"], entry).items():
            print(f"Environment: {name}={shlex.quote(value)}")
    print(f"Runner: {runner}")
    print(f"Base commit: {item['base']}")
    if "dirty_count" in item:
        print(f"Already changed: {item['dirty_count']} " + ("file." if item["dirty_count"] == 1 else "files."))
    print(f"Reservation: {item['id']}")
    print(f"Afterwards: {lane['verification']} verification, then unit.py finish "
          f"--unit {item['id']} with result and proof.")


def check_target(ws, target, brief, uid):
    lines = brief_lint.strip_fenced_code_blocks(brief).splitlines()
    values = reject_tracker.extract_field_values(lines, ("Target", "Hedef"))
    declared = reject_tracker.plain_target(values[0]).rstrip(" .,;:") if values else ""
    if declared.lower() in ("none", "yok"):
        declared = ""
    if declared and target and declared.casefold() != target.casefold():
        raise ValueError("Brief target conflicts with --target.")
    target = target or declared or uid
    reject_tracker.validate_target_name(target)
    registry = reject_tracker.load_registry(ws)
    target = reject_tracker.resolve_target(registry, target)
    state = reject_tracker.evaluate_entry(registry.get(target))
    if (state["locked"] or state["park_required"]) and (
            not declared or reject_tracker.approval_missing(registry[target])):
        raise ValueError(f"Target {target} is blocked. Record approval and include it in the brief, or reopen it.")
    if state["escalation_allowed"] and not declared:
        raise ValueError("Use a brief with Target and Escalation for this target.")
    return target


def check_ownership(ws, units, owned):
    paths = receipt.owned_paths(ws, owned)
    for item in units.values():
        if "result" in item:
            continue
        for name in item["owned"]:
            prior = (ws / name).resolve()
            if (receipt.owns(name, owned) or any(receipt.owns(root, [name]) for root in owned)
                    or any(receipt.overlaps(path, prior) for path in paths)):
                raise ValueError(f"Ownership conflict with {item['id']} on {name!r}.")


def selected_lane(report):
    chosen = report["candidate"] or report["recommended"]
    if not report["decision"]["can_start"]:
        reasons = (chosen or {}).get("reasons") or (chosen or {}).get("state_reasons", [])
        if not chosen:
            reasons = [reason for reason in report["warnings"] if reason.startswith("another project reserved")]
        raise ValueError(", ".join(report["decision"]["reason_codes"] + reasons))
    return chosen


def lane_choice(report, chosen):
    def compact(row, codes):
        return {**{key: row[key] for key in ("model", "effort", "pool", "score", "headroom")}, "reason_codes": codes}

    def key(row):
        return lanes.lane_key(row["model"], row["effort"], row["pool"])

    seen = {key(chosen)}
    others = []
    for row in report["ranked"] + report["excluded"]:
        identity = key(row)
        if identity in seen:
            continue
        seen.add(identity)
        codes = lanes._reason_codes(row, advisory=report["advisory"],
                                    strict_review=report["high_stakes"] and report["role"] == "review")
        others.append(compact(row, codes or ["ready"]))
        if len(others) == 3:
            break
    return {"chosen": compact(chosen, report["decision"]["reason_codes"]), "others": others}


def pending_unit(ws, uid):
    path = ws / lanes.WORKSPACE_STATE
    return lanes.parse_pending(read_quota.load_state(path)).get(uid, {}) if path.exists() else {}


def require_unlaunched(item, pending):
    uid = item["id"]
    if "result" in item or "finished_at" in item or pending.get("finished_at"):
        raise ValueError(f"{uid} already finished. Use unit.py show {uid}.")
    if "launched_at" in item or pending.get("started_at"):
        raise ValueError(f"{uid} already launched. Use unit.py show {uid}.")


def record_launch(ws, uid, **fields):
    receipt.receipt_path(ws, uid)
    with state_lock(safe_output(ws, LOG).with_name("unit-" + uid)):
        return save_launch(ws, uid, fields)


def save_launch(ws, uid, fields, *, submitted=False):
    """The caller holds the unit lock. Cloud work was checked before submission."""
    path = safe_output(ws, LOG)
    state = safe_output(ws, lanes.WORKSPACE_STATE)
    with state_lock(path), state_lock(state):
        item = load_units(path, repair=True).get(uid)
        if not item:
            raise ValueError(f"Unknown unit {uid}.")
        raw = read_quota.load_state(state)
        pending = lanes.parse_pending(raw).get(uid, {})
        require_unlaunched(item, pending)
        if not submitted:
            lanes.require_reserved_start(ws, uid, pending)
        if fields.keys() & (item.keys() | {"result", "finished_at", "review", "review_waived", "review_mode"}):
            raise ValueError("Launch metadata conflicts with unit fields.")
        stamp = receipt.utc_now()
        # connect_ai.run claims a connected reservation under the state lock at the actual start.
        if pending and "connection" not in pending:
            raw[lanes.PENDING_KEY][uid]["started_at"] = stamp
            lanes._write_json_atomic(state, raw)
        shared_quota.update(ws, uid, "started")
        return append_event(path, uid, "launched", time=stamp, **fields)


def has_room(ws, request, pool, selected):
    """True if the pool can take this unit, False if its quota is in the way, None if it is not in question."""
    report = lanes.resolve_from_paths(workspace=ws, selected_accounts=selected, **request)
    rows = [row for row in report["ranked"] + report["excluded"] if row["pool"] == pool]
    if request["candidate"]:
        model, effort = lanes.parse_candidate_spec(request["candidate"])
        rows = [row for row in rows if lanes.lane_key(row["model"], row["effort"], pool)
                == lanes.lane_key(model, effort, pool)]
    if any("reasons" not in row and lanes.dispatch_ok(row) for row in rows):
        return True
    codes = [set(lanes._reason_codes(row, advisory=False, strict_review=False)) for row in rows]
    return False if any(row and not row & NOT_QUOTA for row in codes) else None


def switch_full_accounts(ws, request):
    """Move a pool with spare accounts to the next one that has room for this unit."""
    path = ws / lanes.WORKSPACE_STATE
    everyone = {pool: rows for pool, rows in accounts.load_all(ws).items() if len(rows) > 1}
    if not everyone or not path.exists():
        return
    selected = accounts.selections(accounts.load(ws))

    def refresh(key):
        entry = read_quota.load_state(path).get(key, {})
        with suppress(ValueError):
            age = datetime.now(timezone.utc) - lanes.parse_iso_utc(entry.get("observed_at"))
            if timedelta(0) <= age < FRESH_READING:
                return
        try:
            refresh_quota(ws, key)
        except (read_quota.QuotaError, OSError) as error:
            print(f"Warning: no new reading for {key}. {error}", file=sys.stderr)

    connections = connect_ai.load(ws)
    for pool, rows in everyone.items():
        if pool in connections or has_room(ws, request, pool, selected) is not False:
            continue
        refresh(selected[pool])
        if has_room(ws, request, pool, selected):
            continue
        for entry in rows[1:]:
            key = f"{pool}:{entry['name']}"
            refresh(key)
            if has_room(ws, request, pool, {**selected, pool: key}):
                accounts.switch(ws, pool, entry["name"])
                print(f"Switched account: {selected[pool]} has no room for this unit, using {key}")
                selected[pool] = key
                break


def start(ws, path, args):
    uid = args.unit
    receipt.receipt_path(ws, uid)
    if args.account and not args.candidate:
        raise ValueError("--account requires --candidate.")
    owned = sorted(set(receipt.owned_path(name) for name in args.owns))
    brief = (ws / args.brief).read_text(encoding="utf-8-sig") if args.brief else ""
    request = {key: getattr(args, key) for key in REQUEST}
    identity = json.dumps([request, args.target, owned, args.brief, brief])
    digest = hashlib.sha256(identity.encode()).hexdigest()
    with state_lock(path):
        units = load_units(path, repair=True)
        team = team_work.Team(ws)
        if uid in units:
            prior = units[uid]
            if prior["request"] != digest:
                raise ValueError(f"Request conflict for {uid}.")
            pending = pending_unit(ws, uid)
            require_unlaunched(prior, pending)
            lanes.require_reserved_start(ws, uid, pending)
            team.publish(units)
            return describe_start(ws, prior)
        check_ownership(ws, units, owned)
        if not args.despite_others:
            team.check(owned)
        target = check_target(ws, args.target, brief, uid)
        if not (ws / lanes.WORKSPACE_PROFILE).is_file():
            raise ValueError("Create the project profile. Open /uos-opus in Claude, $uos-sol in Codex "
                             "or /uos-neon in Antigravity.")
        if args.account:
            request["candidate_pool"] = "codex"
        switch_full_accounts(ws, request)
        if args.brief:
            preview = lanes.resolve_from_paths(workspace=ws, **request)
            chosen = preview["candidate"] or preview["recommended"]
            runner = "codex"
            if chosen:
                if "connection" in chosen:
                    runner = (chosen["runner"] or "codex").split()[0]
                elif chosen["pool"] == "gemini" or (chosen.get("runner") or "").startswith("agy"):
                    runner = "agy"
                elif chosen["pool"] == "claude":
                    runner = "claude"
                request.update(candidate=f"{chosen['model']}:{chosen['effort']}", candidate_pool=chosen["pool"])
            lint = brief_lint.lint_brief(brief, runner=runner, files=owned, workspace=ws,
                                         unit_size=request["unit_size"])
            if not lint["ok"]:
                raise ValueError("Brief lint failed: " + " ".join(lint["errors"]))
            selected_lane(preview)
        root = os.fsdecode(receipt.git(ws, "rev-parse", "--show-toplevel")).rstrip("\n")
        if Path(root).resolve() != ws:
            raise ValueError("Use the Git repository root.")
        try:
            base = receipt.commit(ws, "HEAD")
        except ValueError as exc:
            raise ValueError('Make the first Git commit. Run git commit --allow-empty -m "Initial commit".') from exc
        blobs = {}
        changes = receipt.changed_files(ws, base, blobs=blobs)
        initial = {name: receipt.dirty_state(ws, base, name, changes[name], blobs)
                   for name in receipt.outside_owned(changes, owned)}
        report = lanes.resolve_from_paths(workspace=ws, unit=uid, **request)
        decision = report["decision"]
        chosen = selected_lane(report)
        if not decision["reserved"]:
            raise ValueError("No reservation was saved.")
        lane = {key: chosen[key] for key in ("model", "effort", "pool", "runner", "family")}
        lines = brief_lint.strip_fenced_code_blocks(brief).splitlines()
        goals = reject_tracker.extract_field_values(lines, ("Goal", "Amaç"))
        goal = {"goal": receipt.redact(goals[0])[:300]} if goals and goals[0] else {}
        if "connection" in chosen:
            lane.update(connection=chosen["connection"], key_env=connect_ai.load(ws)[lane["pool"]]["key_env"])
        lane["verification"] = decision["required_verification"]
        try:
            row = append_event(path, uid, "started", request=digest, role=args.role, size=args.unit_size,
                               lane=lane, account=chosen.get("account") or lane["pool"], target=target,
                               owned=owned, base=base, reservation_only=True, high_stakes=args.high_stakes,
                               initial=initial, dirty_count=len(changes),
                               choice=lane_choice(preview if args.brief else report, chosen), **goal)
        except OSError:
            lanes.cancel_unit(ws / lanes.WORKSPACE_STATE, unit=uid, unstarted=True)
            raise
        units[uid] = row
        team.publish(units)
        describe_start(ws, row)


def changed(ws, data):
    return [name for name, digest in data["fingerprints"].items() if receipt.fingerprint(ws, name) != digest]


def current_receipt(ws, item):
    data = receipt.read_receipt(receipt.receipt_path(ws, item["id"]), item["id"])
    if data["base"] != item["base"] or data["owned"] != item["owned"]:
        raise ValueError("Receipt does not match the unit.")
    receipt.commit(ws, data["base"])
    return data


def check_id(commands, data):
    # Bind redacted arguments to this receipt without logging the command.
    return hashlib.sha256(json.dumps([commands, data["finished_at"]]).encode()).hexdigest()


def overlap(item, other):
    return (("finished_at" not in item
             or lanes.parse_iso_utc(other["started_at"]) <= lanes.parse_iso_utc(item["finished_at"]))
            and ("finished_at" not in other
                 or lanes.parse_iso_utc(other["finished_at"]) >= lanes.parse_iso_utc(item["started_at"])))


def eligible_owner(ws, item, other):
    # An automatic copy starts from its own snapshot. The commit below it is comparable.
    start, end = (row.get("origin", row["base"]) for row in (other, item))
    if start == end or overlap(item, other):
        return True
    try:
        receipt.git(ws, "merge-base", "--is-ancestor", "--", start, end)
    except ValueError:
        return False
    return True


def unit_changes(ws, item, *, units=None):
    initial = item.get("initial", {})
    outside = item.get("run", {}).get("outside_edits", {})
    if outside:
        initial = {**initial, **outside}
        initial = {name: state for name, state in initial.items() if state is not None}
    changes, unchanged = receipt.since_start(ws, item["base"], initial)
    remaining = unchanged | {name for name in changes if not receipt.owns(name, item["owned"])}
    others = {}
    if not remaining:
        return changes, others
    if units is None:
        with state_lock(ws / LOG):
            units = load_units(ws / LOG)
    # A path can be reassigned after a unit closes. Prefer its latest owner.
    for other in reversed(units.values()):
        if other["id"] == item["id"] or not other["owned"] or other.get("result") not in (None, "accepted"):
            continue
        matches = {name for name in remaining if receipt.owns(name, other["owned"])}
        # An older receipt cannot excuse an edit to a draft made since then.
        if matches and "result" in other and initial and not overlap(item, other):
            matches -= initial.keys() & changes.keys()
        if matches and eligible_owner(ws, item, other):
            if "result" in other:
                if not other.get("receipt"):
                    continue
                try:
                    proof = current_receipt(ws, other)
                except (OSError, ValueError):
                    continue
                if proof["verdict"] != "proven":
                    continue
                files = proof["fingerprints"]
                matches = {name for name in matches & files.keys() if receipt.fingerprint(ws, name) == files[name]}
            for name in sorted(matches):
                others[name] = other["id"]
                # An accepted unit has claimed what is in the file now, whoever wrote it.
                if name not in outside or "result" in other:
                    changes.pop(name, None)
            remaining -= matches
            if not remaining:
                break
    return changes, others


def record_review(ws, uid, *, by, scope, quality, note=None):
    receipt.receipt_path(ws, uid)
    if scope not in ("pass", "fail") or quality not in ("pass", "fail"):
        raise ValueError("Scope and quality must each be pass or fail.")
    model, effort = lanes.parse_candidate_spec(by) if ":" in by else (by.strip(), None)
    if not model or any(not char.isprintable() or char == "|" for char in model + (effort or "")):
        raise ValueError("Use --by MODEL[:EFFORT].")
    path = safe_output(ws, LOG)
    with state_lock(path.with_name("unit-" + uid)), state_lock(path):
        units = load_units(path, repair=True)
        item = units.get(uid)
        if not item:
            raise ValueError(f"Unknown unit {uid}.")
        if "result" in item:
            raise ValueError(f"{uid} already has a result.")
        changes, _ = unit_changes(ws, item, units=units)
        if not changes:
            raise ValueError("Cannot review a unit with no changed files.")
        review = {"model": model, "effort": effort, "family": lanes._infer_model_family(model),
                  "scope": scope, "quality": quality, "fingerprints": receipt.fingerprints(ws, changes)}
        if os.name != "nt":
            review["executable"] = {name: os.access(ws / name, os.X_OK) for name in changes}
        if note:
            review["note"] = receipt.redact(note.strip())
        return append_event(path, uid, "review", review=review)


def has_sensitive_word(part):
    # Use A for uppercase letters, a for other letters and 0 for digits so the regex handles Unicode.
    classes = "".join(
        ("A" if char.isupper() or char.istitle() else "a") if char.isalpha()
        else "0" if char.isdigit() else " " for char in part
    )
    words = [part[match.start():match.end()].lower() for match in PATH_WORD.finditer(classes)]
    return bool(SENSITIVE_WORDS.intersection(words)) or any(
        first + second in SENSITIVE_WORDS for first, second in zip(words, words[1:]))


def sensitive_file(changes):
    for name in changes:
        path = Path(name.replace("\\", "/"))
        filename = path.name.lower()
        if (path.suffix.lower() in ASSETS or filename in MANIFESTS or filename.endswith((".lock", ".lockb"))
                or filename in ("package-lock.json", "pnpm-lock.yaml", "npm-shrinkwrap.json")):
            continue
        lower_parts = tuple(part.lower() for part in path.parts)
        if (filename in SENSITIVE_FILES or filename.startswith(("docker-compose", "dockerfile."))
                or filename.endswith(".sql") or path.stem.lower() in ("hooks", "db")
                or ("hooks" in lower_parts and filename.startswith(("pre-", "post-", "commit-msg", "prepare-commit-msg")))
                or SENSITIVE_PARTS.intersection((*lower_parts, path.stem.lower()))
                or any(pair in SENSITIVE_PATHS for pair in zip(lower_parts, lower_parts[1:]))
                or any(has_sensitive_word(part) for part in path.parts)):
            return name
    return None


def author_family(item):
    return item["lane"].get("family") or lanes._infer_model_family(item["lane"]["model"])


def author_families(item):
    return {author_family(item), *item.get("author_families", [])}


def high_stakes(item):
    return item.get("high_stakes") or item["lane"].get("verification") == "independent review"


def read_review_mode(ws, *, warn=True):
    try:
        data = json.loads(safe_output(ws, REVIEW_MODE).read_text(encoding="utf-8"))
        mode, since = data["mode"], data["since"]
        if mode not in ("on", "off") or not isinstance(since, str) or not since.isprintable():
            raise ValueError
        lanes.parse_iso_utc(since)
        return mode, since
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        if warn and not isinstance(error, FileNotFoundError):
            print("Review settings are damaged, so independent review is on.", file=sys.stderr)
    return "on", None


def set_review_mode(ws, mode):
    with state_lock(ws / LOG):
        current, since = read_review_mode(ws, warn=False)
        if mode != current or since is None:
            write_atomic(safe_output(ws, REVIEW_MODE), json.dumps({"mode": mode, "since": receipt.utc_now()}) + "\n")
    print("Risky work can now be accepted without independent review." if mode == "off"
          else "Independent review is on.")


def unit_review_mode(ws, item, mode=None):
    return item.get("review_mode", "on") if "result" in item else mode or read_review_mode(ws)[0]


def review_details(ws, item, changes, *, files=None, mode=None):
    mode = unit_review_mode(ws, item, mode)
    risk_file = sensitive_file(changes)
    risky = bool(risk_file or high_stakes(item))
    review = item.get("review")
    different = []
    if item.get("review_waived") and (mode == "on" or not review):
        state = "waived"
    elif review:
        if files is None:
            files = receipt.fingerprints(ws, changes)
        different = receipt.different_files(review["fingerprints"], files)
        if os.name != "nt" and "executable" in review:
            modes = {name: os.access(ws / name, os.X_OK) for name in files}
            different = sorted(set(different) | set(receipt.different_files(review["executable"], modes)))
        authors = author_families(item)
        if different:
            state = "stale"
        elif review["scope"] != "pass" or review["quality"] != "pass":
            state = "failed"
        elif "unknown" in authors or review["family"] == "unknown":
            state = "unknown-family"
        else:
            state = "same-family" if review["family"] in authors else "passed"
    elif risky:
        state = "required" if mode == "on" else "not-reviewed"
    elif (item["lane"].get("verification") == "one step higher"
          or any(Path(name.replace("\\", "/")).name.lower() in MANIFESTS for name in changes)):
        state = "recommended"
    else:
        state = "not-required"
    return {"review_required": risky and mode == "on", "risk_file": risk_file, "review_state": state,
            "review_changed": different, "review_mode": mode}


def require_review(details):
    state = details["review_state"]
    if not details["review_required"] or state in ("passed", "waived"):
        return
    risk_file = details["risk_file"]
    message = f"Sensitive file {risk_file!r} needs independent review." if risk_file else "Independent review required."
    if state == "stale":
        message += " Files changed since review: " + ", ".join(map(repr, details["review_changed"])) + "."
    elif state == "failed":
        message += " Both verdicts must pass."
    elif state == "same-family":
        message += " Reviewer and author are from the same family."
    elif state == "unknown-family":
        message += " Use a reviewer from a known, different family."
    raise ValueError(message + " Use unit.py review, or the operator can use --review-waived REASON.")


def proof(ws, item, args, steps, commands):
    if args.no_receipt is not None:
        if not args.no_receipt.strip() or args.check or args.accept_flag:
            raise ValueError("Use --no-receipt with a reason and without checks or flags.")
        if unit_changes(ws, item)[0]:
            raise ValueError("--no-receipt requires no changed files.")
        return {"no_receipt": receipt.redact(args.no_receipt.strip())}, {}
    path = receipt.receipt_path(ws, args.unit)
    if args.result == "cancelled" and not args.check:
        return {}, {}
    data = None
    if path.exists():
        with state_lock(path):
            saved = current_receipt(ws, item)
            same = commands == [check["argv"] for check in saved["checks"]]
            changes, others = unit_changes(ws, item)
            if ((args.result != "accepted" or saved["verdict"] != "failed") and not changed(ws, saved)
                    and saved["fingerprints"].keys() == changes.keys()
                    and saved["outside_owned"] == receipt.outside_owned(saved["fingerprints"], item["owned"])
                    and (not commands or same or item.get("check_id") == check_id(commands, saved))):
                data = saved
                if args.accept_flag:
                    flags = {flag["id"]: flag for flag in data["flags"]}
                    if set(args.accept_flag) - flags.keys():
                        raise ValueError("Unknown receipt flag.")
                    for flag in args.accept_flag:
                        flags[flag]["reason"] = args.reason.strip()
                    data["verdict"] = receipt.verdict(data)
                    steps.append("reviewed flags")
                if args.accept_flag or others != data.get("other_units", {}):
                    data["other_units"] = others
                    lanes._write_json_atomic(path, data)
    if data is None:
        if args.result == "accepted" and not args.check:
            raise ValueError("Acceptance requires a proven receipt. Supply --check.")
        run = argparse.Namespace(unit=args.unit, base=item["base"], owned=item["owned"], timeout=args.timeout,
                                 check=args.check, accept_flag=args.accept_flag,
                                 reason=args.reason if args.accept_flag else "")
        env = connect_ai.check_env(ws, lane=item["lane"], checks=args.check)
        data = receipt.run(ws, run, unit_changes=lambda: unit_changes(ws, item), env=env)
        if commands != [check["argv"] for check in data["checks"]]:
            with state_lock(ws / LOG):
                append_event(ws / LOG, args.unit, "receipt", receipt=path.relative_to(ws).as_posix(),
                             check_id=check_id(commands, data))
        steps.append("receipt")
    if args.result == "accepted" and data["verdict"] != "proven":
        raise ValueError("Acceptance requires a proven receipt.\n" + "\n".join(receipt.summary(data)))
    if data["verdict"] == "failed":
        for failure in receipt.failures(data):
            print(failure, file=sys.stderr)
    return {"receipt": path.relative_to(ws).as_posix()}, data.get("fingerprints", {})


def codex_home(ws, pool):
    """The folder of a Codex account, or None for one that the project does not list."""
    if pool == "codex":
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    homes = codex_pool.load_config(codex_pool.resolve_config_path(ws))["homes"]
    return next((Path(home["path"]) for home in homes if codex_pool._account_key(home) == pool), None)


def read_pool(ws, pool, live=True):
    """Ask the provider for the quota of one account. None means that the project does not list it."""
    now = datetime.now(timezone.utc)
    if pool == "claude":
        return read_quota.read_claude(now)
    if pool == "gemini":
        return read_quota.read_gemini_login(now)
    if pool == "codex" or lanes._is_codex_account(pool):
        home, named = codex_home(ws, pool), pool != "codex"
        if home is None:
            return None
        if live:
            live_quota.ask_codex(home)
        return read_quota.read_codex(home, datetime.now(timezone.utc), pool=pool if named else None,
                                     explicit_codex_home=named or bool(os.environ.get("CODEX_HOME")))
    return read_quota.read_account(ws, pool, now) if accounts.named(pool) else None


def store_reading(ws, reading):
    path = ws / lanes.WORKSPACE_STATE
    with state_lock(path):
        state = read_quota.apply_reading(read_quota.load_state(path), reading)
        if not reading.get("write_skipped"):
            lanes._write_json_atomic(path, state)
            if reading.get("source") == "codex":
                read_quota.share_codex(ws, state, datetime.now(timezone.utc))
            return True
    return False


def refresh_quota(ws, pool):
    login = login_of(ws, pool)
    reading = read_pool(ws, pool)
    if not reading or login_of(ws, pool) != login:
        return False
    live_quota.switched(f"{ws}|{pool}", login)
    live_quota.publish(login, reading)
    return store_reading(ws, reading)


def login_of(ws, pool):
    """The login behind an account, or None for an account that the project does not list."""
    provider = pool.partition(":")[0]
    if provider in accounts.POOLS:
        entry = accounts.find(ws, pool) if accounts.named(pool) else {}
        return None if entry is None else live_quota.login_name(provider, accounts.home_of(ws, entry))
    home = codex_home(ws, pool)
    return live_quota.login_name("codex", home) if home else None


def keep_fresh(ws, pool, ask=True, now=False):
    """Refresh an account when its turn has come or the user asks for it `now`. Else take newer facts from local files or another project."""
    if pool and pool.startswith("api:"):
        return
    login = login_of(ws, pool)
    if not login:
        return
    local = (lambda: read_pool(ws, pool, live=False)) if login.startswith("codex|") else None
    if ask:
        reading = live_quota.paced(login, lambda: read_pool(ws, pool), local, lambda: login_of(ws, pool), project=f"{ws}|{pool}", now=now)
    else:
        reading = live_quota.nearby(login, local)
    if not reading or login.startswith("gemini|") and login_of(ws, pool) != login:
        return
    known = read_quota.load_state(ws / lanes.WORKSPACE_STATE).get(pool)
    if isinstance(known, dict) and known.get("source_time") == reading.get("source_time"):
        seen, clock = lanes._quota_time(known.get("observed_at")), datetime.now(timezone.utc)
        if seen and timedelta(0) <= clock - seen < timedelta(minutes=1):
            return
    store_reading(ws, {**reading, "provider": pool, "warnings": list(reading.get("warnings") or ())})


def burn_snapshot(path, uid, now):
    """The unit log can outlive its quota snapshot."""
    state = read_quota.load_state(path) if path.exists() else {}
    snapshot = lanes.parse_pending(state).get(uid)
    terminal = lanes._finished_units(state).get(uid)
    if terminal == "expired" or (snapshot and lanes._expired_pending(snapshot, now)):
        return snapshot, "burn expired"
    if not snapshot:
        return None, "burn already settled" if terminal else "burn snapshot missing"
    return snapshot, None


def settle(ws, item, steps, retry):
    uid = item["id"]
    path = ws / lanes.WORKSPACE_STATE
    snapshot, skipped = burn_snapshot(path, uid, datetime.now(timezone.utc))
    if snapshot is None:
        if item["event"] != "closed":
            shared_quota.release(ws, uid)
            steps.append(skipped)
        return
    if skipped or item["result"] == "cancelled":
        lanes.cancel_unit(path, unit=uid)
        steps.append(skipped or "cancelled reservation")
        return
    # A previous finish may have saved the reading just before it stopped.
    burn = lanes.record_burn(path, unit=uid) if retry else None
    if not burn or not burn["pending_cleared"]:
        with suppress(read_quota.QuotaError, codex_pool.PoolError, OSError):
            if "connection" not in item["lane"] and refresh_quota(ws, item["account"]):
                steps.append("refreshed quota")
                burn = None
    if burn is None:
        burn = lanes.record_burn(path, unit=uid)
    if burn["pending_cleared"]:
        steps.append("recorded burn")
    else:
        # Keep the observations for a later burn retry without holding capacity.
        with state_lock(path):
            state = read_quota.load_state(path)
            snapshot = state.get(lanes.PENDING_KEY, {}).get(uid)
            if snapshot and snapshot.get("reservations"):
                snapshot.pop("reservations")
                lanes._write_json_atomic(path, state)
            if item["event"] != "closed":
                shared_quota.release(ws, uid)
        steps.append("burn pending")


def outcome(ws, item, steps):
    if item["result"] == "cancelled" or item.get("reject_type") == "env":
        return
    path = safe_output(ws, outcomes.OUTCOMES_FILE)
    with state_lock(path):
        rows = outcomes.load_outcomes(ws)
        if any(row["unit"] == item["id"] for row in rows):
            return
        now = datetime.now(timezone.utc)
        corrected = item.get("corrected") is True
        if not corrected and item.get("run", {}).get("turn", 0) > 1:
            # A second turn can also be a retry. Only the job knows whether checks led to a correction.
            uid = item["id"]
            for name in (uid, uid.rpartition("-")[0]):
                if not name:
                    continue
                with suppress(OSError, ValueError, TypeError, RecursionError):
                    folder = safe_output(safe_output(ws, ".orchestration/runs"), name)
                    job = json.loads(safe_output(folder, "job.json").read_text(encoding="utf-8"))
                    if isinstance(job, dict) and uid in job.get("attempts", [name]):
                        corrected = job.get("fixed") is True and job.get("fixed_unit", uid) == uid
                        break
        rows.append({"unit": item["id"], "role": item["role"], "model": item["lane"]["model"],
                     "pool": item["lane"]["pool"], "corrected": corrected,
                     "effort": item["lane"]["effort"], "result": "pass" if item["result"] == "accepted" else "fail",
                     "size": item.get("size", "unknown"), "date": now.date().isoformat(),
                     "recorded_at": now.isoformat()})
        outcomes.save_outcomes(ws, rows)
        steps.append("recorded outcome")


def finish(ws, path, args):
    uid = args.unit
    commands = [receipt.split_check(check) for check in args.check]
    receipt.receipt_path(ws, uid)
    waiver = getattr(args, "review_waived", None)
    if waiver is not None and (args.result != "accepted" or not waiver.strip()):
        raise ValueError("--review-waived requires acceptance and a reason.")
    steps = []
    unreviewed = False
    with state_lock(path.with_name("unit-" + uid)):
        with state_lock(path):
            item = load_units(path, repair=True).get(uid)
        if not item:
            raise ValueError(f"Unknown unit {uid}.")
        if item.get("result", args.result) != args.result:
            raise ValueError("Result conflict.")
        if args.accept_flag and (args.result != "accepted" or not args.reason.strip()):
            raise ValueError("--accept-flag requires acceptance and --reason.")
        if "result" not in item and args.result == "rejected" and not (args.reject_type and args.reason.strip()):
            raise ValueError("Rejection requires --reject-type and --reason.")
        if "finished_at" not in item:
            state = ws / lanes.WORKSPACE_STATE
            now = datetime.now(timezone.utc)
            snapshot, skipped = burn_snapshot(state, uid, now)
            if skipped:
                boundary = snapshot or {"created_at": item["started_at"]}
                _, finish_time = lanes._completion_boundary(boundary, args.finished_at, now)
                finished_at = lanes.format_iso_precise(finish_time or now)
            else:
                saved = lanes.mark_unit_finished(state, unit=uid, finished_at=args.finished_at, now=now)
                finished_at = saved["finished_at"]
            with state_lock(path):
                append_event(path, uid, "finished", time=finished_at)
            item["finished_at"] = finished_at
            steps.append("recorded finish time")
        elif args.finished_at and lanes.parse_iso_utc(args.finished_at) != lanes.parse_iso_utc(item["finished_at"]):
            raise ValueError("Cannot change a recorded completion time.")
        retry = "result" in item
        if not retry:
            early_mode = None
            if args.result == "accepted" and waiver is None and not args.check:
                early_mode, _ = read_review_mode(ws)
                if early_mode == "on":
                    require_review(review_details(ws, item, unit_changes(ws, item)[0], mode=early_mode))
            fields, fingerprints = proof(ws, item, args, steps, commands)
            if args.result == "accepted":
                files = fingerprints
                if files or high_stakes(item):
                    changes, _ = unit_changes(ws, item)
                    files = receipt.fingerprints(ws, changes)
                if waiver is not None:
                    fields["review_waived"] = receipt.redact(waiver.strip())
                different = receipt.different_files(fingerprints, files)
            elif args.result == "rejected":
                recorded = reject_tracker.record_rejection(
                    ws, target=item["target"], unit=uid, event_id=uid, reject_type=args.reject_type,
                    reason=args.reason, evidence=fields.get("receipt", "") if args.reject_type == "impl" else "")
                fields["reject_type"] = args.reject_type
                if not recorded["duplicate"]:
                    steps.append("recorded rejection")
            with state_lock(path):
                if args.result == "accepted":
                    mode, _ = read_review_mode(ws, warn=early_mode != "on")
                    details = review_details(ws, {**item, **fields}, files, files=files, mode=mode)
                    if waiver is None:
                        require_review(details)
                    if different:
                        names = ", ".join(map(repr, different))
                        raise ValueError(f"Files changed since proof: {names}. Repeat checks.")
                    if mode == "off":
                        fields["review_mode"] = mode
                        unreviewed = (details["risk_file"] or high_stakes(item)) and details["review_state"] != "passed"
                item.update(append_event(path, uid, "result", result=args.result, **fields))
            if unreviewed:
                print("Risky work accepted without a passing independent review.")
            steps.append("recorded result")
        team = team_work.Team(ws)
        if team.link:
            with state_lock(path):
                team.publish(load_units(path))
        settle(ws, item, steps, retry)
        if item["event"] != "closed":
            outcome(ws, item, steps)
            with state_lock(path):
                append_event(path, uid, "closed")
            steps.append("released reservation")
    print(f"{uid} {args.result}: " + (", ".join(steps) or "already complete"))


def status(ws, item, pending, *, units=None, mode=None):
    uid = item["id"]
    result = item.get("result")
    status = result or "running"
    if not result:
        if "finished_at" in item or pending.get("finished_at"):
            status = "finished"
        elif item.get("reservation_only") and not ("launched_at" in item or pending.get("started_at")):
            status = "reserved"
    files = []
    unit_cmd = shlex.join(["python3", "-I", "-B", str(Path(__file__).resolve())])
    receipt_cmd = shlex.join(["python3", "-I", "-B", str(Path(receipt.__file__).resolve())])
    command = f"{unit_cmd} show {uid}"
    if result == "accepted" and item.get("receipt"):
        try:
            data = current_receipt(ws, item)
            files = changed(ws, data)
            if files or data["verdict"] != "proven":
                status = "stale"
        except (ValueError, OSError):
            status = "stale"
    if status == "stale":
        command = f"{receipt_cmd} check --unit {uid}"
    elif not result:
        if receipt.receipt_path(ws, uid).exists():
            command = f"{receipt_cmd} show --unit {uid}"
        else:
            command = shlex.join(["git", "diff", item["base"], "--", *item["owned"]])
    elif item["event"] != "closed" or pending:
        command = f"{unit_cmd} finish --unit {uid} --result {result}"
    mode = unit_review_mode(ws, item, mode)
    try:
        review = review_details(ws, item, unit_changes(ws, item, units=units)[0], mode=mode)
    except (ValueError, OSError):
        review = {"review_state": "unavailable", "review_changed": [], "risk_file": None,
                  "review_required": False if mode == "off" else None, "review_mode": mode}
    return {**item, **review, "status": status, "changed": files, "next": command,
            "burn_pending": bool(result and pending)}


def show(ws, path, args):
    units = load_units(path)
    if args.command == "show" and args.unit not in units:
        raise ValueError(f"Unknown unit {args.unit}.")
    selected = {args.unit: units[args.unit]} if args.command == "show" else units
    state = ws / lanes.WORKSPACE_STATE
    pending = lanes.parse_pending(read_quota.load_state(state)) if units and state.exists() else {}
    mode = read_review_mode(ws)[0] if any("result" not in item for item in selected.values()) else None
    rows = [status(ws, item, pending.get(uid, {}), units=units, mode=mode) for uid, item in selected.items()]
    if args.format == "json":
        print(json.dumps(rows, indent=2))
        return
    for row in rows:
        note = " (do not redo)" if row["status"] == "accepted" else ""
        if row["burn_pending"]:
            note += " (burn pending)"
        if row["changed"]:
            note += " changed " + ", ".join(repr(name) for name in row["changed"])
        print(f"{row['id']} {row['status']}{note} · {row['lane']['model']}:{row['lane']['effort']} "
              f"· {row['account']}")
        if args.command == "show":
            print(f"Base: {row['base']}  Target: {row['target']}  Owned: {row['owned']}")
            print(f"Proof: {row.get('receipt') or row.get('no_receipt') or 'none'}")
            if row.get("review"):
                review = row["review"]
                reviewer = review["model"] + (":" + review["effort"] if review["effort"] else "")
                print(f"Reviewer: {reviewer} ({review['family']}), "
                      f"scope {review['scope']}, quality {review['quality']}")
            if row.get("review_waived"):
                print(f"Review waiver: {row['review_waived']}")
        review_note = " · Requirement off" if row["review_mode"] == "off" else ""
        if row["risk_file"]:
            review_note += f" · Sensitive file: {row['risk_file']!r}"
        if row["review_changed"]:
            review_note += " · Changed: " + ", ".join(map(repr, row["review_changed"]))
        print(f"Review: {row['review_state'].replace('-', ' ')}{review_note}")
        print(f"Next: {row['next']}")


def start_arguments(opening, *, automatic=False):
    opening.add_argument("--role", choices=lanes.ROLES, required=True)
    opening.add_argument("--unit-size", choices=lanes.UNIT_SIZES, required=True)
    opening.add_argument("--difficulty", choices=lanes.DIFFICULTIES, default="normal")
    opening.add_argument("--high-stakes", action="store_true")
    opening.add_argument("--restricted-data", action="store_true")
    opening.add_argument("--author-family")
    opening.add_argument("--candidate", metavar="MODEL:EFFORT" if automatic else None)
    opening.add_argument("--account")
    if automatic:
        opening.add_argument("--or-other", action="store_true", help="Allow another lane if --candidate cannot work.")
    opening.add_argument("--brief", required=automatic)
    opening.add_argument("--owns", nargs="+", action="extend", required=automatic, default=None if automatic else [])
    opening.add_argument("--target")
    opening.add_argument("--despite-others", action="store_true")


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    commands = parser.add_subparsers(dest="command", required=True)
    opening = commands.add_parser("start")
    launching = commands.add_parser("launched", help="Record that a worker began.")
    reviewing = commands.add_parser("review", description="Record a review. The caller vouches for who reviewed.")
    review_mode = commands.add_parser("review-mode")
    closing = commands.add_parser("finish")
    for command in (opening, launching, reviewing, closing):
        command.add_argument("--unit", required=True)
    start_arguments(opening)
    reviewing.add_argument("--by", required=True, metavar="MODEL[:EFFORT]")
    for field in ("--scope", "--quality"):
        reviewing.add_argument(field, required=True, choices=("pass", "fail"))
    reviewing.add_argument("--note")
    review_mode.add_argument("mode", choices=("on", "off", "status"))
    closing.add_argument("--result", required=True, choices=("accepted", "rejected", "cancelled"))
    closing.add_argument("--reject-type", choices=reject_tracker.VALID_TYPES)
    closing.add_argument("--reason", default="")
    closing.add_argument("--check", action="append", default=[])
    closing.add_argument("--timeout", metavar="SECONDS", **receipt.CHECK_TIMEOUT)
    closing.add_argument("--accept-flag", action="append", default=[])
    closing.add_argument("--no-receipt")
    closing.add_argument("--finished-at")
    closing.add_argument("--review-waived", metavar="REASON", help="Operator's reason for waiving independent review.")
    commands.add_parser("list")
    commands.add_parser("resume")
    commands.add_parser("show").add_argument("unit")
    for command in commands.choices.values():
        command.add_argument("--workspace", type=Path, default=argparse.SUPPRESS)
        if command not in (opening, launching, reviewing, review_mode, closing):
            command.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        ws = args.workspace.resolve()
        if args.command == "review-mode":
            if args.mode == "status":
                mode, since = read_review_mode(ws)
                print(f"Independent review has been {mode} since {since}." if since
                      else "Independent review is on by default.")
            else:
                set_review_mode(ws, args.mode)
            return 0
        path = safe_output(ws, LOG)
        if args.command == "launched":
            record_launch(ws, args.unit)
            print(f"{args.unit} launched.")
        elif args.command == "review":
            record_review(ws, args.unit, by=args.by, scope=args.scope, quality=args.quality, note=args.note)
            print(f"{args.unit} review recorded.")
        else:
            action = {"start": start, "finish": finish}.get(args.command, show)
            action(ws, path, args)
    except (ValueError, OSError, KeyError, TypeError, RecursionError, OverflowError, read_quota.QuotaError) as error:
        prefix = "Can start: no" if args.command == "start" else "Unit failed"
        message = str(error) if args.command == "finish" else " ".join(str(error).splitlines())
        print(message if isinstance(error, receipt.CheckError) else f"{prefix}. {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
