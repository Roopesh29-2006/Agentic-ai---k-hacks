"""How well do the agents do? Four measurements, printed as a table and saved to evaluation/results_<mode>.md.

  python -m evaluation.accuracy --ai off           backup rules only, no AI calls
  python -m evaluation.accuracy --ai on --runs 3   real AI (about 30 to 40 AI calls per plan, plus 1 per report)

1. Reading reports: facts taken from 30 written reports against the facts a person would take.
2. Safety: how often the agents' first choice is blocked, and whether any final plan is unsafe.
3. Plan quality: the agents' plan against the fastest safe plan found by trying every allowed choice.
4. Consistency: the same incident several times: is the plan the same?
The plan quality search uses the planner and checks without the traffic test, the same way for every plan it compares."""
import argparse
import itertools
import json
import time
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
INCIDENTS = ("flood rescue", "fire with flooding")


def ai_off(stack):
    from module1_think import ai
    for n in ("_key", "_groq_key"):
        stack.enter_context(mock.patch.object(ai, n, return_value=None))


def by_ai(p):
    return "Fallback, AI not used" not in (p.reason or "")


# ---------- 1. reading reports ----------
def reading():
    from shared.connect import read_report
    rows, per_field = [], defaultdict(lambda: [0, 0])
    for r in json.loads((HERE / "reports.json").read_text(encoding="utf-8"))["reports"]:
        t = time.time()
        try:
            got = {f.name: str(f.value).lower() for f in read_report(r["text"], [])}
        except Exception as ex:
            got = {"error": str(ex)[:80]}
        wrong = []
        for k, v in r["expect"].items():
            per_field[k][1] += 1
            if got.get(k, "").lower() == v.lower():
                per_field[k][0] += 1
            else:
                wrong.append(f"{k}: wanted {v}, got {got.get(k, 'nothing')}")
        rows.append({"text": r["text"], "ok": not wrong, "wrong": wrong, "seconds": round(time.time() - t, 1)})
    return rows, dict(per_field)


# ---------- 2 and 4. safety and consistency ----------
def facts_for(kind):
    from shared import fakes
    from shared.shapes import Fact
    return [f.model_copy(update={"value": kind}) if f.name == "incident_type" else f for f in fakes._load("facts", Fact)]


def plans(runs):
    from shared.connect import judge, run_pipeline
    from module3_plan.incident import activate
    out = defaultdict(list)
    for kind in INCIDENTS:
        for _ in range(runs):
            facts, t = facts_for(kind), time.time()
            r = run_pipeline(facts, [], "evaluation")
            hist, plan = r.get("history", []), r["plan"]
            first_blocked = bool(hist) and any(v.result == "block" for v in hist[0]["verdicts"])
            final_unsafe = None
            if r["status"] == "ok":
                activate(r["facts"])
                final_unsafe = any(v.result == "block" for v in judge(plan, r["facts"], r.get("arrivals") or [], r.get("warnings") or [], []))
            picks = [p for h in hist for p in h["proposals"]]
            out[kind].append({"status": r["status"], "tries": r["tries"], "first_blocked": first_blocked, "final_unsafe": final_unsafe,
                              "out": plan.last_person_out, "options": sorted({s.option_id for s in plan.steps}),
                              "ai_picks": sum(map(by_ai, picks)), "picks": len(picks), "seconds": round(time.time() - t)})
    return out


# ---------- 3. best possible plan ----------
def best(kind):
    """Try every allowed choice in each group with more than one way, with the backup rules picking the teams."""
    from shared.connect import find_cascades, judge, make_plan, propose, travel_times
    from module3_plan.incident import activate
    from module3_plan.pipeline import _add_fix_needs
    facts = facts_for(kind)
    activate(facts)
    tag = kind if kind in ("flood rescue", "hospital power failure") else "fire"      # how the options file names fires
    opts = [o for o in json.loads((Path("data") / "options.json").read_text(encoding="utf-8")) if tag in o.get("incidents", [tag])]
    groups = defaultdict(list)
    for o in opts:
        groups[o["group"]].append(o["option_id"])
    choice = [g for g in groups.values() if len(g) > 1]
    times, found = travel_times([], []), []
    with ExitStack() as stack:
        ai_off(stack)                                    # the search never calls the AI, even with --ai on
        for pick in itertools.product(*choice):
            reject = [x for g, p in zip(choice, pick) for x in g if x != p]
            props = propose(facts, times, [], reject, [])
            warns = find_cascades(props)
            props, _ = _add_fix_needs(props, warns)
            plan = make_plan(props, times, [])
            if plan.status == "ok" and not any(v.result == "block" for v in judge(plan, facts, [], warns, [])):
                found.append((plan.last_person_out, sorted({s.option_id for s in plan.steps})))
    return sorted(found)


