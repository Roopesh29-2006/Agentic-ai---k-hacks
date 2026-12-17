"""Control room screen.   streamlit run module3_plan/app.py"""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from shared import connect  # noqa: E402
from shared.shapes import FACT_NAMES, Change, Fact, LogRow  # noqa: E402
from module3_plan import log as dlog  # noqa: E402
from module3_plan.api import run_pipeline  # noqa: E402
from module3_plan.pipeline import PLAIN, Caller, compare_plans, load_json, load_result  # noqa: E402

st.set_page_config(page_title="City Control Room", layout="centered", initial_sidebar_state="collapsed")

AREA = load_json("area.json")
ROADS = {r["id"]: r["name"] for r in load_json("roads.json")}
UNITS = {u["id"]: u for u in load_json("units.json")}
ZONES = {z["id"]: z["name"] for z in load_json("zones.json")}
DEPTS = {"police": "Police", "eb": "EB (power)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
DEPT_COLOR = {"police": "#257de0", "eb": "#f47230", "fire_rescue": "#00b894", "flood": "#f2a600"}
PILLS = [("police", "Police", ":material/local_police:"), ("eb", "EB (Electricity)", ":material/bolt:"),
         ("fire_rescue", "Fire & Rescue", ":material/local_fire_department:"), ("flood", "Flood", ":material/flood:"),
         ("more", "More", ":material/more_horiz:")]
URGENCY = ["Low", "Medium", "High", "Critical"]
UNKNOWN = "Don't know"
JUDGE_NAMES = {"safety": "Safety", "feasibility": "Can it be done", "fairness": "Fairness",
               "data_trust": "Trust in the facts", "side_effects": "Side effects"}
MARK = {"pass": "✅ pass", "warn": "⚠️ warn", "block": "⛔ block"}
ACCENT = "#5b4bdb"

ss = st.session_state
ss.setdefault("facts", {})          # ONE list of facts, shared by every form and the report box
ss.setdefault("changes", [])
ss.setdefault("asked", [])
ss.setdefault("guesses", [])        # "Don't know" answers and the safer guess used
ss.setdefault("result", None)
ss.setdefault("run_id", None)
ss.setdefault("approved", None)
ss.setdefault("ui_notices", [])
ss.setdefault("open_form", None)
ss.setdefault("extras", [])         # urgency, attachments, voice notes: kept in the record, not read


# ---------- style ----------
def style():
    active = f".st-key-pill_{ss.open_form} button" if ss.open_form else ".no-active-pill"
    st.markdown(f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="st-"], .stMarkdown, button, input, textarea {{
  font-family: Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] {{ display: none; }}
.block-container {{ max-width: 860px; padding-top: 1.5rem; }}
.hero {{ text-align: center; margin: 3.5rem 0 1.6rem; }}
.hero h1 {{ font-size: 2.6rem; font-weight: 650; letter-spacing: -0.02em; margin: 0; padding: 0; }}
.hero p {{ color: #8a8a8a; font-size: 1rem; margin-top: .35rem; }}
.badges {{ text-align: center; margin: -0.6rem 0 1.2rem; }}
.st-key-composer {{ border: 1px solid rgba(128,128,128,.28); border-radius: 24px; padding: 14px 16px 10px;
  box-shadow: 0 6px 24px rgba(0,0,0,.06); }}
.st-key-composer [data-baseweb="textarea"], .st-key-composer [data-baseweb="base-input"] {{
  border: none !important; background: transparent !important; }}
.st-key-composer textarea {{ font-size: 1.05rem; resize: none; background: transparent; padding-left: 4px; }}
.st-key-composer [data-baseweb="select"] > div {{ border-radius: 999px; border-color: rgba(128,128,128,.28); }}
.st-key-attach button, .st-key-mic button {{ border-radius: 999px; border: 1px solid rgba(128,128,128,.28);
  min-height: 38px; }}
.st-key-send button {{ border-radius: 50%; width: 40px; height: 40px; min-height: 40px; padding: 0;
  background: {ACCENT}; border: none; color: #fff; }}
.st-key-send button:hover {{ filter: brightness(1.1); color: #fff; }}
.st-key-send button:disabled {{ background: rgba(128,128,128,.25); color: #fff; }}
.st-key-pills {{ margin-top: .6rem; }}
[class*="st-key-pill_"] button {{ border-radius: 999px; border: 1px solid rgba(128,128,128,.28);
  padding: .3rem .95rem; min-height: 0; font-size: .92rem; }}
{active} {{ background: {ACCENT}1a; border-color: {ACCENT}; color: {ACCENT}; }}
[class*="st-key-card_"] {{ border: 1px solid rgba(128,128,128,.2); border-radius: 16px; padding: 18px 20px;
  box-shadow: 0 1px 4px rgba(0,0,0,.04); margin-top: .4rem; }}
[class*="st-key-card_"] h3 {{ font-size: 1.05rem; font-weight: 600; padding-top: 0; }}
.st-key-makeplan button {{ border-radius: 999px; padding: .55rem 1.6rem; background: {ACCENT}; border-color: {ACCENT}; }}
.muted {{ color: #8a8a8a; font-size: .9rem; }}
</style>""", unsafe_allow_html=True)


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
    for n in notes:
        st.warning(n, icon="⚠️")


def unit_name(u):
    return UNITS.get(u, {}).get("name", u)


def card(key):
    return st.container(key=f"card_{key}")


def make_the_plan():
    r = run_pipeline(facts_list(), list(ss.changes), ss.get("operator") or "Operator")
    if r["status"] != "refused":
        compare_plans(r)
    ss.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    rows = [LogRow(time=now(), who=f.source, step="fact", decision=f"{f.name}={f.value}",
                   inputs=[x for x in (f.second_source,) if x], result=f"label {f.label}") for f in facts_list()]
    rows += [LogRow(time=now(), who="operator note", step="don't know", decision=g) for g in ss.guesses]
    rows += [LogRow(time=now(), who=ss.get("operator") or "operator", step="report extra", decision=e,
                    result="kept with the record, not read automatically") for e in ss.extras]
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
    for k in ("facts", "changes", "asked", "guesses", "result", "run_id", "approved", "ui_notices", "open_form",
              "extras", "report"):
        ss.pop(k, None)


style()

# ---------- top bar: operator, replay, start over ----------
with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", key="topbar"):
    st.text_input("Operator name", key="operator", placeholder="Operator name (needed to approve)",
                  label_visibility="collapsed", width=260)
    replay_clicked = st.button("▶ Replay a saved run (recorded, not live)", key="replay")
    st.button("Start over", key="restart", on_click=start_over, type="tertiary")
if replay_clicked:
    play_replay()

# ---------- hero ----------
st.markdown('<div class="hero"><h1>What\'s the emergency?</h1>'
            '<p>City Control Room - coordinated response</p></div>', unsafe_allow_html=True)
fake = [n for n, s in connect.status().items() if s == "FAKE"]
if fake:
    st.markdown('<div class="badges">' + " ".join(f":orange-badge[SAMPLE: {PLAIN.get(n, n)}]" for n in fake)
                + "</div>", unsafe_allow_html=True)
    st.caption("Parts marked SAMPLE are not connected yet and give sample answers. Sample answers are not real results.")
else:
    st.markdown('<div class="badges">:green-badge[Every part is connected]</div>', unsafe_allow_html=True)
show_notices(ss.ui_notices)

# ---------- the input box ----------
with st.container(key="composer"):
    report = st.text_area("Describe the incident", key="report", placeholder="Describe the incident...",
                          label_visibility="collapsed", height=110)
    with st.container(horizontal=True, vertical_alignment="center", key="composer_bar"):
        with st.popover("", icon=":material/add:", key="attach", help="Attach files"):
            files = st.file_uploader("Attach photos or documents", accept_multiple_files=True, key="files")
            st.caption("Attachments are kept with the record. They are not read automatically.")
        st.space("stretch")
        urgency = st.selectbox("Urgency", URGENCY, index=1, key="urgency", label_visibility="collapsed", width=130)
        with st.popover("", icon=":material/mic:", key="mic", help="Record a voice note"):
            voice = st.audio_input("Voice note", key="voice")
            st.caption("Voice notes are kept with the record. They are not turned into text yet.")
        send = st.button("", icon=":material/arrow_upward:", key="send", help="Send the report")

if send and not (report or "").strip():
    st.toast("Describe the incident first.")
elif send:
    call = Caller()
    new = call("read_report", report, facts_list())
    for f in new:
        ss.facts[f.name] = f
    ss.ui_notices = list(call.notices)
    if "read_report" in call.samples_used:
        ss.ui_notices.append("The report reader is not connected yet: the facts added are a SAMPLE, not read from your text.")
    ss.extras.append(f"urgency: {urgency}")
    for fl in files or []:
        ss.extras.append(f"attachment: {fl.name}")
        ss.ui_notices.append(f"Attachment '{fl.name}' is kept with the record but was not read.")
    if voice is not None:
        ss.extras.append("voice note recorded")
        ss.ui_notices.append("The voice note is kept with the record but was not turned into text.")
    st.rerun()

# ---------- department pills ----------
with st.container(horizontal=True, horizontal_alignment="center", key="pills"):
    for k, label, icon in PILLS:
        if st.button(label, icon=icon, key=f"pill_{k}"):
            ss.open_form = None if ss.open_form == k else k
            st.rerun()


def common_fields(dept):
    """Place, blocked roads by name, manpower and notes: in every department form."""
    place = st.selectbox("Place", AREA["places"], key=f"{dept}_place",
                         index=AREA["places"].index(fact_value("place")) if fact_value("place") in AREA["places"] else 0)
    cur = fact_value("closed_roads") if isinstance(fact_value("closed_roads"), list) else []
    roads = st.multiselect("Blocked roads", list(ROADS), default=[r for r in cur if r in ROADS],
                           format_func=lambda r: ROADS[r], key=f"{dept}_roads")
    c1, c2 = st.columns([1, 2])
    cur_mp = fact_value(f"{dept}_manpower")
    manpower = c1.number_input("Manpower on hand", min_value=0, step=1, key=f"{dept}_mp",
                               value=int(cur_mp) if isinstance(cur_mp, int) else None,
                               placeholder="not given")
    notes = c2.text_input("Notes", key=f"{dept}_notes_in", value=fact_value(f"{dept}_notes") or "")
    return place, roads, manpower, notes


def save_common(dept, src, place, roads, manpower, notes):
    set_fact("place", place, src)
    ss.facts["closed_roads"] = Fact(name="closed_roads", value=roads, source=src, time=now())
    if manpower is not None:
        set_fact(f"{dept}_manpower", int(manpower), src)
    if notes.strip():
        set_fact(f"{dept}_notes", notes.strip(), src)
    update_supported()


form = ss.open_form
if form:
    with card(f"form_{form}"):
        if form == "police":
            with st.form("police"):
                st.markdown("### Police")
                common = common_fields("police")
                crowd = pick("Crowd at the scene?", ["yes", "no"], fact_value("crowd"), "f_crowd")
                if st.form_submit_button("Save police facts", type="primary"):
                    save_common("police", "police form", *common)
                    set_fact("crowd", crowd, "police form")
                    st.toast("Police facts saved")
        elif form == "eb":
            with st.form("eb"):
                st.markdown("### EB (Electricity)")
                common = common_fields("eb")
                line = pick("Power line", ["live", "off"], fact_value("power_line"), "f_line")
                hosp = pick("Is a hospital on the same line?", ["yes", "no"], fact_value("hospital_on_line"), "f_hosp")
                backup = pick("Hospital backup power", ["confirmed", "failed"], fact_value("hospital_backup"), "f_backup")
                if st.form_submit_button("Save EB facts", type="primary"):
                    save_common("eb", "EB form", *common)
                    set_fact("power_line", line, "EB form")
                    set_fact("hospital_on_line", hosp, "EB form")
                    set_fact("hospital_backup", backup, "EB form")
                    st.toast("EB facts saved")
        elif form == "fire_rescue":
            with st.form("fire"):
                st.markdown("### Fire & Rescue")
                common = common_fields("fire_rescue")
                kind = st.selectbox("Incident type", AREA["incident_types"],
                                    index=AREA["incident_types"].index(fact_value("incident_type"))
                                    if fact_value("incident_type") in AREA["incident_types"] else 0)
                inside = pick("People inside?", ["yes", "no"], fact_value("people_inside"), "f_inside")
                inj_unknown = st.checkbox("Number injured not known", value=not known("injured"))
                injured = st.number_input("Number injured", min_value=0, step=1,
                                          value=int(fact_value("injured")) if known("injured") else 0)
                if st.form_submit_button("Save fire and rescue facts", type="primary"):
                    save_common("fire_rescue", "fire and rescue form", *common)
                    set_fact("incident_type", kind, "fire and rescue form")
                    set_fact("people_inside", inside, "fire and rescue form")
                    set_fact("injured", "unknown" if inj_unknown else int(injured), "fire and rescue form")
                    update_supported()
                    st.toast("Fire and rescue facts saved")
        elif form == "flood":
            with st.form("flood"):
                st.markdown("### Flood")
                common = common_fields("flood")
                depth = pick("Water depth", ["dry", "ankle", "knee"], fact_value("water_depth"), "f_depth")
                rising = pick("Water rising?", ["yes", "no"], fact_value("water_rising"), "f_rising")
                if st.form_submit_button("Save flood facts", type="primary"):
                    save_common("flood", "flood form", *common)
                    set_fact("water_depth", depth, "flood form")
                    set_fact("water_rising", rising, "flood form")
                    st.toast("Flood facts saved")
        else:
            with st.form("more"):
                st.markdown("### Any other fact")
                st.caption("Add or correct one fact by hand.")
                name = st.selectbox("Fact", [n for n in FACT_NAMES if n not in ("closed_roads", "supported")],
                                    format_func=lambda n: f"{n.replace('_', ' ')}  ({FACT_NAMES[n]})")
                value = st.text_input("Value (leave empty for “don't know”)")
                if st.form_submit_button("Save this fact", type="primary"):
                    v = value.strip() or "unknown"
                    set_fact(name, int(v) if v.isdigit() else v, "operator")
                    update_supported()
                    st.toast("Fact saved")

if fact_value("supported") == "no":
    st.error(AREA["refuse_text"], icon="⛔")

# ---------- one quick question at a time ----------
if ss.facts and fact_value("supported") != "no":
    call = Caller()
    q = call("next_question", facts_list())
    if q is not None and q.fact not in ss.asked:
        with card("question"):
            st.markdown(f"**Quick question** · from {DEPTS.get(q.asked_by, q.asked_by)}")
            st.markdown(q.text)
            if "next_question" in call.samples_used:
                st.caption("Sample question: the question part is not connected yet.")
            answers = dict(q.answers)
            if q.answers and UNKNOWN not in answers:
                answers[UNKNOWN] = "unknown"
            if answers:
                with st.container(horizontal=True):
                    for label, value in answers.items():
                        if st.button(label, key=f"q_{q.fact}_{label}"):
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

# ---------- facts so far + make the plan ----------
if ss.facts:
    with card("facts"):
        st.markdown("### Facts so far")
        st.dataframe(pd.DataFrame([{"fact": f.name, "value": ", ".join(ROADS.get(x, x) for x in f.value)
                                    if isinstance(f.value, list) else str(f.value), "source": f.source,
                                    "second source": f.second_source or "", "trust": f.label, "time": f.time}
                                   for f in facts_list()]), hide_index=True, width="stretch")

ready = known("incident_type") and known("place") and fact_value("supported") != "no"
with st.container(horizontal=True, horizontal_alignment="center"):
    clicked = st.button("Make the plan", type="primary", disabled=not ready, key="makeplan")
if not ready:
    st.markdown('<p class="muted" style="text-align:center">“Make the plan” works once the incident type and '
                'the place are known. Use the report box or a department button above.</p>', unsafe_allow_html=True)
if clicked:
    with st.spinner("Working out a safe order…"):
        make_the_plan()

# ---------- results ----------
r = ss.result
if r:
    if r.get("replay"):
        st.info(f"REPLAY of a saved run (recorded {r.get('saved_at', '?')}). This is not live. {r.get('about', '')}",
                icon="▶")
    show_notices(r["notices"])
    plan = r["plan"]

    with card("status"):
        if r["status"] == "refused":
            st.error(r["message"], icon="⛔")
        elif r["status"] == "hold":
            st.error("No safe plan. " + r["message"], icon="⛔")
            st.markdown("**Order to every unit: hold at your waiting point.**")
            st.dataframe(pd.DataFrame([{"unit": h["name"], "wait at": h["waiting_point"]} for h in r["hold"]]),
                         hide_index=True, width="stretch")
            if plan.problems:
                st.markdown("**Why:**")
                for p in plan.problems:
                    st.markdown(f"- {p}")
        else:
            st.success(f"{r['message']} Last person out at minute {plan.last_person_out}"
                       + (f" ({ZONES.get(plan.worst_zone, plan.worst_zone)})." if plan.worst_zone else "."), icon="✅")
            for p in plan.problems:
                st.caption("Note: " + p)

    if r["status"] != "refused":
        with card("timeline"):
            st.markdown("### Timeline")
            if plan.steps:
                rows = [{"unit": unit_name(s.unit), "department": DEPTS[s.department], "step": s.option_id,
                         "what": s.action, "where": ZONES.get(s.zone, s.zone), "start": s.start, "end": s.end,
                         "waits for": ", ".join(s.needs) or "nothing"} for s in plan.steps]
                df = pd.DataFrame(rows)
                order = list(dict.fromkeys(df["unit"]))
                chart = alt.Chart(df).mark_bar(cornerRadius=4, height=16).encode(
                    x=alt.X("start:Q", title="Minutes after the report"), x2="end:Q",
                    y=alt.Y("unit:N", sort=order, title=None),
                    color=alt.Color("department:N", scale=alt.Scale(domain=list(DEPTS.values()),
                                                                     range=list(DEPT_COLOR.values())),
                                    legend=alt.Legend(orient="top", title=None)),
                    tooltip=["step", "what", "where", "start", "end", "waits for"])
                labels = alt.Chart(df).mark_text(align="left", dx=4, fontSize=11).encode(
                    x="end:Q", y=alt.Y("unit:N", sort=order), text="step:N")
                st.altair_chart((chart + labels).properties(height=40 * len(order) + 40), width="stretch")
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

        with card("warnings"):
            st.markdown("### Warnings")
            if not r["warnings"]:
                st.caption("No knock-on effects found.")
            for w in r["warnings"]:
                st.warning(f"**{w.option_id}**: {w.text}\n\nChain: {' → '.join(w.chain)}"
                           + (f"\n\nFix: wait for '{w.fix_need}'" if w.fix_need else "")
                           + ("\n\n(No data about part of this chain.)" if w.no_data else ""), icon="⚡")

        with card("judges"):
            st.markdown("### Judges' verdicts")
            cols = st.columns(max(len(r["verdicts"]), 1))
            for col, v in zip(cols, r["verdicts"]):
                col.markdown(f"**{JUDGE_NAMES.get(v.judge, v.judge)}**")
                col.markdown(MARK[v.result] + (f" `{v.option_id}`" if v.option_id else ""))
                col.caption(v.reason)

        with card("first_try"):
            st.markdown("### First try and what changed")
            hist = r["history"]
            if len(hist) < 2:
                st.caption("The first try was not blocked." if hist else "No tries were made.")
            else:
                first, last = hist[0], hist[-1]
                st.markdown(f"**Try 1 was blocked.** Tries made: {r['tries']}.")
                for v in first["verdicts"]:
                    if v.result == "block":
                        st.error(f"{JUDGE_NAMES.get(v.judge, v.judge)} blocked **{v.option_id}**: {v.reason}", icon="⛔")
                before = {p.option_id for p in first["proposals"]}
                after = {p.option_id for p in last["proposals"]}
                st.markdown(f"**Rejected:** {', '.join(r['rejected']) or 'nothing'}  \n"
                            f"**Taken out:** {', '.join(sorted(before - after)) or 'nothing'}  \n"
                            f"**Brought in:** {', '.join(sorted(after - before)) or 'nothing'}")
                for h in hist:
                    for n in h["fix_notes"]:
                        st.caption(f"Try {h['try']}: {n}")

    # ---- approve and ask for a change ----
    with card("approve"):
        st.markdown("### Approve or ask for a change")
        op = (ss.get("operator") or "").strip()
        if r["status"] == "refused":
            st.caption("Nothing to approve: this incident is outside the demo area.")
        elif ss.approved:
            st.success(f"Approved by {ss.approved['by']} at {ss.approved['at']}.", icon="✅")
        elif r.get("replay"):
            st.caption("A replay cannot be approved. Make a live plan to approve.")
        elif r["status"] != "ok":
            st.caption("Nothing to approve: there is no safe plan.")
        else:
            if not op:
                st.caption("Type your name at the top of the page to approve.")
            if st.button(f"Approve this plan as {op or '…'}", type="primary", disabled=not op, key="approve_btn"):
                ss.approved = {"by": op, "at": now()}
                dlog.add_row(ss.run_id, LogRow(time=now(), who=op, step="approve", decision="approved",
                                               inputs=[s.option_id for s in plan.steps],
                                               result=f"last person out at minute {plan.last_person_out}"))
                st.rerun()

        st.divider()
        with st.form("change_text"):
            text = st.text_input("Say what changed", placeholder="Police team 1 is not available")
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
        c1, c2, c3 = st.columns([2, 2, 1.2], vertical_alignment="bottom")
        k = c1.selectbox("Change", list(kinds), format_func=kinds.get, key="chg_kind")
        t = c2.selectbox("Which one", list(targets[k]), format_func=targets[k].get, key=f"chg_target_{k}")
        if c3.button("Apply this change", disabled=t is None):
            ss.changes.append(Change(kind=k, target=t, note=f"picked by {ss.get('operator') or 'operator'}"))
            ss.ui_notices = []
            make_the_plan(); st.rerun()
        if ss.changes:
            st.markdown("**Changes in force:** " + "; ".join(f"{c.kind} {c.target}" for c in ss.changes))
            if st.button("Clear changes"):
                ss.changes = []; make_the_plan(); st.rerun()

    # ---- record ----
    with card("record"):
        st.markdown("### Record")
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

    # ---- ours vs departments alone ----
    if r["status"] != "refused":
        with card("compare"):
            st.markdown("### Our plan vs departments alone")
            c = r.get("compare")
            if c:
                ours = c["ours"] or {}
                st.dataframe(pd.DataFrame([
                    {"measure": "People sent into an unsafe zone", "our plan": ours.get("unsafe_entries"),
                     "departments alone": c["alone"]["unsafe_entries"]},
                    {"measure": "Last person out (minute)", "our plan": ours.get("last_person_out"),
                     "departments alone": c["alone"]["last_person_out"] or "never (blocked)"},
                    {"measure": "Longest wait (minutes)", "our plan": ours.get("worst_wait"),
                     "departments alone": c["alone"]["worst_wait"] or "never (blocked)"},
                ]).astype(str), hide_index=True, width="stretch")
                show_notices(c["notes"])
