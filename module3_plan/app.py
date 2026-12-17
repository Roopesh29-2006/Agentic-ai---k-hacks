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
from module3_plan.api import run_pipeline  # noqa: E402
from module3_plan.pipeline import PLAIN, Caller, compare_plans, load_json, load_result  # noqa: E402

st.set_page_config(page_title="City Response Control Room", page_icon="🚨", layout="wide")
st.markdown("<style>" + (Path(__file__).parent / "style.css").read_text(encoding="utf-8") + "</style>",
            unsafe_allow_html=True)

AREA = load_json("area.json")
ROADS = {r["id"]: r["name"] for r in load_json("roads.json")}
UNITS = {u["id"]: u for u in load_json("units.json")}
ZONES = {z["id"]: z["name"] for z in load_json("zones.json")}
DEPTS = {"police": "Police", "eb": "EB (power)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
# Police blue, EB amber, Fire and Rescue red, Flood teal (checked for colour-blind separation)
DEPT_COLOR = {"police": "#257de0", "eb": "#f2a600", "fire_rescue": "#ec4647", "flood": "#00b894"}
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
    """A part that failed is shown loudly. Sample-answer notes are small grey badges."""
    for n in notes:
        if "failed" in n:
            st.warning(f":red-badge[FALLBACK] {n}", icon="⚠️")
        else:
            st.markdown(f'<div class="note"><b>SAMPLE</b>{e(n)}</div>', unsafe_allow_html=True)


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
    for k in ("facts", "changes", "asked", "guesses", "result", "run_id", "approved", "ui_notices"):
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
        report = st.text_area("Type or paste the report", label_visibility="collapsed",
                              placeholder="Describe the incident... e.g. Fire in two houses near River Road, 7 people burnt")
        with st.container(horizontal=True, vertical_alignment="center", key="report_bar"):
            with st.popover("", icon=":material/add:", key="report_plus", help="More ways to add facts"):
                st.caption("Attachments are not supported yet. Use the department buttons below, "
                           "or the department list in the sidebar, to add facts.")
            st.space("stretch")
            read_clicked = st.button("Read the report", icon=":material/arrow_upward:", key="read_report",
                                     help="Read the report", disabled=not report.strip())
    with st.container(horizontal=True, horizontal_alignment="center", key="report_chips"):
        for chip, label, icon in CHIPS:
            if st.button(f"✓ {label}" if filled(chip) else label, icon=icon, key=f"chip_{chip}"):
                DIALOGS[chip]()
if read_clicked:
    call = Caller()
    new = call("read_report", report, facts_list())
    for f in new:
        ss.facts[f.name] = f
    ss.ui_notices = list(call.notices)
    if "read_report" in call.samples_used:
        ss.ui_notices.append("The report reader is not connected yet: the facts added are a SAMPLE, not read from your text.")
    st.rerun()

if fact_value("supported") == "no":
    st.error(AREA["refuse_text"], icon="⛔")

# ---------- one quick question at a time ----------
if ss.facts and fact_value("supported") != "no":
    call = Caller()
    q = call("next_question", facts_list())
    if q is not None and q.fact not in ss.asked:
        with st.container(key="card_question"):
            st.markdown(f"#### :material/help: Quick question · {DEPTS.get(q.asked_by, q.asked_by)}")
            st.markdown(q.text)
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
for g in ss.guesses:
    st.caption("Not known → " + g)

# ---------- facts so far ----------
with st.container(key="card_facts"):
    st.markdown("#### :material/fact_check: Facts so far")
    if ss.facts:
        st.dataframe(pd.DataFrame([{"fact": f.name, "value": ", ".join(ROADS.get(x, x) for x in f.value)
                                    if isinstance(f.value, list) else str(f.value), "source": f.source,
                                    "second source": f.second_source or "", "trust": f.label, "time": f.time}
                                   for f in facts_list()]), hide_index=True, width="stretch")
    else:
        st.caption("No facts yet. Describe the incident above, or use the department buttons.")

# ---------- make the plan ----------
ready = known("incident_type") and known("place") and fact_value("supported") != "no"
if not ready:
    st.caption("“Make the plan” works once the incident type and the place are known.")
if st.button("Make the plan", type="primary", disabled=not ready, key="make_plan", width="stretch",
             icon=":material/route:"):
    with st.spinner("Working out a safe order…"):
        make_the_plan()


def step_list(plan):
    items = "".join(
        f'<div class="step"><div class="when">min {s.start}–{s.end}<small>{s.end - s.start} min</small></div>'
        f'<div><div class="what">{e(s.action)}</div>'
        f'<div class="meta"><span class="dept"><span class="dot" style="background:{DEPT_COLOR[s.department]}">'
        f'</span>{e(DEPTS[s.department])}</span>{e(unit_name(s.unit))} · {e(ZONES.get(s.zone, s.zone))} · '
        f'<code>{e(s.option_id)}</code></div>'
        f'<div class="meta">Waits for: {e(", ".join(s.needs) or "nothing")}</div></div></div>'
        for s in plan.steps)
    st.markdown(f'<div class="steps">{items}</div>', unsafe_allow_html=True)


def gantt(plan):
    """One row per unit, bars coloured by department. Needs plotly."""
    import plotly.graph_objects as go
    order = list(dict.fromkeys(unit_name(s.unit) for s in plan.steps))
    fig = go.Figure()
    for d, name in DEPTS.items():
        steps = [s for s in plan.steps if s.department == d]
        if not steps:
            continue
        fig.add_trace(go.Bar(
            name=name, orientation="h", y=[unit_name(s.unit) for s in steps], x=[s.end - s.start for s in steps],
            base=[s.start for s in steps], marker=dict(color=DEPT_COLOR[d], line=dict(color="#ffffff", width=2)),
            text=[s.option_id for s in steps], textposition="inside", insidetextanchor="start",
            customdata=[[s.action, ZONES.get(s.zone, s.zone), s.start, s.end] for s in steps],
            hovertemplate="<b>%{text}</b><br>%{customdata[0]}<br>%{customdata[1]}<br>"
                          "minute %{customdata[2]}–%{customdata[3]}<extra>" + name + "</extra>"))
    fig.update_layout(barmode="overlay", height=60 + 38 * len(order), margin=dict(l=0, r=10, t=30, b=30),
                      plot_bgcolor="#ffffff", paper_bgcolor="#ffffff", font=dict(family="Inter, system-ui, sans-serif"),
                      legend=dict(orientation="h", y=1.08, x=0), bargap=0.35)
    fig.update_xaxes(title="Minutes after the report", gridcolor="#eef0f3", zeroline=False)
    fig.update_yaxes(categoryorder="array", categoryarray=order[::-1])
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def delta(ours, alone):
    """Text and colour for 'our plan' against 'departments alone' (lower is better)."""
    if ours is None:
        return None, "off"
    if alone is None:
        return "alone: never", "normal"
    d = ours - alone
    return (f"{d:+d} vs alone", "inverse") if d else ("same as alone", "off")


# ---------- results ----------
r = ss.result
if r:
    if r.get("replay"):
        st.info(f"REPLAY of a saved run (recorded {r.get('saved_at', '?')}). This is not live. {r.get('about', '')}",
                icon="▶")
    show_notices(r["notices"])
    plan = r["plan"]

    with st.container(key="card_status"):
        st.markdown("#### :material/flag: Status")
        if r["status"] == "refused":
            st.markdown(f'<div class="banner bad">⛔ <div>{e(r["message"])}</div></div>', unsafe_allow_html=True)
        elif r["status"] == "hold":
            kind = "bad" if plan.status == "no_safe_plan" else "hold"
            st.markdown(f'<div class="banner {kind}">⛔ <div>No safe plan. Every unit holds at its waiting point.'
                        f'<small>{e(r["message"])}</small></div></div>', unsafe_allow_html=True)
            st.dataframe(pd.DataFrame([{"unit": h["name"], "wait at": h["waiting_point"]} for h in r["hold"]]),
                         hide_index=True, width="stretch")
            if plan.problems:
                st.markdown("**Why:**")
                for p in plan.problems:
                    st.markdown(f"- {p}")
        else:
            st.markdown(f'<div class="banner ok">✅ <div>{e(r["message"])}</div></div>', unsafe_allow_html=True)
            m1, m2, m3 = st.columns(3)
            m1.metric("Last person out", f"min {plan.last_person_out}" if plan.last_person_out is not None else "—")
            m2.metric("Worst zone", ZONES.get(plan.worst_zone, plan.worst_zone) if plan.worst_zone else "—")
            m3.metric("Tries", r["tries"])
            for p in plan.problems:
                st.caption("Note: " + p)

    if r["status"] != "refused":
        with st.container(key="card_timeline"):
            st.markdown("#### :material/view_timeline: Timeline")
            if plan.steps:
                rows = [{"unit": unit_name(s.unit), "department": DEPTS[s.department], "step": s.option_id,
                         "what": s.action, "where": ZONES.get(s.zone, s.zone), "start": s.start, "end": s.end,
                         "waits for": ", ".join(s.needs) or "nothing"} for s in plan.steps]
                df = pd.DataFrame(rows)
                try:
                    gantt(plan)
                except ImportError:
                    step_list(plan)
                except Exception as ex:  # never hide it
                    st.caption(f"The chart could not be drawn ({type(ex).__name__}: {ex}). Showing the step list.")
                    step_list(plan)
                with st.expander("Table view"):
                    st.dataframe(df, hide_index=True, width="stretch")
                if r["arrivals"]:
                    with st.expander("Arrival check (planned vs. tried on the road map)"):
                        st.dataframe(pd.DataFrame([{"step": a.option_id, "unit": unit_name(a.unit),
                                                    "planned arrival": a.planned,
                                                    "checked arrival": "never arrived" if a.simulated is None else a.simulated}
                                                   for a in r["arrivals"]]), hide_index=True, width="stretch")
            else:
                st.caption("No timeline: there is no safe plan.")

        with st.container(key="card_warnings"):
            st.markdown("#### :material/warning: Warnings")
            if not r["warnings"]:
                st.caption("No knock-on effects found.")
            for w in r["warnings"]:
                st.markdown(f":orange-badge[⚡ {w.option_id}] {w.text}")
                st.caption(f"Chain: {' → '.join(w.chain)}"
                           + (f" · Fix: wait for '{w.fix_need}'" if w.fix_need else "")
                           + (" · No data about part of this chain." if w.no_data else ""))

        with st.container(key="card_judges"):
            st.markdown("#### :material/gavel: Judges' verdicts")
            cols = st.columns(max(len(r["verdicts"]), 1))
            for i, (col, v) in enumerate(zip(cols, r["verdicts"])):
                with col.container(key=f"judge_{i}"):
                    st.markdown(f"**{JUDGE_NAMES.get(v.judge, v.judge)}**")
                    st.markdown(MARK[v.result] + (f" `{v.option_id}`" if v.option_id else ""))
                    st.caption(v.reason)

        with st.container(key="card_first"):
            st.markdown("#### :material/compare_arrows: First try and what changed")
            hist = r["history"]
            if len(hist) < 2:
                st.caption("The first try was not blocked." if hist else "No tries were made.")
            else:
                first, last = hist[0], hist[-1]
                left, right = st.columns(2)
                with left:
                    st.markdown("**Try 1** :red-badge[blocked]")
                    for v in first["verdicts"]:
                        if v.result == "block":
                            st.markdown(f":red-badge[BLOCK] **{JUDGE_NAMES.get(v.judge, v.judge)}** on "
                                        f"`{v.option_id}`: {v.reason}")
                    st.caption("Steps: " + ", ".join(p.option_id for p in first["proposals"]))
                with right:
                    st.markdown(f"**What changed** · tries made: {r['tries']}")
                    before = {p.option_id for p in first["proposals"]}
                    after = {p.option_id for p in last["proposals"]}
                    st.markdown(f"**Rejected:** {', '.join(r['rejected']) or 'nothing'}  \n"
                                f"**Taken out:** {', '.join(sorted(before - after)) or 'nothing'}  \n"
                                f"**Brought in:** {', '.join(sorted(after - before)) or 'nothing'}")
                    for h in hist:
                        for n in h["fix_notes"]:
                            st.caption(f"Try {h['try']}: {n}")

        with st.container(key="card_compare"):
            st.markdown("#### :material/balance: Our plan vs departments alone")
            c = r.get("compare")
            if c:
                ours, alone = c["ours"] or {}, c["alone"]
                left, right = st.columns(2)
                with left.container(key="cmp_ours"):
                    st.markdown("**Our plan**")
                    for label, k in (("People sent into an unsafe zone", "unsafe_entries"),
                                     ("Last person out (minute)", "last_person_out"),
                                     ("Longest wait (minutes)", "worst_wait")):
                        dt, dc = delta(ours.get(k), alone.get(k))
                        st.metric(label, "—" if ours.get(k) is None else ours.get(k), dt, delta_color=dc)
                with right.container(key="cmp_alone"):
                    st.markdown("**Departments alone**")
                    st.metric("People sent into an unsafe zone", alone["unsafe_entries"])
                    st.metric("Last person out (minute)", alone["last_person_out"] or "never (blocked)")
                    st.metric("Longest wait (minutes)", alone["worst_wait"] or "never (blocked)")
                show_notices(c["notes"])

    # ---------- approve and ask for a change ----------
    with st.container(key="card_approve"):
        if r["status"] != "refused":
            st.markdown("#### :material/verified: Approve")
            op = (ss.get("operator") or "").strip()
            if ss.approved:
                st.success(f"Approved by {ss.approved['by']} at {ss.approved['at']}.", icon="✅")
            elif r.get("replay"):
                st.caption("A replay cannot be approved. Make a live plan to approve.")
            elif r["status"] != "ok":
                st.caption("Nothing to approve: there is no safe plan.")
            else:
                if not op:
                    st.caption("Type your name in the sidebar to approve.")
                if st.button(f"Approve this plan as {op or '…'}", type="primary", disabled=not op, key="approve",
                             icon=":material/check:"):
                    ss.approved = {"by": op, "at": now()}
                    dlog.add_row(ss.run_id, LogRow(time=now(), who=op, step="approve", decision="approved",
                                                   inputs=[s.option_id for s in r["plan"].steps],
                                                   result=f"last person out at minute {r['plan'].last_person_out}"))
                    st.rerun()

        st.markdown("#### :material/edit_note: Ask for a change")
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
            c1, c2, c3 = st.columns([2, 2, 1.3], vertical_alignment="bottom")
            k = c1.selectbox("Change", list(kinds), format_func=kinds.get, key="chg_kind")
            t = c2.selectbox("Which one", list(targets[k]), format_func=targets[k].get, key=f"chg_target_{k}")
            if c3.button("Apply this change", disabled=t is None):
                ss.changes.append(Change(kind=k, target=t, note=f"picked by {ss.get('operator') or 'operator'}"))
                ss.ui_notices = []
                make_the_plan(); st.rerun()
        if ss.changes:
            st.markdown("**Changes in force:** " + " ".join(f":gray-badge[{c.kind} {c.target}]" for c in ss.changes))
            if st.button("Clear changes"):
                ss.changes = []; make_the_plan(); st.rerun()

    # ---------- record ----------
    with st.expander(":material/history: Record (add-only, cannot be edited)", expanded=False):
        if r.get("replay"):
            st.caption("Showing the saved run's record (not stored in the live record).")
            rows = [x.model_dump() for x in r["log"]]
        else:
            st.caption(f"Run {ss.run_id}. The record can be added to, never edited or deleted.")
            rows = dlog.read_rows(ss.run_id)
        if rows:
            st.dataframe(pd.DataFrame(rows)[["time", "who", "step", "decision", "result"]], hide_index=True,
                         width="stretch", height=260)
        if plan.steps:
            st.markdown("**Trace a decision back to its facts**")
            sid = st.selectbox("Step", [s.option_id for s in plan.steps],
                               format_func=lambda i: f"{i}: {next(s.action for s in plan.steps if s.option_id == i)}")
            s = next(x for x in plan.steps if x.option_id == sid)
            giver = {g: x for x in plan.steps for g in x.gives}
            st.markdown(f"- **Proposed by** {DEPTS[s.department]} for {unit_name(s.unit)} at {ZONES.get(s.zone, s.zone)}, "
                        f"minute {s.start} to {s.end}. Reason: {s.reason or '—'}")
            for n in s.needs:
                g = giver.get(n)
                st.markdown(f"- **Waits for** '{n}' ← {g.option_id} ({g.action}), done at minute {g.end}" if g
                            else f"- **Waits for** '{n}' (not made true by any step)")
            for w in r["warnings"]:
                if w.option_id == sid:
                    st.markdown(f"- **Warning:** {w.text}")
            for v in r["verdicts"]:
                if v.option_id == sid or v.result != "pass":
                    st.markdown(f"- **{JUDGE_NAMES.get(v.judge, v.judge)}:** {v.result}. {v.reason}")
            st.markdown("- **Facts this rested on:**")
            st.dataframe(pd.DataFrame([{"fact": f.name, "value": str(f.value), "source": f.source,
                                        "second source": f.second_source or "", "trust": f.label, "time": f.time}
                                       for f in r["facts"]]), hide_index=True, width="stretch")
            if any(f.label == "Low" or f.value == "unknown" for f in r["facts"]):
                st.caption("Facts marked Low or unknown were treated with the safer guess.")