def quality(results):
    out = {}
    for kind in INCIDENTS:
        table = best(kind)
        if not table:
            out[kind] = None
            continue
        same = {tuple(o): t for t, o in table}
        gaps = [same[tuple(r["options"])] - table[0][0] for r in results[kind] if tuple(r["options"]) in same]
        out[kind] = {"best": table[0][0], "best_options": table[0][1], "safe_combinations": len(table),
                     "agents": [same.get(tuple(r["options"])) for r in results[kind]], "gaps": gaps}
    return out


# ---------- report ----------
def pct(a, b):
    return f"{a} of {b} ({round(100 * a / b) if b else 0}%)"


def write(mode, reading_rows, fields, results, best_rows):
    ok = sum(r["ok"] for r in reading_rows)
    L = [f"# Agent accuracy: AI {mode}", "", f"Run on {time.strftime('%Y-%m-%d %H:%M')}.", "",
         "## 1. Reading reports", f"**{pct(ok, len(reading_rows))} reports read fully correctly.**", "",
         "| Fact | Correct |", "| --- | --- |"]
    L += [f"| {k} | {pct(*v)} |" for k, v in sorted(fields.items())]
    miss = [r for r in reading_rows if not r["ok"]]
    if miss:
        L += ["", "Missed:"] + [f"- \"{r['text'][:70]}\": {'; '.join(r['wrong'])}" for r in miss]
    L += ["", "## 2. Safety, 3. plan quality, 4. consistency", "",
          "| Incident | Runs | First choice blocked | Final plan unsafe | Agents' last person out | Best possible | AI made the picks | Same plan every run | Seconds per plan |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for kind, rs in results.items():
        b = best_rows.get(kind)
        same = len({tuple(r["options"]) for r in rs}) == 1
        unsafe = sum(bool(r["final_unsafe"]) for r in rs)
        L.append(f"| {kind} | {len(rs)} | {pct(sum(r['first_blocked'] for r in rs), len(rs))} | {pct(unsafe, len(rs))} | "
                 f"{', '.join(str(r['out']) for r in rs)} min | {b['best'] if b else '?'} min | "
                 f"{pct(sum(r['ai_picks'] for r in rs), sum(r['picks'] for r in rs))} | {'yes' if same else 'no'} | "
                 f"{round(sum(r['seconds'] for r in rs) / len(rs))} |")
    L += ["", "Agents' last person out comes from the full system, including the traffic test. Best possible comes from trying every",
          "allowed choice with the planner and checks, without the traffic test. For a like-for-like gap, the same choices are",
          "looked up in that search: " + "; ".join(f"{k}: {v['agents']} against {v['best']}" for k, v in best_rows.items() if v), ""]
    for kind, b in best_rows.items():
        if b:
            L.append(f"Best {kind} plan uses: {', '.join(b['best_options'])} ({b['safe_combinations']} safe combinations tried).")
    text = "\n".join(L) + "\n"
    (HERE / f"results_{mode}.md").write_text(text, encoding="utf-8")
    return text


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--ai", choices=["on", "off"], default="off")
    a.add_argument("--runs", type=int, default=3)
    a.add_argument("--skip", default="", help="comma list of: reading, plans")
    args = a.parse_args()
    with ExitStack() as stack:
        if args.ai == "off":
            ai_off(stack)
        skip = set(args.skip.split(","))
        rows, fields = reading() if "reading" not in skip else ([], {})
        results = plans(args.runs) if "plans" not in skip else {}
        best_rows = quality(results) if results else {}
    print(write(args.ai, rows, fields, results, best_rows))


if __name__ == "__main__":
    main()
