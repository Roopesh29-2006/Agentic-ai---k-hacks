"""Control room screen.   streamlit run module3_plan/app.py"""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import html  # noqa: E402

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from shared import connect  # noqa: E402
from shared.shapes import Change, Fact, LogRow  # noqa: E402
from module3_plan import log as dlog  # noqa: E402
from module3_plan.api import run_pipeline  # noqa: E402
from module3_plan.pipeline import PLAIN, Caller, compare_plans, load_json, load_result  # noqa: E402

st.set_page_config(page_title="City emergency control room", layout="wide")
ACCENT = "#5b4bdb"

st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, .stApp, .stMarkdown, button, input, textarea, [data-testid="stWidgetLabel"] {
  font-family: Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.block-container { padding-top: 2rem; padding-bottom: 4rem; max-width: 1200px; }
h1 { font-weight: 700; letter-spacing: -0.02em; }
h2, h3 { font-weight: 600; letter-spacing: -0.01em; margin-top: 1.4rem; }
[data-testid="stCaptionContainer"] { color: #7a7a85; }

/* sidebar */
[data-testid="stSidebar"] { border-right: 1px solid rgba(128,128,128,.18); }
[data-testid="stSidebar"] h2 { font-size: 1.05rem; text-transform: uppercase; letter-spacing: .06em; color: #7a7a85; }
[data-testid="stSidebar"] h3 { font-size: 1rem; margin: 0 0 .4rem; padding-top: 0; }

/* report box, forms, cards */
[data-testid="stTextArea"] textarea { border-radius: 14px; font-size: 1rem; }
[data-testid="stTextArea"] [data-baseweb="textarea"] { border-radius: 14px; box-shadow: 0 2px 10px rgba(0,0,0,.05); }
[data-testid="stForm"] { border: 1px solid rgba(128,128,128,.2); border-radius: 14px; padding: 1rem 1rem .6rem;
  box-shadow: 0 1px 6px rgba(0,0,0,.05); margin-bottom: .8rem; }
[data-testid="stTabs"] { border: 1px solid rgba(128,128,128,.2); border-radius: 16px; padding: .4rem 1.2rem 1.2rem;
  box-shadow: 0 2px 12px rgba(0,0,0,.05); }
[data-testid="stAlert"] > div { border-radius: 12px; }
[data-testid="stDataFrame"] { border-radius: 12px; overflow: hidden; border: 1px solid rgba(128,128,128,.15); }
[data-testid="stExpander"] details { border-radius: 12px; }

/* buttons */
.stButton button, [data-testid="stFormSubmitButton"] button { border-radius: 999px; padding: .4rem 1.1rem;
  font-weight: 500; border: 1px solid rgba(128,128,128,.3); transition: all .15s ease; }
.stButton button:hover, [data-testid="stFormSubmitButton"] button:hover { border-color: ACCENT; color: ACCENT; }
button[kind="primary"], [data-testid="stBaseButton-primary"] { background: ACCENT !important; border-color: ACCENT !important;
  color: #fff !important; box-shadow: 0 2px 8px rgba(91,75,219,.25); }
button[kind="primary"]:hover, [data-testid="stBaseButton-primary"]:hover { filter: brightness(1.08); color: #fff !important; }
button:disabled, button[kind="primary"]:disabled { opacity: .45; box-shadow: none; }

/* timeline step list */
.steps { display: flex; flex-direction: column; gap: 6px; margin: .4rem 0 .8rem; }
.step { display: grid; grid-template-columns: 96px 1fr; gap: 14px; align-items: start; padding: 10px 14px;
  border: 1px solid rgba(128,128,128,.18); border-radius: 12px; }
.step .when { font-variant-numeric: tabular-nums; font-weight: 600; font-size: .92rem; padding-top: 1px; }
.step .when small { display: block; font-weight: 400; color: #7a7a85; font-size: .78rem; }
.step .what { font-weight: 500; }
.step .meta { color: #7a7a85; font-size: .85rem; margin-top: 2px; }
.step .dept { display: inline-flex; align-items: center; gap: 6px; font-size: .82rem; margin-right: 10px; }
.step .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
.step code { font-size: .78rem; }
</style>""".replace("ACCENT", ACCENT), unsafe_allow_html=True)

AREA = load_json("area.json")
ROADS = {r["id"]: r["name"] for r in load_json("roads.json")}
UNITS = {u["id"]: u for u in load_json("units.json")}
ZONES = {z["id"]: z["name"] for z in load_json("zones.json")}
DEPTS = {"police": "Police", "eb": "EB (power)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
DEPT_COLOR = {"police": "#257de0", "eb": "#f47230", "fire_rescue": "#00b894", "flood": "#f2a600"}
UNKNOWN = "Don't know"
JUDGE_NAMES = {"safety": "Safety", "feasibility": "Can it be done", "fairness": "Fairness",
               "data_trust": "Trust in the facts", "side_effects": "Side effects"}
MARK = {"pass": ":green-badge[✅ pass]", "warn": ":orange-badge[⚠️ warn]", "block": ":red-badge[⛔ block]"}

ss = st.session_state
ss.setdefault("facts", {})          # ONE list of facts, shared by the forms and the report box
ss.setdefault("changes", [])
ss.setdefault("asked", [])
ss.setdefault("guesses", [])        # "Don't know" answers and the safer guess used
ss.setdefault("result", None)
ss.setdefault("run_id", None)
ss.setdefault("approved", None)
ss.setdefault("ui_notices", [])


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
        badge = ":red-badge[FALLBACK]" if "failed" in n else ":orange-badge[SAMPLE]" if "sample" in n.lower() else ":orange-badge[NOTICE]"
        st.warning(f"{badge} {n}", icon="⚠️")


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


# ---------- sidebar: operator, sample badges, four quick forms, replay ----------
with st.sidebar:
    st.text_input("Operator name", key="operator", placeholder="Your name (needed to approve)")

    fake = [n for n, s in connect.status().items() if s == "FAKE"]
    if fake:
        st.markdown("**Still using sample answers:**")
        st.markdown(" ".join(f":orange-badge[SAMPLE: {PLAIN.get(n, n)}]" for n in fake))
    else:
        st.markdown(":green-badge[Every part is connected]")

    st.header("Quick forms")
    st.caption("These work on their own. They fill the same list of facts as the report box.")

    with st.form("police"):
        st.subheader(":material/local_police: Police")
        place = st.selectbox("Place", AREA["places"],
                             index=AREA["places"].index(fact_value("place")) if fact_value("place") in AREA["places"] else 0)
        cur_roads = fact_value("closed_roads") if isinstance(fact_value("closed_roads"), list) else []
        roads = st.multiselect("Blocked roads", list(ROADS), default=[r for r in cur_roads if r in ROADS],
                               format_func=lambda r: ROADS[r])
        crowd = pick("Crowd at the scene?", ["yes", "no"], fact_value("crowd"), "f_crowd")
        if st.form_submit_button("Save police facts"):
            set_fact("place", place, "police form")
            ss.facts["closed_roads"] = Fact(name="closed_roads", value=roads, source="police form", time=now())
            set_fact("crowd", crowd, "police form")
            update_supported()

    with st.form("eb"):
        st.subheader(":material/bolt: EB (power)")
        line = pick("Power line", ["live", "off"], fact_value("power_line"), "f_line")
        hosp = pick("Is a hospital on the same line?", ["yes", "no"], fact_value("hospital_on_line"), "f_hosp")
        backup = pick("Hospital backup power", ["confirmed", "failed"], fact_value("hospital_backup"), "f_backup")
        if st.form_submit_button("Save EB facts"):
            set_fact("power_line", line, "EB form")
            set_fact("hospital_on_line", hosp, "EB form")
            set_fact("hospital_backup", backup, "EB form")

    with st.form("fire"):
        st.subheader(":material/local_fire_department: Fire and Rescue")
        kind = st.selectbox("Incident type", AREA["incident_types"],
                            index=AREA["incident_types"].index(fact_value("incident_type"))
                            if fact_value("incident_type") in AREA["incident_types"] else 0)
        inside = pick("People inside?", ["yes", "no"], fact_value("people_inside"), "f_inside")
        inj_unknown = st.checkbox("Number injured not known", value=not known("injured"))
        injured = st.number_input("Number injured", min_value=0, step=1,
                                  value=int(fact_value("injured")) if known("injured") else 0)
        if st.form_submit_button("Save fire and rescue facts"):
            set_fact("incident_type", kind, "fire and rescue form")
            set_fact("people_inside", inside, "fire and rescue form")
            set_fact("injured", "unknown" if inj_unknown else int(injured), "fire and rescue form")
            update_supported()

    with st.form("flood"):
        st.subheader(":material/flood: Flood")
        depth = pick("Water depth", ["dry", "ankle", "knee"], fact_value("water_depth"), "f_depth")
        rising = pick("Water rising?", ["yes", "no"], fact_value("water_rising"), "f_rising")
        if st.form_submit_button("Save flood facts"):
            set_fact("water_depth", depth, "flood form")
            set_fact("water_rising", rising, "flood form")

    st.divider()
    if st.button("▶ REPLAY a saved run (recorded, not live)", width="stretch"):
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
    if st.button("Start over", width="stretch"):
        for k in ("facts", "changes", "asked", "guesses", "result", "run_id", "approved", "ui_notices"):
            del ss[k]
        st.rerun()


# ---------- main area ----------
st.title("City emergency control room")
st.caption(f"{AREA['name']}. All times and units are invented.")
if fake:
    st.info(":orange-badge[SAMPLE] Some parts are not connected yet and give sample answers: "
            + ", ".join(PLAIN.get(n, n) for n in fake) + ". Sample answers are not real results.", icon="ℹ️")
show_notices(ss.ui_notices)

# Report box
st.subheader("1. What happened?")
report = st.text_area("Type or paste the report", placeholder="Fire in two houses near River Road, 7 people burnt")
if st.button("Read the report", disabled=not report.strip()):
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

# One quick question at a time
if ss.facts and fact_value("supported") != "no":
    call = Caller()
    q = call("next_question", facts_list())
    if q is not None and q.fact not in ss.asked:
        st.markdown(f"**Quick question** (from {DEPTS.get(q.asked_by, q.asked_by)}): {q.text}")
        if "next_question" in call.samples_used:
            st.caption("Sample question: the question part is not connected yet.")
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

# Facts table
st.subheader("2. Facts so far")
if ss.facts:
    st.dataframe(pd.DataFrame([{"fact": f.name, "value": ", ".join(ROADS.get(x, x) for x in f.value)
                                if isinstance(f.value, list) else f.value, "source": f.source,
                                "second source": f.second_source or "", "trust": f.label, "time": f.time}
                               for f in facts_list()]), hide_index=True, width="stretch")
else:
    st.caption("No facts yet. Use the quick forms on the left, or the report box.")

# Make the plan
st.subheader("3. Plan")
ready = known("incident_type") and known("place") and fact_value("supported") != "no"
if not ready:
    st.caption("“Make the plan” works once the incident type and the place are known.")
if st.button("Make the plan", type="primary", disabled=not ready):
    with st.spinner("Working out a safe order…"):
        make_the_plan()

r = ss.result
if r:
    if r.get("replay"):
        st.info(f"REPLAY of a saved run (recorded {r.get('saved_at', '?')}). This is not live. {r.get('about', '')}",
                icon="▶")
    show_notices(r["notices"])
    if r["status"] == "refused":
        st.error(r["message"], icon="⛔")
    elif r["status"] == "hold":
        st.error("No safe plan. " + r["message"], icon="⛔")
        st.markdown("**Order to every unit: hold at your waiting point.**")
        st.dataframe(pd.DataFrame([{"unit": h["name"], "wait at": h["waiting_point"]} for h in r["hold"]]),
                     hide_index=True, width="stretch")
        if r["plan"].problems:
            st.markdown("**Why:**")
            for p in r["plan"].problems:
                st.markdown(f"- {p}")
    else:
        plan = r["plan"]
        st.success(f"{r['message']} Last person out at minute {plan.last_person_out}"
                   + (f" ({ZONES.get(plan.worst_zone, plan.worst_zone)})." if plan.worst_zone else "."), icon="✅")
        for p in plan.problems:
            st.caption("Note: " + p)

    if r["status"] != "refused":
        tab_time, tab_warn, tab_judge, tab_first, tab_compare = st.tabs(
            ["Timeline", "Warnings", "Judges", "First try and what changed", "Ours vs departments alone"])

        with tab_time:
            plan = r["plan"]
            if plan.steps:
                rows = [{"unit": unit_name(s.unit), "department": DEPTS[s.department], "step": s.option_id,
                         "what": s.action, "where": ZONES.get(s.zone, s.zone), "start": s.start, "end": s.end,
                         "waits for": ", ".join(s.needs) or "nothing"} for s in plan.steps]
                df = pd.DataFrame(rows)
                e = html.escape
                items = "".join(
                    f'<div class="step"><div class="when">min {s.start}–{s.end}<small>{s.end - s.start} min</small></div>'
                    f'<div><div class="what">{e(s.action)}</div>'
                    f'<div class="meta"><span class="dept"><span class="dot" style="background:{DEPT_COLOR[s.department]}">'
                    f'</span>{e(DEPTS[s.department])}</span>{e(unit_name(s.unit))} · {e(ZONES.get(s.zone, s.zone))} · '
                    f'<code>{e(s.option_id)}</code></div>'
                    f'<div class="meta">Waits for: {e(", ".join(s.needs) or "nothing")}</div></div></div>'
                    for s in plan.steps)
                st.markdown(f'<div class="steps">{items}</div>', unsafe_allow_html=True)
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

        with tab_warn:
            if not r["warnings"]:
                st.caption("No knock-on effects found.")
            for w in r["warnings"]:
                st.warning(f":orange-badge[Warning] **{w.option_id}**: {w.text}\n\nChain: {' → '.join(w.chain)}"
                           + (f"\n\nFix: wait for '{w.fix_need}'" if w.fix_need else "")
                           + ("\n\n(No data about part of this chain.)" if w.no_data else ""), icon="⚡")

        with tab_judge:
            cols = st.columns(max(len(r["verdicts"]), 1))
            for col, v in zip(cols, r["verdicts"]):
                col.markdown(f"**{JUDGE_NAMES.get(v.judge, v.judge)}**")
                col.markdown(MARK[v.result] + (f" `{v.option_id}`" if v.option_id else ""))
                col.caption(v.reason)

        with tab_first:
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
                st.markdown(f"**Rejected:** {', '.join(r['rejected']) or 'nothing'}")
                st.markdown(f"**Taken out:** {', '.join(sorted(before - after)) or 'nothing'}  \n"
                            f"**Brought in:** {', '.join(sorted(after - before)) or 'nothing'}")
                for h in hist:
                    for n in h["fix_notes"]:
                        st.caption(f"Try {h['try']}: {n}")

        with tab_compare:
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

        # Approve
        st.subheader("4. Approve")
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
            if st.button(f"Approve this plan as {op or '…'}", type="primary", disabled=not op):
                ss.approved = {"by": op, "at": now()}
                dlog.add_row(ss.run_id, LogRow(time=now(), who=op, step="approve", decision="approved",
                                               inputs=[s.option_id for s in r["plan"].steps],
                                               result=f"last person out at minute {r['plan'].last_person_out}"))
                st.rerun()

    # Ask for a change
    st.subheader("5. Ask for a change")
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
    c1, c2, c3 = st.columns([2, 2, 1])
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

    # Record view
    st.subheader("6. Record")
    if r.get("replay"):
        st.caption("Showing the saved run's record (not stored in the live record).")
        rows = [x.model_dump() for x in r["log"]]
    else:
        st.caption(f"Run {ss.run_id}. The record can be added to, never edited or deleted.")
        rows = dlog.read_rows(ss.run_id)
    if rows:
        st.dataframe(pd.DataFrame(rows)[["time", "who", "step", "decision", "result"]], hide_index=True,
                     width="stretch", height=260)
    plan = r["plan"]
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
