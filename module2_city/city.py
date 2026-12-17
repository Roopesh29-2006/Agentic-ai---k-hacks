"""travel_times and confirm_run: the parts that ask SUMO."""
import json
import subprocess
import sys
from collections import defaultdict
from datetime import datetime

from shared.shapes import Arrival, Plan, TravelTime
from .common import DATA, ROOT, bases, load_json, roads, route_roads, save_json, zones
from .cascades import _graph, _paths

SUMO_TIMEOUT_SECONDS = 300    # one simulation normally takes 5 to 15 s
NOTES: list[str] = []          # what went wrong in the last SUMO call, shown, never hidden
_cache: dict = {}


def _sumo(job):
    """Run one simulation in a fresh process (SUMO cannot start twice in one program)."""
    proc = subprocess.Popen([sys.executable, "-m", "module2_city.sumo_worker"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT)
    try:
        out, err = proc.communicate(json.dumps(job), timeout=SUMO_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        # Kill the whole tree: on Windows a venv python starts a second python, which starts SUMO.
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.kill()
        proc.communicate()
        raise RuntimeError(f"SUMO run took longer than {SUMO_TIMEOUT_SECONDS} s and was stopped")
    p = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
    if p.returncode != 0:
        raise RuntimeError("SUMO run failed:\n" + p.stderr[-3000:])
    # Take only the last line: traci may print things like "Retrying in 1 seconds" before our answer.
    lines = p.stdout.strip().splitlines()
    if not lines:
        raise RuntimeError("SUMO run gave no answer:\n" + p.stderr[-3000:])
    answer = json.loads(lines[-1])
    NOTES.extend(answer["notes"])
    for n in answer["notes"]:
        print("module2 note:", n, file=sys.stderr)
    return answer["trips"]


def save_last_run(kind, run):
    """Keep the latest SUMO run of each kind in data/last_run.json, so the screen can draw it.
    Routes are SUMO edge ids; their shapes are in data/map_roads.json."""
    path = DATA / "last_run.json"
    try:
        old = load_json(path)
    except Exception:
        old = {}
    old[kind] = {"time": datetime.now().isoformat(timespec="seconds"), **run, "notes": list(NOTES)}
    save_json(path, old)


def closed_edges(closed_roads):
    """Edges of the closed roads. An id we don't know is skipped and reported in NOTES, not fatal."""
    known = roads()
    for r in closed_roads:
        if r not in known:
            NOTES.append(f"unknown road id '{r}' ignored (known ids are in data/roads.json)")
    return sorted({e for r in closed_roads if r in known for e in known[r]})


def junction_node(junction):
    """SUMO signal id of a junction zone, or None (reported in NOTES) if it has no signals."""
    z = zones().get(junction)
    if not z or "node" not in z:
        NOTES.append(f"'{junction}' is not a junction with signals in data/zones.json, so it is not darkened")
        return None
    return z["node"]


def unit_ids():
    return [u["id"] for u in load_json(DATA / "units.json")]


def travel_times(closed_roads: list[str], dark_junctions: list[str]) -> list[TravelTime]:
    key = (tuple(sorted(closed_roads)), tuple(sorted(dark_junctions)))
    if key in _cache:
        return [t.model_copy() for t in _cache[key]]
    NOTES.clear()
    closed = closed_edges(closed_roads)
    dark = [{"node": n, "start": 0, "end": None} for n in map(junction_node, dark_junctions) if n]
    Z, B = zones(), bases()
    trips, out = [], []
    for u in unit_ids():
        b = B.get(u)
        for z in Z:
            if b and not b.get("remote"):
                # Spread departures 15 s apart so the test cars do not queue behind each other.
                trips.append({"id": f"{u}>{z}", "from": b["edge"], "to": Z[z]["edge"], "depart": 15 * len(trips)})
    res = _sumo({"closed_edges": closed, "dark": dark, "trips": trips}) if trips else {}
    for u in unit_ids():
        b = B.get(u)
        for z in Z:
            if b is None:
                NOTES.append(f"{u} has no waiting point in module2_city/bases.json, so it cannot get anywhere")
                out.append(TravelTime(unit=u, zone=z, minutes=None))
            elif b.get("remote"):
                out.append(TravelTime(unit=u, zone=z, minutes=0, route=[]))
            else:
                r = res[f"{u}>{z}"]
                out.append(TravelTime(unit=u, zone=z, minutes=r["minutes"], route=route_roads(r["edges"])))
    save_last_run("travel_times", {
        "closed_roads": list(closed_roads), "dark_junctions": list(dark_junctions),
        "trips": [{"unit": t.unit, "zone": t.zone, "minutes": t.minutes, "roads": t.route,
                   "edges": res.get(f"{t.unit}>{t.zone}", {}).get("edges", [])} for t in out]})
    _cache[key] = out
    return [t.model_copy() for t in out]


def dark_windows(plan: Plan):
    """When each junction is dark during a plan. It goes dark at the end of the first cut that
    darkens it. Police hold it from the end of a step that gives 'manned:<junction>' until that
    police unit starts its next job somewhere else. Returns {junction: [(start, end or None), ...]}."""
    g = _graph()
    cut_at, manned = {}, defaultdict(list)
    steps = sorted(plan.steps, key=lambda s: s.start)
    for s in steps:
        for c in s.cuts:
            for path in _paths(g, c):
                for item in path:
                    if item.startswith("junction"):
                        cut_at[item] = min(cut_at.get(item, 10**9), s.end)
        for gv in s.gives:
            if gv.startswith("manned:"):
                nxt = next((x.start for x in steps if x.unit == s.unit and x is not s and x.start >= s.end), None)
                manned[gv.split(":", 1)[1]].append((s.end, nxt))
    out = {}
    for j, start in cut_at.items():
        dark, t = [], start                       # walk forward in time, skipping manned stretches
        for a, b in sorted(manned[j]):
            if b is not None and b <= t:
                continue
            if a > t:
                dark.append((t, a))
            if b is None:
                t = None
                break
            t = max(t, b)
        if t is not None:
            dark.append((t, None))
        if dark:
            out[j] = dark
    return out


def confirm_run(plan: Plan, closed_roads: list[str]) -> list[Arrival]:
    """Play the plan once in SUMO. Each unit leaves its base at minute 0 for its first step, and
    leaves the previous zone when that step ends for the next one. 'planned' is the base-to-zone
    time the planner was given (no dark junctions); 'simulated' is what SUMO saw, darkness included."""
    planned = {(t.unit, t.zone): t.minutes for t in travel_times(closed_roads, [])}
    Z, B = zones(), bases()
    windows = dark_windows(plan)
    NOTES.clear()
    dark = [{"node": n, "start": s * 60, "end": None if e is None else e * 60}
            for j, spans in windows.items() for (s, e) in spans if (n := junction_node(j))]
    trips, where, free_at, meta = [], {}, defaultdict(int), []
    for i, s in enumerate(sorted(plan.steps, key=lambda s: s.start)):
        b = B.get(s.unit, {})
        meta.append((f"{i}:{s.option_id}", s))
        if b.get("remote") or s.zone not in Z:
            continue
        start_edge = where.get(s.unit, b.get("edge"))
        if start_edge is None:
            continue
        trips.append({"id": f"{i}:{s.option_id}", "from": start_edge, "to": Z[s.zone]["edge"],
                      "depart": free_at[s.unit] * 60})
        where[s.unit], free_at[s.unit] = Z[s.zone]["edge"], s.end
    res = _sumo({"closed_edges": closed_edges(closed_roads), "dark": dark, "trips": trips})
    out = []
    for tid, s in meta:
        if B.get(s.unit, {}).get("remote"):
            out.append(Arrival(option_id=s.option_id, unit=s.unit, planned=0, simulated=0))
            continue
        p = planned.get((s.unit, s.zone))
        r = res.get(tid)
        out.append(Arrival(option_id=s.option_id, unit=s.unit, planned=p if p is not None else -1,
                           simulated=r["minutes"] if r else None))
        if p is None:
            NOTES.append(f"{s.option_id}: no planned travel time for {s.unit} to {s.zone} (shown as -1)")
    save_last_run("confirm_run", {
        "closed_roads": list(closed_roads),
        "dark_windows": {j: [{"start": a, "end": b} for a, b in spans] for j, spans in windows.items()},
        "trips": [{"option_id": s.option_id, "unit": s.unit, "zone": s.zone, "start": s.start,
                   "planned": a.planned, "simulated": a.simulated,
                   "depart_min": round(res[tid]["depart"] / 60, 1) if tid in res and res[tid]["depart"] is not None else None,
                   "edges": res.get(tid, {}).get("edges", [])}
                  for (tid, s), a in zip(meta, out)]})
    return out
