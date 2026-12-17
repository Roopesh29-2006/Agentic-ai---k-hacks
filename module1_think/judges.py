"""judge: five judges, plain code, no AI.

Safety and feasibility can block; they name an option to reject only if its group still has another option
(rule E). Otherwise they leave option_id empty and say the units must hold, so fire and rescue work is never
removed by a rejection. Fairness, data_trust and side_effects only warn.

Safety decides from the plan's own minutes, zones and units, and the hazard zones in data/area.json:
it walks through the plan minute by minute and checks who is standing where. It never reads reason text.
Unknown facts use their safer guess (rule F).
"""
import json
from collections import defaultdict
from pathlib import Path
from typing import Optional

from shared.shapes import Arrival, CascadeWarning, Change, Fact, Plan, PlanStep, Verdict
from .questions import AREA, SAFER

DATA = Path(__file__).resolve().parent.parent / "data"
OPTIONS = {o["option_id"]: o for o in json.loads((DATA / "options.json").read_text(encoding="utf-8"))}
UNITS = {u["id"] for u in json.loads((DATA / "units.json").read_text(encoding="utf-8"))}
LINKS = json.loads((DATA / "links.json").read_text(encoding="utf-8"))
HZ = AREA["hazards"]
MOVE_MINUTES = 2       # moving between two zones at the scene (same as the planner)
LATE_OK = 1.0          # SUMO may be up to 1 minute later than planned before feasibility blocks
NEVER = 10 ** 6
PROTECTED = ("fire_out:", "people_out:", "moved:")     # rejecting these would leave people behind


# ---------- facts, with safer guesses ----------
def fact(facts, name):
    f = next((f for f in facts if f.name == name), None)
    if f is None or f.value == "unknown":
        return SAFER[name][0] if name in SAFER else "unknown"
    return f.value


def _blocked_units(changes):
    return {c.target for c in changes if c.kind in ("remove_unit", "reserve_unit")}


# ---------- the plan's own timeline ----------
def true_from(steps: list[PlanStep], cond: str) -> int:
    """Minute a condition becomes true (end of the first step that gives it), or NEVER."""
    return min((s.end for s in steps if cond in s.gives), default=NEVER)


def held(steps, cond):
    """For "manned:<zone>": the minutes the place is really held. The unit holds it from the end of its job until it
    starts a job somewhere else. Returns a list of (from, until) intervals."""
    out = []
    for g in (s for s in steps if cond in s.gives):
        if g.option_id in HZ.get("remote_hold_options", []):
            out.append((g.end, NEVER))                   # e.g. portable signal power: safe after the team leaves
            continue
        later = [x.start for x in steps if x.unit == g.unit and x is not g and x.start >= g.start and x.zone != g.zone]
        out.append((g.end, min(later, default=NEVER)))
    return out


def true_at(steps, cond, minute) -> bool:
    if cond.startswith("manned:"):
        return any(a <= minute < b for a, b in held(steps, cond))
    return true_from(steps, cond) <= minute


def confirmed_from(steps):
    """power_confirmed counts only if a second person confirms (not a unit that did the cut), and only if the test
    starts after the cut has ended."""
    cutters = {s.unit for s in steps if HZ["live"]["off_by"] in s.gives}
    off = true_from(steps, HZ["live"]["off_by"])
    return min((s.end for s in steps if HZ["live"]["until"] in s.gives and s.unit not in cutters and s.start >= off),
               default=NEVER)


def move_gap(a, b, arr):
    """Minutes a unit needs between job a and job b: the hospital trip for ambulances, else 2 between zones."""
    if any(g.startswith("moved:") for g in a.gives):
        back = arr.get((b.option_id, b.unit))
        return back.planned if back else MOVE_MINUTES
    if a.zone == b.zone:
        return 0
    try:                                     # the same zone-to-zone drive time the planner used (SUMO)
        import math
        from module2_city.api import last_move_times
        t = last_move_times().get((a.zone, b.zone))
        if t is not None:
            return int(math.ceil(t))
    except Exception:
        pass
    return MOVE_MINUTES


def downstream(cuts):
    seen, todo = set(), list(cuts)
    while todo:
        n = todo.pop()
        for link in LINKS:
            if link["from"] == n and link["to"] not in seen:
                seen.add(link["to"])
                todo.append(link["to"])
    return seen


def nameable(option_id, changes) -> Optional[str]:
    """Rule E: name an option only if its group has another option left, and never fire/rescue/transport work."""
    o = OPTIONS.get(option_id)
    if o is None or any(g.startswith(PROTECTED) for g in o["gives"]):
        return None
    blocked = _blocked_units(changes)
    others = [x for x in OPTIONS.values() if x["group"] == o["group"] and x["option_id"] != option_id
              and any(u not in blocked for u in x["units"])]
    return option_id if others else None


