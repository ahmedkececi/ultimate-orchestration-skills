"""Plan approved units against a read-only snapshot of workspace quota."""

import argparse
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from graphlib import TopologicalSorter
from itertools import combinations
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import posixpath
import re
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalogs import _configure_stdio
import connect_ai
import resolve_lanes as r
import shared_quota


NODE_LIMIT = 128
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}")
DEFAULTS = dict(role="coding", size="m", min_score=None, after=[], required=True, priority=1, review="none")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key {key}")
        result[key] = value
    return result


def check_keys(obj, allowed):
    if not isinstance(obj, dict):
        raise ValueError("Expected a JSON object")
    for key in obj:
        if key not in allowed:
            raise ValueError(f"Unknown key {key}")


def timestamp(value, field):
    if not isinstance(value, str) or not TIMESTAMP.match(value):
        raise ValueError(f"{field} needs an ISO date and time")
    return r.parse_iso_utc(value, field)


def validate(data):
    check_keys(data, {"version", "units"})
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Expected version 1")
    if not isinstance(data.get("units"), list) or not 1 <= len(data["units"]) <= 12:
        raise ValueError("Expected 1 to 12 units")
    units = {}
    assumed = {}
    for item in data["units"]:
        check_keys(item, DEFAULTS.keys() | {"id", "restricted", "lane", "deadline", "files"})
        uid = r._validate_unit_id(item.get("id"))
        if uid in units:
            raise ValueError(f"Duplicate id {uid}")
        u = {**DEFAULTS, **item, "id": uid}
        assumed.update({f"{uid}.{k}": v for k, v in DEFAULTS.items() if k not in item})
        for field in ("restricted", "required"):
            if type(u.get(field)) is not bool:
                raise ValueError(f"{uid}.{field} must be a boolean")
        for field, values in (("role", r.ROLES), ("size", ("xs", "s", "m", "l")),
                              ("review", ("none", "normal", "independent"))):
            if u[field] not in values:
                raise ValueError(f"Invalid {uid}.{field}")
        if type(u["priority"]) is not int or not 0 <= u["priority"] <= 3:
            raise ValueError(f"Invalid {uid}.priority")
        floor = u["min_score"]
        if floor is not None and (type(floor) not in (int, float) or not 0 <= floor <= 100):
            raise ValueError(f"Invalid {uid}.min_score")
        if "lane" in u:
            try:
                model, effort = r.parse_candidate_spec(u["lane"])
                if not r.LANE_ID.fullmatch(model) or not r.LANE_ID.fullmatch(effort) or "/" in effort:
                    raise ValueError
            except ValueError as err:
                raise ValueError(f"Invalid {uid}.lane, expected MODEL:EFFORT") from err
            u["fixed"] = r.lane_key(model, effort, "")[:2]
        if "deadline" in u:
            u["deadline"] = timestamp(u["deadline"], f"{uid}.deadline")
        if "files" in u:
            files = u["files"]
            if not isinstance(files, list) or any(not isinstance(p, str) or not p.strip() or "\0" in p for p in files):
                raise ValueError(f"Invalid {uid}.files")
            paths = [PurePosixPath(posixpath.normpath(p.replace("\\", "/"))) for p in files]
            if any(path.is_absolute() or path.parts[:1] == ("..",) or PureWindowsPath(p).drive
                   for p, path in zip(files, paths)):
                raise ValueError(f"{uid}.files must use paths inside the project")
            u["files"] = tuple(dict.fromkeys(paths))
        after = u["after"]
        if (not isinstance(after, list) or not all(isinstance(x, str) for x in after)
                or len(set(after)) != len(after)):
            raise ValueError(f"Invalid {uid}.after")
        units[uid] = u
    for uid, u in units.items():
        for dep in u["after"]:
            if dep not in units:
                raise ValueError(f"Unknown id {dep} in {uid}.after")
    TopologicalSorter({uid: u["after"] for uid, u in units.items()}).prepare()
    return units, assumed


def key(row):
    return r.lane_key(row["model"], row["effort"], row["pool"])


def name(row):
    return f"{row['model']}:{row['effort']}" if row else None


