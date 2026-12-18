"""Runs an approved plan: who gets GO, what a reply changes, and when a new plan is needed.

Rules that never change:
  * A team gets GO only when every job it depends on is confirmed done, and its own earlier job is finished.
  * Finished and running jobs are never planned again.
  * If the jobs, teams or order change, nothing new is sent until the operator approves.

No screen code and no internet here. `state` is a plain dict that can be saved as JSON.
"""
import json
import math
import secrets
from datetime import datetime
from pathlib import Path

from shared.connect import find_cascades, judge, propose
from shared.shapes import CascadeWarning, Change, Fact, Plan, Proposal, TravelTime
from .incident import activate
from .live import _proposal, replan, same_orders
from .pipeline import _add_fix_needs, _agent_talk
from .planner import MOVE, _move_times

DATA = Path(__file__).resolve().parent.parent / "data"
REMIND_AFTER = 2          # minutes past its end before a silent team is reminded, and again before "call them"
TELL_AFTER = 3            # a waiting team hears about a later start only when it moves this much
TRIES = 3


def _names(file):
    return {x["id"]: x["name"] for x in json.loads((DATA / file).read_text(encoding="utf-8"))}


UNITS, ZONES = _names("units.json"), _names("zones.json")
OPTIONS = {o["option_id"]: o for o in json.loads((DATA / "options.json").read_text(encoding="utf-8"))}
DEPTS = {"police": "Police", "eb": "EB", "fire_rescue": "Fire and Rescue", "flood": "Flood"}


# ---------- reading the state ----------
def _plan(state) -> Plan:
    return Plan(**state["plan"])


def _done(state) -> dict:
    return {i: r["at"] for i, r in state["reports"].items() if r["state"] == "done"}


def _true(state, plan) -> set:
    done = _done(state)
    return {g for s in plan.steps if s.option_id in done for g in s.gives}


def _before(plan, step):
    """This team's job just before this one, or None."""
    mine = [s for s in plan.steps if s.unit == step.unit]
    i = next(k for k, s in enumerate(mine) if s.option_id == step.option_id)
    return mine[i - 1] if i else None


def _ready(state, plan, step) -> bool:
    if step.option_id in state["go"] or step.option_id in _done(state):
        return False
    prev = _before(plan, step)
    return all(n in _true(state, plan) for n in step.needs) and (prev is None or prev.option_id in _done(state))


def _waits_for(state, plan, step) -> str:
    """What is still missing, in plain words."""
    true, out = _true(state, plan), []
    for n in step.needs:
        if n not in true:
            who = next((s for s in plan.steps if n in s.gives), None)
            out.append(f"{UNITS.get(who.unit, who.unit)} finishes: {_low(who.action)}" if who else n.replace(":", " ").replace("_", " "))
    prev = _before(plan, step)
    if prev and prev.option_id not in _done(state):
        out.append(f"you finish: {_low(prev.action)}")
    return "; ".join(dict.fromkeys(out))


def _travel(state, unit, zone):
    t = next((x for x in state["times"] if x["unit"] == unit and x["zone"] == zone), None)
    return None if t is None or t["minutes"] is None else t["minutes"]