TIMING = "timing"      # marker: a timing problem, never a reason to reject an option


def _verdict(judge, problems, changes, warn_only=False, ok="No problems found."):
    """problems: list of (option_id, None or TIMING, text)."""
    if not problems:
        return Verdict(judge=judge, result="pass", reason=ok)
    timing_only = all(oid == TIMING for oid, _ in problems)
    problems = [(None if oid == TIMING else oid, t) for oid, t in problems]
    text = " ".join(dict.fromkeys(t for _, t in problems))
    if warn_only:
        return Verdict(judge=judge, result="warn", reason=text)
    name = next((n for oid, _ in problems if (n := nameable(oid, changes))), None)
    if timing_only:
        text += " This is a timing problem, not a bad choice: replan with the slower times; no option is rejected."
    elif name is None:
        text += " No option can be rejected for this without losing needed work: units must hold until it is fixed."
    return Verdict(judge=judge, result="block", option_id=name, reason=text)


# ---------- 1. safety ----------
def safety(plan: Plan, facts, changes):
    steps, found, warns = plan.steps, {}, []

    def add(oid, kind, text):
        found.setdefault((oid, kind), (oid, text))     # first minute only, per step and hazard
    incident = str(fact(facts, "incident_type")).lower()
    fire_on = "fire" in incident
    rescue_on = fire_on or incident == "flood rescue" or bool(HZ.get("danger_always"))   # people to bring out
    danger_on = fire_on or bool(HZ.get("danger_always"))      # e.g. a collapsed house not yet shored
    danger_word = "still burning" if fire_on else HZ.get("danger_word", "not yet safe")
    exempt = set(HZ.get("danger_exempt_units", []))
    flood_on = fact(facts, HZ["flooded"]["when_fact"]) in HZ["flooded"]["deep"]
    confirmed = confirmed_from(steps)
    end = max((s.end for s in steps), default=0)

    # minute by minute: who stands in a live, burning or flooded zone?
    for minute in range(end + 1):
        for s in steps:
            if not (s.start <= minute < s.end):
                continue
            z = s.zone
            if z in HZ["live"]["zones"] and minute < confirmed and s.unit not in HZ["live"]["allowed_units"]:
                add(s.option_id, "live", f"Minute {minute}: {s.unit} ({s.option_id}) is in {z} while the power "
                                              f"is not confirmed dead by a second person.")
            if danger_on and z in HZ["burning"] and minute < true_from(steps, HZ["burning"][z]) \
                    and HZ["burning"][z] not in s.gives and s.unit not in exempt:
                add(s.option_id, "burning", f"Minute {minute}: {s.unit} ({s.option_id}) is in {z} while it is "
                                            f"{danger_word}.")
            if flood_on and z in HZ["flooded"]["zones"] and minute < true_from(steps, HZ["flooded"]["until"]):
                msg = f"Minute {minute}: {s.unit} ({s.option_id}) works in knee-deep (or unknown) water in {z}."
                if s.unit in HZ["flooded"]["warn_units"]:
                    warns.append((s.option_id, msg))
                else:
                    add(s.option_id, "flood", msg)

    passable = true_from(steps, HZ["ambulance_needs"])
    for s in steps:
        if any(g.startswith("moved:") for g in s.gives) and s.start < passable:
            when = "never" if passable == NEVER else f"only at minute {passable}"
            add(s.option_id, "route", f"Ambulance {s.unit} ({s.option_id}) leaves at minute {s.start}, but the "
                                      f"ambulance route is passable {when}.")
        reached = downstream(s.cuts)
        if HZ["hospital"] in reached and fact(facts, "hospital_backup") != "confirmed":   # links beat the fact
            add(s.option_id, "hospital", f"{s.option_id} cuts power to {HZ['hospital']} at minute {s.start} and its "
                                         f"backup is not confirmed.")

    cutters = {s.unit for s in steps if HZ["live"]["off_by"] in s.gives}
    off = true_from(steps, HZ["live"]["off_by"])
    for s in steps:
        if HZ["live"]["until"] in s.gives and s.unit in cutters:
            add(s.option_id, "second", f"{s.unit} cut the power and also 'confirms' it ({s.option_id}): that is "
                                       f"not a second source.")
        elif HZ["live"]["until"] in s.gives and s.start < off:
            add(s.option_id, "second", f"{s.option_id} tests the line at minute {s.start}, before the cut ends "
                                       + ("(it never ends)." if off == NEVER else f"at minute {off}."))

    # 5: a junction darkened by a cut must stay held once police are there
    plan_end = max((s.end for s in steps), default=0)
    for s in steps:
        for node in sorted(n for n in downstream(s.cuts) if n.startswith("junction")):
            spans = held(steps, f"manned:{node}")
            if not spans:
                continue                                 # never held: side_effects warns
            first_held = min(a for a, _ in spans)
            for minute in range(max(s.start, first_held), plan_end):
                if not true_at(steps, f"manned:{node}", minute):
                    add(s.option_id, "left", f"{node} is dark after {s.option_id} and its police leave at minute "
                                             f"{minute}: the junction is held and then left.")
                    break

    # 10: people brought out must also be taken to hospital
    if fact(facts, "injured") != 0:
        for house, out in HZ["people"].items():
            if true_from(steps, out) != NEVER and true_from(steps, f"moved:{house}") == NEVER:
                add(None, f"moved_{house}", f"People brought out of {house} are never taken to hospital.")

    if rescue_on and fact(facts, "people_inside") != "no":
        for house, out in HZ["people"].items():
            if true_from(steps, out) == NEVER:
                add(None, house, f"Nobody brings the people out of {house}: they are left inside.")

    root_first = ["second", "hospital", "left", *HZ["people"], *[f"moved_{h}" for h in HZ["people"]], "route",
                  "live", "burning", "flood"]
    problems = [found[k] for k in sorted(found, key=lambda k: root_first.index(k[1]))]
    if problems:
        return _verdict("safety", problems, changes)
    if warns:
        return Verdict(judge="safety", result="warn",
                       reason="Nobody enters a live or burning zone. " + warns[0][1] + " Watch the crews in the water.")
    return Verdict(judge="safety", result="pass", reason="Nobody enters a live, burning or flooded zone.")