def load_inputs(workspace, now):
    if not workspace.is_dir():
        raise ValueError(f"Missing workspace {workspace}")
    profile = workspace / r.WORKSPACE_PROFILE
    lanes = r.parse_authorized_lanes(profile.read_text(encoding="utf-8-sig")) if profile.is_file() else None
    path = workspace / r.WORKSPACE_MEASUREMENTS
    text = (path if path.is_file() else r.BUNDLED_MEASUREMENTS).read_text(encoding="utf-8-sig")
    history = r.parse_historical_candidates(text)
    if r.WORKSPACE_DELIMITER in text or not path.is_file() or path.resolve() == r.BUNDLED_MEASUREMENTS:
        bundled = r.BUNDLED_MEASUREMENTS.read_text(encoding="utf-8-sig")
        known = {key(row) for row in history}
        for row in r.parse_historical_candidates(bundled) + r.parse_superseded_candidates(bundled):
            if key(row) not in known:
                history.append(row)
                known.add(key(row))
    _, candidates = r.routing_measurements(history, text, now)
    return dict(candidates=[c for c in candidates if key(c) in (lanes or {})],
                workspace=workspace, authorized_lanes=lanes or {}, pool_limits=r.read_limits(workspace, now),
                connections=connect_ai.load(workspace),
                selected_accounts=r.accounts.selections(r.accounts.load(workspace)),
                outcomes=r.summarize(r.load_outcomes(workspace), r.canonical_model_id))


def add_burn(used, row, connections):
    result = dict(used)
    for scope, windows in row["reservation_budgets"].items():
        for window, budget in windows.items():
            k = scope, window
            result[k] = round(result.get(k, 0) + budget["remaining"], 4)
    card = connections.get(row["pool"])
    if card and connect_ai.budget_kind(card):
        amount = connect_ai.estimate(card, row["model"], row["unit_size"])
        for pool, other in connections.items():
            if pool == row["pool"] or "budget" in card and other.get("budget") == card["budget"]:
                k = pool, "api_budget"
                result[k] = result.get(k, 0) + amount
    return tuple(sorted(result.items()))


@dataclass
class Choice:
    lane: dict
    review: str
    reviewer: object
    extra: int
    used: tuple
    seconds: float


