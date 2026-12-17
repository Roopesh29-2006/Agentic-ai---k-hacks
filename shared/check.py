"""Does a module keep its promise?   python -m shared.check 1   (or 2, 3, all)"""
import sys
from . import connect as c, fakes as f
from .shapes import *

F, T = f._load("facts", Fact), f._load("times", TravelTime)
P1, P = f._load("proposals_first_try", Proposal), f._load("proposals", Proposal)
W, PLAN, A = f._load("warnings", CascadeWarning), f._load("plan", Plan), f._load("arrivals", Arrival)
ROADS = next(x.value for x in F if x.name == "closed_roads")
NO_POLICE_1 = [Change(kind="remove_unit", target="police_1")]

# "live" tests prove the answer really changes with the input, so they are skipped for fakes.
TESTS = {
    "1": [("read_report", ("Fire in two houses near River Road, 7 people burnt", []), [Fact]),
          ("next_question", (F,), Question), ("read_change", ("Police team 1 is not available", F), [Change]),
          ("propose", (F, T, [], [], []), [Proposal]), ("propose", (F, T, W, ["EB_WHOLE"], []), [Proposal]),
          ("judge", (PLAN, F, A, W, []), [Verdict]),
          ("propose", (F, T, W, ["EB_WHOLE"], NO_POLICE_1), [Proposal], "live"),
          ("read_report", ("Gas leak in T Nagar", []), [Fact], "live")],
    "2": [("travel_times", (ROADS, []), [TravelTime]), ("find_cascades", (P1,), [CascadeWarning]),
          ("confirm_run", (PLAN, ROADS), [Arrival]), ("run_baseline", (F, T), Plan), ("score", (PLAN, F), Scores)],
    "3": [("make_plan", (P, T, []), Plan), ("run_pipeline", (F, [], "Operator"), dict)],
}


def ok(result, want):
    if isinstance(want, list):
        return isinstance(result, list) and len(result) > 0 and all(isinstance(r, want[0]) for r in result)
    return isinstance(result, want) or (want is Question and result is None)


def extra(name, args, r):
    """A few checks on meaning, not only on shape."""
    if name == "propose" and args[3] and any(p.option_id in args[3] for p in r):
        return "it offered a rejected option again"
    if name == "propose" and any(c.target in {p.unit for p in r} for c in args[4] if c.kind == "remove_unit"):
        return "it used a unit that was removed"
    if name == "read_report" and "T Nagar" in args[0] and not any(x.name == "supported" and x.value == "no" for x in r):
        return "it should say this is outside the demo area"
    if name == "find_cascades" and not any("hospital_1" in w.chain for w in r):
        return "it missed the hospital on feeder_1"
    if name == "judge" and len({v.judge for v in r}) != 5:
        return "it needs a verdict from all five judges"
    if name == "make_plan" and r.status == "ok":
        done = {g: s.end for s in r.steps for g in s.gives}
        for s in r.steps:
            for n in s.needs:
                if n not in done or s.start < done[n]:
                    return f"{s.option_id} starts before '{n}' is true"
    if name == "run_pipeline" and not {"plan", "verdicts", "warnings", "arrivals", "tries"} <= set(r):
        return "the result must have plan, verdicts, warnings, arrivals, tries"


def main(which):
    real, bad = c.status(), 0
    for m in ("1", "2", "3") if which == "all" else (which,):
        for name, args, want, *live in TESTS[m]:
            if live and real[name] == "FAKE":
                print(f"skip FAKE {name} (live test, runs once this is real)")
                continue
            try:
                r = getattr(c, name)(*args)
                why = extra(name, args, r) if ok(r, want) else "wrong shape returned"
            except Exception as e:
                why = f"{type(e).__name__}: {e}"
            bad += bool(why)
            print(f"{'FAIL' if why else 'ok  '} {real[name]:4} {name} {why or ''}")
    print("\nFAKE means that function is not built yet." if "FAKE" in real.values() else f"\nEverything is real, but {bad} check(s) failed." if bad else "\nEverything is real and passing.")
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "all"))
