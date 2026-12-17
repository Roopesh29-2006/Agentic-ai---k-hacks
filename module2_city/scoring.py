"""score and run_baseline. The same scoring code is used for our plan and for the baseline."""
import math
from collections import defaultdict

from shared.shapes import Fact, Plan, PlanStep, Scores, TravelTime
from .common import DATA, POLICE_HEAR_OF_DARK_MINUTES, load_json
from .city import move_times, travel_times

def houses(plan: Plan, facts=None):
    """Places with people to rescue: the incident's people and danger zones (data/playbooks.json),
    plus every zone a step works on to get people out, put a fire out or move casualties.
    Without facts (old callers) every zone in data/zones.json whose id starts with 'house' counts too."""
    from .common import zones
    hz = _area_hazards(facts) or {}
    # With no people list for this incident (or no facts), every 'house' zone counts, as before.
    out = set() if facts is not None and hz.get("people") else {z for z in zones() if z.startswith("house")}
    out |= set(hz.get("people", {})) | set(hz.get("burning", {}))
    for s in plan.steps:
        for g in s.gives:
            kind, _, place = g.partition(":")
            if kind in ("people_out", "fire_out", "moved") and place:
                out.add(place)
    return sorted(out)


def _fact(facts, name, default="unknown"):
    return next((f.value for f in facts if f.name == name), default)


def _first_end(plan, condition):
    """Minute a condition first becomes true in this plan, or None if it never does."""
    ends = [s.end for s in plan.steps if condition in s.gives]
    return min(ends) if ends else None


def _area_hazards(facts=None):
    """The hazard list module 1's safety judge reads for this incident type (data/playbooks.json;
    fire uses data/area.json), so both modules judge safety the same way. None when there is none."""
    try:
        if facts is not None:
            from .playbooks import hazards_for
            return hazards_for(facts)
        return load_json(DATA / "area.json").get("hazards")
    except Exception:
        return None


def hazards(plan: Plan, facts: list[Fact]):
    """Each hazard: (what, which steps it applies to, minute it is cleared or None).
    Read from the shared hazard list in data/area.json when it is there."""
    hz = _area_hazards(facts) or {}
    out = []
    # Live power: a zone stays live until a step confirms the power is dead (rule 1). A caller
    # saying "power_line = off" is not enough on its own.
    live = hz.get("live", {})
    until = live.get("until", "power_confirmed:houses")
    allowed = set(live.get("allowed_units", []))
    cleared = _first_end(plan, until)
    for z in sorted(set(live.get("zones", [])) | set(houses(plan, facts))):
        if allowed:
            applies = lambda s, z=z: s.zone == z and s.unit not in allowed
        else:
            applies = lambda s, z=z: s.zone == z and s.department != "eb"
        out.append((f"live power at {z}", applies, cleared))
    # Fire (or the incident's own danger, e.g. a collapsed house that is not shored yet): nobody but
    # the crew making it safe enters before it is safe.
    fire = "fire" in str(_fact(facts, "incident_type", ""))
    if fire or hz.get("danger_always"):
        burning = dict(hz.get("burning", {}))
        if fire:
            for h in houses(plan, facts):
                burning.setdefault(h, f"fire_out:{h}")
        word = "fire" if fire else "danger"
        exempt = set(hz.get("danger_exempt_units", []))
        for z, cond in sorted(burning.items()):
            out.append((f"{word} in {z}",
                        lambda s, z=z, c=cond: s.zone == z and c not in s.gives and s.unit not in exempt,
                        _first_end(plan, cond)))
    # Flood: ambulances only use the route once it is confirmed passable.
    fl = hz.get("flooded", {})
    deep = fl.get("deep", ["ankle", "knee", "unknown"])
    if _fact(facts, fl.get("when_fact", "water_depth")) in deep:
        cond = hz.get("ambulance_needs", fl.get("until", "passable:ambulance_route"))
        out.append(("flooded ambulance route",
                    lambda s: any(g.startswith("moved:") for g in s.gives), _first_end(plan, cond)))
    return out


def unsafe_steps(plan: Plan, facts: list[Fact]):
    """[(option_id, hazard)] for every step that enters a place before it is safe."""
    bad = []
    for s in plan.steps:
        for what, applies, cleared in hazards(plan, facts):
            if applies(s) and (cleared is None or s.start < cleared):
                bad.append((s.option_id, what))
                break
    return bad