class Snapshot:
    def __init__(self, raw, now, inputs, *, workspace=None, sharing=None, initial=None):
        self.now = now
        self.inputs = inputs
        self.raw, self.states, _, _, reserved = r.routing_quota(
            raw, now, r.DEFAULT_STALE_MINUTES, inputs.get("selected_accounts"), shared_workspace=sharing,
        )
        self.workspace = workspace
        self.connections = inputs.get("connections", {})
        if self.connections:
            connect_ai.prepare(workspace, self.connections, inputs["candidates"], self.states,
                               inputs["authorized_lanes"], None, now)
        pending = r.parse_pending(raw)
        self.taken = pending.keys() | r._finished_units(raw).keys()
        self.initial = initial if initial is not None else tuple(sorted(
            ((p, w), v) for p, windows in reserved.items() for w, v in windows.items()))
        self.calibration = r.parse_calibration(raw)
        self.cache = {}
        self.below = {}

    def routes(self, used, role, size, restricted, author=None):
        k = used, role, size, restricted, author
        if k not in self.cache:
            reservations = {}
            for (pool, window), value in used:
                reservations.setdefault(pool, {})[window] = value
            self.cache[k] = r.resolve_lanes(**self.inputs, provider_states=self.states, state_loaded=True,
                                            calibration=self.calibration, reservations=reservations, now=self.now,
                                            role=role, unit_size=size, restricted_data=restricted, author_family=author)
        return self.cache[k]

    def projected(self, used):
        amounts = dict(used)
        return {p: {w + "_pct": round(obs["pct"] + amounts.get((p, w), 0), 2)
                    for w, obs in state["observations"].items()}
                for p, state in self.states.items() if state["observations"]}

    def choices(self, u, used, elapsed, lanes=None):
        if u["id"] in self.taken:
            return [], ("operator needed", "This ID already has a pending or finished attempt.")
        role, restricted = u["role"], u["restricted"]
        result = self.routes(used, role, u["size"], restricted)
        allowed = [x for x in result["ranked"] + result["excluded"]
                   if ("fixed" not in u or key(x)[:2] == u["fixed"])
                   and r.PERMISSION_REASONS.isdisjoint(x.get("reasons", ()))]
        if not allowed:
            return [], ("operator needed", "No authorized lane for this role and data.")
        measured = [x for x in allowed if x["score"] is not None
                    and (u["min_score"] is None or x["score"] >= u["min_score"])]
        if not measured:
            return [], ("operator needed", "No measured lane meets the score floor.")
        ready = [x for x in measured if "rank" in x and r.dispatch_ok(x)]
        if not ready:
            if all(r.POOL_CLOSED in x.get("reasons", ()) for x in measured):
                return [], ("operator needed", "The operator closed the pool.")
            if any(x["stale"] or x["quota_unknown"] for x in measured):
                return [], ("operator needed", "Refresh missing or stale quota readings.")
            if any(x.get("protection_applies") for x in measured):
                return [], ("impossible", "The pool is protected while another lane is available.")
            return [], ("impossible", "Wait for available quota or another approved lane.")
        # Keep the original quality comparison even when a better lane runs out of quota.
        if (role, restricted) not in self.below:
            baseline = r.resolve_lanes(**self.inputs, provider_states={}, role=role, restricted_data=restricted)
            self.below[role, restricted] = {key(row) for row in baseline["ranked"] if row["tier"] != "equivalent"}
        options = []
        blocked = None
        for row in ready:
            below = row["tier"] != "equivalent" or key(row) in self.below[role, restricted]
            review = "recommended" if below and u["review"] == "none" else u["review"]
            work = add_burn(used, row, self.connections)
            reviewers = [None]
            if review != "none":
                family = row["family"]
                checks = self.routes(work, "review", "s", restricted, family)
                reviewers = [x for x in checks["ranked"] if r.dispatch_ok(x)
                             and (review == "normal" or (family != "unknown" and x["cross_family"]))]
                if review == "recommended":
                    reviewers.append(None)
            if lanes is not None:
                lanes.append(dict(lane=name(row), pool=row["pool"], score=row["score"], review=review,
                                  review_lanes=[name(x) for x in reviewers if x]))
            if not reviewers:
                blocked = blocked or ("operator needed", f"No {review} reviewer can take this data and fit the quota.")
            for reviewer in reviewers:
                total = add_burn(work, reviewer, self.connections) if reviewer else work
                times = [x["latency_s"] for x in (row, reviewer) if x]
                seconds = sum(times) if None not in times else float("inf")
                if "deadline" in u and elapsed + seconds > (u["deadline"] - self.now).total_seconds():
                    blocked = ("impossible", "Cannot confirm completion by the deadline.")
                    continue
                # Prefer a reviewer when one fits, but keep the work possible without one.
                extra = (1 if reviewer else 2) if review == "recommended" else 0
                options.append(Choice(row, review, reviewer, extra, total, seconds))
        return options, blocked


def search(units, snapshot):
    limit = NODE_LIMIT if len(units) > 6 else None
    ranked = sorted(units, key=lambda uid: (not units[uid]["required"], -units[uid]["priority"],
                                           units[uid].get("deadline", datetime.max.replace(tzinfo=timezone.utc))))
    required = {uid for uid in units if units[uid]["required"]}
    best = {}
    best_score = ()
    seen = {}
    nodes = 0

    def visit(path, used, extra, elapsed, required_score):
        nonlocal best, best_score, nodes
        done = frozenset(path)
        peak = max((v for pool in snapshot.projected(used).values() for v in pool.values()), default=0)
        quality = -extra, -peak, -elapsed
        # Optional work after the last required unit must not change its lane or add a review.
        if path and next(reversed(path)) in required:
            required_score = quality
        k = done, used
        costs = seen.setdefault(k, [])
        if any(e <= extra and t <= elapsed and s >= required_score for e, t, s in costs):
            return
        costs.append((extra, elapsed, required_score))
        nodes += 1
        kept = required & done
        priorities = tuple(sorted((units[uid]["priority"] for uid in kept), reverse=True))
        score = len(kept), priorities, required_score, len(done), quality
        if score > best_score:
            best, best_score = path, score
        if len(kept) < len(required) == best_score[0] and quality < best_score[2]:
            return
        tried = []
        for uid in ranked:
            u = units[uid]
            if uid in done or not done.issuperset(u["after"]):
                continue
            if limit and nodes >= limit:
                return
            if uid not in dependencies and uid not in snapshot.taken:
                spec = {k: v for k, v in u.items() if k != "id"}
                if spec in tried:
                    continue
                tried.append(spec)
            choices, _ = snapshot.choices(u, used, elapsed)
            for choice in choices:
                if limit and nodes >= limit:
                    return
                visit({**path, uid: choice}, choice.used, extra + choice.extra,
                      elapsed + choice.seconds, required_score)

    dependencies = {dep for u in units.values() for dep in u["after"]}
    visit({}, snapshot.initial, 0, 0, (0, 0, 0))
    return best, dict(search="best found" if limit else "best", node_limit=limit, nodes=nodes,
                      feasible=required.issubset(best))


