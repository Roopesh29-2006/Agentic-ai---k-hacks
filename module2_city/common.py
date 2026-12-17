"""Small helpers shared by the Module 2 files: paths, data loading and the one named assumption."""
import heapq
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MAP = DATA / "map"
HERE = Path(__file__).resolve().parent

NET_FILE = MAP / "area.net.xml"
OSM_FILE = MAP / "area.osm.xml"
TRAFFIC_FILE = MAP / "background.rou.xml"
LAYOUT_FILE = HERE / "layout.json"
BASES_FILE = HERE / "bases.json"

# OUR ASSUMPTION (tested by the team): turning signals off in SUMO does not cause a jam on its own,
# cars often get faster. So when a junction goes dark we cap every road that enters it at this speed.
# It is lifted again while police direct the traffic there (a step that gives "manned:<junction>").
DARK_JUNCTION_SPEED = 1.5          # metres per second, about walking pace

# OUR ASSUMPTION for the baseline (departments acting alone): nobody tells the police about a power
# cut in advance. They only head to a junction after its signals have gone dark and someone has
# reported it, which takes this many minutes. Our coordinated plan does not use it, because there
# the police are sent before the cut.
POLICE_HEAR_OF_DARK_MINUTES = 5

# Story timing used by the simulator.
WARMUP_SECONDS = 300               # background traffic runs this long before any unit leaves
GIVE_UP_SECONDS = 3600             # a unit still driving after this never arrived


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def roads():
    """road id -> list of SUMO edge ids."""
    return {r["id"]: r["edges"] for r in load_json(DATA / "roads.json")}


def zones():
    return {z["id"]: z for z in load_json(DATA / "zones.json")}


def bases():
    return load_json(BASES_FILE)


def edge_to_road():
    out = {}
    for rid, edges in roads().items():
        for e in edges:
            out[e] = rid
    return out


def route_roads(edges):
    """Turn a SUMO edge route into the road ids it uses, in order, without repeats."""
    lookup, out = edge_to_road(), []
    for e in edges:
        r = lookup.get(e)
        if r and (not out or out[-1] != r):
            out.append(r)
    return out


def shortest_path(net, start, goal, blocked=frozenset()):
    """Plain Dijkstra on free-flow travel time. Used only to check the map, not for results."""
    if start in blocked or goal in blocked:
        return None
    dist, todo = {start: 0.0}, [(0.0, start)]
    prev = {}
    while todo:
        d, eid = heapq.heappop(todo)
        if eid == goal:
            path = [eid]
            while path[-1] in prev:
                path.append(prev[path[-1]])
            return path[::-1]
        if d > dist.get(eid, 1e18):
            continue
        edge = net.getEdge(eid)
        for nxt in edge.getOutgoing():
            nid = nxt.getID()
            if nid in blocked or not nxt.allows("passenger"):
                continue
            nd = d + nxt.getLength() / max(nxt.getSpeed(), 0.1)
            if nd < dist.get(nid, 1e18):
                dist[nid], prev[nid] = nd, eid
                heapq.heappush(todo, (nd, nid))
    return None
