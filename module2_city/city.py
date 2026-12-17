"""travel_times and confirm_run: the parts that ask SUMO."""
import json
import subprocess
import sys
from collections import defaultdict
from datetime import datetime

from shared.shapes import Arrival, Plan, TravelTime
from .common import DATA, ROOT, bases, load_json, roads, route_roads, save_json, zones
from .cascades import _graph, _paths

NOTES: list[str] = []          # what went wrong in the last SUMO call, shown, never hidden
_cache: dict = {}


def _sumo(job):
    """Run one simulation in a fresh process (SUMO cannot start twice in one program)."""
    p = subprocess.run([sys.executable, "-m", "module2_city.sumo_worker"], input=json.dumps(job),
                       capture_output=True, text=True, cwd=ROOT, timeout=900)
    if p.returncode != 0:
        raise RuntimeError("SUMO run failed:\n" + p.stderr[-3000:])
    # Take only the last line: traci may print things like "Retrying in 1 seconds" before our answer.
    lines = p.stdout.strip().splitlines()
    if not lines:
        raise RuntimeError("SUMO run gave no answer:\n" + p.stderr[-3000:])
    answer = json.loads(lines[-1])
    NOTES[:] = answer["notes"]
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
    known = roads()
    unknown = [r for r in closed_roads if r not in known]
    if unknown:
        raise ValueError(f"Unknown road id(s) {unknown}. Known ids are in data/roads.json.")
    return sorted({e for r in closed_roads for e in known[r]})


def junction_node(junction):
    z = zones().get(junction)
    if not z or "node" not in z:
        raise ValueError(f"'{junction}' is not a junction with signals in data/zones.json.")
    return z["node"]


def unit_ids():
    return [u["id"] for u in load_json(DATA / "units.json")]


def travel_times(closed_roads: list[str], dark_junctions: list[str]) -> list[TravelTime]:
    key = (tuple(sorted(closed_roads)), tuple(sorted(dark_junctions)))
    if key in _cache:
        return [t.model_copy() for t in _cache[key]]
    closed = closed_edges(closed_roads)
    dark = [{"node": junction_node(j), "start": 0, "end": None} for j in dark_junctions]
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
    """When each junction is dark during a plan: from the end of the cut that darkens it, until
    the end of a step that gives 'manned:<junction>' (police there). Returns {junction: [(start, end)]}."""
    g = _graph()
    cut_at, manned_at = {}, {}
    for s in plan.steps:
        for c in s.cuts:
            for path in _paths(g, c):
                for item in path:
                    if item.startswith("junction"):
                        cut_at[item] = min(cut_at.get(item, 10**9), s.end)
        for gv in s.gives:
            if gv.startswith("manned:"):
                j = gv.split(":", 1)[1]
                manned_at[j] = min(manned_at.get(j, 10**9), s.end)
    out = {}
    for j, start in cut_at.items():
        end = manned_at.get(j)
        if end is None:
            out[j] = (start, None)
        elif end > start:
            out[j] = (start, end)
    return out


def confirm_run(plan: Plan, closed_roads: list[str]) -> list[Arrival]:
    """Play the plan once in SUMO. Each unit leaves its base at minute 0 for its first step, and
    leaves the previous zone when that step ends for the next one. 'planned' is the base-to-zone
    time the planner was given (no dark junctions); 'simulated' is what SUMO saw, darkness included."""
    planned = {(t.unit, t.zone): t.minutes for t in travel_times(closed_roads, [])}
    Z, B = zones(), bases()
    windows = dark_windows(plan)
    dark = [{"node": junction_node(j), "start": s * 60, "end": None if e is None else e * 60}
            for j, (s, e) in windows.items()]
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
        "dark_windows": {j: {"start": a, "end": b} for j, (a, b) in windows.items()},
        "trips": [{"option_id": s.option_id, "unit": s.unit, "zone": s.zone, "start": s.start,
                   "planned": a.planned, "simulated": a.simulated,
                   "depart_min": round(res[tid]["depart"] / 60, 1) if tid in res and res[tid]["depart"] is not None else None,
                   "edges": res.get(tid, {}).get("edges", [])}
                  for (tid, s), a in zip(meta, out)]})
    return out
