"""What the operator must see: facts, the agents' choices try by try, the judges, the map, and the comparison.
Only draws what run_pipeline returned. It decides nothing."""
import html
import json
import re
from pathlib import Path

import pydeck as pdk
import streamlit as st

from module2_city.cascades import describe   # a warning's chain with owners

DATA = Path(__file__).resolve().parent.parent / "data"
e = html.escape
PX = pdk.types.String("pixels")          # a plain string would be read as a formula and draw metres
DEPTS = {"police": "Police", "eb": "Electricity (EB)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
COLOR = {"police": "#2563eb", "eb": "#f59e0b", "fire_rescue": "#dc2626", "flood": "#0d9488"}
JUDGES = {"safety": "Safety", "feasibility": "Can it be done", "fairness": "Fairness",
          "data_trust": "Trust in facts", "side_effects": "Side effects"}
FACTS = {"incident_type": "Incident", "place": "Place", "people_inside": "People inside", "injured": "Injured",
         "power_line": "Power line", "water_depth": "Water", "closed_roads": "Closed roads",
         "hospital_on_line": "Hospital on line", "hospital_backup": "Hospital backup"}
CSS = """<style>
.lv-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin:6px 0 10px}
.lv-a{border:1px solid #e5e7eb;border-top:4px solid var(--c);border-radius:10px;padding:12px 14px;background:#fff}
.lv-a h5{margin:0 0 6px;font-size:15px;font-weight:600;padding:0;display:flex;justify-content:space-between;gap:8px;align-items:center}
.lv-pick{font-size:15px;font-weight:600;margin:6px 0 2px}.lv-why{font-size:13px;color:#4b5563;line-height:1.45}
.lv-more{font-size:12.5px;color:#6b7280;margin-top:8px;border-top:1px solid #f1f2f4;padding-top:6px}
.lv-t{font-size:11.5px;font-weight:600;border-radius:99px;padding:2px 9px;white-space:nowrap}
.lv-ai{background:#e0e7ff;color:#3730a3}.lv-fb{background:#fef3c7;color:#92400e}
.lv-saved{background:#f1f5f9;color:#475569;border:1px dashed #94a3b8}.lv-tags{display:flex;gap:6px;align-items:center}
.lv-pass{background:#dcfce7;color:#166534}.lv-warn{background:#fef3c7;color:#92400e}.lv-block{background:#fee2e2;color:#991b1b}
.lv-no{border:1px solid #fecaca;background:#fef2f2;border-radius:10px;padding:12px 16px;color:#7f1d1d;font-size:15px;margin:8px 0}
.lv-yes{border:1px solid #bbf7d0;background:#f0fdf4;border-radius:10px;padding:12px 16px;color:#14532d;font-size:15px;margin:8px 0}
.lv-say{border-left:4px solid var(--c);background:#f8fafc;border-radius:0 10px 10px 0;padding:8px 14px;margin:0 0 8px;font-size:14px;line-height:1.5;max-width:760px}
.lv-f{display:inline-block;border:1px solid #e5e7eb;border-radius:8px;padding:5px 10px;margin:0 6px 6px 0;font-size:13.5px;background:#fff}
.lv-f b{font-weight:600}.lv-f i{font-style:normal;color:#6b7280}
</style>"""


def _json(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except Exception:
        return default


def _groups():
    g = {}
    for o in _json("options.json", []):
        g.setdefault(o["group"], []).append(o["option_id"])
    return g, {o["option_id"]: o["group"] for o in _json("options.json", [])}


def by_ai(p):
    """Did an AI model make this pick? The reason text says so when it did not."""
    return not re.search(r"Fallback, AI not used", p.reason or "")


@st.cache_data(show_spinner=False)
def _names():
    n = {o["option_id"]: f'"{o["action"]}"' for o in _json("options.json", [])}
    n |= {x["id"]: x["name"] for f in ("units.json", "zones.json", "roads.json") for x in _json(f, [])}
    n |= {"people_inside": "people inside", "power_line": "power line", "hospital_on_line": "hospital on the line",
          "hospital_backup": "hospital backup", "water_depth": "water depth", "ambulance_route": "ambulance route",
          "signals_1": "traffic signals", "incident_type": "incident type"}
    return n


def plain(text):
    """Code names such as EB_WHOLE or police_2 become the words people use."""
    n = _names()
    return re.sub(r"\b[A-Za-z]+(?:_[A-Za-z0-9]+)+\b", lambda m: n.get(m.group(0), m.group(0)), text or "")


def short(text, limit=170):
    """Whole sentences up to the limit, so nothing stops in the middle of a word."""
    out = ""
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z\"])", text.strip()):
        if out and len(out) + len(part) > limit:
            break
        out = (out + " " + part).strip()
    return out


def clean(reason):
    r = re.sub(r"^Fallback, AI not used \(.*?\)[.:]\s*", "", reason or "")
    r = re.sub(r"lowest ready-at minute in group \w+\.\s*", "Quickest option. ", r)
    r = re.sub(r"\s*\[main_reason:.*?\]", "", r)
    r = re.sub(r"\s\((?:Power|House|Access|River|Gandhi)[^)]*\)", "", r)
    return plain(re.sub(r"(Fallback|Reason written by code):?\s*", "", r)).strip()


def facts_row(facts, roads):
    """What the system understood, always on screen."""
    shown = {f.name: f for f in facts}
    if not shown:
        return
    st.markdown(CSS, unsafe_allow_html=True)
    out = []
    for n, label in FACTS.items():
        f = shown.get(n)
        if f is None:
            continue
        v = f"{len(f.value)} roads" if isinstance(f.value, list) else str(f.value)
        cls = {"High": "lv-pass", "Medium": "lv-warn"}.get(f.label, "lv-block")
        tip = ", ".join(roads.get(r, r) for r in f.value) if isinstance(f.value, list) else f.source
        out.append(f'<span class="lv-f" title="{e(tip)}"><i>{label}:</i> <b>{e(v)}</b> '
                   f'<span class="lv-t {cls}">{e(f.label)}</span></span>')
    st.markdown("**What the system understood**")
    st.markdown("".join(out), unsafe_allow_html=True)


def ai_banner(r):
    picks = [p for h in r.get("history", []) for p in h["proposals"]]
    if not picks or r.get("replay"):
        return
    ai = sum(by_ai(p) for p in picks)
    if ai == 0:
        why = re.search(r"AI not used \((.*?)\)", picks[0].reason or "")
        st.warning(f"**The AI agents did not run.** Every choice below was made by the backup rules. "
                   f"Reason: {why.group(1) if why else 'unknown'}.", icon="⚠️")
    elif ai < len(picks):
        st.info(f"AI made {ai} of {len(picks)} picks. Backup rules made the rest; they are marked.", icon="ℹ️")


def agents(h, units):
    groups, group_of = _groups()
    cards = []
    for d, name in DEPTS.items():
        ps = [p for p in h["proposals"] if p.department == d]
        real = [p for p in ps if len(groups.get(group_of.get(p.option_id), [])) > 1]
        rest = [p for p in ps if p not in real]
        tag = ("No job", "lv-fb") if not ps else ("AI", "lv-ai") if all(map(by_ai, ps)) else ("Backup rule", "lv-fb")
        saved = ('<span class="lv-t lv-saved" title="This answer was reused from data/ai_cache.json: '
                 'the same question was asked before, so no model was called.">saved answer</span>'
                 if ps and d in h.get("saved", []) else "")
        body = ""
        for p in real or ps[:1]:
            n = len(groups.get(group_of.get(p.option_id), []))
            body += (f'<div class="lv-pick">{e(p.action)}</div><div class="lv-why two" title="{e(clean(p.reason))}">{e(short(clean(p.reason)))}</div>'
                     + (f'<div class="lv-why"><b>Chosen from {n} options</b>'
                        + (f', {sum(x in h["rejected_before"] for x in groups[group_of[p.option_id]])} already rejected'
                           if any(x in h["rejected_before"] for x in groups[group_of[p.option_id]]) else "") + "</div>"
                        if n > 1 else ""))
        others = rest if real else rest[1:]
        if others:
            body += '<div class="lv-more">Also: ' + e("; ".join(f"{p.action} ({units.get(p.unit, p.unit)})" for p in others)) + "</div>"
        cards.append(f'<div class="lv-a" style="--c:{COLOR[d]}"><h5>{name}<span class="lv-tags">{saved}<span class="lv-t {tag[1]}">{tag[0]}</span></span></h5>'
                     f'{body or "<div class=lv-why>Nothing this department can do right now.</div>"}</div>')
    st.markdown(f'<div class="lv-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


TALK_COLOR = {"police": "police", "eb": "eb", "electricity": "eb", "fire and rescue": "fire_rescue", "flood team": "flood", "flood": "flood"}


def conversation(h):
    """What the agents asked each other. Look-ups are folded away; nothing is shown when nobody talked."""
    talk = h.get("talk") or []
    said = [t for t in talk if t.get("kind") in ("request", "answer")]
    if not said:
        return
    rows = []
    for t in said:
        c = COLOR.get(TALK_COLOR.get(str(t.get("from", "")).lower(), ""), "#6b7280")
        ok = t.get("checked")
        tag = "" if t["kind"] == "request" or ok is None else (
            '<span class="lv-t lv-pass">Promise checked</span>' if ok else '<span class="lv-t lv-block">Promise rejected</span>')
        who = "" if t.get("by_ai") else '<span class="lv-t lv-fb">By code</span>'
        rows.append(f'<div class="lv-say" style="--c:{c};margin-left:{0 if t["kind"] == "request" else 36}px"><b>{e(str(t.get("from", "")))}'
                    f' → {e(str(t.get("to", "")))}</b> {tag} {who}<br>{e(plain(str(t.get("text", ""))))}</div>')
    st.markdown("**The agents ask each other**")
    st.markdown("".join(rows), unsafe_allow_html=True)
    looks = [t for t in talk if t.get("kind") == "lookup"]
    if looks:
        with st.popover(f"{len(looks)} things they looked up"):
            for t in looks:
                st.caption(f"{t.get('from')}: {plain(str(t.get('text', '')))}")


def judges(h):
    cards = "".join(
        f'<div class="lv-a" style="--c:{ {"pass": "#16a34a", "warn": "#d97706", "block": "#dc2626"}[v.result] }">'
        f'<h5>{JUDGES.get(v.judge, v.judge)}<span class="lv-t lv-{v.result}">{v.result.upper()}</span></h5>'
        f'<div class="lv-why" title="{e(plain(v.reason))}">{e(short(plain(v.reason), 150))}</div></div>'
        for v in h["verdicts"])
    st.markdown(f'<div class="lv-grid" style="grid-template-columns:repeat(auto-fit,minmax(165px,1fr))">{cards}</div>',
                unsafe_allow_html=True)


def ai_chip(r):
    """Who made the picks: the AI models, or the backup rules."""
    picks = [p for h in r.get("history", []) for p in h["proposals"]]
    if not picks or r.get("replay"):
        return
    ai = sum(map(by_ai, picks))
    why = next((m.group(1) for p in picks if (m := re.search(r"AI not used \((.*?)\)", p.reason or ""))), "")
    text = f"All {ai} picks by AI" if ai == len(picks) else f"AI made {ai} of {len(picks)} picks" if ai else "AI did not answer: backup rules chose"
    st.markdown(f'<span class="chip {"green" if ai == len(picks) else "amber"}" title="{e(why)}">{text}</span>',
                unsafe_allow_html=True, width="content")


def one_try(r, units, i):
    """One round: what the agents said and chose, the knock-on harm, the judges, and what changed next."""
    hist = r["history"]
    h = hist[i]
    st.markdown(CSS, unsafe_allow_html=True)
    actions = {o["option_id"]: o["action"] for o in _json("options.json", [])}
    blocks = [v for v in h["verdicts"] if v.result == "block"]
    if blocks:
        names = [actions.get(v.option_id, v.option_id) for v in blocks if v.option_id]
        nxt = ""
        if i + 1 < len(hist):
            a, b = {p.option_id for p in h["proposals"]}, hist[i + 1]["proposals"]
            new = [p.action for p in b if p.option_id not in a]
            nxt = f" <b>Next, the agents chose:</b> {e('; '.join(new))}." if new else ""
        st.markdown(f'<div class="lv-no"><b>Blocked{": " + e("; ".join(names)) if names else ""}.</b> '
                    f'{e(short(plain(blocks[0].reason)))}{nxt}</div>', unsafe_allow_html=True)
    else:
        st.markdown('<div class="lv-yes"><b>Passed every safety check.</b></div>', unsafe_allow_html=True)
    left, right = st.columns([1.7, 1], gap="large")
    with left:
        conversation(h)
        st.markdown("#### What each department chose")
        agents(h, units)
    with right:
        st.markdown("#### Hidden harm found")
        for w in h["warnings"]:
            st.markdown(f'<div class="harm">{e(w.text)}<small>{e(describe(w.chain))}</small></div>', unsafe_allow_html=True)
        if not h["warnings"]:
            st.caption("None in this round.")
        st.markdown("#### The five checks")
        word = {"pass": "Pass", "warn": "Warning", "block": "Blocked"}
        order = {"block": 0, "warn": 1, "pass": 2}
        st.markdown("".join(
            f'<details class="check"{" open" if v.result == "block" else ""}><summary><b>{JUDGES.get(v.judge, v.judge)}</b>'
            f'<span class="lv-t lv-{v.result}">{word[v.result]}</span></summary><p>{e(plain(v.reason))}</p></details>'
            for v in sorted(h["verdicts"], key=lambda v: order[v.result])), unsafe_allow_html=True)


def compare(r):
    c = r.get("compare") or {}
    if not c.get("ours") or not c.get("alone"):
        return
    with st.container(key="card_compare_main"):
        st.markdown("#### Departments alone, and with this plan")
        x, y = st.columns(2)
        for col, k, t in ((x, "alone", "Departments alone"), (y, "ours", "This plan")):
            with col:
                st.markdown(f"**{t}**")
                p, q = st.columns(2)
                p.metric("Unsafe entries", c[k]["unsafe_entries"])
                q.metric("Last person out (min)", "never" if c[k]["last_person_out"] is None else c[k]["last_person_out"])


# ---------- map ----------
def _rgb(h):
    return [int(h[i:i + 2], 16) for i in (1, 3, 5)]


def _along(path, f):
    seg = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** .5 for a, b in zip(path, path[1:])]
    d = max(0.0, min(1.0, f)) * sum(seg)
    for (a, b), s in zip(zip(path, path[1:]), seg):
        if d <= s and s:
            return [a[0] + (b[0] - a[0]) * d / s, a[1] + (b[1] - a[1]) * d / s]
        d -= s
    return path[-1]


@st.cache_data(show_spinner=False)
def _roads():
    m = _json("map_roads.json", {})
    return m.get("edges", []), m.get("zones", []), m.get("bases", [])


def city_map(r, units, slots=None):
    plan = r["plan"]
    edges, zones, bases = _roads()
    run = r.get("map_run") or {}
    with st.container(key="teams_map"):
        if not edges:
            st.caption("No map data: data/map_roads.json is missing.")
            return
        closed = set(r.get("closed_roads") or [])
        shape = {x["id"]: x["path"] for x in edges}
        dept = {s.unit: s.department for s in plan.steps}
        trips = []
        for t in run.get("trips", []):
            path = [pt for i in t.get("edges", []) for pt in shape.get(i, [])]
            if len(path) > 1 and t.get("simulated") is not None and t["unit"] in dept:
                trips.append({**t, "path": path, "color": _rgb(COLOR[dept[t["unit"]]]), "name": units.get(t["unit"], t["unit"])})
        end = max([s.end for s in plan.steps], default=1)
        a, b = slots or st.columns([3, 1])
        minute = a.slider("Minute", 0, int(end), 0, key="map_minute")
        close = b.toggle("Close-up", value=False, key="map_close")
        if not trips:
            st.caption("No routes for this plan, so only the streets and places are shown.")
        here = []
        base = {x["unit"]: [x["lon"], x["lat"]] for x in bases}
        for u in dept:
            mine = sorted((t for t in trips if t["unit"] == u), key=lambda t: t["depart_min"])
            pos = mine[0]["path"][0] if mine else base.get(u)
            for t in mine:
                if minute >= t["depart_min"]:
                    pos = _along(t["path"], (minute - t["depart_min"]) / max(t["simulated"], .1))
            if pos:
                here.append({"pos": pos, "label": units.get(u, u), "color": _rgb(COLOR[dept[u]])})
        groups = {}
        for x in here:                                   # units at the same spot share one label
            groups.setdefault((round(x["pos"][0], 4), round(x["pos"][1], 4)), []).append(x)
        labels = [{"pos": v[0]["pos"], "label": ", ".join(x["label"] for x in v)} for v in groups.values()] if close else []   # whole-area view: point at a dot to see its name
        main = {"Gandhi Mandapam Road", "Sardar Patel Road", "Durgabai Deshmukh Road", "Thiru Vi Ka Bridge"}
        streets = [{"path": x["path"], "color": [17, 24, 39] if x.get("road") in closed else
                    [148, 163, 184] if x["name"] in main else [203, 213, 225],
                    "w": 6 if x.get("road") in closed else 4 if x["name"] in main else 2, "label": (x["name"] or "unnamed road") + (" (closed)" if x.get("road") in closed else "")} for x in edges]
        wanted = {"house_a", "house_b", "junction_1", "hospital_1"} | ({"section_1", "access_road"} if close else set())
        places = [{"pos": [z["lon"], z["lat"]], "label": z["name"]} for z in zones if z["id"] in wanted]
        L = [pdk.Layer("PathLayer", streets, get_path="path", get_color="color", get_width="w", width_units=PX, pickable=True),
             pdk.Layer("PathLayer", trips, get_path="path", get_color="color", get_width=4, width_units=PX, opacity=.55),
             pdk.Layer("ScatterplotLayer", places, get_position="pos", get_radius=7, radius_units=PX,
                       get_fill_color=[255, 255, 255], get_line_color=[17, 24, 39], stroked=True, line_width_min_pixels=2),
             pdk.Layer("TextLayer", places, get_position="pos", get_text="label", get_size=13, get_color=[17, 24, 39], font_family=pdk.types.String("Arial"),
                       get_pixel_offset=[0, -18], font_weight=700),
             pdk.Layer("ScatterplotLayer", here, get_position="pos", get_radius=9, radius_units=PX, get_fill_color="color",
                       get_line_color=[255, 255, 255], stroked=True, line_width_min_pixels=2, pickable=True),
             pdk.Layer("TextLayer", labels, get_position="pos", get_text="label", get_size=12, get_color=[55, 65, 81],
                       get_pixel_offset=[0, 20])]
        hz = next((z for z in zones if z["id"] == "house_a"), zones[0])
        view = pdk.ViewState(longitude=hz["lon"] - .0015 if close else 80.250, latitude=hz["lat"] - .0015 if close else 13.0095,
                             zoom=15.1 if close else 13.05)
        st.pydeck_chart(pdk.Deck(layers=L, initial_view_state=view, map_style="light", tooltip={"text": "{label}"}), height=520)
        now = [s for s in plan.steps if s.start <= minute < s.end]
        st.markdown("**Now:** " + ("; ".join(f"{units.get(s.unit, s.unit)}: {s.action.lower()}" for s in now) or "units are driving or waiting"))
        st.caption("Planned run, not live tracking. Blue: police. Amber: electricity. Red: fire and rescue. Teal: flood. "
                   "Black: closed road. Point at a dot for its name. © OpenStreetMap contributors")