# ---------- the clock: same jobs and order, new minutes ----------
def _retime(state, plan, now) -> Plan:
    """Keep every job, team and order. Only move the minutes to fit what has really happened."""
    done, moves, ends, starts = _done(state), _move_times(), {}, {}
    left = list(plan.steps)
    while left:
        before = len(left)
        for s in list(left):
            prev = _before(plan, s)
            givers = [next((x.option_id for x in plan.steps if n in x.gives), None) for n in s.needs]
            wait_on = [g for g in givers if g] + ([prev.option_id] if prev else [])
            i = s.option_id
            if i not in done and any(w not in ends for w in wait_on):
                continue
            work = state["work"].get(i, s.end - s.start)
            if i in done:
                ends[i] = done[i]
                starts[i] = min(state["go"].get(i, s.start), done[i]) if s.start > done[i] else s.start
            else:
                if prev is None:
                    arrive = state["left"].get(s.unit, 0) + (_travel(state, s.unit, s.zone) or 0)
                elif any(g.startswith("moved:") for g in prev.gives):
                    arrive = ends[prev.option_id] + max(_travel(state, s.unit, s.zone) or 0, MOVE)
                else:
                    arrive = ends[prev.option_id] + (0 if prev.zone == s.zone else moves.get((prev.zone, s.zone)) or MOVE)
                first = max([math.ceil(arrive)] + [ends[w] for w in wait_on])
                going = i in state["go"]
                starts[i] = max(first, state["go"][i]) if going else max(first, now)
                r = state["reports"].get(i)
                ends[i] = max(r["at"] if r and r["state"] == "late" else starts[i] + work, now if going else 0)
                starts[i] = min(starts[i], ends[i])
            left.remove(s)
        if len(left) == before:               # cannot happen with a checked plan; keep the old minutes rather than stop
            for s in left:
                starts[s.option_id], ends[s.option_id] = s.start, s.end
            break
    steps = sorted((s.model_copy(update={"start": starts[s.option_id], "end": ends[s.option_id]}) for s in plan.steps),
                   key=lambda s: (s.start, s.end, s.option_id))
    out = max((s for s in steps if any(g.startswith("people_out:") for g in s.gives)), key=lambda s: s.end, default=None)
    return plan.model_copy(update={"steps": steps, "last_person_out": out and out.end, "worst_zone": out and out.zone,
                                   "worst_wait": out and out.end})


# ---------- messages ----------
# Phones see clock time (HH:MM, 24-hour), never plan minutes. Titles are a friendly status and the team; the colour
# comes from the ntfy tag (notify.TAGS). Bodies are at most 4 short lines, the action first.
STATUS = {"GO": "Go ahead", "WAIT": "Get ready", "GO_AND_WAIT": "Get ready", "UPDATE": "Time changed",
          "STAND_DOWN": "Not needed now", "REMINDER": "How is it going?"}
# Needs that get a safety line in GO, in this order, best first within a line. At most MAX_SAFETY lines.
SAFETY = (("power", ("power_confirmed", "power_off"), {"power_confirmed": "\u26a1 Power at {place} is off ({unit} checked at {at})",
                                                       "power_off": "\u26a1 Power at {place} was cut ({unit} at {at})"}),
          ("fire", ("fire_out",), {"fire_out": "\U0001f525 Fire at {place} is out ({unit} at {at})"}),
          ("route", ("passable",), {"passable": "\U0001f691 Route to {hospital} checked passable ({unit} at {at})"}))
MAX_SAFETY = 2


def _clock(state, minute) -> str:
    """A plan minute as clock time, counted from when the plan was approved and sent (state["started_at"])."""
    base = state.setdefault("started_at", datetime.now().strftime("%H:%M"))
    h, m = (int(x) for x in str(base).split(":")[:2])
    total = h * 60 + m + math.ceil(minute - 1e-9)
    return f"{total // 60 % 24:02d}:{total % 60:02d}"


def _unit(u) -> str:
    return UNITS.get(u, u)


def _place(z) -> str:
    return ZONES.get(z, z)


def _act(step) -> str:
    return step.action.strip().rstrip(".")


def _message(state, step, kind, lines) -> dict:
    state["sent"] += 1
    return {"id": f"{state['dispatch_id']}-{state['sent']}", "dispatch_id": state["dispatch_id"], "department": step.department,
            "unit": step.unit, "option_id": step.option_id, "kind": kind,
            "title": f"{STATUS[kind]} · {_unit(step.unit)}", "text": "\n".join(x for x in lines if x)}


def _low(text) -> str:
    return text[:1].lower() + text[1:]


