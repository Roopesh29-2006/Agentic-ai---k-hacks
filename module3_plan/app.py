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
from module3_plan import live_view  # noqa: E402
from module3_plan import log as dlog  # noqa: E402
from module3_plan import report as rpt  # noqa: E402
from module3_plan.api import run_pipeline  # noqa: E402
from module3_plan.pipeline import PLAIN, Caller, another_plan, compare_plans, load_json, load_result  # noqa: E402
from module2_city.cascades import describe as chain_words  # noqa: E402  (a warning's chain with owners)

st.set_page_config(page_title="City Response Control Room", page_icon="🚨", layout="wide",
                   initial_sidebar_state="collapsed")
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
ss.setdefault("view", "report")     # which screen is open: report, plan, map, agents, phones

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
    ss.result, ss.approved, ss.view = r, None, "plan"
    ss["playing"], ss["line_minute"], ss["station"] = False, 0, "all"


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
    ss.result, ss.approved, ss.run_id, ss.view = r, None, None, "plan"
    ss["playing"], ss["line_minute"], ss["station"] = False, 0, "all"


def start_over():
    for k in ("facts", "changes", "asked", "guesses", "result", "run_id", "approved", "ui_notices", "reports", "view", "ops"):
        ss.pop(k, None)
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
NAMES = {u: v["name"] for u, v in UNITS.items()}
try:                                        # the phone board (Rohit): shown as soon as board.py exists
    from module3_plan import board
except ImportError:
    board = None

NICE = {"incident_type": "Incident", "place": "Place", "people_inside": "People trapped / inside", "injured": "Injured",
        "power_line": "Power line", "water_depth": "Water depth", "water_rising": "Water rising",
        "hospital_on_line": "Hospital on the line", "hospital_backup": "Hospital backup power",
        "closed_roads": "Roads blocked", "crowd": "Crowd", "fuel_leak": "Fuel leak / smoke", "gas_smell": "Smell of gas",
        "aftershocks": "Aftershocks", "slope_moving": "Slope still moving", "gas_shut": "Gas shut off"}


def ready():
    return known("incident_type") and known("place") and fact_value("supported") != "no"


def why_not(r):
    """Why this plan cannot be approved, or None when it can."""
    if not r or r["status"] != "ok":
        return "There is no safe plan to approve."
    if r.get("replay"):
        return "A replay cannot be approved. Make a live plan first."
    if r.get("samples_used"):
        return "Part of this result is sample data, so it cannot be approved."
    return None


def go(view):
    ss.view = view
    ss["playing"] = False


def ask(what):
    ss["_do"] = what


