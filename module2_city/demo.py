"""Show what Module 2 does, in plain numbers.   python -m module2_city.demo

The 'coordinated plan' here is a tiny stand-in scheduler (everyone waits for what they need), only
so Module 2 can be shown before Module 3's real planner is merged.
"""
from collections import defaultdict

from shared.fakes import _load
from shared.shapes import Fact, Plan, PlanStep, Proposal
from module2_city.api import NOTES, confirm_run, find_cascades, run_baseline, score, travel_times

FACTS = _load("facts", Fact)
CLOSED = next(f.value for f in FACTS if f.name == "closed_roads")


def simple_plan(proposals, times):
    tt = {(t.unit, t.zone): t for t in times}
    done, free, steps, todo = {}, defaultdict(int), [], list(proposals)
    while todo:
        p = next(p for p in todo if all(n in done for n in p.needs))
        t = tt[(p.unit, p.zone)]
        arrive = round(t.minutes) if free[p.unit] == 0 else free[p.unit]
        start = max([arrive] + [done[n] for n in p.needs])
        s = PlanStep(option_id=p.option_id, department=p.department, unit=p.unit, zone=p.zone,
                     action=p.action, start=start, end=start + p.minutes, needs=p.needs, gives=p.gives,
                     cuts=p.cuts, route=t.route, reason=p.reason)
        steps.append(s)
        for g in p.gives:
            done.setdefault(g, s.end)
        free[p.unit] = s.end
        todo.remove(p)
    out = {h: min((s.end for s in steps if f"people_out:{h}" in s.gives), default=None) for h in ("house_a", "house_b")}
    return Plan(status="ok", steps=steps, last_person_out=max(out.values()),
                worst_zone=max(out, key=out.get), worst_wait=max(out.values()))


def main():
    print("1) Travel minutes with road_1..road_8 flooded (normal signals vs junction_1 dark)")
    normal = {(t.unit, t.zone): t for t in travel_times(CLOSED, [])}
    dark = {(t.unit, t.zone): t for t in travel_times(CLOSED, ["junction_1"])}
    print(f"   {'unit':12} {'zone':11} {'normal':>6} {'dark':>6}  route")
    for (u, z), t in normal.items():
        if z in ("house_a", "junction_1", "hospital_1") and u != "eb_control":
            print(f"   {u:12} {z:11} {t.minutes:6} {dark[(u, z)].minutes:6}  {' > '.join(t.route) or '-'}")

    print("\n2) Cascades of the first try (cutting the whole feeder)")
    for w in find_cascades(_load("proposals_first_try", Proposal)):
        print(f"   {w.option_id}: {' > '.join(w.chain)}  | fix: {w.fix_need}\n      {w.text}")

    times = travel_times(CLOSED, [])
    ours = simple_plan(_load("proposals", Proposal), times)
    from module2_city.scoring import _baseline, unsafe_steps
    base = run_baseline(FACTS, times)
    old = _baseline(FACTS, times, police_react=False)
    so, sb, sold = score(ours, FACTS), score(base, FACTS), score(old, FACTS)
    print("\n3) Coordinated plan vs departments acting alone (same units, roads, travel times)")
    print(f"   {'':22}{'coordinated':>12}{'alone':>8}{'alone, police know early':>26}")
    for k in ("unsafe_entries", "last_person_out", "worst_wait"):
        print(f"   {k:22}{str(getattr(so, k)):>12}{str(getattr(sb, k)):>8}{str(getattr(sold, k)):>26}")
    for label, p in (("alone", base), ("alone, police know early", old)):
        print(f"\n   [{label}]")
        print("   unsafe steps:", unsafe_steps(p, FACTS))
        print("   steps:", [(s.option_id, s.start, s.end) for s in sorted(p.steps, key=lambda s: s.start)])
        for n in p.problems:
            print("   -", n)
    print("\n   coordinated steps:", [(s.option_id, s.start, s.end) for s in ours.steps])

    print("\n4) Confirm run of the coordinated plan in SUMO (planned vs simulated travel minutes)")
    for a in confirm_run(ours, CLOSED):
        print(f"   {a.option_id:11} {a.unit:12} planned {a.planned:5}  simulated {a.simulated}")

    print("\n5) EB cuts the whole feeder at minute 0. Fire engine and ambulance 2 drive to house A.")
    cut = PlanStep(option_id="EB_WHOLE", department="eb", unit="eb_control", zone="feeder_1",
                   action="cut", start=0, end=0, cuts=["feeder_1"])
    trips = [PlanStep(option_id=f"GO_{u}", department="fire_rescue", unit=u, zone="house_a",
                      action="drive", start=15, end=16) for u in ("engine_1", "ambulance_2")]
    hold = PlanStep(option_id="POL_HOLD", department="police", unit="police_1", zone="junction_1",
                    action="hold", start=0, end=0, gives=["manned:junction_1"])
    for label, steps in (("   junction dark, no police:", [cut] + trips),
                         ("   police holding junction:", [cut, hold] + trips)):
        print(label, [(a.unit, a.simulated) for a in confirm_run(Plan(status="ok", steps=steps), CLOSED)
                      if a.option_id.startswith("GO_")])
    print("\nnotes:", NOTES or "none")


if __name__ == "__main__":
    main()
