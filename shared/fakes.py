"""Pretend versions of every module. They return sample data so you can build alone.
These answers are invented. Never show them as results."""
import json
from pathlib import Path
from .shapes import *

S = Path(__file__).resolve().parent.parent / "data" / "samples"
IS_FAKE = True


def _load(name, shape):
    raw = json.loads((S / f"{name}.json").read_text(encoding="utf-8"))
    return [shape(**r) for r in raw] if isinstance(raw, list) else shape(**raw)


# ---- module 1: think ----
def read_report(text, facts): return _load("facts", Fact)
def next_question(facts):
    known = {f.name for f in facts if f.value != "unknown"}
    q = _load("question", Question)
    return None if q.fact in known else q
def read_change(text, facts): return _load("changes", Change)
def propose(facts, times, warnings, rejected, changes):
    first_try = not warnings and not rejected
    return _load("proposals_first_try" if first_try else "proposals", Proposal)
def judge(plan, facts, arrivals, warnings, changes):
    bad = any(s.option_id == "EB_WHOLE" for s in plan.steps)
    return _load("verdicts_first_try" if bad else "verdicts", Verdict)


# ---- module 2: city ----
def travel_times(closed_roads, dark_junctions): return _load("times", TravelTime)
def find_cascades(proposals):
    bad = any(p.option_id == "EB_WHOLE" for p in proposals)
    return _load("warnings_first_try" if bad else "warnings", CascadeWarning)
def confirm_run(plan, closed_roads): return _load("arrivals", Arrival)
def run_baseline(facts, times): return _load("plan", Plan)
def score(plan, facts): return _load("baseline_scores", Scores)


# ---- module 3: plan and show ----
def make_plan(proposals, times, changes): return _load("plan", Plan)
def run_pipeline(facts, changes, operator): return {"plan": _load("plan", Plan), "verdicts": _load("verdicts", Verdict),
    "warnings": _load("warnings", CascadeWarning), "arrivals": _load("arrivals", Arrival), "tries": 2}
