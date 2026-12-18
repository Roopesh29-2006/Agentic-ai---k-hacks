"""How well do the agents do? Four measurements, printed as a table and saved to evaluation/results_<mode>.md.

  python -m evaluation.accuracy --ai off                         backup rules only, no AI calls
  python -m evaluation.accuracy --ai on --runs 3                 real AI (about 30 to 40 AI calls per plan, plus 1 per report)
  python -m evaluation.accuracy --ai on --only reading           one part only: results_on_reading.md
  python -m evaluation.accuracy --ai on --only agents --runs 2    one part only: results_on_agents.md

1. Reading reports: facts taken from 30 written reports against the facts a person would take.
2. Safety: how often the agents' first choice is blocked, and whether any final plan is unsafe.
3. Plan quality: the agents' plan against the fastest safe plan found by trying every allowed choice.
4. Consistency: the same incident several times: is the plan the same?
The plan quality search uses the planner and checks without the traffic test, the same way for every plan it compares.

Who answered: every report read and every agent pick is recorded as "ai" or "backup". AI accuracy is worked out only
over the answers the AI gave; the backup rules, run on the same inputs with the AI switched off, are shown beside it
as the baseline. With --ai on, live calls are paced (see Pacer) and saved answers (data/ai_cache.json) are not used."""
import argparse
import itertools
import json
import sys
import threading
import time
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
INCIDENTS = ("flood rescue", "fire with flooding")
PACE_SECONDS = 4            # wait between live AI calls
LIMIT_WAIT_SECONDS = 30     # after a 429, wait this long and ask once more
STOP_AFTER = 5              # this many failed calls in a row: stop asking, write what we have
STOPPED_TEXT = "stopped early: rate limit"


def ai_off(stack):
    from module1_think import ai
    for n in ("_key", "_groq_key"):
        stack.enter_context(mock.patch.object(ai, n, return_value=None))


def by_ai(p):
    return "Fallback, AI not used" not in (p.reason or "")


# ---------- pacing live calls ----------
class Pacer:
    """Stands in for ai.ask_json during an --ai on run. One call at a time, PACE_SECONDS apart. If a call fails with
    a 429, wait LIMIT_WAIT_SECONDS and ask once more. After STOP_AFTER failed calls in a row, stop asking: every
    later question gets the backup rule at once, and .stopped is set so the run ends and writes partial results."""

    def __init__(self, sleep=time.sleep, out=sys.stderr):
        self.sleep, self.out = sleep, out
        self.lock = threading.Lock()                 # the agents ask in parallel; the pacer makes them take turns
        self.last = None
        self.calls = self.n429 = self.asked = self.answered = self.failed_in_row = 0
        self.stopped = False
        self.outcomes: list[str] = []                # "ai" or "backup", one per question, in order

    def install(self, stack):
        from module1_think import ai
        self.ai, self.real = ai, ai.ask_json
        stack.enter_context(mock.patch.object(ai, "ask_json", self.ask))
        stack.enter_context(mock.patch.object(ai, "cache_on", lambda: False))   # live answers only

    def say(self, text):
        print(f"[ai] {text}", file=self.out, flush=True)

    def ask(self, system, user, schema, check=None):
        ai = self.ai
        with self.lock:
            self.asked += 1
            if self.stopped:
                self.outcomes.append("backup")
                return None, f"limit: {STOPPED_TEXT}"
            for attempt in (1, 2):
                if self.last is not None:
                    gap = PACE_SECONDS - (time.monotonic() - self.last)
                    if gap > 0:
                        self.sleep(gap)
                ai._limit_until = 0.0                # the pacer does the waiting here, not ai.py's own pause
                ai._model_limited.clear()
                calls0, errs0 = ai.STATS["calls"], len(ai.STATS["errors"])
                answer, note = self.real(system, user, schema, check)
                self.last = time.monotonic()
                self.calls += ai.STATS["calls"] - calls0
                hit429 = sum(e.endswith(": 429") for e in ai.STATS["errors"][errs0:])
                self.n429 += hit429
                if answer is not None or not hit429 or attempt == 2:
                    break
                self.say(f"429: waiting {LIMIT_WAIT_SECONDS} s, then asking once more")
                self.sleep(LIMIT_WAIT_SECONDS)
            if answer is not None:
                self.answered += 1
                self.failed_in_row = 0
                self.outcomes.append("ai")
            else:
                self.failed_in_row += 1
                self.outcomes.append("backup")
                if self.failed_in_row >= STOP_AFTER:
                    self.stopped = True
                    self.say(f"{STOP_AFTER} calls in a row failed: {STOPPED_TEXT}")
            self.say(f"calls made {self.calls}, 429s {self.n429}, AI answered {self.answered} of {self.asked}")
            return answer, note