def _safety(state, plan, step) -> list[str]:
    """Facts this job needs that an earlier job in this plan made true and its team reported Done. Never invented:
    no such fact, no line. At most MAX_SAFETY lines: any more are joined onto the last one."""
    done, lines = _done(state), []
    for _, kinds, text in SAFETY:
        for kind in kinds:
            need = next((n for n in step.needs if n.split(":")[0] == kind), None)
            giver = need and next((x for x in plan.steps if need in x.gives and x.option_id in done
                                   and x.option_id != step.option_id), None)
            if giver:
                target = need.split(":", 1)[1] if ":" in need else ""
                place = _place(target) if kind == "fire_out" and target in ZONES else _place(step.zone)
                lines.append(text[kind].format(place=place, hospital=_hospital(state, step) if kind == "passable" else "",
                                               unit=_unit(giver.unit), at=_clock(state, done[giver.option_id])))
                break
    return lines[:MAX_SAFETY - 1] + [" · ".join(lines[MAX_SAFETY - 1:])] if len(lines) > MAX_SAFETY else lines


def _hospital(state, step) -> str:
    """The hospital this incident sends casualties to, by name, if the data names it; else just "hospital".
    The "outside the power cut" choices go to a hospital the data does not name."""
    from module2_city import playbooks as pb
    try:
        hz = pb.hazards_for([Fact(**f) for f in state.get("facts") or []])
    except Exception:
        return "hospital"
    if step.option_id in hz.get("far_hospital_options", []) or hz.get("hospital") not in ZONES:
        return "hospital"
    return ZONES[hz["hospital"]]


def _first_line(s) -> str:
    """The action as written, first letter capitalised, and where, unless the action already names the place."""
    act, place = _act(s), _place(s.zone)
    act = act[:1].upper() + act[1:]
    return act if place.lower() in act.lower() else f"{act} at {place}"


def _go(state, plan, s) -> list[str]:
    return [_first_line(s), *_safety(state, plan, s), f"Aim to finish by {_clock(state, s.end)} · Tap Done when finished"]


def _after(state, plan, step) -> str:
    """What this job still waits for, in plain words: the job itself when there is one, else who must finish."""
    true, jobs = _true(state, plan), []
    for n in step.needs:
        if n not in true:
            who = next((s for s in plan.steps if n in s.gives), None)
            if who and who not in jobs:
                jobs.append(who)
    prev = _before(plan, step)
    mine = prev if prev and prev.option_id not in _done(state) else None
    if mine and not jobs:
        return f"you finish: {_low(_act(mine))}"
    if len(jobs) == 1 and not mine:
        return f"{_unit(jobs[0].unit)} finishes: {_low(_act(jobs[0]))}"
    names = (["you"] if mine else []) + list(dict.fromkeys(_unit(j.unit) for j in jobs))
    if not names:
        return ""
    return names[0] + " finishes" if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]} finish"


def _wait(state, plan, s) -> list[str]:
    return [f"Next: {_act(s)}", None if _before(plan, s) else "You can drive there now and wait at a safe distance",
            f"Start after {_after(state, plan, s) or 'control says go'} (about {_clock(state, s.start)})"]


def _late_reason(state, plan, step, now) -> str:
    """The running job this one waits for, directly or further back, that is late. Empty if there is none."""
    done, by_id = _done(state), {s.option_id: s for s in plan.steps}
    seen, todo, late = set(), [step], []
    while todo:
        s = todo.pop()
        prev = _before(plan, s)
        for w in [x for n in s.needs for x in plan.steps if n in x.gives] + ([prev] if prev else []):
            if w.option_id in seen or w.option_id in done:
                continue
            seen.add(w.option_id)
            todo.append(w)
            i = w.option_id
            if i in state["go"] and (state["reports"].get(i, {}).get("state") == "late" or now >= state["due"].get(i, w.end)):
                late.append(by_id[i])
    if not late:
        return ""
    w = max(late, key=lambda x: x.end)
    left = math.ceil(w.end - now)
    if left >= 2:
        return f"{_unit(w.unit)} needs {left} more minutes"
    return f"{_unit(w.unit)} is almost done" if left == 1 else f"{_unit(w.unit)} is running late"