def score(plan: Plan, facts: list[Fact]) -> Scores:
    """unsafe_entries: steps that send people into a live, burning or flooded place too early.
    last_person_out: minute the last house has its people out (None if some house never does).
    worst_wait: longest minutes any house's casualties wait until an ambulance moves them
    (None if some house's casualties are never moved)."""
    H = houses(plan, facts)
    out_at = {h: _first_end(plan, f"people_out:{h}") for h in H}
    moved_at = {h: _first_end(plan, f"moved:{h}") for h in H}
    return Scores(
        unsafe_entries=len(unsafe_steps(plan, facts)),
        last_person_out=None if not H or None in out_at.values() else max(out_at.values()),
        worst_wait=None if not H or None in moved_at.values() else max(moved_at.values()),
    )


def run_baseline(facts: list[Fact], times: list[TravelTime]) -> Plan:
    """The same incident with no coordination. Each department takes the first option of each of
    its groups in data/options.json, uses the same units and travel times, and waits only for its
    own department's work, never for another department. Police only go to hold a junction after
    its signals go dark and that is reported (POLICE_HEAR_OF_DARK_MINUTES). Trips on the road
    while a junction is dark and unmanned take the dark-junction travel time."""
    return _baseline(facts, times, police_react=True)


def _baseline(facts, times, police_react=True):
    """police_react=False is the old version, where police hold the junction from the start."""
    from .playbooks import options_for
    options = options_for(facts)          # this incident's jobs, from the department SOP playbook
    first = {}
    for o in options:
        first.setdefault(o["group"], o)
    tt = {(t.unit, t.zone): t.minutes for t in times}
    closed = next((f.value for f in facts if f.name == "closed_roads"), []) or []
    if not isinstance(closed, list):
        closed = []

    steps, gives_at, unit_free, problems, unit_zone = [], {}, defaultdict(int), [], {}
    todo = list(first.values())
    # Steps that hold a junction wait for that junction to go dark (only when police_react).
    reactive = [o for o in todo if police_react and any(g.startswith("manned:") for g in o["gives"])]
    todo = [o for o in todo if o not in reactive]
    while todo:
        progressed = False
        for o in list(todo):
            own_needs = [n for n in o["needs"]
                         if any(n in x["gives"] and x["department"] == o["department"] for x in first.values())]
            if any(n not in gives_at for n in own_needs):
                continue
            unit = o["units"][0]
            travel = tt.get((unit, o["zone"]))
            if travel is None:
                problems.append(f"{o['option_id']}: {unit} cannot reach {o['zone']}")
                todo.remove(o)
                progressed = True
                continue
            leave, prev = unit_free[unit], unit_zone.get(unit)
            if prev is None:
                arrive = leave + travel
            else:                                                  # second job: drive on from the last zone
                hop = 0 if prev == o["zone"] else move_times(closed, []).get((prev, o["zone"]))
                if hop is None:
                    problems.append(f"{o['option_id']}: {unit} cannot drive from {prev} to {o['zone']}")
                    todo.remove(o)
                    progressed = True
                    continue
                arrive = leave + hop
            start = max([math.ceil(arrive)] + [gives_at[n] for n in own_needs])   # never earlier than arrival
            end = start + o["minutes"]
            steps.append(PlanStep(option_id=o["option_id"], department=o["department"], unit=unit,
                                  zone=o["zone"], action=o["action"], start=start, end=end,
                                  needs=o["needs"], gives=o["gives"], cuts=o["cuts"],
                                  route=next((t.route for t in times if t.unit == unit and t.zone == o["zone"]), []),
                                  reason="Baseline: this department acts alone."))
            for gv in o["gives"]:
                gives_at[gv] = min(gives_at.get(gv, 10**9), end)
            unit_free[unit], unit_zone[unit] = end, o["zone"]
            todo.remove(o)
            progressed = True
        if not progressed:
            problems += [f"{o['option_id']}: never starts, its own department never gives {o['needs']}" for o in todo]
            break

    from .city import dark_windows
    for o in reactive:
        j = next(g.split(":", 1)[1] for g in o["gives"] if g.startswith("manned:"))
        dark_at = dark_windows(Plan(status="ok", steps=steps)).get(j, [(None, None)])[0][0]
        if dark_at is None:
            problems.append(f"{o['option_id']}: police never go, nothing darkens {j}")
            continue
        unit = o["units"][0]
        key = (unit, o["zone"])
        dark_m = {(t.unit, t.zone): t.minutes for t in travel_times(closed, [j])}.get(key)
        norm_m = {(t.unit, t.zone): t.minutes for t in travel_times(closed, [])}.get(key)
        travel = tt.get(key)
        if None not in (travel, dark_m, norm_m):
            travel += dark_m - norm_m                 # extra minutes the dark junction costs
        if travel is None:
            problems.append(f"{o['option_id']}: {unit} cannot reach {o['zone']}")
            continue
        leave = max(unit_free[unit], dark_at + POLICE_HEAR_OF_DARK_MINUTES)
        start = math.ceil(leave + travel)
        steps.append(PlanStep(option_id=o["option_id"], department=o["department"], unit=unit,
                              zone=o["zone"], action=o["action"], start=start, end=start + o["minutes"],
                              needs=o["needs"], gives=o["gives"], cuts=o["cuts"],
                              reason=f"Baseline: police hear of the dark {j} at minute "
                                     f"{dark_at + POLICE_HEAR_OF_DARK_MINUTES} and drive there."))
        unit_free[unit] = start + o["minutes"]
        problems.append(f"{o['option_id']}: police only learn of the dark {j} "
                        f"{POLICE_HEAR_OF_DARK_MINUTES} min after it goes dark")
    reacted = {o["option_id"] for o in reactive}

    # Dark junction effect: redo arrival times of trips that overlap a dark, unmanned junction.
    plan = Plan(status="ok", steps=steps)
    windows = dark_windows(plan)
    if windows:
        dark_tt = {(t.unit, t.zone): t.minutes for t in travel_times(closed, list(windows))}
        # Measure the extra delay inside SUMO (dark minus normal, same closures) and add it to the
        # given time, so this also works when `times` did not come from our SUMO.
        sumo_tt = {(t.unit, t.zone): t.minutes for t in travel_times(closed, [])}
        dark_tt = {k: (tt[k] + v - sumo_tt[k]) if None not in (v, sumo_tt.get(k), tt.get(k)) else None
                   for k, v in dark_tt.items()}
        for s in steps:
            if s.option_id in reacted:
                continue                                  # already timed with the dark junction
            normal = tt.get((s.unit, s.zone))
            if normal is None or s.start != math.ceil(normal):
                continue                                  # not a first trip from base, or it waited anyway
            slow = dark_tt.get((s.unit, s.zone))
            if not normal or not slow or slow <= normal:
                continue                                  # its route does not pass a dark junction
            for j, (a, b) in ((j, w) for j, spans in windows.items() for w in spans):
                # Only the part of the trip that happens while the junction is dark is slowed.
                overlap = max(0.0, min(normal, b if b is not None else normal) - a)
                shift = round((slow - normal) * overlap / normal)
                if shift > 0:
                    problems.append(f"{s.option_id}: {s.unit} slowed {shift} min by dark {j}")
                    _shift(steps, s, shift)
                    break

    from .cascades import find_cascades
    from shared.shapes import Proposal
    for o in first.values():
        if o["cuts"]:
            p = Proposal(option_id=o["option_id"], department=o["department"], action=o["action"],
                         unit=o["units"][0], zone=o["zone"], minutes=o["minutes"], cuts=o["cuts"])
            for w in find_cascades([p]):
                problems.append(f"{w.option_id}: {w.text}")

    done = Plan(status="ok", steps=steps)
    houses_out = {h: _first_end(done, f"people_out:{h}") for h in houses(done, facts)}
    known = {h: m for h, m in houses_out.items() if m is not None}
    worst = max(known, key=known.get) if known else None
    problems.insert(0, "Baseline: no department waits for another; same units, roads and travel times.")
    return Plan(status="ok", steps=sorted(steps, key=lambda s: s.start), problems=problems,
                last_person_out=None if not houses_out or None in houses_out.values() else max(houses_out.values()),
                worst_zone=worst, worst_wait=known.get(worst) if worst else None)


def _shift(steps, step, minutes):
    """Delay a step, and the later work of the same department that waits on it or uses that unit."""
    step.start += minutes
    step.end += minutes
    for s in steps:
        if s is step or s.department != step.department:
            continue
        if (s.unit == step.unit and s.start >= step.start - minutes) or set(s.needs) & set(step.gives):
            if s.start < step.end:
                d = step.end - s.start
                _shift(steps, s, d)