# ---------- 1. reading reports ----------
def _reports():
    return json.loads((HERE / "reports.json").read_text(encoding="utf-8"))["reports"]


def reading(pacer=None):
    """One row per report: which facts were right, and who answered ("ai" or "backup")."""
    from shared.connect import read_report
    rows = []
    for r in _reports():
        t, n0 = time.time(), len(pacer.outcomes) if pacer else 0
        try:
            got = {f.name: str(f.value).lower() for f in read_report(r["text"], [])}
        except Exception as ex:
            got = {"error": str(ex)[:80]}
        fields, wrong = {}, []
        for k, v in r["expect"].items():
            fields[k] = got.get(k, "").lower() == v.lower()
            if not fields[k]:
                wrong.append(f"{k}: wanted {v}, got {got.get(k, 'nothing')}")
        who = "ai" if pacer and "ai" in pacer.outcomes[n0:] else "backup"
        rows.append({"text": r["text"], "ok": not wrong, "fields": fields, "wrong": wrong, "who": who,
                     "seconds": round(time.time() - t, 1)})
        if pacer and pacer.stopped:
            break
    return rows


# ---------- 2 and 4. safety and consistency ----------
def facts_for(kind):
    from shared import fakes
    from shared.shapes import Fact
    return [f.model_copy(update={"value": kind}) if f.name == "incident_type" else f for f in fakes._load("facts", Fact)]


def plans(runs, pacer=None):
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
            picks = [{"department": p.department, "option_id": p.option_id, "who": "ai" if by_ai(p) else "backup"}
                     for h in hist for p in h["proposals"]]
            n_ai = sum(p["who"] == "ai" for p in picks)
            out[kind].append({"status": r["status"], "tries": r["tries"], "first_blocked": first_blocked, "final_unsafe": final_unsafe,
                              "out": plan.last_person_out, "options": sorted({s.option_id for s in plan.steps}),
                              "picks": picks, "ai_picks": n_ai,
                              "who": "ai" if picks and n_ai == len(picks) else "backup" if not n_ai else "mixed",
                              "seconds": round(time.time() - t)})
            if pacer and pacer.stopped:
                return out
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


def quality(kinds):
    out = {}
    for kind in kinds:
        table = best(kind)
        out[kind] = None if not table else {"best": table[0][0], "best_options": table[0][1],
                                            "safe_combinations": len(table), "lookup": {tuple(o): t for t, o in table}}
    return out


# ---------- summaries: AI only over AI answers, backup rules as the baseline ----------
def pct(a, b):
    return f"{a} of {b} ({round(100 * a / b) if b else 0}%)"


def summarize_reading(rows, base):
    """rows: the run being measured. base: the same reports read by the backup rules alone."""
    ai_rows = [r for r in rows if r["who"] == "ai"]
    texts = {r["text"] for r in ai_rows}
    same = [b for b in base if b["text"] in texts]

    def fields(rs):
        f = defaultdict(lambda: [0, 0])
        for r in rs:
            for k, ok in r["fields"].items():
                f[k][0] += ok
                f[k][1] += 1
        return dict(f)
    return {"ai_answered": len(ai_rows), "total": len(rows),
            "ai_correct": sum(r["ok"] for r in ai_rows) if ai_rows else None, "ai_fields": fields(ai_rows) if ai_rows else None,
            "backup_same_correct": sum(r["ok"] for r in same), "backup_same_total": len(same), "backup_same_fields": fields(same),
            "backup_correct": sum(r["ok"] for r in base), "backup_total": len(base), "backup_fields": fields(base)}