def read_the_report(text):
    call = Caller()
    new = call("read_report", text, facts_list())
    for f in new:
        ss.facts[f.name] = f
    so_far = fact_value("report_text")
    ss.facts["report_text"] = Fact(name="report_text", value=f"{so_far}\n{text}" if known("report_text") else text,
                                   source="operator", time=now(), label="High")
    try:
        from module1_think.questions import heard
        for f in heard(text, facts_list()):
            ss.facts[f.name] = f
    except Exception as ex:
        call.notices.append(f"extra facts from the words failed: {ex}")
    ss.reports = ss.reports + [text]
    ss.result = ss.approved = None        # the facts changed: an old plan no longer fits
    ss.ui_notices = list(call.notices)
    if "read_report" in call.samples_used:
        ss.ui_notices.append("The report reader is not connected yet: the facts added are a SAMPLE, not read from your text.")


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
            st.caption(f"Chain: {chain_words(w.chain)}" + (f" · Fix: wait for '{w.fix_need}'" if w.fix_need else "")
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



# ---------- approve and change: short pop-ups ----------
def _approve():
    """Runs before the page is drawn, so the operator name can still be filled in."""
    who = (ss.get("approve_name") or "").strip()
    if not who or why_not(ss.result) or ss.approved:
        return
    ss["operator"] = who
    ss.approved = {"by": who, "at": now()}
    plan = ss.result["plan"]
    dlog.add_row(ss.run_id, LogRow(time=now(), who=who, step="approve", decision="approved",
                                   inputs=[s.option_id for s in plan.steps],
                                   result=f"last person out at minute {plan.last_person_out}"))
    ss["_toast"] = f"Plan approved by {who}"


@st.dialog("Approve this plan?", width="large")
def approve_dialog():
    plan = ss.result["plan"]
    warn = [v for v in ss.result["verdicts"] if v.result == "warn"]
    left, right = st.columns([1.35, 1], gap="large")
    with left:
        if warn:
            st.markdown(f"#### Read before you approve ({len(warn)})")
            st.markdown('<div class="warnings">' + "".join(
                f"<p><b>{e(JUDGE_NAMES.get(v.judge, v.judge))}.</b> {e(live_view.plain(v.reason))}</p>" for v in warn) + "</div>",
                unsafe_allow_html=True)
        else:
            st.markdown("Every check passed with no warnings.")
    with right:
        st.markdown(f"**{len(plan.steps)} jobs for {len({s.unit for s in plan.steps})} teams.** "
                    f"The last person should be out by minute {plan.last_person_out}.")
        st.text_input("Your name", value=(ss.get("operator") or "").strip(), key="approve_name")
        if st.button("Approve plan", type="primary", key="approve", icon=":material/check:", width="stretch", on_click=_approve):
            if ss.approved:
                st.rerun()
            st.error("Type your name to approve.")
        st.caption("Your name and the time go into the decision record and cannot be edited.")


@st.dialog("What changed?")
def change_dialog():
    with st.form("change_text", border=False):
        text = st.text_input("Say it in your own words", placeholder="Fire engine 1 is not available")
        if st.form_submit_button("Update the plan", type="primary", width="stretch") and text.strip():
            call = Caller()
            with st.spinner("Reading the change"):
                new = call("read_change", text, facts_list())
            ss.ui_notices = list(call.notices)
            if "read_change" in call.samples_used:
                ss.ui_notices.append("The change reader is not connected yet: the change added is a SAMPLE, not read from your text.")
            if new:
                ss.changes += new
                ask("plan")
                st.rerun()
            st.warning(f'I didn\'t understand "{text.strip()}". Nothing was changed. Try naming the team or road.')
    with st.expander("Pick the change from a list"):
        kinds = {"remove_unit": "A team is not available", "close_road": "Close a road", "reserve_unit": "Keep a team in reserve",
                 "dark_junction": "Junction signals are off", "doubt_fact": "Doubt a fact"}
        targets = {"close_road": ROADS, "remove_unit": NAMES, "reserve_unit": NAMES,
                   "dark_junction": {"junction_1": ZONES["junction_1"]},
                   "doubt_fact": {f: NICE.get(f, f) for f in ss.facts if f not in ("report_text", "supported")}}
        k = st.selectbox("Change", list(kinds), format_func=kinds.get, key="chg_kind")
        t = st.selectbox("Which one", list(targets[k]), format_func=targets[k].get, key=f"chg_target_{k}")
        if st.button("Apply this change", key="chg_apply", disabled=t is None, width="stretch"):
            ss.changes.append(Change(kind=k, target=t, note=f"picked by {ss.get('operator') or 'operator'}"))
            ss.ui_notices = []
            ask("plan")
            st.rerun()
    if ss.changes:
        st.markdown("**Changes in force:** " + ", ".join(
            f"{kinds.get(c.kind, c.kind).lower()}: {live_view.plain(c.target)}" for c in ss.changes))
        if st.button("Clear changes", key="chg_clear", width="stretch"):
            ss.changes = []
            ask("plan")
            st.rerun()


# ---------- work asked for by the last click ----------
overlay = st.empty()          # always the first thing on the page, so the working screen never mixes with the rest
todo = ss.pop("_do", None)
if todo == "restart":
    start_over()
if todo == "replay":
    play_replay()
    st.rerun()
if todo == "plan" and ready():
    with overlay.container(key="busy"):
        st.markdown("<h3>Making a safe plan</h3><p>The agents choose, the planner orders the jobs, and the checks and "
                    "traffic test run. This can take a minute or two.</p>", unsafe_allow_html=True)
        with st.spinner("Working", show_time=True):
            make_the_plan()
    st.rerun()

r = ss.result
if ss.view not in ("report", "whatif") and not r:
    ss.view = "report"

# ---------- top bar ----------
with st.container(horizontal=True, vertical_alignment="center", key="topbar"):
    place, kind = fact_value("place"), fact_value("incident_type")
    about = " · ".join(str(x).capitalize() if i == 0 else str(x) for i, x in enumerate((kind, place)) if x and x != "unknown")
    st.markdown('<div class="brand"><span class="name">City Response</span>'
                f'<span class="sub">{e(about or "No active incident")}</span></div>', unsafe_allow_html=True, width="content")
    st.space("stretch")
    st.markdown('<span class="chip sim">Simulated exercise</span>', unsafe_allow_html=True, width="content")
    notes = list(ss.ui_notices) + (list(r["notices"]) + list((r.get("compare") or {}).get("notes", [])) if r else [])
    notes = list(dict.fromkeys(notes))
    if fake:
        notes.append("Sample answers, not real results, are used for: " + ", ".join(PLAIN.get(n, n) for n in fake))
    if notes:
        broken = any("failed" in n for n in notes)
        with st.popover("A part failed" if broken else "Notes", icon=":material/warning:" if broken else ":material/info:",
                        key="notes_bad" if broken else "notes_ok"):
            for n in notes:
                st.markdown(f"- {n}")
    op = (ss.get("operator") or "").strip()
    with st.popover(op or "Sign in", icon=":material/account_circle:", key="op_pop"):
        st.text_input("Operator name", key="operator", placeholder="Your name")
        st.caption("Needed to approve a plan. It is saved in the decision record.")
    with st.popover("More", icon=":material/more_vert:", key="more_pop"):
        st.button("Start over", key="top_restart", icon=":material/restart_alt:", width="stretch", on_click=ask, args=("restart",))
        st.button("Replay a saved run (not live)", key="top_replay", icon=":material/history:", width="stretch",
                  on_click=ask, args=("replay",))


# ---------- the screens: one at a time ----------
def report_view():
    if ss.get("ops") and ss["ops"]["finished"] is None:
        st.info("Teams are at work. Record what changes on the Phones screen, so finished work is kept.", icon=":material/phone_iphone:")
        st.markdown("".join(f'<div class="said">{e(t)}</div>' for t in ss.reports), unsafe_allow_html=True)
        return
    started = bool(ss.reports or facts_list())
    left, right = (st.columns([1, 1], gap="large") if started else (st.container(key="solo"), None))
    with left, st.container(key="pane_report"):
        st.markdown(f'<div class="hero{" small" if started else ""}"><h1>{"Add to the report" if started else "What’s the emergency?"}</h1>'
                    f'<p>{"New details are added to what is already known." if started else "Describe it in plain words. Tamil-English works too."}</p></div>',
                    unsafe_allow_html=True)
        with st.container(key="report_card"), st.form("report_form", border=False, clear_on_submit=True):
            text = st.text_area("Report", label_visibility="collapsed", height=120,
                                placeholder="Water has entered two houses at River View Road. 4 people are stuck inside…")
            with st.container(horizontal=True, vertical_alignment="center", key="report_bar"):
                st.caption("Ctrl+Enter to send")
                st.space("stretch")
                sent = st.form_submit_button("Read the report", icon=":material/arrow_upward:", key="read_report", type="primary")
        st.markdown('<p class="or">Or fill in a department form</p>', unsafe_allow_html=True)
        with st.container(horizontal=True, key="report_chips"):
            for chip, label, icon in CHIPS:
                if st.button(label, icon=":material/check:" if filled(chip) else icon, key=f"chip_{chip}"):
                    DIALOGS[chip]()
        for t in reversed(ss.reports[-3:]):
            st.markdown(f'<div class="said">{e(t)}</div>', unsafe_allow_html=True)
        if sent and not text.strip():
            st.warning("Type what is happening first.")
        elif sent:
            with st.spinner("The agents are reading your report"):
                read_the_report(text.strip())
            st.rerun()
    if not started:
        return
    with right, st.container(key="pane_known"):
        if fact_value("supported") == "no":
            st.error(AREA["refuse_text"], icon="⛔")
        quick_question()
        st.markdown("#### What we know")
        rows = ""
        for n, f in ss.facts.items():
            if n in ("report_text", "supported"):
                continue
            v = ", ".join(ROADS.get(x, str(x)) for x in f.value) if isinstance(f.value, list) else str(f.value)
            sure = {"High": ("ok", "Confirmed twice"), "Medium": ("mid", "One source")}.get(f.label, ("low", "Not known"))
            if n in ("incident_type", "place") and f.label == "High":
                sure = ("ok", "Clear")
            rows += (f'<tr><th>{e(NICE.get(n, n.replace("_", " ").capitalize()))}</th><td>{e(v or "none")}</td>'
                     f'<td><span class="sure {sure[0]}">{sure[1]}</span></td></tr>')
        st.markdown(f'<table class="facts">{rows}</table>' if rows else
                    "Nothing usable was found in that text. Try naming the place and what happened.", unsafe_allow_html=True)


def quick_question():
    if not ss.facts or fact_value("supported") == "no":
        return
    call = Caller()
    q = call("next_question", facts_list())
    if q is None or q.fact in ss.asked:
        return

    def answer(value):
        set_fact(q.fact, value, "question")
        ss.asked.append(q.fact)
        if value in ("unknown", UNKNOWN):
            ss.guesses.append(f"{q.fact}: not known. Safer guess: {q.if_unknown}")
        ss.result = ss.approved = None    # the facts changed: an old plan no longer fits
        st.rerun()

    with st.container(key="card_question"):
        st.markdown(f'<div class="q"><small>{e(DEPTS.get(q.asked_by, str(q.asked_by).capitalize()))} asks</small>{e(q.text)}</div>', unsafe_allow_html=True)
        answers = dict(q.answers)
        if answers:
            answers.setdefault(UNKNOWN, "unknown")
            with st.container(horizontal=True, key="answers"):
                for label, value in answers.items():
                    if st.button(label, key=f"q_{q.fact}_{label}"):
                        answer(value)
        else:
            with st.form(f"free_{q.fact}", border=False):
                text = st.text_input("Answer", label_visibility="collapsed")
                with st.container(horizontal=True):
                    ok, no = st.form_submit_button("Save answer", type="primary"), st.form_submit_button(UNKNOWN)
                if ok and text.strip():
                    answer(text.strip())
                if no:
                    answer("unknown")
        st.caption(f"If you don't know: {q.if_unknown}")
        if "next_question" in call.samples_used:
            st.caption("SAMPLE: the question part is not connected yet.")


def headline():
    """One line that says what came out, beside what the departments would have done alone."""
    plan, c = r["plan"], r.get("compare") or {}
    chips = ""
    if r.get("replay"):
        chips += '<span class="chip amber">Replay of a saved run, not live</span>'
    if r.get("samples_used"):
        chips += '<span class="chip amber">Contains sample data</span>'
    if ss.approved and not r.get("replay"):
        chips += f'<span class="chip green">Approved by {e(ss.approved["by"])} at {e(ss.approved["at"])}</span>'
    if r["status"] == "ok":
        title = f"Everyone out by minute {plan.last_person_out}"
        ours, alone = c.get("ours"), c.get("alone")
        if ss.changes and not r.get("replay"):       # the "working alone" plan does not know about live changes
            kinds = {"remove_unit": "{} not available", "close_road": "{} closed", "reserve_unit": "{} kept in reserve",
                     "dark_junction": "signals off at {}", "doubt_fact": "{} in doubt"}
            n = ours["unsafe_entries"] if ours else None
            sub = (f"<b>{n} unsafe entries.</b> " if n is not None else "") + "Updated for: " + e("; ".join(
                kinds.get(c.kind, c.kind + " {}").format(live_view.plain(c.target)) for c in ss.changes)) + "."
        elif ours and alone:
            n, m = ours["unsafe_entries"], alone["unsafe_entries"]
            last = "never" if alone["last_person_out"] is None else f"minute {alone['last_person_out']}"
            sub = (f"<b>{n} unsafe entries.</b> Departments working alone: {last}, with "
                   f"<b>{m} unsafe entr{'y' if m == 1 else 'ies'}</b>.")
        else:
            sub = e(r["message"])
    elif r["status"] == "hold":
        title, sub = "No safe plan yet. All teams hold.", e(live_view.short(live_view.plain(r["message"]), 260))
    else:
        title, sub = "Outside this demo area", e(r["message"])
    st.markdown(f'<div class="headline {r["status"]}"><div><h1>{e(title)}</h1><p>{sub}</p></div><div class="chips">{chips}</div></div>',
                unsafe_allow_html=True)


def track_stops(steps, plan, whole):
    """The stops on the line, top to bottom: each job where it starts, then everyone out, then the end."""
    stops = [{"at": s.start, "kind": "job", "s": s} for s in steps]
    if whole and plan.last_person_out is not None:
        stops.append({"at": plan.last_person_out, "kind": "out"})
    stops.append({"at": max(s.end for s in steps), "kind": "end"})
    stops.sort(key=lambda x: (x["at"], {"job": 0, "out": 1, "end": 2}[x["kind"]]))
    y = 0
    for i, x in enumerate(stops):
        x["y"] = y
        later = stops[i + 1]["at"] - x["at"] if i + 1 < len(stops) else 0
        x["h"] = (92 if x["kind"] == "job" else 60) + min(later, 8) * 7      # a longer wait is a longer stretch of line
        y += x["h"]
    return stops, y


def marker_y(stops, minute):
    """Where the marker sits on the line at this minute."""
    before = [x for x in stops if x["at"] <= minute]
    if not before:
        return 0
    here = before[-1]
    after = next((x for x in stops if x["at"] > minute), None)
    if after is None:
        return here["y"]
    return here["y"] + (after["y"] - here["y"]) * (minute - here["at"]) / (after["at"] - here["at"])


def rail(plan, dept, minute):
    """The plan as a train line: start on the left, the job in the middle, done on the right."""
    steps = [s for s in plan.steps if dept in ("all", s.department)]
    stops, height = track_stops(steps, plan, dept == "all")
    top = marker_y(stops, minute)
    rows = ""
    for x in stops:
        past = "past" if x["at"] < minute else ""
        if x["kind"] == "job":
            s = x["s"]
            state = "done" if minute >= s.end else "on" if minute >= s.start else ""
            wait = f'<small class="wait" title="{e(waits(s))}">Waits for: {e(waits(s))}</small>' if s.needs else ""
            rows += (f'<div class="stop {state}" style="top:{x["y"]}px;--c:{DEPT_COLOR[s.department]}"><time>{s.start}</time><i></i>'
                     f'<div><b>{e(s.action)}</b><small>{e(unit_name(s.unit))} · {e(ZONES.get(s.zone, s.zone))}</small>{wait}</div>'
                     f'<time>{s.end}</time></div>')
        else:
            name = "Last person out" if x["kind"] == "out" else "All jobs done" if dept == "all" else "This department is done"
            rows += (f'<div class="stop last {"done" if minute >= x["at"] else ""}" style="top:{x["y"]}px;--c:{"#8e1b87" if x["kind"] == "out" else "#43297a"}">'
                     f'<time>{x["at"]}</time><i></i><div><b>{name}</b></div><time></time></div>')
    line = stops[-1]["y"]
    busy = sum(s.start <= minute < s.end for s in steps)
    say = ("All done" if minute >= stops[-1]["at"] else f"{busy} team{'' if busy == 1 else 's'} working" if busy
           else "Teams on the way" if not any(s.end <= minute for s in steps) else "Next team getting ready")
    st.markdown(
        '<div class="line-head"><span>Start<small>minute</small></span><b>' + f'Minute {minute}: {say.lower()}' + '</b><span>Done<small>minute</small></span></div>'
        f'<div class="line" style="height:{height}px"><div class="rail" style="height:{line + 18}px"></div>'
        f'<div class="rail gone" style="height:{top + 9:.0f}px"></div>{rows}'
        f'<div class="train" style="top:{top - 9:.0f}px"><span class="cab">{minute}</span></div></div>',
        unsafe_allow_html=True)
    if ss.get("playing"):                    # keep the marker in sight while it moves
        try:
            st.html(f"<script>/*{minute}*/document.querySelector('.st-key-line_box')?.scrollTo({{top:{max(0, top - 150):.0f},behavior:'smooth'}})</script>",
                    unsafe_allow_javascript=True)
        except TypeError:                    # an older Streamlit: no automatic scrolling
            pass


def stations(plan):
    """Department stations on one line. Tap one to see only its jobs."""
    firsts = sorted((min(s.start for s in plan.steps if s.department == d), d) for d in DEPTS
                    if any(s.department == d for s in plan.steps))
    names = {"all": "All", "police": "Police", "eb": "EB (power)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
    order = ["all"] + [d for _, d in firsts]
    if ss.get("station") not in order:
        ss["station"] = "all"
    with st.container(horizontal=True, key="stations", gap=None):
        for d in order:
            n = sum(d in ("all", s.department) for s in plan.steps)
            st.button(f"{names[d]} · {n}", key=f"station_{d}", width="stretch", on_click=ss.__setitem__, args=("station", d),
                      type="primary" if ss["station"] == d else "secondary")
    return ss["station"]


def _play():
    end = max(s.end for s in ss.result["plan"].steps)
    if not ss.get("playing") and ss.get("line_minute", 0) >= end:
        ss["line_minute"] = 0
    ss["playing"] = not ss.get("playing")


def timeline():
    """The line and what happens at the chosen minute. Redraws by itself while it plays."""
    plan = ss.result["plan"]
    end = max(s.end for s in plan.steps)
    ss["line_minute"] = min(ss.get("line_minute", 0), end)
    if ss.get("playing"):
        if ss["line_minute"] >= end:
            ss["playing"] = False
            st.rerun()
        ss["line_minute"] += 1
    left, right = st.columns([1.9, 1], gap="medium")
    with left, st.container(key="pane_time"):
        dept = stations(plan)
        line = st.container(key="line_box")
    with right, st.container(key="pane_jobs"):
        with st.container(horizontal=True, vertical_alignment="center", key="play_row"):
            st.markdown(f'<div class="clock">Minute {ss["line_minute"]}<small>of {end}, plan preview, not live</small></div>', unsafe_allow_html=True)
            st.space("stretch")
            if st.button("Pause" if ss.get("playing") else "Play", key="play", on_click=_play,
                         icon=":material/pause:" if ss.get("playing") else ":material/play_arrow:"):
                st.rerun()
        minute = st.slider("Minute", 0, end, key="line_minute", label_visibility="collapsed")
        on = [s for s in plan.steps if s.start <= minute < s.end]
        nxt = sorted((s for s in plan.steps if s.start > minute), key=lambda s: s.start)[:3]
        done = sum(s.end <= minute for s in plan.steps)

        def jobs(title, steps, empty, when):
            body = "".join(f'<div class="job" style="--c:{DEPT_COLOR[s.department]}"><span>{when(s)}</span><div><b>{e(s.action)}</b>'
                           f'<small>{e(unit_name(s.unit))}</small></div></div>' for s in steps) or f'<p class="none">{empty}</p>'
            st.markdown(f"<h4>{title}</h4>{body}", unsafe_allow_html=True)

        jobs("Working now", on, "Nobody is working at this minute.", lambda s: f"{s.end - minute} min left")
        if nxt:
            jobs("Starts next", nxt, "", lambda s: f"in {s.start - minute} min")
        st.markdown(f'<div class="meter"><i style="width:{100 * done / len(plan.steps):.0f}%"></i></div>'
                    f'<p class="none">{done} of {len(plan.steps)} jobs done</p>', unsafe_allow_html=True)
    with line:
        rail(plan, dept, minute)


def use_plan(i):
    o = r["options"][i]
    for k in ("plan", "verdicts", "warnings", "arrivals", "history", "message", "map_run"):
        r[k] = o.get(k)
    r["chosen"] = i
    if r.get("compare") and o.get("score"):
        r["compare"]["ours"] = o["score"]
    ss.approved, ss["playing"], ss["line_minute"] = None, False, 0


def ask_another_plan():
    """Only when the operator asks: a second safe plan that does one job a different way."""
    start = len(r["log"])
    with st.spinner("Asking the agents for another plan…"):
        second = another_plan(r)
    if second and r.get("compare"):
        second["score"] = Caller()("score", second["plan"], r["facts"]).model_dump()
    dlog.add_rows(ss.run_id, r["log"][start:])
    st.rerun()


def plan_view():
    headline()
    plan, opts = r["plan"], r.get("options") or []
    if r["status"] == "hold":
        with st.container(key="pane_hold"):
            st.markdown("#### Where each team waits")
            st.dataframe(pd.DataFrame([{"Team": h["name"], "Wait at": h["waiting_point"]} for h in r["hold"]]),
                         hide_index=True, width="stretch")
        return
    if r["status"] != "ok" or not plan.steps:
        return
    if len(opts) > 1 and not ss.approved and not r.get("replay"):
        chosen = r.get("chosen", 0)
        diff = opts[chosen]["differs"] or opts[1 - chosen]["differs"]
        with st.container(horizontal=True, vertical_alignment="center", key="choice"):
            for i, o in enumerate(opts):
                st.button(f"Plan {o['n']} · minute {o['last_person_out']}", key=f"choose_{i}", on_click=use_plan, args=(i,),
                          type="primary" if i == chosen else "secondary")
            st.caption(("This plan: " if opts[chosen]["differs"] else f"Plan {opts[1 - chosen]['n']}: ") + "; ".join(diff))
    elif len(opts) == 1 and not ss.approved and not r.get("replay"):
        with st.container(horizontal=True, vertical_alignment="center", key="another"):
            if r.get("another_asked"):
                st.caption("The agents found no other safe plan.")
            elif st.button("Show another plan", icon=":material/alt_route:", key="another_plan",
                           help="Ask the agents for a second safe plan that does one job a different way"):
                ask_another_plan()
    st.fragment(timeline, run_every=0.8 if ss.get("playing") else None)()


def waits(step):
    """The jobs that make this job's needs true, in plain words."""
    names = []
    for n in step.needs:
        who = [s.action for s in r["plan"].steps if n in s.gives]
        names.append((who[0][0].lower() + who[0][1:]) if who else live_view.plain(n.replace(":", " ")))
    return "; ".join(dict.fromkeys(names))


def map_view():
    with st.container(key="pane_map"):
        modes = ["Teams moving", "People and roads"]
        can = r["plan"].status == "ok" and r["plan"].steps and not r.get("replay")
        pick_box, *rest = st.columns([1.3, 3, .8], vertical_alignment="center", gap="large")
        mode = modes[1]
        if can:
            mode = pick_box.segmented_control("Map", modes, default=modes[0], key="map_mode", label_visibility="collapsed") or modes[0]
        if mode == modes[0]:
            live_view.city_map(r, NAMES, rest)
            return
        from module2_city import screen as city_screen
        deck = city_screen.city_map(r.get("closed_roads"), r.get("dark_junctions"), r["plan"], facts=r.get("facts"))
        if not deck:
            st.info("The map data is not available.")
            return
        st.pydeck_chart(deck, height=520)
        st.caption("Red ring: the incident. Lines: the road each team drives. Purple: closed roads. Amber: roads likely hit too. "
                   "Heat: where people live.")


def agents_view():
    hist = r.get("history", [])
    if not hist:
        st.info("The agents were not asked for this run.")
        return
    blocked = [any(v.result == "block" for v in h["verdicts"]) for h in hist]
    label = {i: f"Try {h['try']}: {'blocked' if blocked[i] else 'passed'}" for i, h in enumerate(hist)}
    with st.container(key="pane_agents"):
        with st.container(horizontal=True, vertical_alignment="center", key="tries"):
            i = st.segmented_control("Try", list(label), format_func=label.get, default=0, key=f"try_{ss.run_id}_{r.get('chosen', 0)}",
                                     label_visibility="collapsed")
            st.space("stretch")
            live_view.ai_chip(r)
        live_view.one_try(r, NAMES, 0 if i is None else i)


with st.container(key=f"view_{ss.view}"):
    if ss.view == "whatif":
        from module3_plan import whatif
        whatif.render()
    elif ss.view == "phones" and board:
        board.render(r, ss)
    else:
        {"plan": plan_view, "map": map_view, "agents": agents_view}.get(ss.view, report_view)()

# ---------- the floating bar, and one main action ----------
NAV = [("report", "Report", ":material/campaign:"), ("plan", "Plan", ":material/view_timeline:"),
       ("map", "Map", ":material/map:"), ("agents", "Agents", ":material/forum:")]
NAV.append(("whatif", "What if", ":material/touch_app:"))
if board:
    NAV.append(("phones", "Phones", ":material/phone_iphone:"))
with st.container(horizontal=True, vertical_alignment="center", key="dock"):
    with st.container(horizontal=True, vertical_alignment="center", key="dockbar"):
        for v, label, icon in NAV:
            on = ss.view == v
            st.button(label, icon=icon, key=f"nav_{v}", type="primary" if on else "secondary", on_click=go, args=(v,),
                      disabled=v not in ("report", "whatif") and not r, help=None if on else label if r or v in ("report", "whatif") else f"{label}: make a plan first")
        if st.button("Record", icon=":material/description:", key="nav_record", disabled=not r, help="Full report and decision record"):
            report_dialog()
    if not r:
        st.button("Make the plan", icon=":material/route:", key="make_plan", disabled=not ready(), on_click=ask, args=("plan",),
                  help=None if ready() else "Needs the incident type and the place first")
    elif board and ss.get("ops"):
        if ss["ops"]["pending"]:
            if st.button("Approve new plan", icon=":material/check:", key="fab_approve"):
                board.approve(r, ss)
                ss.view = "phones"
                st.rerun()
        elif ss["ops"]["finished"] is not None or ss["ops"]["hold"]:
            st.button("New incident", icon=":material/add:", key="fab_new", on_click=ask, args=("restart",))
    elif not why_not(r) and not ss.approved:
        if st.button("Change", icon=":material/edit_note:", key="fab_change2", help="Something changed? Update the plan"):
            change_dialog()
        if st.button("Approve", icon=":material/check:", key="fab_approve"):
            approve_dialog()
    elif board and ss.approved:
        if st.button("Send to phones", icon=":material/send_to_mobile:", key="fab_send", help="Every department gets its own jobs"):
            with st.spinner("Sending"):
                board.dispatch(r, ss)
            ss.view = "phones"
            st.rerun()
    elif r.get("replay"):
        st.button("New incident", icon=":material/add:", key="fab_new", on_click=ask, args=("restart",))
    else:
        if st.button("Change", icon=":material/edit_note:", key="fab_change", help="Something changed? Update the plan"):
            change_dialog()
