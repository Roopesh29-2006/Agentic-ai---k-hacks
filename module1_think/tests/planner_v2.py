"""COPY of Module 3's planner v2 (make_plan), used only by Module 1's tests to check that propose's output,
the planner and judge agree. Not used at run time: the real planner is reached through shared.connect.
If Module 3 changes their planner, refresh this copy."""
import math

from ortools.sat.python import cp_model

from shared.shapes import Change, Plan, PlanStep, Proposal, TravelTime
from module1_think.agents import REMOTE_HOLD

MOVE_MINUTES = 2          # our assumption: moving between two zones at the scene
HORIZON = 600             # minutes


def _loop(props, giver):
    """Names of steps that wait on each other in a circle, or []."""
    after = {p.option_id: [giver[n].option_id for n in p.needs if n in giver] for p in props}
    state, path = {}, []

    def visit(x):
        state[x] = 1
        path.append(x)
        for y in after.get(x, []):
            if state.get(y) == 1:
                return path[path.index(y):] + [y]
            if y not in state and (found := visit(y)):
                return found
        path.pop()
        state[x] = 2
        return []

    for p in props:
        if p.option_id not in state and (found := visit(p.option_id)):
            return found
    return []


def make_plan(proposals: list[Proposal], times: list[TravelTime], changes: list[Change]) -> Plan:
    trip = {(t.unit, t.zone): t for t in times}
    off = {c.target for c in changes or [] if c.kind in ("remove_unit", "reserve_unit")}
    problems, giver = [], {}
    for p in proposals:
        for g in p.gives:
            giver.setdefault(g, p)
        t = trip.get((p.unit, p.zone))
        if p.unit in off:
            problems.append(f"{p.option_id}: {p.unit} is not available.")
        elif t is None or t.minutes is None:
            problems.append(f"{p.option_id}: {p.unit} cannot reach {p.zone}.")
    for p in proposals:
        problems += [f"{p.option_id} needs '{n}', but nothing in the plan provides it." for n in p.needs if n not in giver]
    if circle := _loop(proposals, giver):
        problems.append("These steps wait on each other in a circle: " + " -> ".join(circle) + ".")
    if not proposals:
        problems.append("No actions were proposed.")
    if problems:
        return Plan(status="no_safe_plan", problems=problems)

    m = cp_model.CpModel()
    start = {p.option_id: m.new_int_var(math.ceil(trip[p.unit, p.zone].minutes), HORIZON, p.option_id) for p in proposals}
    for p in proposals:
        for n in p.needs:
            m.add(start[p.option_id] >= start[giver[n].option_id] + giver[n].minutes)

    def gap(a, b):
        if any(g.startswith("moved:") for g in a.gives):         # to the hospital and back
            return math.ceil(trip[b.unit, b.zone].minutes)
        return 0 if a.zone == b.zone else MOVE_MINUTES

    def holds(p):                                   # test copy only: a remote hold (POL_POWER) does not stay
        return any(g.startswith("manned:") for g in p.gives) and p.option_id not in REMOTE_HOLD

    for i, a in enumerate(proposals):
        for b in proposals[i + 1:]:
            if a.unit == b.unit:
                first = m.new_bool_var("")                      # True: a is done before b
                if holds(a) and holds(b) and a.zone != b.zone:
                    problems.append(f"{a.unit} cannot hold both {a.zone} and {b.zone}.")
                elif holds(a):
                    m.add(first == 0)
                elif holds(b):
                    m.add(first == 1)
                m.add(start[b.option_id] >= start[a.option_id] + a.minutes + gap(a, b)).only_enforce_if(first)
                m.add(start[a.option_id] >= start[b.option_id] + b.minutes + gap(b, a)).only_enforce_if(~first)
    if problems:
        return Plan(status="no_safe_plan", problems=problems)
    rescues = [p for p in proposals if any(g.startswith("people_out:") for g in p.gives)]
    last = m.new_int_var(0, 2 * HORIZON, "last")
    for p in rescues or proposals:
        m.add(last >= start[p.option_id] + p.minutes)
    m.minimize(last * 10000 + sum(start.values()))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = 5
    if s.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return Plan(status="no_safe_plan", problems=["No order of these actions works with the units available."])

    steps = []
    for p in proposals:
        t0 = s.value(start[p.option_id])
        steps.append(PlanStep(option_id=p.option_id, department=p.department, unit=p.unit, zone=p.zone, action=p.action,
                              start=t0, end=t0 + p.minutes, needs=p.needs, gives=p.gives, cuts=p.cuts,
                              route=trip[p.unit, p.zone].route, reason=p.reason))
    steps.sort(key=lambda x: (x.start, x.option_id))
    out = {g.split(":", 1)[1]: x.end for x in steps for g in x.gives if g.startswith("people_out:")}
    worst = max(out, key=out.get) if out else None
    return Plan(status="ok", steps=steps, last_person_out=max(out.values()) if out else None,
                worst_zone=worst, worst_wait=out.get(worst))
