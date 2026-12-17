"""The city map for the control room screen, drawn from the real road network.

Module 3 usage:
    from module2_city import screen
    deck = screen.city_map(result["closed_roads"], result["dark_junctions"], result["plan"])
    if deck: st.pydeck_chart(deck)

Grey: open roads. Red: closed roads. Orange: a dark junction. Coloured dots: incident places.
Lines: where each unit in the plan drives from. Heat: where people live (data/population.json).
Never raises: returns None and sets problem() if something is missing.
"""
from .common import DATA, load_json

COLORS = {"police": [37, 99, 235], "eb": [234, 179, 8], "fire_rescue": [220, 38, 38],
          "flood": [8, 145, 178], "ambulance": [22, 163, 74]}
_state = {"problem": None}


def problem():
    return _state["problem"]


def _dept(unit, department=""):
    if unit.startswith("ambulance"):
        return "ambulance"
    return department or ("police" if unit.startswith("police") else "eb" if unit.startswith("eb")
                          else "flood" if unit.startswith("pump") else "fire_rescue")


def city_map(closed_roads=(), dark_junctions=(), plan=None, heat=True):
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
    open_roads = [{"path": e["path"], "name": e["name"]} for e in m["edges"] if e.get("road") not in closed]
    shut_roads = [{"path": e["path"], "name": f"{e['name']} (closed)"} for e in m["edges"] if e.get("road") in closed]
    places = [{"lon": z["lon"], "lat": z["lat"], "name": z["name"],
               "color": [249, 115, 22] if z["id"] in set(dark_junctions or []) else [17, 24, 39]}
              for z in m["zones"]]
    trips = []
    for s in (plan.steps if plan else []):
        b, z = bases.get(s.unit), zones.get(s.zone)
        if b and z:
            trips.append({"from": [b["lon"], b["lat"]], "to": [z["lon"], z["lat"]],
                          "name": f"{s.unit} → {z['name']} ({s.option_id}, minute {s.start})",
                          "color": COLORS.get(_dept(s.unit, s.department), [100, 100, 100])})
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
        pdk.Layer("PathLayer", shut_roads, get_path="path", get_color=[220, 38, 38], get_width=25,
                  width_min_pixels=3, pickable=True),
        pdk.Layer("LineLayer", trips, get_source_position="from", get_target_position="to",
                  get_color="color", get_width=4, pickable=True),
        pdk.Layer("ScatterplotLayer", places, get_position="[lon, lat]", get_fill_color="color",
                  get_radius=90, radius_min_pixels=5, pickable=True),
    ]
    lat = sum(z["lat"] for z in m["zones"]) / len(m["zones"])
    lon = sum(z["lon"] for z in m["zones"]) / len(m["zones"])
    return pdk.Deck(layers=layers, initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=13.8),
                    tooltip={"text": "{name}"}, map_style=None)