def _plan_stats(rs, b):
    if not rs:
        return None
    lookup = (b or {}).get("lookup", {})
    gaps = [lookup[tuple(r["options"])] - b["best"] for r in rs if b and tuple(r["options"]) in lookup]
    return {"plans": len(rs), "first_blocked": sum(r["first_blocked"] for r in rs), "unsafe": sum(bool(r["final_unsafe"]) for r in rs),
            "out": [r["out"] for r in rs], "gaps": gaps, "same": len({tuple(r["options"]) for r in rs}) == 1,
            "seconds": round(sum(r["seconds"] for r in rs) / len(rs))}


def summarize_agents(results, base, best_rows):
    out = {}
    for kind in INCIDENTS:
        rs, b = results.get(kind, []), best_rows.get(kind)
        if not rs and not base.get(kind):
            continue
        out[kind] = {"ai_picks": sum(r["ai_picks"] for r in rs), "picks": sum(len(r["picks"]) for r in rs),
                     "runs": len(rs), "mixed": sum(r["who"] == "mixed" for r in rs),
                     "ai": _plan_stats([r for r in rs if r["who"] == "ai"], b),
                     "backup": _plan_stats(base.get(kind, []), b), "best": b}
    return out


# ---------- report ----------
def _cell(a, b):
    return pct(a, b) if b else "n/a"


