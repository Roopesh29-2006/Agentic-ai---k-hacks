"""Runs SUMO once, in its own process. JSON in on stdin, JSON out on stdout.

Why a separate process: starting SUMO twice in one Python program fails, so every call from
api.py starts a fresh `python -m module2_city.sumo_worker`.

Job (all times are seconds after the report; SUMO first warms up background traffic):
{
  "closed_edges": ["edge", ...],                     # shut for everyone
  "dark": [{"node": "tls id", "start": 0, "end": null}],  # signals off, approach speed capped
  "slow": [{"edges": ["edge"], "factor": 0.7}],      # roads estimated likely hit (estimate.py)
  "trips": [{"id": "x", "from": "edge", "to": "edge", "depart": 0}]
}
Answer:
{"trips": {"x": {"depart": s, "arrive": s or null, "minutes": m or null, "edges": [...]}},
 "notes": ["..."]}
"""
import json
import re
import sys
import tempfile
from pathlib import Path

import sumo
import traci

from .common import DARK_JUNCTION_SPEED, GIVE_UP_SECONDS, NET_FILE, TRAFFIC_FILE, WARMUP_SECONDS

VEH_RE = re.compile(r'<vehicle id="([^"]*)" depart="([^"]*)"[^>]*>\s*<route edges="([^"]*)"\s*/>\s*</vehicle>')


def _background(closed):
    """Background cars. A car whose usual route uses a closed road does not vanish: it becomes a
    trip from the same start to the same goal, and SUMO finds it a way round the closure when it
    leaves. So the detour traffic loads the roads next to the closure, as it would in the city.
    Only a car that starts or ends on a closed road piece stays home (it cannot leave or arrive)."""
    text = TRAFFIC_FILE.read_text(encoding="utf-8")
    keep, moved, home = [], 0, 0
    for m in VEH_RE.finditer(text):
        vid, depart, route = m.group(1), m.group(2), m.group(3).split()
        if not closed & set(route):
            keep.append(m.group(0))
        elif route[0] in closed or route[-1] in closed:
            home += 1
        else:
            keep.append(f'<trip id="{vid}" depart="{depart}" from="{route[0]}" to="{route[-1]}"/>')
            moved += 1
    tmp = Path(tempfile.mkdtemp()) / "bg.rou.xml"
    tmp.write_text("<routes>\n" + "\n".join(keep) + "\n</routes>\n", encoding="utf-8")
    return tmp, moved, home


def _incoming_lanes(node):
    lanes = set()
    for link_group in traci.trafficlight.getControlledLinks(node):
        for link in link_group:
            if link and not link[0].startswith(":"):
                lanes.add(link[0])
    return sorted(lanes)


def run(job):
    closed = set(job.get("closed_edges", []))
    notes = []
    # A unit parked on a closed road can still drive off it, so its own start piece stays open.
    starts = {t["from"] for t in job["trips"]} & closed
    for e in sorted(starts):
        notes.append(f"a unit starts on closed road piece {e}; it is allowed to drive off it")
    closed -= starts
    bg, detoured, stayed = _background(closed)
    if detoured or stayed:
        notes.append(f"background traffic: {detoured} cars that used a closed road drive round it, "
                     f"{stayed} start or end on it and stay home")
    traci.start([sumo.SUMO_HOME + "/bin/sumo", "-n", str(NET_FILE), "-r", str(bg),
                 "--seed", "42", "--no-step-log", "true", "--no-warnings", "true",
                 "--ignore-route-errors", "true", "--time-to-teleport", "300"],
                stdout=open(Path(tempfile.gettempdir()) / "m2_sumo.log", "w"))
    try:
        for e in closed:
            for i in range(traci.edge.getLaneNumber(e)):
                traci.lane.setDisallowed(f"{e}_{i}", ["all"])
        for s in job.get("slow", []):              # probably hit too, nobody reported it: slower
            for e in s["edges"]:
                if e in closed:
                    continue
                for i in range(traci.edge.getLaneNumber(e)):
                    lane = f"{e}_{i}"
                    traci.lane.setMaxSpeed(lane, traci.lane.getMaxSpeed(lane) * s["factor"])

        # Dark junctions: remember normal speeds and signal programs so they can be restored.
        dark = []
        for d in job.get("dark", []):
            lanes = _incoming_lanes(d["node"])
            dark.append({**d, "lanes": {l: traci.lane.getMaxSpeed(l) for l in lanes},
                         "program": traci.trafficlight.getProgram(d["node"]), "on": False})

        traci.vehicletype.copy("DEFAULT_VEHTYPE", "unit")
        traci.vehicletype.setVehicleClass("unit", "emergency")
        traci.vehicletype.setSpeedFactor("unit", 1.0)
        traci.vehicletype.setColor("unit", (255, 0, 0, 255))

        traci.simulationStep(WARMUP_SECONDS)          # let background traffic fill the roads
        t0 = traci.simulation.getTime()

        out, pending = {}, {}
        for trip in job["trips"]:
            res = {"depart": None, "arrive": None, "minutes": None, "edges": []}
            out[trip["id"]] = res
            if trip["from"] == trip["to"]:
                res.update(depart=trip["depart"], arrive=trip["depart"], minutes=0.0, edges=[trip["from"]])
                continue
            try:
                route = traci.simulation.findRoute(trip["from"], trip["to"], vType="unit")
            except traci.TraCIException as e:
                notes.append(f"{trip['id']}: SUMO could not route it ({e})")
                continue
            if not route.edges:
                notes.append(f"{trip['id']}: no road from its start to its goal with these closures")
                continue
            res["edges"] = list(route.edges)
            vid = "unit:" + trip["id"]
            traci.route.add("r:" + trip["id"], route.edges)
            traci.vehicle.add(vid, "r:" + trip["id"], typeID="unit", depart=str(t0 + trip["depart"]),
                              departLane="best")
            pending[vid] = trip["id"]

        last = t0 + max([t["depart"] for t in job["trips"]] + [0]) + GIVE_UP_SECONDS
        while pending and traci.simulation.getTime() < last:
            now = traci.simulation.getTime() - t0
            for d in dark:
                want = d["start"] <= now and (d["end"] is None or now < d["end"])
                if want != d["on"]:
                    d["on"] = want
                    for lane, speed in d["lanes"].items():
                        traci.lane.setMaxSpeed(lane, DARK_JUNCTION_SPEED if want else speed)
                    traci.trafficlight.setProgram(d["node"], "off" if want else d["program"])
            traci.simulationStep()
            now = traci.simulation.getTime() - t0
            for vid in traci.simulation.getDepartedIDList():
                if vid in pending:
                    out[pending[vid]]["depart"] = now - 1
            for vid in traci.simulation.getArrivedIDList():
                if vid in pending:
                    res = out[pending.pop(vid)]
                    res["arrive"] = now
                    res["minutes"] = round((now - res["depart"]) / 60, 1)
        for tid in pending.values():
            notes.append(f"{tid}: still on the road after {GIVE_UP_SECONDS // 60} minutes, counted as never arrived")
        return {"trips": out, "notes": notes}
    finally:
        traci.close()


if __name__ == "__main__":
    job = json.loads(sys.stdin.read())
    print(json.dumps(run(job)))
