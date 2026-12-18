"""What else goes dark when something is switched off. Plain code, no simulator.

data/links.json says "A feeds B" (if A loses power or fails, B fails). For each thing a proposal cuts we walk every
path downstream and warn when a path reaches a hospital, the ambulance route, or a node whose failure hurts people
(an "effect" in data/link_nodes.json, such as homes losing drinking water). data/link_nodes.json also gives every node
its owner department, so a chain can be shown as "Power section 1 -> pump (Water board) -> homes lose water".
"""
from collections import defaultdict

from shared.shapes import CascadeWarning, Proposal
from .common import DATA, load_json, zones

AMBULANCE_ROUTE = "ambulance_route"


def nodes() -> dict:
    """node id -> {"name", "owner", "effect"?}. Zones take their name from zones.json; other nodes from link_nodes.json."""
    data = load_json(DATA / "link_nodes.json")["nodes"]
    z = zones()
    return {n: {**v, "name": z[n]["name"] if n in z else v.get("name", n.replace("_", " "))} for n, v in data.items()}


def _label(n, info) -> str:
    """A node with its owner: "River Road junction (Police/Traffic)", "Pump (made up, Water board)"."""
    i = info.get(n)
    if not i:
        return n.replace("_", " ")
    name, owner = i["name"], i.get("owner")
    if not owner:
        return name
    return f"{name[:-1]}, {owner})" if name.endswith(")") else f"{name} ({owner})"


def describe(chain, info=None) -> str:
    """A warning's chain in words, with owners: the cut first, then each thing that fails, and what it means at the end."""
    info = nodes() if info is None else info
    if not chain:
        return ""
    first = info.get(chain[0], {}).get("name", chain[0].replace("_", " "))
    if len(chain) == 1:
        return first
    last = chain[-1]
    end = info.get(last, {}).get("effect") or _label(last, info)
    return " \u2192 ".join([first] + [_label(n, info) for n in chain[1:-1]] + [end])


def _first_low(text) -> str:
    return text[:1].lower() + text[1:]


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
    info = nodes()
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
                    elif info.get(item, {}).get("effect"):
                        cutter = info.get(cut, {}).get("owner")
                        tell = [o for o in dict.fromkeys(info.get(n, {}).get("owner") for n in path[1:i + 1]) if o and o != cutter]
                        hurts, fix = item, None              # no team in the plan can fix this: the owners are told
                        effect = info[item]["effect"]
                        stops = [info.get(n, {}).get("name", n) for n in path[1:i]]
                        text = (effect[:1].upper() + effect[1:] + (f": this cut stops the {_first_low(' and the '.join(stops))}"
                                                                    if stops else "") + "." + (f" Tell: {', '.join(tell)}." if tell else ""))
                    else:
                        continue
                    if (p.option_id, hurts) not in done:
                        done.add((p.option_id, hurts))
                        out.append(CascadeWarning(option_id=p.option_id, chain=path,
                                                  hurts=hurts, fix_need=fix, text=text))
                    break
    return out