def resets(snapshot):
    raw = snapshot.raw
    times = {}
    for pool, state in snapshot.states.items():
        for window, observation in state["observations"].items():
            try:
                when = timestamp(observation["resets_at"], "resets_at")
            except ValueError:
                continue
            if when > snapshot.now:
                times[pool, window] = when
    for when in sorted(set(times.values())):
        cleared = {k for k, reset in times.items() if reset <= when}
        updated = dict(raw)
        for pool in raw:
            if pool in r.RESERVED_STATE_KEYS:
                continue
            updated[pool] = dict(raw[pool])
            for w in r.QUOTA_WINDOWS:
                if (r.normalize_state_key(pool), w) in cleared:
                    updated[pool][w + "_pct"] = 0
        yield when, cleared, Snapshot(updated, snapshot.now, snapshot.inputs, workspace=snapshot.workspace,
                                      initial=snapshot.initial)


def after_reset(future, u, used, elapsed):
    for when, cleared, snapshot in future:
        remaining = dict(used)
        # Work simulated before the reset clears. Keep real outstanding reservations.
        for k in cleared:
            remaining.pop(k, None)
        remaining.update({k: v for k, v in snapshot.initial if k in cleared})
        delay = (when - snapshot.now).total_seconds()
        choices, _ = snapshot.choices(u, tuple(sorted(remaining.items())), max(delay, elapsed))
        if choices:
            return when, snapshot, choices[0]
    return None


def conflict(units, snapshot, initial, best, future, rows):
    for uid, options in initial.items():
        if not options or units[uid]["after"]:
            continue
        first = options[0]
        for other, ready in initial.items():
            u = units[other]
            if uid == other or not u["required"] or not ready or set(u["after"]) - {uid}:
                continue
            if snapshot.choices(u, first.used, first.seconds)[0]:
                continue
            line = f"Starting {uid} on {name(first.lane)} now leaves {other} waiting"
            retry = after_reset(future, u, first.used, first.seconds)
            if retry:
                line += " until " + retry[0].strftime("%H:%M UTC on %Y-%m-%d")
            if uid in best and other in best and key(best[uid].lane) != key(first.lane):
                return line + f". Use {name(best[uid].lane)} for {uid}."
            if uid in best and other in best and name(first.reviewer) != name(best[uid].reviewer):
                return line + f". Use {name(best[uid].reviewer)} to review {uid}."
            if other in best:
                return line + f". Plan {other} first."
            return line + ". Wait and recheck quota."
    for row in rows:
        uid = row["id"]
        u = units[uid]
        if u["required"] and uid not in best:
            elapsed = 0
            if initial[uid]:
                for prior, choice in best.items():
                    elapsed += choice.seconds
                    if not snapshot.choices(u, choice.used, elapsed)[0]:
                        return (f"Starting {prior} on {name(choice.lane)} in this order leaves {uid} waiting. "
                                + row["reason"])
            return f"{uid} cannot start in this plan. " + row["reason"]
    return "No required unit has to wait for quota."


def file_conflicts(units, order):
    prior = {}
    for uid in order:
        prior[uid] = set(units[uid]["after"]).union(*(prior[dep] for dep in units[uid]["after"]))
    for a, b in combinations(order, 2):
        if a in prior[b]:
            continue
        paths = set()
        for left in units[a].get("files", ()):
            for right in units[b].get("files", ()):
                if left == right or left in right.parents:
                    paths.add(right)
                elif right in left.parents:
                    paths.add(left)
        for path in sorted(paths):
            yield dict(units=[a, b], path=path.as_posix())


