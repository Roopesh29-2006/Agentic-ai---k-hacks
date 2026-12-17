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


def _late(plan, arrivals, known) -> dict:
    """First trips that took longer in the traffic run than the plan allowed, not yet planned for."""
    sim, seen, out = {a.option_id: a.simulated for a in arrivals}, set(), {}
    for s in plan.steps:
        if s.unit in seen:
            continue
        seen.add(s.unit)
        t = sim.get(s.option_id)
        if t is not None and t > s.start and t > known.get((s.unit, s.zone), 0):
            out[s.unit, s.zone] = float(t)
    return out


def _agent_talk() -> list[dict]:
    """What the agents said in the latest propose(), for the screen. Empty if Module 1 keeps no conversation."""
    try:
        from module1_think import agents
        return [dict(x) for x in agents.LAST_TALK]
    except Exception:
        return []


def _saved_answers() -> list[str]:
    """Departments whose AI answer in the latest propose() came from data/ai_cache.json, not a model."""
    try:
        from module1_think import agents
        return list(agents.LAST_STATS.get("saved", []))
    except Exception:
        return []


def _map_run():
    """The routes of the latest traffic run, kept with its plan so the map never shows another plan's drive."""
    try:
        return json.loads((Path(__file__).resolve().parent.parent / "data" / "last_run.json").read_text(encoding="utf-8")).get("confirm_run")
    except Exception:
        return None


def hold_orders(reason: str) -> list[dict]:
    return [{"unit": u["id"], "name": u["name"], "waiting_point": u.get("waiting_point", "its base"),
             "order": f"Hold at {u.get('waiting_point', 'your base')}. {reason}"} for u in load_json("units.json")]


def _search(call, facts, closed, dark, changes, log, fact_names, rejected, tries, label=""):
    """Propose, check, order and judge until a safe plan is found or there is none. 'rejected' options
    are left out from the start (used to ask the agents for a second, different plan)."""
    rejected = list(rejected)
    warnings = []
    result = {"status": "", "message": "", "hold": [], "plan": Plan(status="no_safe_plan"), "verdicts": [],
              "warnings": [], "arrivals": [], "tries": 0, "history": []}
    slower = {}                                       # (unit, zone) -> minutes, when the arrival check was slower
    for attempt in range(1, tries + 1):
        result["tries"] = attempt
        times = [t.model_copy(update={"minutes": max(t.minutes, slower[t.unit, t.zone])})
                 if t.minutes is not None and (t.unit, t.zone) in slower else t
                 for t in call("travel_times", closed, dark)]
        proposals = call("propose", facts, times, warnings, list(rejected), changes)
        talk, saved = _agent_talk(), _saved_answers()
        warnings = call("find_cascades", proposals)
        proposals, fix_notes = _add_fix_needs(proposals, warnings)
        plan = call("make_plan", proposals, times, changes)
        # Judge first: a plan that is already unsafe is not worth a slow traffic run.
        arrivals, verdicts = [], call("judge", plan, facts, [], warnings, changes)
        unsafe = any(v.result == "block" and v.option_id for v in verdicts)
        if plan.status == "ok" and not unsafe:
            arrivals = call("confirm_run", plan, closed)
            verdicts = call("judge", plan, facts, arrivals, warnings, changes)
            result["map_run"] = _map_run()
        blocks = [v for v in verdicts if v.result == "block"]

        result.update(plan=plan, verdicts=verdicts, warnings=warnings, arrivals=arrivals)
        result["history"].append({"try": attempt, "proposals": proposals, "warnings": warnings, "plan": plan,
                                  "arrivals": arrivals, "verdicts": verdicts, "rejected_before": list(rejected),
                                  "fix_notes": fix_notes, "talk": talk, "saved": saved})
        tag = f"{label}try {attempt}"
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
        late = {} if can_reject else _late(plan, arrivals, slower)
        if late and attempt < tries:
            slower.update(late)
            log.append(LogRow(time=_now(), who="planner", step=f"{tag}: replan", decision="use slower travel times",
                              inputs=sorted(u for u, _ in late), result="The arrival check was slower than planned."))
            continue
        if not can_reject:
            why = "A judge blocked the plan and no single option can be dropped to fix it: " + \
                  "; ".join(v.reason for v in blocks)
            result.update(status="hold", message=why, hold=hold_orders(why))
            break
        rejected += can_reject
        log.append(LogRow(time=_now(), who="planner", step=f"{tag}: reject", decision=", ".join(can_reject),
                          result="; ".join(v.reason for v in blocks)))
    else:
        why = f"Still blocked after {tries} tries."
        result.update(status="hold", message=why, hold=hold_orders(why))

    result["rejected"] = rejected
    return result


# Groups where agents can pick either of two ways; swapping one gives the human a real second choice.
SWAP_ORDER = ["EB_CUT", "AMB_A", "AMB_B", "RA_AMB", "GAS_AMB", "POL_HOLD", "FLD_ROUTE", "OUT_A", "OUT_B"]


