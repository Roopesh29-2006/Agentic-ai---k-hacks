"""Replans while the work is going on. Finished jobs stay as they happened; only the rest is planned again.

reports: option_id -> {"state": "done" | "late" | "failed", "at": minute}
  done   = finished at that minute
  late   = will now finish at that minute
  failed = cannot be done by this team (leave it out, the agents must choose again)
All minutes count from the original report.
"""
import math

from shared.shapes import Change, Plan, PlanStep, Proposal, TravelTime
from .planner import MOVE, _move_times, make_plan


def _proposal(s: PlanStep, **new) -> Proposal:
    d = {k: getattr(s, k) for k in ("option_id", "department", "action", "unit", "zone", "needs", "gives", "cuts", "reason")}
    return Proposal(**{**d, "minutes": s.end - s.start, **new})


def replan(plan: Plan, reports: dict, now: int, times: list[TravelTime], changes: list[Change],
           proposals: list[Proposal] | None = None) -> Plan:
    """proposals = the agents' new choices after a failure. Leave out when a job is only late."""
    old = {s.option_id: s for s in plan.steps}
    done = [old[i].model_copy(update={"end": r["at"], "start": min(old[i].start, r["at"])})
            for i, r in reports.items() if r["state"] == "done" and i in old]
    now = max([now] + [s.end for s in done])                  # never plan from before the latest report
    late = {i: r["at"] for i, r in reports.items() if r["state"] == "late" and i in old}
    failed = {i for i, r in reports.items() if r["state"] == "failed" and i in old}
    true = {g for s in done for g in s.gives}
    # A job already under way stays with its team until it ends, even if nobody has reported on it.
    for s in plan.steps:
        if s.option_id not in reports and s.start < now and all(n in true for n in s.needs):
            late[s.option_id] = max(s.end, now + 1)

    wanted = proposals if proposals is not None else [_proposal(s) for s in plan.steps]
    done_ids = {s.option_id for s in done}
    left = [p for p in wanted if p.option_id not in done_ids and not (p.option_id in failed and p.unit == old[p.option_id].unit)
            and not (p.gives and set(p.gives) <= true)]

    full = {(t.unit, t.zone): t for t in times}
    sent = {s.unit for s in plan.steps}                       # these teams left at minute 0
    last = {}
    for s in sorted(done, key=lambda s: s.end):
        last[s.unit] = s
    jobs, clock, moves = [], {}, _move_times()
    for p in left:
        t = full.get((p.unit, p.zone))
        if t is None or t.minutes is None:
            jobs.append(p)
            continue
        before = last.get(p.unit)
        if before is None:
            ready = t.minutes if p.unit in sent else now + t.minutes
        elif any(g.startswith("moved:") for g in before.gives):
            ready = before.end + max(t.minutes, MOVE)
        else:
            ready = before.end + (0 if before.zone == p.zone else moves.get((before.zone, p.zone)) or MOVE)
        wait = max(0, math.ceil(ready) - now)
        if p.option_id in late:
            wait = max(0, late[p.option_id] - p.minutes - now)
            p = p.model_copy(update={"minutes": max(1, late[p.option_id] - now - wait)})
        clock[p.unit, p.zone] = max(wait, clock.get((p.unit, p.zone), 0))
        jobs.append(p.model_copy(update={"needs": [n for n in p.needs if n not in true]}))
    for busy in [p for p in jobs if p.option_id in late]:     # its team does this first, then anything else
        mark = f"after:{busy.option_id}"
        jobs = [p.model_copy(update={"gives": p.gives + [mark]}) if p.option_id == busy.option_id else
                p.model_copy(update={"needs": p.needs + [mark]}) if p.unit == busy.unit and p.option_id not in late else p
                for p in jobs]
    if not jobs:
        return plan.model_copy(update={"steps": done})

    now_times = [t.model_copy(update={"minutes": float(clock[t.unit, t.zone])}) if (t.unit, t.zone) in clock else t
                 for t in times]
    new = make_plan(jobs, now_times, changes)
    if new.status != "ok":
        return new
    real = {p.option_id: p for p in left}
    steps = done + [s.model_copy(update={
        "start": min(s.start + now, old[s.option_id].start) if s.option_id in late else s.start + now,
        "end": s.end + now, "needs": real[s.option_id].needs, "gives": real[s.option_id].gives}) for s in new.steps]
    steps.sort(key=lambda s: (s.start, s.end, s.option_id))
    out = [s for s in steps if any(g.startswith("people_out:") for g in s.gives)]
    worst = max(out, key=lambda s: s.end, default=None)
    return Plan(status="ok", steps=steps, problems=new.problems, last_person_out=worst and worst.end,
                worst_zone=worst and worst.zone, worst_wait=worst and worst.end)


def ready_to_go(plan: Plan, reports: dict) -> list[PlanStep]:
    """Jobs whose every need is confirmed done. Only these teams get the GO message."""
    ended = {i for i, r in reports.items() if r["state"] == "done"}
    true = {g for s in plan.steps if s.option_id in ended for g in s.gives}
    return [s for s in plan.steps if s.option_id not in reports and all(n in true for n in s.needs)]


def same_orders(a: Plan, b: Plan) -> bool:
    """True when only the minutes moved: same jobs, same teams, same order for each team."""
    def key(p):
        return sorted((s.unit, [x.option_id for x in p.steps if x.unit == s.unit]) for s in p.steps)
    return key(a) == key(b)
