"""The What if screen: tap something on the map to remove it and see what fails next.

What depends on what comes from data/links.json, the same file the hidden-harm check uses. Drive times and routes were
worked out beforehand with the traffic simulation (module3_plan/whatif_build.py), so every tap answers at once."""
import json
import math
from pathlib import Path

import streamlit as st

DATA = Path(__file__).resolve().parent.parent / "data"
WEST, EAST, SOUTH, NORTH = 80.2300, 80.2640, 13.0042, 13.0252
SCALE = 46000                                   # drawing units per degree
ROADS = ["road_2", "road_10"]                   # the two roads on the ambulance's way that can be removed


def _xy(lon, lat):
    return round((lon - WEST) * math.cos(math.radians(13)) * SCALE, 1), round((NORTH - lat) * SCALE, 1)


def _read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@st.cache_data(show_spinner=False)
def _scene(stamp):
    m, runs, zones = _read("map_roads.json"), _read("whatif.json"), {z["id"]: z for z in _read("zones.json")}
    shape = {x["id"]: x["path"] for x in m["edges"]}
    line = lambda pts: "M" + "L".join(f"{x} {y}" for x, y in (_xy(*p) for p in pts))
    inside = lambda p: WEST - .002 < p[0] < EAST + .002 and SOUTH - .002 < p[1] < NORTH + .002
    thin, wide, closed, near = [], [], {r: [] for r in ROADS}, []
    j = zones["junction_1"]
    for x in m["edges"]:
        if not any(inside(p) for p in x["path"]):
            continue
        (wide if x["lanes"] > 1 else thin).append(line(x["path"]))
        if x.get("road") in closed:
            closed[x["road"]].append(line(x["path"]))
        a, b = x["path"][0], x["path"][-1]
        if min(math.dist(p, (j["lon"], j["lat"])) for p in (a, b)) < .0011 and math.dist(a, b) > .0003:
            into = math.dist(b, (j["lon"], j["lat"])) < math.dist(a, (j["lon"], j["lat"]))
            near.append(line(x["path"] if into else x["path"][::-1]))
    trips = {}
    for r in runs["runs"]:
        if set(r["closed"]) <= set(ROADS):
            pts = [p for i in r["edges"] for p in shape.get(i, [])]
            trips["+".join(sorted(r["closed"])) + ("|dark" if r["dark"] else "")] = {"min": r["minutes"], "d": line(pts) if pts else ""}
    at = {k: _xy(z["lon"], z["lat"]) for k, z in zones.items()}
    names = {r["id"]: r["name"] for r in _read("roads.json")}
    links = {}
    for x in _read("links.json"):
        links.setdefault(x["from"], []).append(x["to"])
    return {"thin": "".join(thin), "wide": "".join(wide), "closed": {r: "".join(d) for r, d in closed.items()}, "near": near[:10],
            "trips": trips, "at": at, "names": {r: names[r] for r in ROADS}, "links": links,
            "size": [_xy(EAST, SOUTH)[0], _xy(EAST, SOUTH)[1]]}


def render():
    files = [DATA / f for f in ("whatif.json", "map_roads.json", "links.json", "zones.json")]
    if not all(f.exists() for f in files):
        st.info("The numbers for this screen are missing. Run: python -m module3_plan.whatif_build")
        return
    scene = _scene(tuple(f.stat().st_mtime for f in files))
    page = (Path(__file__).parent / "whatif.html").read_text(encoding="utf-8")
    with st.container(key="whatif_box"):
        st.components.v1.html(page.replace("__SCENE__", json.dumps(scene).replace("</", "<\\/")), height=620)
