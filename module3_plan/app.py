"""Control room screen.   streamlit run module3_plan/app.py"""
import html
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from shared import connect  # noqa: E402
from shared.shapes import Change, Fact, LogRow  # noqa: E402
from module3_plan import log as dlog  # noqa: E402
from module3_plan import report as rpt  # noqa: E402
from module3_plan.api import run_pipeline  # noqa: E402
from module1_think import ai as _ai  # noqa: E402  (local test copy: always ask the AI, never replay saved answers)
_ai.FRESH = True
from module3_plan.pipeline import PLAIN, Caller, compare_plans, load_json, load_result  # noqa: E402

st.set_page_config(page_title="City Response Control Room", page_icon="🚨", layout="wide",
                   initial_sidebar_state="expanded")
st.markdown("<style>" + (Path(__file__).parent / "style.css").read_text(encoding="utf-8") + "</style>",
            unsafe_allow_html=True)

AREA = load_json("area.json")
ROADS = {r["id"]: r["name"] for r in load_json("roads.json")}
UNITS = {u["id"]: u for u in load_json("units.json")}
ZONES = {z["id"]: z["name"] for z in load_json("zones.json")}
DEPTS = {"police": "Police", "eb": "EB (power)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
# Police blue, EB amber, Fire and Rescue red, Flood teal (checked for colour-blind separation, all pairs)
DEPT_COLOR = {"police": "#2563eb", "eb": "#f59e0b", "fire_rescue": "#dc2626", "flood": "#0d9488"}
UNKNOWN = "Don't know"
JUDGE_NAMES = {"safety": "Safety", "feasibility": "Can it be done", "fairness": "Fairness",
               "data_trust": "Trust in the facts", "side_effects": "Side effects"}
MARK = {"pass": ":green-badge[PASS]", "warn": ":orange-badge[WARN]", "block": ":red-badge[BLOCK]"}
e = html.escape

ss = st.session_state
ss.setdefault("facts", {})          # ONE list of facts, shared by the forms and the report box
ss.setdefault("changes", [])
ss.setdefault("asked", [])
ss.setdefault("guesses", [])        # "Don't know" answers and the safer guess used
ss.setdefault("result", None)
ss.setdefault("run_id", None)
ss.setdefault("approved", None)
ss.setdefault("ui_notices", [])
ss.setdefault("reports", [])         # what the operator typed, in order
ss.setdefault("station", None)    # which department station is open on the timeline (screen only)

if ss.get("_toast"):
    st.toast(ss.pop("_toast"), icon="✅")


# ---------- helpers ----------
def now():
    return datetime.now().strftime("%H:%M")


def set_fact(name, value, source):
    if value == UNKNOWN:
        value = "unknown"
    old = ss.facts.get(name)
    if old is not None and old.value == value and old.value != "unknown":
        if old.source != source:
            old.second_source, old.label = source, "High"
        return
    ss.facts[name] = Fact(name=name, value=value, source=source, time=now(),
                          label="Low" if value == "unknown" else "Medium")


def update_supported():
    place, kind = ss.facts.get("place"), ss.facts.get("incident_type")
    if place and kind and "unknown" not in (place.value, kind.value):
        ok = place.value in AREA["places"] and kind.value in AREA["incident_types"]
        ss.facts["supported"] = Fact(name="supported", value="yes" if ok else "no", source="area check",
                                     time=now(), label="High")


def fact_value(name):
    f = ss.facts.get(name)
    return None if f is None else f.value


def known(name):
    v = fact_value(name)
    return v not in (None, "unknown", "", [])


def facts_list():
    return list(ss.facts.values())


def pick(label, options, current, key):
    opts = list(options) + [UNKNOWN]
    idx = opts.index(current) if current in opts else len(opts) - 1
    return st.selectbox(label, opts, index=idx, key=key)


def show_notices(notes):
    """A part that failed is shown loudly. Sample-answer notes fold into one small grey chip (details on hover)."""
    rest = []
    for n in notes:
        if "failed" in n:
            st.warning(f":red-badge[FALLBACK] {n}", icon="⚠️")
        else:
            rest.append(n)
    if rest:
        st.markdown(f'<span class="note" title="{e(" | ".join(rest))}"><b>SAMPLE</b>sample answers used · '
                    f'hover for details</span>', unsafe_allow_html=True)


def unit_name(u):
    return UNITS.get(u, {}).get("name", u)


def make_the_plan():
    r = run_pipeline(facts_list(), list(ss.changes), ss.get("operator") or "Operator")
    if r["status"] != "refused":
        compare_plans(r)
    ss.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    rows = [LogRow(time=now(), who=f.source, step="fact", decision=f"{f.name}={f.value}",
                   inputs=[x for x in (f.second_source,) if x], result=f"label {f.label}") for f in facts_list()]
    rows += [LogRow(time=now(), who="operator note", step="don't know", decision=g) for g in ss.guesses]
    dlog.add_rows(ss.run_id, rows + r["log"])
    r["replay"] = False
    ss.result, ss.approved = r, None


def play_replay():
    raw = json.loads((ROOT / "data" / "replay.json").read_text(encoding="utf-8"))
    r = load_result(raw)
    r["replay"] = True
    with st.status("Playing the saved run…", expanded=True) as box:
        for h in r["history"]:
            blocks = [v for v in h["verdicts"] if v.result == "block"]
            st.write(f"Try {h['try']}: {len(h['proposals'])} steps proposed, "
                     + (f"blocked ({', '.join(v.option_id or '?' for v in blocks)})" if blocks else "no blocks"))
            time.sleep(0.8)
        box.update(label="Saved run played", state="complete")
    ss.result, ss.approved, ss.run_id = r, None, None


def start_over():
    for k in ("facts", "changes", "asked", "guesses", "result", "run_id", "approved", "ui_notices", "reports"):
        del ss[k]
    st.rerun()


# ---------- the four department forms (shown as pop-ups) ----------
def _k(prefix, name):
    return None   # keyless, so each form always starts from the current facts


def _saved(prefix, what="Facts"):
    ss["_toast"] = f"{what} saved"
    st.rerun()    # closes the pop-up and redraws everything with the new facts


def police_form(prefix=""):
    with st.form(f"{prefix}police", border=False):
        place = st.selectbox("Place", AREA["places"], key=_k(prefix, "place"),
                             index=AREA["places"].index(fact_value("place")) if fact_value("place") in AREA["places"] else 0)
        cur_roads = fact_value("closed_roads") if isinstance(fact_value("closed_roads"), list) else []
        roads = st.multiselect("Blocked roads", list(ROADS), default=[r for r in cur_roads if r in ROADS],
                               format_func=lambda r: ROADS[r], key=_k(prefix, "roads"))
        crowd = pick("Crowd at the scene?", ["yes", "no"], fact_value("crowd"), f"{prefix}f_crowd")
        if st.form_submit_button("Save police facts", type="primary", width="stretch"):
            set_fact("place", place, "police form")
            ss.facts["closed_roads"] = Fact(name="closed_roads", value=roads, source="police form", time=now())
            set_fact("crowd", crowd, "police form")
            update_supported()
            _saved(prefix, "Police facts")


def eb_form(prefix=""):
    with st.form(f"{prefix}eb", border=False):
        line = pick("Power line", ["live", "off"], fact_value("power_line"), f"{prefix}f_line")
        hosp = pick("Is a hospital on the same line?", ["yes", "no"], fact_value("hospital_on_line"), f"{prefix}f_hosp")
        backup = pick("Hospital backup power", ["confirmed", "failed"], fact_value("hospital_backup"), f"{prefix}f_backup")
        if st.form_submit_button("Save EB facts", type="primary", width="stretch"):
            set_fact("power_line", line, "EB form")
            set_fact("hospital_on_line", hosp, "EB form")
            set_fact("hospital_backup", backup, "EB form")
            _saved(prefix, "EB facts")


def fire_form(prefix=""):
    with st.form(f"{prefix}fire", border=False):
        kind = st.selectbox("Incident type", AREA["incident_types"], key=_k(prefix, "kind"),
                            index=AREA["incident_types"].index(fact_value("incident_type"))
                            if fact_value("incident_type") in AREA["incident_types"] else 0)
        inside = pick("People inside?", ["yes", "no"], fact_value("people_inside"), f"{prefix}f_inside")
        inj_unknown = st.checkbox("Number injured not known", value=not known("injured"), key=_k(prefix, "inj_unknown"))
        injured = st.number_input("Number injured", min_value=0, step=1, key=_k(prefix, "injured"),
                                  value=int(fact_value("injured")) if known("injured") else 0)
        if st.form_submit_button("Save fire and rescue facts", type="primary", width="stretch"):
            set_fact("incident_type", kind, "fire and rescue form")
            set_fact("people_inside", inside, "fire and rescue form")
            set_fact("injured", "unknown" if inj_unknown else int(injured), "fire and rescue form")
            update_supported()
            _saved(prefix, "Fire and rescue facts")


def flood_form(prefix=""):
    with st.form(f"{prefix}flood", border=False):
        depth = pick("Water depth", ["dry", "ankle", "knee"], fact_value("water_depth"), f"{prefix}f_depth")
        rising = pick("Water rising?", ["yes", "no"], fact_value("water_rising"), f"{prefix}f_rising")
        if st.form_submit_button("Save flood facts", type="primary", width="stretch"):
            set_fact("water_depth", depth, "flood form")
            set_fact("water_rising", rising, "flood form")
            _saved(prefix, "Flood facts")


FORMS = {"police": police_form, "eb": eb_form, "fire_rescue": fire_form, "flood": flood_form}
FORM_SOURCE = {"police": "police form", "eb": "EB form", "fire_rescue": "fire and rescue form", "flood": "flood form"}
CHIPS = [("police", "Police", ":material/local_police:"), ("eb", "EB", ":material/bolt:"),
         ("fire_rescue", "Fire & Rescue", ":material/local_fire_department:"), ("flood", "Flood", ":material/flood:")]
@st.dialog("🛡 Police facts")
def police_dialog():
    police_form()


@st.dialog("⚡ EB facts")
def eb_dialog():
    eb_form()


@st.dialog("🔥 Fire & Rescue facts")
def fire_dialog():
    fire_form()


@st.dialog("🌊 Flood facts")
def flood_dialog():
    flood_form()


DIALOGS = {"police": police_dialog, "eb": eb_dialog, "fire_rescue": fire_dialog, "flood": flood_dialog}


def filled(dept):
    """A department counts as filled once its form has saved at least one fact."""
    src = FORM_SOURCE[dept]
    return any(f.source == src or f.second_source == src for f in facts_list())


fake = [n for n, s in connect.status().items() if s == "FAKE"]

# ---------- sidebar: slim panel ----------
with st.sidebar:
    st.markdown('<div class="sb-brand"><span class="logo">🚨</span>City Response</div>', unsafe_allow_html=True)

    st.markdown('<div class="sb-title">Operator</div>', unsafe_allow_html=True)
    with st.container(key="op_card"):
        op_now = (ss.get("operator") or "").strip()
        initials = "".join(w[0] for w in op_now.split()[:2]).upper() or "?"
        st.markdown(f'<span class="avatar">{e(initials)}</span>', unsafe_allow_html=True)
        st.text_input("Operator name", key="operator", placeholder="Your name (needed to approve)",
                      label_visibility="collapsed")
        if op_now:
            st.markdown(f'<div class="signed">✓ Signed in as {e(op_now)}</div>', unsafe_allow_html=True)

    st.markdown('<div class="sb-title">Departments</div>', unsafe_allow_html=True)
    for d, label, _icon in CHIPS:
        status = ":green-background[Filled]" if filled(d) else ":gray-background[Empty]"
        if st.button(f"{label} {status}", key=f"dept_row_{d}", icon=":material/circle:", width="stretch"):
            DIALOGS[d]()

    st.markdown('<div class="sb-title">Sample answers</div>', unsafe_allow_html=True)
    if fake:
        with st.expander(f"Demo mode · {len(fake)} sample parts :gray-badge[demo]", expanded=False):
            st.markdown("".join(f'<span class="tag">{e(PLAIN.get(n, n))}</span>' for n in fake), unsafe_allow_html=True)
            st.caption("These parts are not connected yet. Their answers are samples, not real results.")
    else:
        st.markdown(":green-badge[Every part is connected]")

    st.markdown('<div class="sb-title">Session</div>', unsafe_allow_html=True)
    side_replay = st.button("▶ Replay saved run (not live)", key="side_replay", width="stretch")
    side_restart = st.button("Start over", key="side_restart", width="stretch")
    st.markdown('<div class="sb-foot">v1 · Module 3</div>', unsafe_allow_html=True)


# ---------- top bar ----------
with st.container(horizontal=True, vertical_alignment="center", key="topbar"):
    st.markdown('<div class="brand"><span class="logo">🚨</span><div><span class="name">City Response Control Room</span>'
                f'<small>{e(AREA["name"])} · all times and units are invented</small></div></div>',
                unsafe_allow_html=True, width="content")
    st.space("stretch")
    op_now = (ss.get("operator") or "").strip()
    op_init = "".join(w[0] for w in op_now.split()[:2]).upper() or "?"
    st.markdown(f'<span class="op-chip{"" if op_now else " none"}"><span class="avatar sm">{e(op_init)}</span>'
                f'{e(op_now) or "No operator"}</span>', unsafe_allow_html=True, width="content")
    top_replay = st.button("▶ Replay saved run (not live)", key="top_replay")
    top_restart = st.button("Start over", key="top_restart")

if side_restart or top_restart:
    start_over()
if side_replay or top_replay:
    play_replay()

if fake:
    with st.popover(f"Demo mode · {len(fake)} parts use sample answers", icon=":material/info:", key="demo_strip",
                    width="stretch"):
        st.markdown("".join(f'<span class="tag">{e(PLAIN.get(n, n))}</span>' for n in fake), unsafe_allow_html=True)
        st.caption("These parts are not connected yet. Their answers are samples, not real results. "
                   "The same list is in the sidebar.")
show_notices(ss.ui_notices)

# ---------- report box ----------
with st.container(key="report_section"):
    st.markdown('<div class="rb-hero"><h2>What\'s the emergency?</h2>'
                '<p>City Control Room - coordinated response</p></div>', unsafe_allow_html=True)
    with st.container(key="report_card"):
        # A form: the send button is always there and reads the box as typed (no wait for the box to
        # lose focus), and Ctrl+Enter sends too.
        with st.form("report_form", border=False, clear_on_submit=True):
            report = st.text_area("Type or paste the report", label_visibility="collapsed",
                                  placeholder="Describe the incident, or add to it... e.g. Car and bus crashed at "
                                              "River Road junction, 3 people trapped, fuel leaking")
            with st.container(horizontal=True, vertical_alignment="center", key="report_bar"):
                st.caption("Ctrl+Enter to send. Each message adds to what is known; answers below change the plan.")
                st.space("stretch")
                read_clicked = st.form_submit_button("Read the report", icon=":material/arrow_upward:",
                                                     key="read_report", help="Read the report")
    with st.container(horizontal=True, horizontal_alignment="center", key="report_chips"):
        for chip, label, icon in CHIPS:
            if st.button(f"✓ {label}" if filled(chip) else label, icon=icon, key=f"chip_{chip}"):
                DIALOGS[chip]()
if read_clicked and not report.strip():
    st.toast("Type what is happening first.", icon=":material/edit:")
elif read_clicked:
    call = Caller()
    with st.spinner("The agents are reading your report…"):
        new = call("read_report", report, facts_list())
    for f in new:
        ss.facts[f.name] = f
    so_far = fact_value("report_text")
    ss.facts["report_text"] = Fact(name="report_text", value=(f"{so_far}\n{report.strip()}" if known("report_text")
                                                              else report.strip()), source="operator", time=now(),
                                   label="High")
    try:
        from module1_think.questions import heard
        for f in heard(report, facts_list()):
            ss.facts[f.name] = f
    except Exception as ex:
        call.notices.append(f"extra facts from the words failed: {ex}")
    ss.reports = ss.reports + [report.strip()]
    ss.result = None                      # the facts changed: an old plan no longer fits
    ss.ui_notices = list(call.notices)
    if "read_report" in call.samples_used:
        ss.ui_notices.append("The report reader is not connected yet: the facts added are a SAMPLE, not read from your text.")
    st.rerun()

if fact_value("supported") == "no":
    st.error(AREA["refuse_text"], icon="⛔")

# ---------- what the agents understood ----------
NICE = {"incident_type": "Incident", "place": "Place", "people_inside": "People trapped / inside", "injured": "Injured",
        "power_line": "Power line", "water_depth": "Water depth", "water_rising": "Water rising",
        "hospital_on_line": "Hospital on the line", "hospital_backup": "Hospital backup power",
        "closed_roads": "Roads blocked", "crowd": "Crowd", "fuel_leak": "Fuel leak / smoke", "gas_smell": "Smell of gas",
        "aftershocks": "Aftershocks", "slope_moving": "Slope still moving", "gas_shut": "Gas shut off"}
if ss.get("reports"):
    with st.container(key="card_understood"):
        st.markdown("#### :material/fact_check: What the agents understood")
        for rtext in ss.reports[-3:]:
            st.markdown(f"> {e(rtext)}")
        shown = [(NICE.get(n, n.replace("_", " ").capitalize()), f) for n, f in ss.facts.items()
                 if n not in ("report_text", "supported")]
        if shown:
            st.markdown(" ".join(
                f'<span class="tag" title="{e(str(f.source))}">{e(lbl)}: <b>{e(", ".join(map(str, f.value)) if isinstance(f.value, list) else str(f.value))}</b></span>'
                for lbl, f in shown), unsafe_allow_html=True)
        else:
            st.caption("Nothing usable was found in that text. Try naming the place and what happened.")

# ---------- one quick question at a time ----------
if ss.facts and fact_value("supported") != "no":
    call = Caller()
    q = call("next_question", facts_list())
    if q is not None and q.fact not in ss.asked:
        with st.container(key="card_question"):
            st.markdown(f"#### :material/help: Quick question · {DEPTS.get(q.asked_by, q.asked_by)}")
            st.markdown(q.text)
            try:
                from module1_think.questions import LAST_NOTE
                note = LAST_NOTE["note"]
                if note.startswith(("limit", "no key", "AI question failed", "timeout", "broken")):
                    st.caption(f"The agents could not be asked just now ({note}), so this is the next question "
                               "in the SOP order.")
            except Exception:
                pass
            if "next_question" in call.samples_used:
                st.markdown('<div class="note"><b>SAMPLE</b>The question part is not connected yet.</div>',
                            unsafe_allow_html=True)
            answers = dict(q.answers)
            if q.answers and UNKNOWN not in answers:
                answers[UNKNOWN] = "unknown"
            if answers:
                cols = st.columns(len(answers))
                for col, (label, value) in zip(cols, answers.items()):
                    if col.button(label, key=f"q_{q.fact}_{label}", width="stretch"):
                        set_fact(q.fact, value, "question")
                        ss.asked.append(q.fact)
                        if value == "unknown":
                            ss.guesses.append(f"{q.fact}: not known. Safer guess: {q.if_unknown}")
                        st.rerun()
            else:
                with st.form(f"free_{q.fact}"):
                    text = st.text_input("Answer")
                    c1, c2 = st.columns(2)
                    if c1.form_submit_button("Save answer") and text.strip():
                        set_fact(q.fact, text.strip(), "question"); ss.asked.append(q.fact); st.rerun()
                    if c2.form_submit_button(UNKNOWN):
                        set_fact(q.fact, "unknown", "question"); ss.asked.append(q.fact)
                        ss.guesses.append(f"{q.fact}: not known. Safer guess: {q.if_unknown}"); st.rerun()
            st.caption(f"If you don't know: {q.if_unknown}")
    show_notices(call.notices)
# ---------- make the plan ----------
ready = known("incident_type") and known("place") and fact_value("supported") != "no"
if st.button("Make the plan", type="primary", disabled=not ready, key="make_plan", width="stretch",
             icon=":material/route:", help=None if ready else
             "Works once the incident type and the place are known: describe the incident or use a department button."):
    with st.spinner("Working out a safe order…"):
        make_the_plan()


def step_list(plan, dept=None):
    steps = [s for s in plan.steps if dept is None or s.department == dept]
    items = "".join(
        f'<div class="step"><div class="when mono">min {s.start}–{s.end}<small>{s.end - s.start} min</small></div>'
        f'<div><div class="what">{e(s.action)}</div>'
        f'<div class="meta">{e(unit_name(s.unit))} · {e(ZONES.get(s.zone, s.zone))} · '
        f'<code>{e(s.option_id)}</code></div>'
        f'<div class="meta">Waits for: {e(", ".join(s.needs) or "nothing")}</div></div></div>'
        for s in steps)
    st.markdown(f'<div class="steps">{items}</div>', unsafe_allow_html=True)


def status_banner(r):
    plan = r["plan"]
    if r["status"] == "ok":
        cls = "ok"
        text = f"✓ Safe plan · last person out minute {plan.last_person_out}"
        if plan.worst_zone:
            text += f" · {ZONES.get(plan.worst_zone, plan.worst_zone)}"
    elif r["status"] == "hold" and plan.status == "no_safe_plan":
        cls, text = "bad", "✕ No safe plan · every unit holds at its waiting point"
    elif r["status"] == "hold":
        cls, text = "hold", f"⏸ Hold · still blocked after {r['tries']} tries · every unit holds at its waiting point"
    else:
        cls, text = "bad", f"✕ {r['message']}"
    chips = ""
    if r.get("replay"):
        chips += '<span class="chip amber">REPLAY · saved run, not live</span>'
    if r.get("samples_used"):
        chips += '<span class="chip grey">SAMPLE</span>'
    if ss.approved and not r.get("replay"):
        chips += f'<span class="chip green">Approved by {e(ss.approved["by"])} · {e(ss.approved["at"])}</span>'
    st.markdown(f'<div class="sbar {cls}"><span>{e(text)}</span><span class="chips">{chips}</span></div>',
                unsafe_allow_html=True)


def railway(plan):
    """Department stations on one line. Click a station to see that department's plan."""
    stations = []
    for d in DEPTS:
        steps = [s for s in plan.steps if s.department == d]
        stations.append((min((s.start for s in steps), default=10 ** 6), d, steps))
    stations.sort()
    live = [d for _, d, steps in stations if steps]
    if ss.get("station") not in live:
        ss["station"] = live[0] if live else None
    sel = ss["station"]
    if sel:
        st.markdown(f"<style>.st-key-station_{sel} button {{ color: #111827 !important; }}"
                    f".st-key-station_{sel} button::before {{ box-shadow: 0 0 0 4px #fff, 0 0 0 6px var(--c); }}</style>",
                    unsafe_allow_html=True)
    with st.container(key="card_timeline"):
        st.markdown("#### :material/route: Timeline")
        with st.container(horizontal=True, key="railway", gap=None):
            for _, d, steps in stations:
                label = f"{DEPTS[d]} · {len(steps)}" if steps else f"{DEPTS[d]} · none"
                if st.button(label, key=f"station_{d}", width="stretch", disabled=not steps,
                             help=f"{len(steps)} jobs, minute {steps[0].start if steps else 0} to "
                                  f"{max((s.end for s in steps), default=0)}" if steps else "No jobs for this department"):
                    ss["station"] = d
                    st.rerun()
        if sel:
            steps = [s for s in plan.steps if s.department == sel]
            st.markdown(f'<div class="st-head"><span class="dot" style="background:{DEPT_COLOR[sel]}"></span>'
                        f'<b>{e(DEPTS[sel])}</b><span class="mono">{len(steps)} jobs · minute {min(s.start for s in steps)}'
                        f'–{max(s.end for s in steps)}</span></div>', unsafe_allow_html=True)
            step_list(plan, sel)


SAMPLE_CHIP = " · <span class='chip grey'>SAMPLE</span>"


@st.dialog("Full report", width="large")
def report_dialog():
    r = ss.result
    rows = [x.model_dump() for x in r["log"]] if r.get("replay") else dlog.read_rows(ss.run_id)
    g = rpt.gather(r, rows, None if r.get("replay") else ss.approved, ss.ui_notices)
    label, kind = g["status"]
    k = g["kpi"]
    st.markdown(
        f'<div class="rp-head"><div class="rp-kicker">City Response Control Room'
        f'{" · REPLAY of a saved run, not live" if g["replay"] else ""}</div>'
        f'<h1>Incident Response Report <span class="rp-badge {kind}">{e(label)}</span></h1>'
        f'<div class="rp-meta"><b>{e(str(g["incident"]))}</b> · {e(str(g["place"]))} · <span class="mono">{e(g["when"])}</span>'
        f' · Operator: <b>{e(g["operator"])}</b>'
        f'{SAMPLE_CHIP if g["samples"] else ""}</div></div>', unsafe_allow_html=True)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Last person out (min)", "—" if k["last"] is None else k["last"])
    c2.metric("Total waiting (min)", "—" if k["wait"] is None else k["wait"])
    c3.metric("Units used", k["units"])
    c4.metric("Tries needed", k["tries"])

    ch = rpt.charts(g)
    with st.container(key="card_r_gantt"):
        st.markdown("#### Every unit’s jobs over time")
        if ch["gantt"]:
            st.altair_chart(ch["gantt"], width="stretch")
        else:
            st.caption("No steps to show.")
    left, right = st.columns(2)
    with left.container(key="card_r_people"):
        st.markdown("#### When each zone’s people are out")
        if ch["people"]:
            st.altair_chart(ch["people"], width="stretch")
        else:
            st.caption("No rescue steps in this plan.")
    with right.container(key="card_r_work"):
        st.markdown("#### Workload share")
        if ch["workload"]:
            st.altair_chart(ch["workload"], width="stretch")
        else:
            st.caption("No steps to show.")
    with st.container(key="card_r_compare"):
        st.markdown("#### Our plan vs departments alone")
        if ch["compare"]:
            st.altair_chart(ch["compare"], width="stretch")
        imp = rpt.improvement_text(g)
        if imp:
            st.markdown(f'<div class="rp-imp">{e(imp)}</div>', unsafe_allow_html=True)
        elif not ch["compare"]:
            st.caption("No comparison available.")

    with st.container(key="card_r_depts"):
        st.markdown("#### Department plans")
        tables = rpt.dept_tables(g["plan"])
        for d, name in DEPTS.items():
            if name in tables:
                st.markdown(f'<div class="st-head"><span class="dot" style="background:{DEPT_COLOR[d]}"></span>'
                            f'<b>{e(name)}</b></div>', unsafe_allow_html=True)
                st.dataframe(tables[name], hide_index=True, width="stretch")
        if not tables:
            st.caption("No steps.")
    with st.container(key="card_r_warn"):
        st.markdown("#### Warnings")
        if not r["warnings"]:
            st.caption("No knock-on effects found.")
        for w in r["warnings"]:
            st.markdown(f":orange-badge[⚡ {w.option_id}] {w.text}")
            st.caption(f"Chain: {' → '.join(w.chain)}" + (f" · Fix: wait for '{w.fix_need}'" if w.fix_need else "")
                       + (" · No data about part of this chain." if w.no_data else ""))
    with st.container(key="card_r_judges"):
        st.markdown("#### Judges’ verdicts")
        for v in r["verdicts"]:
            st.markdown(f"{MARK[v.result]} **{JUDGE_NAMES.get(v.judge, v.judge)}**"
                        + (f" · `{v.option_id}`" if v.option_id else "") + f" — {v.reason}")
        if not r["verdicts"]:
            st.caption("No verdicts.")
    with st.container(key="card_r_first"):
        st.markdown("#### First try and what changed")
        hist = r.get("history", [])
        if len(hist) < 2:
            st.caption("The first try was not blocked." if hist else "No tries were made.")
        else:
            first, last = hist[0], hist[-1]
            a, b = st.columns(2)
            with a:
                st.markdown("**Try 1** :red-badge[blocked]")
                for v in first["verdicts"]:
                    if v.result == "block":
                        st.markdown(f":red-badge[BLOCK] **{JUDGE_NAMES.get(v.judge, v.judge)}** on `{v.option_id}`: {v.reason}")
                st.caption("Steps: " + ", ".join(p.option_id for p in first["proposals"]))
            with b:
                before, after = {p.option_id for p in first["proposals"]}, {p.option_id for p in last["proposals"]}
                st.markdown(f"**What changed** · tries made: {r['tries']}  \n"
                            f"**Rejected:** {', '.join(r['rejected']) or 'nothing'}  \n"
                            f"**Taken out:** {', '.join(sorted(before - after)) or 'nothing'}  \n"
                            f"**Brought in:** {', '.join(sorted(after - before)) or 'nothing'}")
                for h in hist:
                    for n in h["fix_notes"]:
                        st.caption(f"Try {h['try']}: {n}")
    with st.container(key="card_r_record"):
        st.markdown("#### Decision record")
        st.caption("Who decided what, and from which facts. The live record can be added to, never edited or deleted.")
        st.dataframe(rpt.record_table(rows), hide_index=True, width="stretch", height=260)
        st.markdown("**Facts the decisions rested on**")
        st.dataframe(rpt.facts_table(r), hide_index=True, width="stretch")
        if r["status"] == "hold" and r["plan"].problems:
            st.markdown("**Why there is no safe plan**")
            for p in r["plan"].problems:
                st.markdown(f"- {p}")
    with st.container(key="card_r_notices"):
        st.markdown("#### Notices")
        for n in g["notices"]:
            st.markdown(f"- {n}")
        if not g["notices"]:
            st.caption("None.")
        if g["samples"]:
            st.markdown("".join(f'<span class="tag">{e(s)}</span>' for s in g["samples"]), unsafe_allow_html=True)
    stamp = (ss.run_id or "replay")
    st.download_button("Download report (HTML)", data=rpt.to_html(g), file_name=f"incident-report-{stamp}.html",
                       mime="text/html", key="dl_report", type="primary", icon=":material/download:", width="stretch")
    st.caption("The file holds all text and tables. Its charts are drawn by a script loaded from the web, "
               "so they need an internet connection.")


# ---------- results: banner, timeline, one action row ----------
r = ss.result
if r:
    for n in list(r["notices"]) + list((r.get("compare") or {}).get("notes", [])):
        if "failed" in n:   # a part that crashed is never hidden
            st.warning(f":red-badge[FALLBACK] {n}", icon="⚠️")
    opts = r.get("options") or []
    if len(opts) > 1:
        with st.container(key="card_choice"):
            st.markdown("#### :material/alt_route: Two safe plans: choose one")
            cols = st.columns(len(opts))
            for i, (col, o) in enumerate(zip(cols, opts)):
                with col.container(border=True):
                    pick_me = r.get("chosen", 0) == i
                    st.markdown(f"**Plan {o['n']}**" + (" · chosen" if pick_me else ""))
                    sc = o.get("score") or {}
                    st.metric("Last person out", f"minute {o['last_person_out']}" if o["last_person_out"] is not None else "—")
                    if sc:
                        st.caption(f"Unsafe entries: {sc.get('unsafe_entries', 0)} · steps: {len(o['plan'].steps)}")
                    if o["differs"]:
                        st.markdown("Does differently: " + "; ".join(o["differs"]))
                    else:
                        st.markdown("The agents' first choice.")
                    if st.button("Use this plan" if not pick_me else "Using this plan", key=f"choose_{i}",
                                 type="primary" if not pick_me else "secondary", disabled=pick_me, width="stretch"):
                        for k in ("plan", "verdicts", "warnings", "arrivals", "history", "message"):
                            r[k] = o[k]
                        r["chosen"] = i
                        if r.get("compare") and o.get("score"):
                            r["compare"]["ours"] = o["score"]
                        ss.approved = None
                        st.rerun()
    elif r["status"] == "ok":
        st.caption("Only one safe plan was found: the other ways to do these jobs were not safe here.")
    status_banner(r)
    plan = r["plan"]

    if plan.status == "ok" and plan.steps and r["status"] != "refused":
        railway(plan)
    if r["status"] != "refused":
        from module2_city import screen as city_screen
        deck = city_screen.city_map(r.get("closed_roads"), r.get("dark_junctions"), plan, facts=r.get("facts"))
        if deck:
            with st.container(key="card_map"):
                st.markdown("#### :material/map: City map")
                st.pydeck_chart(deck, height=460)
                st.caption("Red ring: the incident. Coloured dots: the department bases each unit starts from. "
                           "Coloured lines: the road each unit drives (SUMO). Purple: closed roads. "
                           "Amber: roads estimated likely hit too. Grey dots: other places. Heat: where people live.")
    if r["status"] == "hold":
        with st.container(key="card_hold"):
            st.markdown("#### :material/pan_tool: Hold orders")
            st.dataframe(pd.DataFrame([{"unit": h["name"], "wait at": h["waiting_point"]} for h in r["hold"]]),
                         hide_index=True, width="stretch")
            st.caption("The full reasons are in the report.")

    op = (ss.get("operator") or "").strip()
    with st.container(horizontal=True, vertical_alignment="center", key="actions"):
        if ss.approved and not r.get("replay"):
            st.markdown(f'<span class="chip green big">✓ Approved by {e(ss.approved["by"])} at {e(ss.approved["at"])}</span>',
                        unsafe_allow_html=True, width="content")
        else:
            why = ("A replay cannot be approved. Make a live plan to approve." if r.get("replay") else
                   "Nothing to approve: there is no safe plan." if r["status"] != "ok" else
                   "Type your name in the sidebar to approve." if not op else "Approve and record your name")
            can = r["status"] == "ok" and not r.get("replay") and bool(op)
            if st.button(f"Approve this plan as {op or '…'}", type="primary", disabled=not can, key="approve",
                         icon=":material/check:", help=why):
                ss.approved = {"by": op, "at": now()}
                dlog.add_row(ss.run_id, LogRow(time=now(), who=op, step="approve", decision="approved",
                                               inputs=[s.option_id for s in r["plan"].steps],
                                               result=f"last person out at minute {r['plan'].last_person_out}"))
                st.rerun()
        with st.popover("Ask for a change", icon=":material/edit_note:", key="change_pop"):
            with st.container(key="change_card"):
                with st.form("change_text", border=False):
                    text = st.text_input("Say what changed", placeholder="Police team 1 is not available",
                                         label_visibility="collapsed")
                    if st.form_submit_button("Read this change") and text.strip():
                        call = Caller()
                        new = call("read_change", text, facts_list())
                        ss.changes += new
                        ss.ui_notices = list(call.notices)
                        if "read_change" in call.samples_used:
                            ss.ui_notices.append("The change reader is not connected yet: the change added is a SAMPLE, not read from your text.")
                        make_the_plan(); st.rerun()
            st.caption("Or pick the change yourself:")
            kinds = {"close_road": "Close a road", "remove_unit": "A unit is not available",
                     "reserve_unit": "Keep a unit in reserve", "dark_junction": "Junction signals are off",
                     "doubt_fact": "Doubt a fact"}
            units_named = {u: v["name"] for u, v in UNITS.items()}
            targets = {"close_road": ROADS, "remove_unit": units_named, "reserve_unit": units_named,
                       "dark_junction": {"junction_1": ZONES["junction_1"]}, "doubt_fact": {f: f for f in ss.facts}}
            k = st.selectbox("Change", list(kinds), format_func=kinds.get, key="chg_kind")
            t = st.selectbox("Which one", list(targets[k]), format_func=targets[k].get, key=f"chg_target_{k}")
            if st.button("Apply this change", disabled=t is None, width="stretch"):
                ss.changes.append(Change(kind=k, target=t, note=f"picked by {ss.get('operator') or 'operator'}"))
                ss.ui_notices = []
                make_the_plan(); st.rerun()
            if ss.changes:
                st.markdown("**Changes in force:** " + " ".join(f":gray-badge[{c.kind} {c.target}]" for c in ss.changes))
                if st.button("Clear changes", width="stretch"):
                    ss.changes = []; make_the_plan(); st.rerun()
        if st.button("View full report", key="view_report", icon=":material/description:"):
            report_dialog()
