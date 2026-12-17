"""Finds a safe order for the proposed jobs.

Rules:
- A unit cannot start before it has travelled to its zone.
- No job starts before every one of its needs is true (made true by some other job).
- One unit does one job at a time, plus MOVE minutes when it changes zone.
- A team that holds a place by hand ("manned:...") stays there, so its other jobs come first.
- After taking people to hospital, an ambulance needs the trip back before its next job.
- Goal: last person out as early as possible, then the least waiting.
"""
import json
import math
from pathlib import Path

from ortools.sat.python import cp_model
from shared.shapes import Change, Plan, PlanStep, Proposal, TravelTime

MOVE = 2                 # minutes between zones, only if the city has no drive time for that pair


def _move_times():
    """Zone-to-zone drive times from the same SUMO run as the travel times ({} if not available)."""
    try:
        from module2_city.api import last_move_times
        return last_move_times()
    except Exception:
        return {}
TIME_LIMIT = 10.0        # seconds the optimiser may think
PEOPLE_OUT = "people_out:"
AREA = Path(__file__).resolve().parent.parent / "data" / "area.json"


def _remote_holds() -> set[str]:
    """Options that keep a junction safe without the team staying (data/area.json)."""
    try:
        return set(json.loads(AREA.read_text(encoding="utf-8"))["hazards"].get("remote_hold_options", []))
    except Exception:
        return set()


def _gone_units(changes: list[Change]) -> dict[str, str]:
    """unit id -> why it cannot be used."""
    gone = {}
    for c in changes:
        if c.kind == "remove_unit":
            gone[c.target] = "not available"
        elif c.kind == "reserve_unit":
            gone[c.target] = "kept in reserve"
    return gone


def _find_loops(jobs: list[Proposal], stuck: set[str]) -> list[list[str]]:
    """Groups of stuck jobs that wait on each other in a circle."""
    givers = {}
    for p in jobs:
        for g in p.gives:
            givers.setdefault(g, []).append(p.option_id)
    edges = {p.option_id: [g for n in p.needs for g in givers.get(n, []) if g in stuck]
             for p in jobs if p.option_id in stuck}

    # Tarjan's strongly connected components
    index, low, on, stack, out, i = {}, {}, set(), [], [], [0]

    def visit(v):
        index[v] = low[v] = i[0]; i[0] += 1
        stack.append(v); on.add(v)
        for w in edges[v]:
            if w not in index:
                visit(w); low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop(); on.discard(w); comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in edges[v]:
                out.append(sorted(comp))

    for v in edges:
        if v not in index:
            visit(v)
    return out


def _check_needs(jobs: list[Proposal], dropped: dict[str, str]) -> list[str]:
    """Plain check before any optimising: every need can be met and nothing waits in a circle."""
    true, stuck = set(), {p.option_id for p in jobs}
    changed = True
    while changed:
        changed = False
        for p in jobs:
            if p.option_id in stuck and all(n in true for n in p.needs):
                stuck.discard(p.option_id)
                true.update(p.gives)
                changed = True
    if not stuck:
        return []

    problems = []
    given_by_someone = {g for p in jobs for g in p.gives}
    in_loop = set()
    for loop in _find_loops(jobs, stuck):
        in_loop.update(loop)
        problems.append("These steps wait on each other in a circle, so none can start: " + " -> ".join(loop + [loop[0]]))
    for p in jobs:
        if p.option_id not in stuck or p.option_id in in_loop:
            continue
        for n in p.needs:
            if n in true:
                continue
            if n not in given_by_someone:
                why = f"{p.option_id} needs '{n}', but no step makes it true"
                lost = [oid for oid, reason in dropped.items() if n in reason.split("|")[1:]]
                if lost:
                    why += " (" + "; ".join(dropped[o].split("|")[0] for o in lost) + ")"
                problems.append(why)
            else:
                problems.append(f"{p.option_id} needs '{n}', which only comes after a step that can never start")
    return problems


