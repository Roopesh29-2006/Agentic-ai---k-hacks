"""Build the offline city map once.   python -m module2_city.build_map

1. Download the streets of the area (only if data/map/area.osm.xml is missing).
2. Turn them into a SUMO road network (data/map/area.net.xml).
3. Pin every zone, unit base and named road from layout.json to SUMO edges, and save
   data/zones.json, data/roads.json and module2_city/bases.json.
4. Make fixed background traffic (data/map/background.rou.xml) so roads are not empty.
5. Check that every unit still reaches every zone with road_1 to road_8 closed.
After this, nothing needs the internet.
"""
import json
import subprocess
import sys
import urllib.parse
import urllib.request

import sumo
import sumolib

from .common import (BASES_FILE, DATA, LAYOUT_FILE, MAP, NET_FILE, OSM_FILE, TRAFFIC_FILE,
                     load_json, save_json, shortest_path)

MIRRORS = ["https://overpass-api.de/api/interpreter",
           "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
ROAD_TYPES = ("motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|"
              "motorway_link|trunk_link|primary_link|secondary_link|tertiary_link")
BIN = sumo.SUMO_HOME + "/bin/"
FLOODED = [f"road_{i}" for i in range(1, 9)]


def download(bbox):
    q = (f'[out:xml][timeout:120];(way["highway"~"^({ROAD_TYPES})$"]'
         f'({bbox["south"]},{bbox["west"]},{bbox["north"]},{bbox["east"]}););(._;>;);out body;')
    body = urllib.parse.urlencode({"data": q}).encode()
    for url in MIRRORS:
        try:
            req = urllib.request.Request(url, data=body, headers={"User-Agent": "osm-map-fetch/1.0"})
            text = urllib.request.urlopen(req, timeout=180).read()
            if b"</osm>" in text:
                OSM_FILE.write_bytes(text)
                print("downloaded map from", url)
                return
        except Exception as e:
            print("mirror failed:", url, e)
    sys.exit("Could not download the map from any mirror. Try again in a minute.")


def convert():
    # Relative names on purpose: the repo folder has "---" in its name, which is not allowed
    # inside the XML comment SUMO writes at the top of each file.
    subprocess.run([BIN + "netconvert", "--osm-files", OSM_FILE.name, "-o", NET_FILE.name,
                    "--geometry.remove", "--ramps.guess", "--junctions.join",
                    "--tls.guess-signals", "--tls.discard-simple", "--tls.join",
                    "--keep-edges.components", "1", "--remove-edges.isolated",
                    "--output.street-names", "--osm.lane-access", "false", "--no-warnings"], check=True, cwd=MAP)


def pin(net, spot, what):
    """Nearest edge on the named street to the given point."""
    x, y = net.convertLonLat2XY(spot["lon"], spot["lat"])
    near = [(d, e) for e, d in net.getNeighboringEdges(x, y, 300)
            if e.getName() == spot["street"] and e.allows("passenger") and e.getLength() > 15]
    if not near:
        sys.exit(f"{what}: no edge of '{spot['street']}' within 300 m of {spot['lat']},{spot['lon']}")
    return min(near, key=lambda t: t[0])[1].getID()


def write_map_roads(net=None):
    """data/map_roads.json: every road piece as a lon/lat line, so the screen can draw the map and
    the routes in data/last_run.json (which list these edge ids). Also where zones and bases are."""
    net = net or sumolib.net.readNet(str(NET_FILE))
    road_of = {e: r["id"] for r in load_json(DATA / "roads.json") for e in r["edges"]}
    edges = []
    for e in net.getEdges():
        path = [[round(c, 6) for c in net.convertXY2LonLat(x, y)] for x, y in e.getShape()]
        edges.append({"id": e.getID(), "name": e.getName(), "road": road_of.get(e.getID()),
                      "lanes": e.getLaneNumber(), "path": path})
    zones = [{"id": z["id"], "name": z["name"], "lon": z["lon"], "lat": z["lat"]}
             for z in load_json(DATA / "zones.json")]
    bases = [{"unit": u, "name": b["name"], "lon": b["lon"], "lat": b["lat"]}
             for u, b in load_json(BASES_FILE).items() if not b.get("remote")]
    out = {"about": "Road shapes from OpenStreetMap via SUMO. 'road' is the id in data/roads.json, if any.",
           "edges": edges, "zones": zones, "bases": bases}
    (DATA / "map_roads.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print("map_roads.json:", len(edges), "road pieces")


def traffic():
    subprocess.run([sys.executable, sumo.SUMO_HOME + "/tools/randomTrips.py", "-n", NET_FILE.name,
                    "-o", "background.trips.xml", "-r", TRAFFIC_FILE.name,
                    "-b", "0", "-e", "4200", "-p", "1.2", "--fringe-factor", "5", "--min-distance", "600",
                    "--seed", "42", "--validate", "--prefix", "bg"], check=True, capture_output=True, cwd=MAP)
    (MAP / "background.trips.xml").unlink(missing_ok=True)
    count = TRAFFIC_FILE.read_text(encoding="utf-8").count("<vehicle ")
    if count < 1000:
        sys.exit(f"background traffic looks wrong: only {count} cars")
    print("background traffic:", count, "cars")


def main():
    layout = load_json(LAYOUT_FILE)
    MAP.mkdir(parents=True, exist_ok=True)
    if not OSM_FILE.exists():
        download(layout["bbox"])
    convert()
    net = sumolib.net.readNet(str(NET_FILE))

    zones = load_json(DATA / "zones.json")
    for z in zones:
        spot = layout["zones"][z["id"]]
        z.update(street=spot["street"], lat=spot["lat"], lon=spot["lon"], edge=pin(net, spot, z["id"]))
        if "node" in spot:
            z["node"] = spot["node"]
    save_json(DATA / "zones.json", zones)

    bases = {}
    for unit, spot in layout["bases"].items():
        b = {"name": spot["name"]}
        if spot.get("remote"):
            b["remote"] = True
        else:
            b.update(street=spot["street"], lat=spot["lat"], lon=spot["lon"], edge=pin(net, spot, unit))
        bases[unit] = b
    save_json(BASES_FILE, bases)

    roads = []
    for rid, street in layout["roads"].items():
        edges = sorted(e.getID() for e in net.getEdges() if e.getName() == street)
        if not edges:
            sys.exit(f"{rid}: no edges named '{street}'")
        roads.append({"id": rid, "name": street, "edges": edges})
    save_json(DATA / "roads.json", roads)

    traffic()
    write_map_roads(net)

    blocked = {e for r in roads if r["id"] in FLOODED for e in r["edges"]}
    bad = []
    for unit, b in bases.items():
        if b.get("remote"):
            continue
        for z in zones:
            if not shortest_path(net, b["edge"], z["edge"], frozenset(blocked)):
                bad.append(f"{unit} -> {z['id']}")
    print("map ready:", len(net.getEdges()), "edges,", len(net.getTrafficLights()), "signals")
    if bad:
        sys.exit("NOT reachable with road_1..road_8 closed: " + ", ".join(bad))
    print("every unit reaches every zone with road_1..road_8 closed")


if __name__ == "__main__":
    main()