def _advance(state, now) -> list[dict]:
    """Move the minutes, then tell the teams that can start, and those whose time moved a lot."""
    plan = _retime(state, _plan(state), now)
    state["plan"] = plan.model_dump()
    if state["pending"] or state["hold"]:
        return []
    out = []
    for s in plan.steps:
        if _ready(state, plan, s):
            state["go"][s.option_id] = now
            state["due"][s.option_id] = s.end
            state["told"][s.option_id] = s.start
            out.append(_message(state, s, "GO", _go(state, plan, s)))
        elif s.option_id not in state["go"] and s.option_id not in _done(state):
            if s.option_id in state["told"] and s.start - state["told"][s.option_id] >= TELL_AFTER:
                was, state["told"][s.option_id] = state["told"][s.option_id], s.start
                out.append(_message(state, s, "UPDATE", [f"Your start moved to {_clock(state, s.start)} (was {_clock(state, was)})",
                                                          _late_reason(state, plan, s, now)]))
    if all(s.option_id in _done(state) for s in plan.steps):
        state["finished"] = now
    return out


def _outcome(state, messages=(), reason="", ignored=False) -> dict:
    return {"state": state, "messages": list(messages), "needs_approval": bool(state["pending"]),
            "new_plan": state["pending"] and state["pending"]["plan"], "reason": reason, "hold": state["hold"], "ignored": ignored}


# ---------- public ----------
def start(result: dict, early=None, started_at=None) -> tuple[dict, list[dict]]:
    """After the operator approves. Every team gets one message per job: GO, or WAIT and what it waits for.
    started_at ("HH:MM", when the plan was approved) is minute 0 of the plan: phones are told clock times from it."""
    from shared.connect import travel_times
    plan = result["plan"]
    times = travel_times(result.get("closed_roads") or [], result.get("dark_junctions") or [])
    state = {"dispatch_id": secrets.token_hex(6), "plan": plan.model_dump(), "facts": [f.model_dump() for f in result["facts"]],
             "changes": [c.model_dump() for c in result.get("changes") or []], "rejected": list(result.get("rejected") or []),
             "warnings": [w.model_dump() for w in result.get("warnings") or []], "times": [t.model_dump() for t in times],
             "work": {s.option_id: s.end - s.start for s in plan.steps}, "left": {s.unit: 0 for s in plan.steps},
             "first": {s.option_id: [s.start, s.end] for s in plan.steps},
             "reports": {}, "reached": [], "go": {}, "due": {}, "told": {}, "seen": [], "reminded": {}, "call": [],
             "pending": None, "hold": None, "finished": None, "sent": 0, "now": 0,
             "started_at": (started_at or datetime.now().strftime("%H:%M"))[:5]}
    messages = _advance(state, 0)
    plan = _plan(state)
    for s in plan.steps:
        if s.option_id not in state["go"]:
            state["told"][s.option_id] = s.start
            messages.append(_message(state, s, "WAIT", _wait(state, plan, s)))
    return state, messages