def make_plan(proposals: list[Proposal], times: list[TravelTime], changes: list[Change]) -> Plan:
    gone = _gone_units(changes)
    jobs, dropped = [], {}
    for p in proposals:
        if p.unit in gone:
            # "message|gives..." so the need check can say why something is missing
            dropped[p.option_id] = "|".join([f"{p.option_id} was dropped: {p.unit} is {gone[p.unit]}"] + p.gives)
        else:
            jobs.append(p)

    seen = set()
    for p in jobs:
        if p.option_id in seen:
            return Plan(status="no_safe_plan", problems=[f"{p.option_id} was proposed twice"])
        seen.add(p.option_id)

    # Travel: from where each unit is now to the zone of its job
    tt = {(t.unit, t.zone): t for t in times}
    problems = []
    for p in jobs:
        t = tt.get((p.unit, p.zone))
        if t is None:
            problems.append(f"{p.option_id}: no travel time known for {p.unit} to {p.zone}")
        elif t.minutes is None:
            problems.append(f"{p.option_id}: {p.unit} cannot reach {p.zone} (every road is blocked)")
    problems += _check_needs(jobs, dropped)
    if problems:
        return Plan(status="no_safe_plan", problems=problems)
    if not jobs:
        return Plan(status="no_safe_plan", problems=["There are no steps to plan"])

    travel = {p.option_id: int(math.ceil(tt[(p.unit, p.zone)].minutes)) for p in jobs}
    moves = _move_times()
    longest_move = max([MOVE] + [int(math.ceil(t)) for t in moves.values() if t is not None])
    horizon = sum(p.minutes for p in jobs) + sum(travel.values()) + longest_move * len(jobs) + 1

    m = cp_model.CpModel()
    start = {p.option_id: m.NewIntVar(travel[p.option_id], horizon, f"s_{p.option_id}") for p in jobs}
    end = {p.option_id: m.NewIntVar(0, horizon + max(p.minutes for p in jobs), f"e_{p.option_id}") for p in jobs}
    for p in jobs:
        m.Add(end[p.option_id] == start[p.option_id] + p.minutes)

    # Needs: some step that gives it must end before this one starts
    givers = {}
    for p in jobs:
        for g in p.gives:
            givers.setdefault(g, []).append(p)
    for p in jobs:
        for n in p.needs:
            gs = [g for g in givers[n] if g.option_id != p.option_id]
            if len(gs) == 1:
                m.Add(start[p.option_id] >= end[gs[0].option_id])
            else:
                picks = []
                for g in gs:
                    b = m.NewBoolVar(f"need_{p.option_id}_{g.option_id}")
                    m.Add(start[p.option_id] >= end[g.option_id]).OnlyEnforceIf(b)
                    picks.append(b)
                m.AddBoolOr(picks)

    # One job at a time per unit, with MOVE minutes between different zones
    remote = _remote_holds()

    def holds(p):
        return p.option_id not in remote and any(g.startswith("manned:") for g in p.gives)

    by_unit = {}
    for p in jobs:
        by_unit.setdefault(p.unit, []).append(p)
    def gap(x, y):                  # real drive time from x's zone to y's zone
        if any(g.startswith("moved:") for g in x.gives):
            return max(travel[y.option_id], MOVE)              # back from the hospital
        if x.zone == y.zone:
            return 0
        t = moves.get((x.zone, y.zone), MOVE) if moves else MOVE
        return horizon if t is None else int(math.ceil(t))     # no road: never this order

    for unit_jobs in by_unit.values():
        for i, a in enumerate(unit_jobs):
            for b in unit_jobs[i + 1:]:
                a_first = m.NewBoolVar(f"order_{a.option_id}_{b.option_id}")
                m.Add(start[b.option_id] >= end[a.option_id] + gap(a, b)).OnlyEnforceIf(a_first)
                m.Add(start[a.option_id] >= end[b.option_id] + gap(b, a)).OnlyEnforceIf(a_first.Not())
                if a.zone != b.zone and holds(a):
                    m.Add(a_first == 0)
                if a.zone != b.zone and holds(b):
                    m.Add(a_first == 1)

    # Goal
    rescue = [p for p in jobs if any(g.startswith(PEOPLE_OUT) for g in p.gives)]
    big = horizon * 2
    last = m.NewIntVar(0, big, "last_person_out")
    m.AddMaxEquality(last, [end[p.option_id] for p in (rescue or jobs)])
    waiting = sum(end[p.option_id] for p in rescue) if rescue else 0
    tidy = sum(end[p.option_id] for p in jobs)          # keeps everything else early too
    w_tidy = 1
    w_wait = big * len(jobs) + 1
    w_last = w_wait * (big * max(len(rescue), 1) + 1) + w_tidy * big * len(jobs)
    m.Minimize(w_last * last + w_wait * waiting + w_tidy * tidy)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = TIME_LIMIT
    solver.parameters.num_workers = 8
    status = solver.Solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return Plan(status="no_safe_plan", problems=["No order of these steps keeps every rule. Steps: "
                                                     + ", ".join(p.option_id for p in jobs)])

    steps = []
    for p in jobs:
        steps.append(PlanStep(option_id=p.option_id, department=p.department, unit=p.unit, zone=p.zone,
                              action=p.action, start=solver.Value(start[p.option_id]),
                              end=solver.Value(end[p.option_id]), needs=p.needs, gives=p.gives, cuts=p.cuts,
                              route=tt[(p.unit, p.zone)].route, reason=p.reason))
    steps.sort(key=lambda s: (s.start, s.end, s.option_id))

    notes = [d.split("|")[0] for d in dropped.values()]
    if status == cp_model.FEASIBLE:
        notes.append(f"Stopped looking after {TIME_LIMIT:.0f} seconds: this order is safe but may not be the fastest")

    if rescue:
        worst = max((s for s in steps if s.option_id in {p.option_id for p in rescue}), key=lambda s: s.end)
        return Plan(status="ok", steps=steps, last_person_out=worst.end, worst_zone=worst.zone,
                    worst_wait=worst.end, problems=notes)
    return Plan(status="ok", steps=steps, problems=notes)
