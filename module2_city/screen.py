"""The city map for the control room screen, drawn from the real road network.

Module 3 usage:
    from module2_city import screen
    deck = screen.city_map(result["closed_roads"], result["dark_junctions"], result["plan"])
    if deck: st.pydeck_chart(deck)

Grey: open roads. Red: closed roads. Amber: open roads estimated likely hit too (estimate.py,
kriging from the closed roads; darker = more likely), labelled with the chance. Orange: a dark junction. Coloured dots: incident places.
Coloured lines: the road route each unit drives in the plan, exactly as SUMO drove it in the last
arrival check (data/last_run.json). Heat: where people live (data/population.json).
A step with no SUMO route for this plan (e.g. a replay) gets the shortest open road route on the same
map, marked "(no traffic)". A unit with no road route is listed in problem(), never drawn as a straight line.
Never raises: returns None and sets problem() if something is missing.
"""
from .common import DATA, NET_FILE, load_json, roads, shortest_path

COLORS = {"police": [37, 99, 235], "eb": [234, 179, 8], "fire_rescue": [220, 38, 38],
          "flood": [8, 145, 178], "ambulance": [22, 163, 74]}
_state = {"problem": None}


def problem():
    return _state["problem"]


_net = {}


def _free_route(from_edge, to_edge, closed_roads):
    """Shortest open road route on the SUMO map, without traffic. Used only when the arrival check
    has no route for this step."""
    if "net" not in _net:
        import sumolib
        _net["net"] = sumolib.net.readNet(str(NET_FILE))
    known = roads()
    blocked = frozenset(e for r in closed_roads for e in known.get(r, [])) - {from_edge}
    return shortest_path(_net["net"], from_edge, to_edge, blocked) or []


def unit_routes(plan, closed_roads=()):
    """{option_id: {"edges": [...], "from_zone": zone or None, "source": "sumo" | "no traffic"}}
    for every step that drives somewhere. Matches the last arrival check only if it was for this plan."""
    try:
        run = load_json(DATA / "last_run.json").get("confirm_run", {})
    except Exception:
        run = {}
    same_plan = (sorted(run.get("closed_roads", [])) == sorted(closed_roads or [])
                 and {(t["option_id"], t["unit"], t["zone"], t["start"]) for t in run.get("trips", [])}
                 == {(s.option_id, s.unit, s.zone, s.start) for s in plan.steps})
    sumo = {t["option_id"]: t for t in run.get("trips", [])} if same_plan else {}
    from .common import bases, zones
    B, Z = bases(), zones()
    out, at = {}, {}
    for s in sorted(plan.steps, key=lambda s: s.start):
        b = B.get(s.unit, {})
        if b.get("remote") or s.zone not in Z:
            continue
        prev = at.get(s.unit)
        at[s.unit] = s.zone
        t = sumo.get(s.option_id)
        if t and t.get("edges"):
            out[s.option_id] = {"edges": t["edges"], "from_zone": t.get("from_zone", prev), "source": "sumo"}
            continue
        start = Z[prev]["edge"] if prev else b.get("edge")
        if start:
            out[s.option_id] = {"edges": _free_route(start, Z[s.zone]["edge"], closed_roads or []),
                                "from_zone": prev, "source": "no traffic"}
    return out


def _dept(unit, department=""):
    if unit.startswith("ambulance"):
        return "ambulance"
    return department or ("police" if unit.startswith("police") else "eb" if unit.startswith("eb")
                          else "flood" if unit.startswith("pump") else "fire_rescue")


