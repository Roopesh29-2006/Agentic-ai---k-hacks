"""The whole loop: travel times -> proposals -> knock-on warnings -> plan -> arrival check -> judges.
If a judge blocks an option, reject it and go round again, MAX_TRIES at most. Then: hold."""
import json
from datetime import datetime
from pathlib import Path

from shared import connect, fakes
from shared.shapes import Arrival, CascadeWarning, Change, Fact, LogRow, Plan, Proposal, Verdict

DATA = Path(__file__).resolve().parent.parent / "data"
MAX_TRIES = 3


def _now():
    return datetime.now().strftime("%H:%M:%S")


def load_json(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


PLAIN = {"read_report": "reading the report", "next_question": "next question", "read_change": "reading a change",
         "propose": "department proposals", "judge": "safety review", "travel_times": "travel times",
         "find_cascades": "knock-on check", "confirm_run": "arrival check", "run_baseline": "departments-alone plan",
         "score": "scoring", "make_plan": "ordering", "run_pipeline": "full run"}


class Caller:
    """Calls other modules through shared.connect. If one crashes, uses the sample answer and says so."""

    def __init__(self):
        self.notices: list[str] = []
        self.samples_used: set[str] = set()

    def __call__(self, name, *args):
        try:
            out = getattr(connect, name)(*args)
        except Exception as e:  # never hide it: fall back, and record that we did
            self.notices.append(f"{PLAIN.get(name, name)} failed ({type(e).__name__}: {e}). A sample answer was used instead.")
            self.samples_used.add(name)
            return getattr(fakes, name)(*args)
        if connect.STATUS.get(name) == "FAKE":
            self.samples_used.add(name)
        return out


def apply_changes(facts: list[Fact], changes: list[Change]):
    """Returns (new facts, closed roads, dark junctions). The input list is not changed."""
    facts = [f.model_copy(deep=True) for f in facts]
    by_name = {f.name: f for f in facts}
    stamp = datetime.now().strftime("%H:%M")
    for c in changes:
        if c.kind == "close_road":
            f = by_name.get("closed_roads")
            if f is None:
                f = Fact(name="closed_roads", value=[], source="change", time=stamp)
                facts.append(f); by_name[f.name] = f
            if not isinstance(f.value, list):
                f.value = []
            if c.target not in f.value:
                f.value = f.value + [c.target]
        elif c.kind == "doubt_fact":
            f = by_name.get(c.target)
            if f is None:
                f = Fact(name=c.target, value="unknown", source="change", time=stamp, label="Low")
                facts.append(f); by_name[f.name] = f
            f.value, f.label = "unknown", "Low"
    closed = by_name["closed_roads"].value if "closed_roads" in by_name and isinstance(by_name["closed_roads"].value, list) else []
    dark = [c.target for c in changes if c.kind == "dark_junction"]
    return facts, list(closed), dark


def _add_fix_needs(proposals: list[Proposal], warnings) -> tuple[list[Proposal], list[str]]:
    """A warning may name a need that makes its proposal safe. Add it only if some step can make it true;
    otherwise leave the proposal alone so the judges see the danger."""
    gives = {g for p in proposals for g in p.gives}
    out, notes = [], []
    for p in proposals:
        p = p.model_copy(deep=True)
        for w in warnings:
            if w.option_id == p.option_id and w.fix_need and w.fix_need not in p.needs:
                if w.fix_need in gives:
                    p.needs.append(w.fix_need)
                    notes.append(f"{p.option_id} now waits for '{w.fix_need}' because: {w.text}")
                else:
                    notes.append(f"{p.option_id}: no step can make '{w.fix_need}' true, left for the judges to decide")
        out.append(p)
    return out, notes


def hold_orders(reason: str) -> list[dict]:
    return [{"unit": u["id"], "name": u["name"], "waiting_point": u.get("waiting_point", "its base"),
             "order": f"Hold at {u.get('waiting_point', 'your base')}. {reason}"} for u in load_json("units.json")]


def run_pipeline(facts: list[Fact], changes: list[Change], operator: str) -> dict:
    call = Caller()
    log: list[LogRow] = []
    fact_names = [f"{f.name}={f.value}" for f in facts]
    facts, closed, dark = apply_changes(facts, changes)
    from .incident import activate
    kind = activate(facts)                    # this incident's SOP jobs and hazards (data/playbooks.json)
    for c in changes:
        log.append(LogRow(time=_now(), who=operator, step="change", decision=f"{c.kind} {c.target}",
                          inputs=[c.note] if c.note else [], result="applied"))

    result = {"status": "", "plan": Plan(status="no_safe_plan"), "verdicts": [], "warnings": [], "arrivals": [],
              "tries": 0, "history": [], "rejected": [], "hold": [], "notices": call.notices, "samples_used": [],
              "facts": facts, "closed_roads": closed, "dark_junctions": dark, "operator": operator, "log": log,
              "message": "", "incident": kind}

    supported = next((f.value for f in facts if f.name == "supported"), "unknown")
    if supported == "no":
        text = load_json("area.json")["refuse_text"]
        result.update(status="refused", message=text)
        result["plan"] = Plan(status="no_safe_plan", problems=[text])
        log.append(LogRow(time=_now(), who="planner", step="area check", decision="refused",
                          inputs=["supported=no"], result=text))
        return result

    rejected: list[str] = []
    warnings = []
    for attempt in range(1, MAX_TRIES + 1):
        result["tries"] = attempt
        times = call("travel_times", closed, dark)
        proposals = call("propose", facts, times, warnings, list(rejected), changes)
        warnings = call("find_cascades", proposals)
        proposals, fix_notes = _add_fix_needs(proposals, warnings)
        plan = call("make_plan", proposals, times, changes)
        arrivals = call("confirm_run", plan, closed) if plan.status == "ok" else []
        verdicts = call("judge", plan, facts, arrivals, warnings, changes)
        blocks = [v for v in verdicts if v.result == "block"]

        result.update(plan=plan, verdicts=verdicts, warnings=warnings, arrivals=arrivals)
        result["history"].append({"try": attempt, "proposals": proposals, "warnings": warnings, "plan": plan,
                                  "arrivals": arrivals, "verdicts": verdicts, "rejected_before": list(rejected),
                                  "fix_notes": fix_notes})
        tag = f"try {attempt}"
        for p in proposals:
            log.append(LogRow(time=_now(), who=p.department, step=f"{tag}: propose", decision=p.option_id,
                              inputs=fact_names, options=[p.action], result=p.reason))
        for w in warnings:
            log.append(LogRow(time=_now(), who="city check", step=f"{tag}: knock-on", decision=w.option_id,
                              inputs=w.chain, result=w.text))
        log.append(LogRow(time=_now(), who="planner", step=f"{tag}: order", decision=plan.status,
                          inputs=[p.option_id for p in proposals], options=fix_notes,
                          result="; ".join(plan.problems) or f"last person out at minute {plan.last_person_out}"))
        for v in verdicts:
            log.append(LogRow(time=_now(), who=f"{v.judge} judge", step=f"{tag}: judge", decision=v.result,
                              inputs=[v.option_id] if v.option_id else [], result=v.reason))

        if plan.status != "ok" and not blocks:
            why = "No safe order exists: " + "; ".join(plan.problems)
            result.update(status="hold", message=why, hold=hold_orders(why))
            break
        if not blocks:
            result.update(status="ok", message=f"Safe plan found on try {attempt}.")
            break
        can_reject = [v.option_id for v in blocks if v.option_id and v.option_id not in rejected]
        if not can_reject:
            why = "A judge blocked the plan and no single option can be dropped to fix it: " + \
                  "; ".join(v.reason for v in blocks)
            result.update(status="hold", message=why, hold=hold_orders(why))
            break
        rejected += can_reject
        log.append(LogRow(time=_now(), who="planner", step=f"{tag}: reject", decision=", ".join(can_reject),
                          result="; ".join(v.reason for v in blocks)))
    else:
        why = f"Still blocked after {MAX_TRIES} tries."
        result.update(status="hold", message=why, hold=hold_orders(why))

    if result["status"] == "hold":
        log.append(LogRow(time=_now(), who="planner", step="hold", decision="all units hold",
                          result=result["message"]))
    result["rejected"] = rejected
    result["samples_used"] = sorted(call.samples_used)
    if result["samples_used"]:
        call.notices.append("Sample answers (not real) were used for: " + ", ".join(PLAIN.get(n, n) for n in result["samples_used"]))
    return result


# ---- saving a run (for Replay) ----
_SHAPES = {"plan": Plan, "verdicts": Verdict, "warnings": CascadeWarning, "arrivals": Arrival, "facts": Fact,
           "log": LogRow, "proposals": Proposal}


def _dump(x):
    if hasattr(x, "model_dump"):
        return x.model_dump()
    if isinstance(x, dict):
        return {k: _dump(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_dump(v) for v in x]
    return x


def _load(key, x):
    shape = _SHAPES.get(key)
    if isinstance(x, list):
        return [_load(key, v) for v in x]
    if shape and isinstance(x, dict):
        return shape(**x)
    if isinstance(x, dict):
        return {k: _load(k, v) for k, v in x.items()}
    return x


def dump_result(result: dict) -> dict:
    return _dump(result)


def load_result(raw: dict) -> dict:
    return {k: _load(k, v) for k, v in raw.items()}


# ---- our plan beside each department working alone ----
def compare_plans(result: dict) -> dict:
    """Adds result["compare"]: scores for our plan and for departments acting alone. Plain dicts."""
    call = Caller()
    facts = result["facts"]
    from .incident import activate
    activate(facts)
    times = call("travel_times", result["closed_roads"], result["dark_junctions"])
    alone = call("run_baseline", facts, times)
    ours = result["plan"]
    s_alone = call("score", alone, facts)
    s_ours = call("score", ours, facts) if ours.status == "ok" else None
    notes = list(call.notices)
    if call.samples_used:
        notes.append("Comparison uses sample answers (not real) for: " + ", ".join(PLAIN.get(n, n) for n in sorted(call.samples_used)))
    result["compare"] = {"ours": s_ours.model_dump() if s_ours else None, "alone": s_alone.model_dump(),
                         "alone_plan": alone.model_dump(), "notes": notes}
    return result
