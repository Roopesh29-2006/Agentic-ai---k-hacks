"""Works out the numbers for the What if screen, once, with the real traffic simulation (several minutes).

Run:  python -m module3_plan.whatif_build      ->  data/whatif.json
Journey: the ambulance drives from the hospital to the patients at House A, with each mix of closed roads and dark signals."""
import json
from itertools import combinations
from pathlib import Path

from module2_city.api import travel_times
from module2_city.common import DATA, edge_to_road

OUT = Path(DATA) / "whatif.json"
UNIT, FROM, TO, MOST_ROADS = "ambulance_1", "hospital_1", "house_a", 3


def journey(closed, dark):
    travel_times(list(closed), ["junction_1"] if dark else [])
    run = json.loads((Path(DATA) / "last_run.json").read_text(encoding="utf-8"))["travel_times"]
    m = next((x for x in run["trips"] if x["unit"] == UNIT and x["zone"] == TO), None)
    note = next((n for n in run["notes"] if UNIT in n and TO in n), "")
    return {"closed": sorted(closed), "dark": dark, "minutes": m and m["minutes"], "edges": (m or {}).get("edges") or [], "note": note}


def main():
    of = edge_to_road()
    rows = [journey([], False)]
    print(rows[0]["minutes"], "min normally", flush=True)
    count = {}
    for e in rows[0]["edges"]:
        if of.get(e):
            count[of[e]] = count.get(of[e], 0) + 1
    roads = sorted(count, key=lambda r: -count[r])[:MOST_ROADS]
    for n in range(len(roads) + 1):
        for closed in combinations(roads, n):
            for dark in (False, True):
                if closed or dark:
                    rows.append(journey(closed, dark))
                    print(closed, "dark" if dark else "", rows[-1]["minutes"], rows[-1]["note"][:90], flush=True)
    OUT.write_text(json.dumps({"about": "Made by module3_plan/whatif_build.py with SUMO. Streets are real; traffic, work and signal "
                               "behaviour are the team's model.", "from": FROM, "to": TO, "roads": roads, "runs": rows}), encoding="utf-8")


if __name__ == "__main__":
    main()