def _groups():
    from collections import defaultdict
    g = defaultdict(list)
    for o in load_json("options.json"):
        g[o["group"]].append(o)
    return g


def _second_plan(call, facts, closed, dark, changes, log, fact_names, first):
    """Ask the agents for a second safe plan that does one job a different way. Returns its summary or None."""
    from module2_city import playbooks as pb
    kind = pb.kind_of(facts)
    tag = "fire" if kind in ("fire", "fire with flooding") else kind
    groups = _groups()
    chosen = {s.option_id for s in first["plan"].steps}
    tried = 0
    for gname in SWAP_ORDER + sorted(groups):
        alts = [o for o in groups.get(gname, []) if tag in o.get("incidents", ["fire"])]
        used = [o["option_id"] for o in alts if o["option_id"] in chosen]
        if len(alts) < 2 or not used or tried >= 2:
            continue
        tried += 1
        other = _search(call, facts, closed, dark, changes, log, fact_names, first["rejected"] + used, 2,
                        label="plan 2, ")
        if other["status"] == "ok" and {s.option_id for s in other["plan"].steps} != chosen:
            return _summary(other, 2, first)
    return None


def _summary(found, n, base):
    plan = found["plan"]
    ids = {s.option_id for s in plan.steps}
    acts = {o["option_id"]: o for o in load_json("options.json")}
    diff = []
    if base:
        before = {s.option_id for s in base["plan"].steps}
        for oid in sorted(ids - before):
            gone = [b for b in before - ids if acts.get(b, {}).get("group") == acts.get(oid, {}).get("group")]
            diff.append(f"{acts.get(oid, {}).get('action', oid)}" +
                        (f" instead of: {acts[gone[0]]['action'].lower()}" if gone else ""))
    return {"n": n, "plan": plan, "verdicts": found["verdicts"], "warnings": found["warnings"],
            "arrivals": found["arrivals"], "map_run": found.get("map_run"), "history": found["history"], "message": found["message"],
            "last_person_out": plan.last_person_out, "differs": diff}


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
              "message": "", "incident": kind, "changes": list(changes), "fact_names": fact_names}

    supported = next((f.value for f in facts if f.name == "supported"), "unknown")
    if supported == "no":
        text = load_json("area.json")["refuse_text"]
        result.update(status="refused", message=text)
        result["plan"] = Plan(status="no_safe_plan", problems=[text])
        log.append(LogRow(time=_now(), who="planner", step="area check", decision="refused",
                          inputs=["supported=no"], result=text))
        return result

    rejected: list[str] = []
    found = _search(call, facts, closed, dark, changes, log, fact_names, [], MAX_TRIES)
    result.update({k: v for k, v in found.items() if k != "rejected"})
    rejected = found["rejected"]
    if found["status"] == "ok":                 # a second plan is only made when asked: see another_plan()
        result["options"] = [_summary(found, 1, None)]
        result["chosen"] = 0
    if result["status"] == "hold":
        log.append(LogRow(time=_now(), who="planner", step="hold", decision="all units hold",
                          result=result["message"]))
    result["rejected"] = rejected
    result["samples_used"] = sorted(call.samples_used)
    if result["samples_used"]:
        call.notices.append("Sample answers (not real) were used for: " + ", ".join(PLAIN.get(n, n) for n in result["samples_used"]))
    return result


def another_plan(result: dict):
    """Asks the agents for a second safe plan that does one job a different way (the "Show another plan" button).
    Adds it to result["options"] and its steps to result["log"]. Returns the new option, or None if there is none."""
    if result.get("status") != "ok" or not result.get("options"):
        return None
    call = Caller()
    from .incident import activate
    activate(result["facts"])
    first = {"plan": result["options"][0]["plan"], "rejected": list(result.get("rejected") or [])}
    second = _second_plan(call, result["facts"], result.get("closed_roads") or [], result.get("dark_junctions") or [],
                          list(result.get("changes") or []), result["log"], result.get("fact_names") or [], first)
    result["another_asked"] = True
    result["notices"] = list(dict.fromkeys(list(result.get("notices") or []) + call.notices))
    if call.samples_used:
        result["samples_used"] = sorted(set(result.get("samples_used") or []) | call.samples_used)
    if second:
        result["options"].append(second)
    return second


# ---- saving a run (for Replay) ----
_SHAPES = {"plan": Plan, "verdicts": Verdict, "warnings": CascadeWarning, "arrivals": Arrival, "facts": Fact,
           "log": LogRow, "proposals": Proposal, "changes": Change}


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
    for opt in result.get("options", []):
        opt["score"] = (s_ours.model_dump() if opt["plan"] is ours and s_ours else
                        call("score", opt["plan"], facts).model_dump())
    result["compare"] = {"ours": s_ours.model_dump() if s_ours else None, "alone": s_alone.model_dump(),
                         "alone_plan": alone.model_dump(), "notes": notes}
    return result