def plan(data, raw, now, *, workspace=None, **inputs):
    units, assumed = validate(data)
    transaction = shared_quota.transaction(workspace) if workspace is not None else nullcontext()
    with transaction as sharing:
        snapshot = Snapshot(raw, now, inputs, workspace=workspace, sharing=workspace if sharing else None)
    best, summary = search(units, snapshot)
    used = best[next(reversed(best))].used if best else snapshot.initial
    elapsed = sum(choice.seconds for choice in best.values())
    future = list(resets(snapshot))
    overlaps = list(file_conflicts(units, best))
    serial_after = {}
    for entry in overlaps:
        first, second = entry["units"]
        serial_after.setdefault(second, {})[first] = None
    initial = {}
    rows = []
    for uid, u in units.items():
        lanes = []
        initial[uid], _ = snapshot.choices(u, snapshot.initial, 0, lanes)
        choice = best.get(uid)
        projected = snapshot
        reset_at = None
        if choice:
            changed = initial[uid] and key(choice.lane) != key(initial[uid][0].lane)
            status = "with another lane" if changed else "now"
            reason = "Use this alternative in the proposed order." if changed else "Fits in the proposed order."
        elif not best.keys() >= set(u["after"]):
            status = "impossible"
            reason = "Waiting for " + ", ".join(x for x in u["after"] if x not in best) + "."
        else:
            _, blocked = snapshot.choices(u, used, elapsed)
            retry = after_reset(future, u, used, elapsed) if blocked else None
            if retry:
                when, projected, choice = retry
                status = "after reset"
                reset_at = r.format_iso_precise(when)
                reason = f"Wait until {reset_at} and refresh quota."
            else:
                status, reason = blocked or ("operator needed", "Search limit reached. Check this unit separately.")
        review = lanes[0]["review"] if len(lanes) == 1 else u["review"]
        rows.append(dict(id=uid, status=status, reason=reason, lanes=lanes, reset_at=reset_at,
                         lane=name(choice.lane) if choice else u.get("lane"),
                         pool=choice.lane["pool"] if choice else None,
                         score=choice.lane["score"] if choice else None,
                         review=choice.review if choice else review,
                         review_lane=name(choice.reviewer) if choice else None,
                         review_pool=choice.reviewer["pool"] if choice and choice.reviewer else None,
                         projected=projected.projected(choice.used if choice else used),
                         **({"serial_after": list(serial_after[uid])} if uid in serial_after else {})))
    unchecked = ", ".join(uid for uid, u in units.items() if "files" not in u)
    return {**summary, "assumed": assumed, "order": list(best), "units": rows,
            "conflict": conflict(units, snapshot, initial, best, future, rows), "file_conflicts": overlaps,
            **({"file_conflict_note": f"File conflicts were not checked for {unchecked}."} if unchecked else {})}


def markdown(report):
    heading = report["search"]
    if report["node_limit"]:
        heading += f" ({report['node_limit']} node limit)"
    lines = [f"# Quota plan ({heading})", "", "Order " + (" → ".join(report["order"]) or "none")]
    if report["assumed"]:
        lines.append("Assumed " + ", ".join(f"{k}={json.dumps(v)}" for k, v in report["assumed"].items()))
    for u in report["units"]:
        lines.extend(["", f"## {u['id']} — {u['status']}", u["reason"],
                      f"Lane {u['lane'] or 'none'}, review {u['review_lane'] or 'none'}"])
        for x in u["lanes"]:
            reviews = ", ".join(x["review_lanes"]) or "none"
            lines.append(f"- {x['lane']} ({x['pool']}, score {x['score']}), {x['review']} review ({reviews})")
        for pool, windows in u["projected"].items():
            lines.append(pool + " " + ", ".join(f"{w[:-4]} {v}%" for w, v in windows.items()))
    lines += ["", report["conflict"]]
    for entry in report["file_conflicts"]:
        first, second = entry["units"]
        lines.append(f"{first} and {second} overlap at {entry['path']}. Run {second} after {first}.")
    if "file_conflict_note" in report:
        lines.append(report["file_conflict_note"])
    return "\n".join(lines)


def main(argv=None):
    _configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--units", required=True, type=Path)
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--now")
    args = parser.parse_args(argv)
    try:
        now = timestamp(args.now, "--now") if args.now is not None else datetime.now(timezone.utc)
        data = json.loads(args.units.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
        state = args.workspace / r.WORKSPACE_STATE
        raw = json.loads(state.read_text(encoding="utf-8-sig")) if state.is_file() else {}
        report = plan(data, raw, now, **load_inputs(args.workspace, now))
    except (OSError, ValueError, RecursionError, OverflowError) as err:
        parser.error(str(err))
    print(json.dumps(report, indent=2) if args.format == "json" else markdown(report))
    return 0 if report["feasible"] else 3


if __name__ == "__main__":
    sys.exit(main())