# ---------- 2. feasibility ----------
def feasibility(plan: Plan, arrivals: list[Arrival], changes):
    steps, problems = plan.steps, []
    if plan.status != "ok":
        return _verdict("feasibility", [(None, "The planner found no safe plan: " + "; ".join(plan.problems))], changes)
    blocked = _blocked_units(changes)
    for s in steps:
        o = OPTIONS.get(s.option_id)
        if o is None:
            problems.append((None, f"{s.option_id} is not a known option."))
            continue
        if s.unit not in UNITS:
            problems.append((s.option_id, f"{s.unit} does not exist."))
        elif s.unit in blocked:
            problems.append((s.option_id, f"{s.unit} was removed or reserved but is used for {s.option_id}."))
        elif s.unit not in o["units"]:
            problems.append((s.option_id, f"{s.unit} cannot do {s.option_id}."))
        if s.end - s.start < o["minutes"]:
            problems.append((s.option_id, f"{s.option_id} is planned for {s.end - s.start} minutes but the work takes "
                                          f"{o['minutes']}."))
        for need in s.needs:
            if true_at(steps, need, s.start):
                continue
            t = true_from(steps, need)
            problems.append((s.option_id, f"{s.option_id} starts at minute {s.start} but '{need}' is "
                                          + ("never true." if t == NEVER else
                                             f"not true then (true from minute {t}" +
                                             (", but the unit holding it has left)." if need.startswith("manned:")
                                              else ").")) ))
    by_unit = defaultdict(list)
    for s in steps:
        by_unit[s.unit].append(s)
    arr = {(a.option_id, a.unit): a for a in arrivals}
    for unit, ss in by_unit.items():
        ss.sort(key=lambda s: s.start)
        for a, b in zip(ss, ss[1:]):
            if b.start < a.end:
                problems.append((b.option_id, f"{unit} is in two places at once: {a.option_id} in {a.zone} "
                                              f"(minutes {a.start}-{a.end}) and {b.option_id} in {b.zone} "
                                              f"(from minute {b.start})."))
            elif b.start < a.end + move_gap(a, b, arr):
                need = a.end + move_gap(a, b, arr)
                trip = "takes casualties to hospital" if any(g.startswith("moved:") for g in a.gives) else \
                    f"works in {a.zone}"
                problems.append((TIMING, f"{unit} {trip} until minute {a.end} and cannot be at {b.zone} "
                                              f"before minute {need:g}, but {b.option_id} starts at minute {b.start}."))
    for unit, ss in by_unit.items():
        first = ss[0]
        a = arr.get((first.option_id, unit))
        if a is None:
            continue
        if a.simulated is None:
            problems.append((first.option_id, f"The traffic simulation says {unit} never reaches {first.zone}."))
        elif first.start < a.planned:
            problems.append((TIMING, f"{first.option_id} starts at minute {first.start} but {unit} needs "
                                              f"{a.planned:g} minutes to get there."))
        elif a.simulated > first.start + LATE_OK:
            problems.append((TIMING, f"The traffic simulation says {unit} arrives at minute {a.simulated:g}, "
                                              f"but {first.option_id} starts at minute {first.start}."))
    return _verdict("feasibility", problems, changes, ok="Every unit exists, is free, and gets there in time.")