def on_reply(state: dict, reply: dict, now: int) -> dict:
    """One reply from a phone, or from a team by radio."""
    now = state["now"] = max(int(now), state["now"])
    plan, i, kind = _plan(state), reply.get("option_id"), reply.get("state")
    step = next((s for s in plan.steps if s.option_id == i and s.unit == reply.get("unit")), None)
    if reply.get("dispatch_id") != state["dispatch_id"] or reply.get("id") in state["seen"] or step is None or state["finished"] is not None:
        return _outcome(state, reason="Old, repeated or unknown reply. Nothing changed.", ignored=True)
    state["seen"].append(reply.get("id"))
    name = UNITS.get(step.unit, step.unit)
    if i in _done(state):
        return _outcome(state, reason=f"{name} had already finished that job. Nothing changed.", ignored=True)
    if kind in ("reached", "done", "late"):
        for lst in (state["call"],):
            if i in lst:
                lst.remove(i)
    if kind == "reached":
        if i not in state["reached"]:
            state["reached"].append(i)
        return _outcome(state, reason=f"{name} reached {ZONES.get(step.zone, step.zone)}.")
    if kind == "done":
        if i not in state["go"]:              # nobody can finish a job that was never released
            return _outcome(state, reason=f"{name} tapped Done before getting GO. Call them to check.", ignored=True)
        state["reports"][i] = {"state": "done", "at": now}
        return _outcome(state, _advance(state, now), f"{name} finished: {_low(step.action)}.")
    if kind == "late":
        return _late(state, plan, step, int(reply.get("minutes") or 0), now)
    if kind == "failed":
        return _failed(state, plan, step, now)
    return _outcome(state, reason="Reply not understood.", ignored=True)


def _late(state, plan, step, minutes, now) -> dict:
    i, name = step.option_id, UNITS.get(step.unit, step.unit)
    state["reports"][i] = {"state": "late", "at": max(step.end, now) + minutes}
    state["due"][i] = state["reports"][i]["at"]
    state["reminded"].pop(i, None)
    same = _retime(state, plan, now)
    why = f"{name} is {minutes} min late. "
    if not state["pending"] and not state["hold"]:
        new = replan(plan, state["reports"], now, [TravelTime(**t) for t in state["times"]], [Change(**c) for c in state["changes"]])
        better = (new.status == "ok" and not same_orders(plan, new) and new.last_person_out is not None
                  and same.last_person_out is not None and new.last_person_out < same.last_person_out)
        if better and not _blocks(state, new):
            state["pending"] = {"plan": new.model_dump(), "proposals": None, "why": why}
            return _outcome(state, reason=why + f"A new order gets the last person out at minute {new.last_person_out} "
                                                f"instead of {same.last_person_out}.")
    return _outcome(state, _advance(state, now), why + f"Same jobs and order. Last person out: minute {same.last_person_out}.")


def _for_judges(state, plan) -> Plan:
    """The same plan on a clock the judges can read. Finished jobs get the times they were approved with, because a job
    that went faster than planned is not a mistake. Everything else moves later by one equal amount, so the order and
    every gap between the remaining jobs stay exactly as they are."""
    done, first = _done(state), state["first"]
    ends = [first[i][1] for i in done if i in first]
    rest = [s for s in plan.steps if s.option_id not in done]
    push = max([0] + [first[s.option_id][0] - s.start for s in rest if s.option_id in state["go"] and s.option_id in first]
               + ([max(ends) - min(s.start for s in rest)] if ends and rest else []))
    steps = [s.model_copy(update={"start": first[s.option_id][0], "end": first[s.option_id][1]}) if s.option_id in done and s.option_id in first
             else s.model_copy(update={"start": s.start + push, "end": s.end + push}) for s in plan.steps]
    return plan.model_copy(update={"steps": sorted(steps, key=lambda s: (s.start, s.end, s.option_id))})


def _blocks(state, plan, changes=None, warnings=None) -> list:
    facts = [Fact(**f) for f in state["facts"]]
    activate(facts)
    warnings = [CascadeWarning(**w) for w in state["warnings"]] if warnings is None else warnings
    changes = [Change(**c) for c in state["changes"]] if changes is None else changes
    return [v for v in judge(_for_judges(state, plan), facts, [], warnings, changes) if v.result == "block"]