def write(run):
    mode, s = run["mode"], run
    L = [f"# Agent accuracy: AI {mode}" + (f", {s['only']} only" if s.get("only") else ""), "",
         f"Run on {time.strftime('%Y-%m-%d %H:%M')}."]
    if s.get("stopped"):
        L += ["", f"> **{STOPPED_TEXT.capitalize()}.** {STOP_AFTER} AI calls in a row failed, so the run stopped asking. "
                  "The results below are partial: only what was measured before the stop."]
    if mode == "on":
        L += ["", f"Live AI calls made: {s['calls']}. 429 (limit reached): {s['n429']}. "
                  f"Calls paced {PACE_SECONDS} s apart; after a 429, one more try {LIMIT_WAIT_SECONDS} s later. Saved answers not used."]
    L += ["", "AI accuracy counts only the answers the AI gave. Backup rules are the same reader and agents with the AI "
              "switched off, shown as the baseline."]
    if s.get("reading") is not None:
        R = summarize_reading(s["reading"], s["reading_base"])
        L += ["", "## 1. Reading reports", f"**AI answered {R['ai_answered']} of {R['total']}** reports.", ""]
        if R["ai_correct"] is None:
            L.append(f"- With AI: not measured (AI answered 0 of {R['total']}).")
        else:
            L.append(f"- With AI: {pct(R['ai_correct'], R['ai_answered'])} reports read fully correctly.")
            L.append(f"- Backup rules on the same reports: {_cell(R['backup_same_correct'], R['backup_same_total'])}.")
        L.append(f"- Backup rules on all reports: {_cell(R['backup_correct'], R['backup_total'])}.")
        L += ["", "| Fact | With AI (reports the AI answered) | Backup rules, same reports | Backup rules, all reports |",
              "| --- | --- | --- | --- |"]
        for k in sorted(R["backup_fields"]):
            a = (R["ai_fields"] or {}).get(k)
            sm = R["backup_same_fields"].get(k)
            L.append(f"| {k} | {_cell(*a) if a else 'n/a'} | {_cell(*sm) if sm else 'n/a'} | {_cell(*R['backup_fields'][k])} |")
        miss = [r for r in s["reading"] if not r["ok"]]
        if miss:
            L += ["", "Missed (who answered in brackets):"] + [f"- [{r['who']}] \"{r['text'][:70]}\": {'; '.join(r['wrong'])}" for r in miss]
    if s.get("agents") is not None:
        A = summarize_agents(s["agents"], s["agents_base"], s["best"])
        tot_ai, tot = sum(a["ai_picks"] for a in A.values()), sum(a["picks"] for a in A.values())
        L += ["", "## 2. Safety, 3. plan quality, 4. consistency", f"**AI answered {tot_ai} of {tot}** agent picks.", "",
              "| Incident | Who | Plans | First choice blocked | Final plan unsafe | Last person out | Gap to best possible | Same plan every run | Seconds per plan |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for kind, a in A.items():
            for who, label in (("ai", "With AI (every pick by AI)"), ("backup", "Backup rules (baseline)")):
                p = a[who]
                if p is None:
                    L.append(f"| {kind} | {label} | 0 | not measured (AI answered {a['ai_picks']} of {a['picks']} picks) | | | | | |"
                             if who == "ai" else f"| {kind} | {label} | 0 | not run | | | | | |")
                    continue
                gap = ", ".join(f"{g} min" for g in p["gaps"]) or "?"
                L.append(f"| {kind} | {label} | {p['plans']} | {pct(p['first_blocked'], p['plans'])} | {pct(p['unsafe'], p['plans'])} | "
                         f"{', '.join(str(x) for x in p['out'])} min | {gap} | {'yes' if p['same'] else 'no'} | {p['seconds']} |")
        L.append("")
        for kind, a in A.items():
            L.append(f"- {kind}: AI answered {a['ai_picks']} of {a['picks']} picks over {a['runs']} run(s)"
                     + (f"; {a['mixed']} plan(s) mixed AI and backup picks and are counted in neither row" if a["mixed"] else "") + ".")
        L += ["", "Last person out comes from the full system, including the traffic test. Best possible comes from trying every",
              "allowed choice with the planner and checks, without the traffic test (and without the AI). The gap looks the same",
              "choices up in that search.", ""]
        for kind, a in A.items():
            if a["best"]:
                L.append(f"Best {kind} plan: {a['best']['best']} min, uses {', '.join(a['best']['best_options'])} "
                         f"({a['best']['safe_combinations']} safe combinations tried).")
    return "\n".join(L) + "\n"


def out_path(mode, only):
    return HERE / (f"results_{mode}_{only}.md" if only else f"results_{mode}.md")


# ---------- the run ----------
def evaluate(mode, only=None, runs=3, sleep=time.sleep, out=sys.stderr):
    """Returns the run as a dict for write(). The backup-rule baseline is measured first, with the AI switched off;
    then, with --ai on, the paced live run. A stop during reading skips the agents part."""
    run = {"mode": mode, "only": only, "reading": None, "agents": None, "calls": 0, "n429": 0, "stopped": False}
    pacer = Pacer(sleep, out) if mode == "on" else None

    def live(fn):
        with ExitStack() as stack:
            if pacer:
                pacer.install(stack)
            else:
                ai_off(stack)
            return fn()

    def off(fn):
        with ExitStack() as stack:
            ai_off(stack)
            return fn()

    if only in (None, "reading"):
        run["reading_base"] = off(reading)
        run["reading"] = live(lambda: reading(pacer)) if pacer else run["reading_base"]
    if only in (None, "agents") and not (pacer and pacer.stopped):
        run["agents_base"] = off(lambda: plans(1 if pacer else runs))   # the backup rules give the same plan each time
        run["agents"] = live(lambda: plans(runs, pacer)) if pacer else run["agents_base"]
        run["best"] = quality(INCIDENTS)
    if pacer:
        run.update(calls=pacer.calls, n429=pacer.n429, stopped=pacer.stopped)
    return run


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--ai", choices=["on", "off"], default="off")
    a.add_argument("--runs", type=int, default=3)
    a.add_argument("--only", choices=["reading", "agents"], help="run one part and write results_<mode>_<part>.md")
    a.add_argument("--skip", choices=["reading", "agents", "plans"], help="older spelling: --skip reading is --only agents")
    args = a.parse_args()
    only = args.only or {"reading": "agents", "agents": "reading", "plans": "reading"}.get(args.skip)
    run = evaluate(args.ai, only, args.runs)
    text = write(run)
    out_path(args.ai, only).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