# ---------- 3. fairness ----------
def fairness(plan: Plan, facts):
    out = {h: true_from(plan.steps, c) for h, c in HZ["people"].items()}
    known = {h: t for h, t in out.items() if t != NEVER}
    if not known:
        return Verdict(judge="fairness", result="warn", reason="No house has a rescue in this plan.")
    worst = max(known, key=known.get)
    missing = [h for h in out if h not in known]
    if missing:
        return Verdict(judge="fairness", result="warn",
                       reason=f"{', '.join(missing)} has no rescue; {worst} is out at minute {known[worst]}.")
    gap = known[worst] - min(known.values())
    if gap > 15:
        return Verdict(judge="fairness", result="warn",
                       reason=f"{worst} waits {gap} minutes longer than the other house (out at minute {known[worst]}).")
    return Verdict(judge="fairness", result="pass",
                   reason=f"{worst} waits longest: people out at minute {known[worst]}, {gap} min after the other.")


# ---------- 4. data trust ----------
KEY_FACTS = ["place", "incident_type", "people_inside", "injured", "power_line", "hospital_on_line",
             "hospital_backup", "water_depth"]


def data_trust(plan: Plan, facts, arrivals):
    by = {f.name: f for f in facts}
    notes = []
    for n in KEY_FACTS:
        f = by.get(n)
        if f is None or f.value == "unknown":
            guess = SAFER.get(n, ("?", "?"))[1]
            notes.append(f"{n} is unknown, so the plan assumes: {guess}.")
        elif f.label == "Low":
            notes.append(f"{n} = {f.value!r} has low trust ({f.source}).")
        elif f.source.startswith("caller") and not f.second_source and n in ("injured", "people_inside", "power_line"):
            notes.append(f"{n} = {f.value!r} comes from one caller only.")
    arr = {(a.option_id, a.unit) for a in arrivals}
    no_sim = [s.option_id for s in plan.steps if (s.option_id, s.unit) not in arr]
    if no_sim:
        notes.append(f"No traffic simulation for: {', '.join(no_sim)}.")
    late = [f"{a.unit} +{a.simulated - a.planned:g} min" for a in {x.unit: x for x in arrivals}.values()
            if a.simulated is not None and 0 < a.simulated - a.planned <= LATE_OK]
    if late:
        notes.append(f"Simulation is slightly later than planned: {', '.join(late)}.")
    if not notes:
        return Verdict(judge="data_trust", result="pass", reason="Key facts are confirmed and travel times simulated.")
    return Verdict(judge="data_trust", result="warn", reason=" ".join(notes))


# ---------- 5. side effects ----------
def side_effects(plan: Plan, warnings: list[CascadeWarning], facts=()):
    notes = []
    if fact(list(facts), "hospital_backup") != "confirmed":
        near = [s.option_id for s in plan.steps if any(g.startswith("moved:") for g in s.gives)
                and s.option_id not in HZ.get("far_hospital_options", [])]
        if near:
            notes.append(f"{', '.join(near)} take casualties to the near hospital, whose backup power is not "
                         f"confirmed.")
    for s in plan.steps:
        for node in sorted(downstream(s.cuts)):
            if node.startswith("junction"):
                if not true_at(plan.steps, f"manned:{node}", s.start):
                    spans = held(plan.steps, f"manned:{node}")
                    notes.append(f"{s.option_id} darkens {node} from minute {s.start} and no police hold it then"
                                 + ("." if spans else " or later."))
    for s in plan.steps:                                 # a need the option normally has was dropped
        missing = [n for n in OPTIONS.get(s.option_id, {}).get("needs", []) if n not in s.needs]
        for n in missing:
            notes.append(f"{s.option_id} goes ahead without '{n}' (no unit was available for it).")
    planned = {s.option_id for s in plan.steps}
    for w in warnings:
        if w.option_id in planned and w.no_data:
            notes.append(f"No data on what {w.option_id} affects: {w.text}")
    if notes:
        return Verdict(judge="side_effects", result="warn", reason=" ".join(notes))
    return Verdict(judge="side_effects", result="pass", reason="No cut darkens a junction without police there.")


def judge(plan: Plan, facts: list[Fact], arrivals: list[Arrival], warnings: list[CascadeWarning],
          changes: list[Change]) -> list[Verdict]:
    changes = list(changes or [])
    return [safety(plan, facts, changes), feasibility(plan, arrivals or [], changes), fairness(plan, facts),
            data_trust(plan, facts, arrivals or []), side_effects(plan, warnings or [], facts)]