def _failed(state, plan, step, now) -> dict:
    """This team is out. The agents choose again for the work that is left, and the judges check it."""
    name = UNITS.get(step.unit, step.unit)
    if not any(c["target"] == step.unit and c["kind"] == "remove_unit" for c in state["changes"]):
        state["changes"].append(Change(kind="remove_unit", target=step.unit, note="reported by the team").model_dump())
    for s in plan.steps:
        if s.unit == step.unit and s.option_id not in _done(state):
            state["reports"][s.option_id] = {"state": "failed", "at": now}
    facts, changes = [Fact(**f) for f in state["facts"]], [Change(**c) for c in state["changes"]]
    times = [TravelTime(**t) for t in state["times"]]
    activate(facts)
    gone = {i for i, r in state["reports"].items() if r["state"] == "failed"}
    keep = [s for s in plan.steps if (s.option_id in _done(state) or s.option_id in state["go"]) and s.option_id not in gone]
    kept_groups = {OPTIONS.get(s.option_id, {}).get("group") for s in keep}
    rejected, warnings, why = list(state["rejected"]), [CascadeWarning(**w) for w in state["warnings"]], "No other safe way was found."
    for _ in range(TRIES):
        before = list(rejected)
        picks = propose(facts, times, warnings, list(rejected), changes)
        talk = _agent_talk()
        picks = [p for p in picks if OPTIONS.get(p.option_id, {}).get("group") not in kept_groups] + [_proposal(s) for s in keep]
        warnings = find_cascades(picks)
        picks, _notes = _add_fix_needs(picks, warnings)
        new = replan(plan, state["reports"], now, times, changes, picks)
        if new.status != "ok":
            why = "; ".join(new.problems) or why
            break
        verdicts = judge(_for_judges(state, new), facts, [], warnings, changes)
        blocks = [v for v in verdicts if v.result == "block"]
        if not blocks:
            state.update(rejected=rejected, hold=None, warnings=[w.model_dump() for w in warnings])
            state["pending"] = {"plan": new.model_dump(), "proposals": [p.model_dump() for p in picks], "why": f"{name} can't do it.",
                                "round": {"proposals": [p.model_dump() for p in picks], "warnings": [w.model_dump() for w in warnings],
                                          "verdicts": [v.model_dump() for v in verdicts], "rejected_before": before, "talk": talk,
                                          "plan": new.model_dump()}}
            old = {(s.option_id, s.unit) for s in plan.steps}
            fresh = [s for s in new.steps if (s.option_id, s.unit) not in old]
            say = "; ".join(f"{_low(s.action)} ({UNITS.get(s.unit, s.unit)})" for s in fresh)
            return _outcome(state, reason=f"{name} can't do it. The agents chose: {say or 'the remaining teams carry on'}.")
        why = blocks[0].reason
        more = [v.option_id for v in blocks if v.option_id and v.option_id not in rejected]
        if not more:
            break
        rejected += more
    state["pending"] = None
    state["hold"] = f"{name} can't do it, and no safe plan is left. {why}"
    messages = [_message(state, s, "WAIT", [f"Please hold and do not start yet: {_low(_act(s))}", "Control is getting more help"])
                for s in plan.steps
                if s.option_id not in state["go"] and s.option_id not in _done(state) and s.option_id not in gone]
    return _outcome(state, messages, state["hold"])