def city_map(closed_roads=(), dark_junctions=(), plan=None, heat=True):
    _state["problem"] = None
    try:
        import pydeck as pdk
        m = load_json(DATA / "map_roads.json")
    except Exception as e:
        _state["problem"] = f"map not available: {e}"
        return None
    closed = set(closed_roads or [])
    zones = {z["id"]: z for z in m["zones"]}
    bases = {b["unit"]: b for b in m["bases"] if b.get("lat") is not None}
    # One layer per road state with fixed colours: per-row colours on a PathLayer did not draw
    # in Streamlit's map.
    try:
        from .estimate import _krige
        likely = _krige(closed)[0]
    except Exception as e:
        likely, _state["problem"] = {}, f"road estimate skipped: {e}"
    open_roads = [{"path": e["path"], "name": e["name"]} for e in m["edges"]
                  if e.get("road") not in closed and likely.get(e["id"], 0) < 0.3]
    guessed = {"likely": [], "maybe": []}
    for e in m["edges"]:
        p = likely.get(e["id"], 0)
        if e.get("road") not in closed and p >= 0.3:
            guessed["likely" if p >= 0.6 else "maybe"].append(
                {"path": e["path"], "name": f"{e['name']}: estimated {int(p * 100)}% likely hit too (not reported)"})
    shut_roads = [{"path": e["path"], "name": f"{e['name']} (closed)"} for e in m["edges"] if e.get("road") in closed]
    places = [{"lon": z["lon"], "lat": z["lat"], "name": z["name"],
               "color": [249, 115, 22] if z["id"] in set(dark_junctions or []) else [17, 24, 39]}
              for z in m["zones"]]
    shapes = {e["id"]: e["path"] for e in m["edges"]}
    trips, missing = {}, []
    try:
        routes = unit_routes(plan, closed) if plan else {}
    except Exception as e:
        routes, missing = {}, [f"routes not available: {e}"]
    for s in (plan.steps if plan else []):
        r = routes.get(s.option_id)
        if r is None:
            continue
        path = []
        for eid in r["edges"]:
            for pt in shapes.get(eid, []):
                if not path or path[-1] != pt:
                    path.append(pt)
        if len(path) < 2:
            missing.append(f"{s.unit} to {s.zone}: no road route")
            continue
        z = zones.get(s.zone, {}).get("name", s.zone)
        start = zones[r["from_zone"]]["name"] if r["from_zone"] in zones else \
            bases.get(s.unit, {}).get("name", "base")
        tag = "" if r["source"] == "sumo" else " (no traffic)"
        dept = _dept(s.unit, s.department)
        trips.setdefault(dept, []).append({"path": path, "name": f"{s.unit}: {start} → {z} "
                                           f"({s.option_id}, work starts minute {s.start}){tag}"})
    if missing:
        _state["problem"] = "; ".join(missing)
    layers = []
    if heat:
        try:
            from . import heatmap
            h = heatmap.heat_layer(opacity=0.22)
            if h:
                layers.append(h)
        except Exception as e:
            _state["problem"] = f"heatmap skipped: {e}"
    layers += [
        pdk.Layer("PathLayer", open_roads, get_path="path", get_color=[120, 120, 120], get_width=6,
                  width_min_pixels=1, pickable=True),
        pdk.Layer("PathLayer", guessed["maybe"], get_path="path", get_color=[253, 186, 116], get_width=12,
                  width_min_pixels=2, pickable=True),
        pdk.Layer("PathLayer", guessed["likely"], get_path="path", get_color=[234, 88, 12], get_width=16,
                  width_min_pixels=2, pickable=True),
        pdk.Layer("PathLayer", shut_roads, get_path="path", get_color=[220, 38, 38], get_width=25,
                  width_min_pixels=3, pickable=True),
        *[pdk.Layer("PathLayer", rows, get_path="path", get_color=COLORS.get(dept, [100, 100, 100]),
                    get_width=14, width_min_pixels=3, pickable=True, joint_rounded=True, cap_rounded=True)
          for dept, rows in trips.items()],
        pdk.Layer("ScatterplotLayer", places, get_position="[lon, lat]", get_fill_color="color",
                  get_radius=90, radius_min_pixels=5, pickable=True),
    ]
    lat = sum(z["lat"] for z in m["zones"]) / len(m["zones"])
    lon = sum(z["lon"] for z in m["zones"]) / len(m["zones"])
    return pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=13.8),
                    tooltip={"text": "{name}"}, map_style=None)
