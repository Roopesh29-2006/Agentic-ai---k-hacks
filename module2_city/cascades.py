"""What else goes dark when something is switched off. Plain code, no simulator.

data/links.json says "A feeds B". For each thing a proposal cuts we walk every path downstream and
warn when a path reaches a hospital or the ambulance route.
"""
from collections import defaultdict

from shared.shapes import CascadeWarning, Proposal
from .common import DATA, load_json, zones

AMBULANCE_ROUTE = "ambulance_route"


def _graph():
    g = defaultdict(list)
    for link in load_json(DATA / "links.json"):
        g[link["from"]].append(link["to"])
    return g


def _paths(g, start, seen=()):
    """Every path from start to an end point. Loops are cut off, never followed forever."""
    nxt = [n for n in g.get(start, []) if n not in seen and n != start]
    if not nxt:
        return [[start]]
    return [[start] + p for n in nxt for p in _paths(g, n, seen + (start,))]


def _is_hospital(item, names):
    return item.startswith("hospital") or "hospital" in names.get(item, "").lower()


def _name(item, names):
    return names.get(item, item.replace("_", " "))


def find_cascades(proposals: list[Proposal]) -> list[CascadeWarning]:
    g = _graph()
    names = {z: v["name"] for z, v in zones().items()}
    out, done = [], set()
    for p in proposals:
        for cut in p.cuts:
            if cut not in g:
                out.append(CascadeWarning(
                    option_id=p.option_id, chain=[cut], hurts=cut, no_data=True,
                    text=f"We have no data on what {_name(cut, names)} feeds. Check before cutting it."))
                continue
            for path in _paths(g, cut):
                for i, item in enumerate(path):
                    if _is_hospital(item, names):
                        hurts, fix = item, f"backup_confirmed:{item}"
                        text = (f"This cut also powers down {_name(item, names)}"
                                f"{' and its ' + path[i + 1] if i + 1 < len(path) else ''}. Is its backup confirmed?")
                    elif item == AMBULANCE_ROUTE:
                        junction = next((x for x in reversed(path[:i]) if x.startswith("junction")), None)
                        hurts, fix = item, (f"manned:{junction}" if junction else None)
                        where = f" at {_name(junction, names)}" if junction else ""
                        text = f"This cut darkens the signals{where} on the ambulance route."
                    else:
                        continue
                    if (p.option_id, hurts) not in done:
                        done.add((p.option_id, hurts))
                        out.append(CascadeWarning(option_id=p.option_id, chain=path,
                                                  hurts=hurts, fix_need=fix, text=text))
                    break
    return out