def approve(state: dict, operator: str, now: int | None = None) -> dict:
    """The operator accepts the waiting plan. Only teams whose orders changed hear about it."""
    if not state["pending"] or not (operator or "").strip():
        return _outcome(state, reason="Nothing was approved.", ignored=True)
    now = state["now"] = max(int(now if now is not None else state["now"]), state["now"])
    old, wait = _plan(state), state["pending"]
    picks = wait["proposals"] and [Proposal(**p) for p in wait["proposals"]]
    changes = [Change(**c) for c in state["changes"]]
    # Work went on while the operator decided, so fit the new plan to this minute and check it once more.
    new = replan(old, state["reports"], now, [TravelTime(**t) for t in state["times"]], changes, picks or None)
    blocks = _blocks(state, new, changes) if new.status == "ok" else []
    if new.status != "ok" or blocks:
        state["pending"], state["hold"] = None, "The new plan no longer works. " + (blocks[0].reason if blocks else "; ".join(new.problems))
        return _outcome(state, reason=state["hold"])
    state["pending"] = None
    now_has, had = {(s.option_id, s.unit) for s in new.steps}, {(s.option_id, s.unit) for s in old.steps}
    messages = [_message(state, s, "STAND_DOWN", [f"The new plan no longer needs you at {_place(s.zone)}. Thank you.",
                                                  f"Approved by {operator.strip()} at {_clock(state, now)}"])
                for s in old.steps if (s.option_id, s.unit) not in now_has and s.option_id not in _done(state)]
    for i in [i for i, r in state["reports"].items() if r["state"] == "failed"]:
        del state["reports"][i]
    for s in old.steps:
        if (s.option_id, s.unit) not in now_has and s.option_id not in _done(state):
            for k in ("go", "due", "told", "reminded", "reports"):
                state[k].pop(s.option_id, None)
            for k in ("reached", "call"):
                if s.option_id in state[k]:
                    state[k].remove(s.option_id)
    for s in new.steps:
        state["left"].setdefault(s.unit, now)
        if (s.option_id, s.unit) not in had:
            state["first"][s.option_id] = [s.start, s.end]
            state["work"][s.option_id] = next((p.minutes for p in picks or [] if p.option_id == s.option_id), s.end - s.start)
    state["plan"] = new.model_dump()
    # A released job that now comes after another job of the same team goes back to WAIT: one job at a time.
    for s in new.steps:
        prev = _before(new, s)
        if s.option_id in state["go"] and s.option_id not in _done(state) and prev and prev.option_id not in _done(state):
            for k in ("go", "due", "told", "reminded"):
                state[k].pop(s.option_id, None)
            if s.option_id in state["reached"]:
                state["reached"].remove(s.option_id)
    messages += _advance(state, now)
    plan = _plan(state)
    for s in plan.steps:
        if s.option_id not in state["told"] and s.option_id not in state["go"] and s.option_id not in _done(state):
            state["told"][s.option_id] = s.start
            messages.append(_message(state, s, "WAIT", _wait(state, plan, s)))
    return _outcome(state, messages, f"New plan approved by {operator}. Last person out: minute {plan.last_person_out}.")


def tick(state: dict, now: int) -> dict:
    """Finds teams that should have answered by now. One reminder, then the operator is told to call."""
    now = state["now"] = max(int(now), state["now"])
    if state["finished"] is not None:
        return _outcome(state)
    plan, messages, reason = _plan(state), [], ""
    for s in plan.steps:
        i = s.option_id
        if i not in state["go"] or i in _done(state) or state["reports"].get(i, {}).get("state") == "failed" or i in state["call"]:
            continue
        if i not in state["reminded"]:
            if now >= state["due"][i] + REMIND_AFTER:
                state["reminded"][i] = now
                messages.append(_message(state, s, "REMINDER", [f"{_act(s)} was due by {_clock(state, state['due'][i])}. "
                                                                 "Tap Done, Late or Can't do it."]))
        elif now >= state["reminded"][i] + REMIND_AFTER:
            state["call"].append(i)
            reason = f"No reply from {UNITS.get(s.unit, s.unit)}. Call them."
    messages += _advance(state, now)          # silent teams push the later jobs back
    return _outcome(state, messages, reason)


def board(state: dict) -> list[dict]:
    plan, rows = _plan(state), []
    for s in plan.steps:
        i, r = s.option_id, state["reports"].get(s.option_id, {}).get("state")
        status = ("done" if r == "done" else "problem" if r == "failed" else "late" if r == "late" else
                  "reached" if i in state["reached"] and i in state["go"] else "go" if i in state["go"] else "waiting")
        rows.append({"unit": s.unit, "department": s.department, "option_id": i, "action": s.action, "zone": s.zone, "start": s.start,
                     "end": s.end, "status": status, "call": i in state["call"], "at_site": i in state["reached"],
                     "waits_for": "" if i in state["go"] or r else _waits_for(state, plan, s)})
    return rows
