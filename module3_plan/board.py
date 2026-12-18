"""The Phones screen: sends an approved plan to the teams, shows their replies, and asks the operator when the plan must change.

notify.py talks to the phones, control.py decides. This file only connects them to the screen."""
import html
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import streamlit as st

from module3_plan import control, live_view, notify
from module3_plan import log as dlog
from module3_plan.pipeline import load_result
from shared.shapes import Change, LogRow, Plan

e = html.escape
POLL_SECONDS = 5                       # ntfy.sh limits how often one address may ask
SPEEDS = {"Real time": 1, "Demo clock ×10": 10, "Demo clock ×30": 30}
DEFAULT_SPEED = "Demo clock ×10"
COLOR = {"police": "#2563eb", "eb": "#f59e0b", "fire_rescue": "#dc2626", "flood": "#0d9488"}
STATUS = {"waiting": ("Wait", "grey"), "go": ("GO sent", "violet"), "reached": ("At the site", "violet"), "done": ("Done", "green"),
          "late": ("Late", "amber"), "problem": ("Can't do it", "red")}
KIND = control.STATUS                  # the phone titles: "Go ahead", "Get ready", "Time changed", "Not needed now", ...


def _ss():
    return st.session_state


# ---------- clock ----------
def minute():
    c = _ss()["ops_clock"]
    if c["paused"]:
        return int(c["base"])
    return int(c["base"] + (time.time() - c["t0"]) / 60 * c["speed"])


def _pause(on):
    c = _ss()["ops_clock"]
    if on != c["paused"]:
        c["base"] = minute() if on else c["base"]
        c["t0"], c["paused"] = time.time(), on


def _speed():
    c = _ss()["ops_clock"]
    c["base"], c["t0"], c["speed"] = minute(), time.time(), SPEEDS[_ss().get("ops_speed") or DEFAULT_SPEED]


# ---------- sending and logging ----------
def _note(text, tone="", sub=""):
    _ss()["ops_feed"].insert(0, {"at": minute(), "text": text, "tone": tone, "sub": sub})


def _log(who, step, decision, result="", inputs=()):
    dlog.add_row(_ss().get("run_id") or "phones", LogRow(time=datetime.now().strftime("%H:%M"), who=who, step=step, decision=decision,
                                                          inputs=list(inputs), result=result))


def _send(messages):
    """All at once, so a dead connection costs seconds and not a minute. A failure is shown, never hidden."""
    if not messages:
        return
    with ThreadPoolExecutor(8) as pool:
        answers = {k: v for d in pool.map(lambda m: notify.send([m]), messages) for k, v in d.items()}
    for m in messages:
        a = answers.get(m["id"], {"status": "Failed"})
        ok = a["status"] == "Sent"
        _ss()["ops_failed"].pop((m["option_id"], m["unit"]), None)
        if not ok:
            _ss()["ops_failed"][m["option_id"], m["unit"]] = {**m, "why": a.get("why", "")}
        _note(f"{m['title']}" + ("" if ok else " was not sent. Call them."), "" if ok else "bad", m["text"])
        _log("control", f"phone: {KIND.get(m['kind'], m['kind'])}", a["status"].lower(), m["text"], [m["id"], m["option_id"]])


def send_again():
    """Failed messages once more, under new ids, because a phone message id is only ever sent once."""
    again = [{**{k: v for k, v in m.items() if k != "why"}, "id": f"{m['id']}r{int(time.time())}"} for m in _ss()["ops_failed"].values()]
    _send(again)


def _take(out, who="control"):
    """Use what control decided. Returns True when the whole page must be drawn again."""
    ss = _ss()
    ss["ops"] = out["state"]
    if out["reason"]:
        _note(live_view.plain(out["reason"]), "bad" if out["hold"] or "Call" in out["reason"] else "ask" if out["needs_approval"] else "reply")
        _log(who, "phone: reply" if who != "control" else "control", "ignored" if out["ignored"] else "noted", out["reason"])
    _send(out["messages"])
    now = (bool(ss["ops"]["pending"]), bool(ss["ops"]["hold"]), ss["ops"]["finished"] is not None)
    _pause(now[0] or now[2])
    changed, ss["ops_shown"] = ss.get("ops_shown") != now, now      # the main button depends on these three
    return changed


def dispatch(r, ss):
    """Send an approved plan. Called by the main button, once per approval."""
    if ss.get("ops") or not ss.get("approved") or r.get("replay") or r.get("samples_used") or r["status"] != "ok":
        return
    ss["ops_feed"], ss["ops_failed"], ss["ops_polled"], ss["ops_shown"] = [], {}, 0, (False, False, False)
    ss["ops_clock"] = {"t0": time.time(), "base": 0, "speed": SPEEDS[DEFAULT_SPEED], "paused": False}
    ss["ops"], messages = control.start({**r, "changes": list(ss.get("changes") or [])},
                                        started_at=(ss.get("approved") or {}).get("at"))   # minute 0 = approval time
    _send(messages)
    ss["ops_clock"]["t0"] = time.time()


def approve(r, ss):
    """The operator accepts the new plan: the teams hear about it, and every screen shows it."""
    wait = ss["ops"]["pending"]
    if not wait:
        return
    out = control.approve(ss["ops"], ss["approved"]["by"], minute())
    _log(ss["approved"]["by"], "approve new plan", "approved" if not out["hold"] else "refused", out["reason"])
    if not out["hold"] and r:
        r["plan"], r["options"], r["status"] = Plan(**out["state"]["plan"]), [], "ok"
        ss["changes"] = [Change(**c) for c in out["state"]["changes"]]
        if wait.get("round"):
            extra = load_result({"history": [{**wait["round"], "arrivals": [], "fix_notes": []}]})["history"][0]
            extra["try"] = len(r["history"]) + 1
            r["history"].append(extra)
            r["verdicts"], r["warnings"] = extra["verdicts"], extra["warnings"]
        ss["line_minute"] = 0
    _take(out)
    _pause(False)


# ---------- replies ----------
def _hear(reply):
    """One reply. A 'can't do it' makes the agents choose again, so it can take a while."""
    if reply["state"] == "failed":
        _pause(True)
        with st.spinner("The agents are choosing another way"):
            out = control.on_reply(_ss()["ops"], reply, minute())
        if not out["needs_approval"]:
            _pause(False)
    else:
        out = control.on_reply(_ss()["ops"], reply, minute())
    return _take(out, control.UNITS.get(reply["unit"], reply["unit"]))


def _listen():
    ss = _ss()
    again = False
    if time.time() - ss["ops_polled"] >= POLL_SECONDS:
        ss["ops_polled"] = time.time()
        for reply in notify.read_replies():
            again |= _hear(reply)
    if ss["ops"]["finished"] is None:
        again |= _take(control.tick(ss["ops"], minute()))
    return again


def _radio(row, state, minutes=0):
    _ss()["_radio"] = {"id": f"radio-{time.time_ns()}", "dispatch_id": _ss()["ops"]["dispatch_id"], "department": row["department"],
                       "unit": row["unit"], "option_id": row["option_id"], "state": state, "minutes": minutes}


# ---------- drawing ----------
def _line(rows):
    body = ""
    for x in rows:
        word, tone = STATUS[x["status"]]
        if x["call"]:
            word, tone = "Call them", "red"
        sub = f'{e(control.UNITS.get(x["unit"], x["unit"]))} · {e(control.ZONES.get(x["zone"], x["zone"]))}'
        wait = f'<small>Waits until {e(x["waits_for"])}</small>' if x["waits_for"] else ""
        body += (f'<div class="lstop {x["status"]}" style="--c:{COLOR[x["department"]]}"><time>{x["start"]}</time><i></i>'
                 f'<div><b>{e(x["action"])}</b><small>{sub}</small>{wait}</div><time>{x["end"]}</time><span class="chip {tone}">{word}</span></div>')
    st.markdown('<div class="line-head live"><span>Start<small>minute</small></span><b>Live jobs</b><span>Done<small>minute</small></span>'
                f'<span>Status</span></div><div class="lline">{body}</div>', unsafe_allow_html=True)


def _ask(ops):
    """Old and new side by side: only what changes."""
    old, new = Plan(**ops["plan"]), Plan(**ops["pending"]["plan"])
    a, b = {(s.option_id, s.unit): s for s in old.steps}, {(s.option_id, s.unit): s for s in new.steps}
    li = lambda steps, none: "".join(f"<li>{e(s.action)} <small>{e(control.UNITS.get(s.unit, s.unit))}</small></li>" for s in steps) or f"<li>{none}</li>"
    st.markdown(f'<div class="ask"><h4>{e(ops["pending"]["why"])} Approve the new plan?</h4><div class="two"><div><b>Stops</b><ul>'
                f'{li([s for k, s in a.items() if k not in b], "Nothing, only the order changes")}</ul></div><div><b>Starts instead</b><ul>'
                f'{li([s for k, s in b.items() if k not in a], "Nothing new")}</ul></div></div>'
                f'<p>Last person out by minute <b>{new.last_person_out}</b>. It passed every safety check. New GO messages wait for you.</p></div>',
                unsafe_allow_html=True)


def _live():
    ss = _ss()
    again = _hear(ss.pop("_radio")) if ss.get("_radio") else False
    again |= _listen()
    if again:
        st.rerun()
    ops, rows = ss["ops"], control.board(ss["ops"])
    out, done = ops["plan"]["last_person_out"], sum(x["status"] == "done" for x in rows)
    title = (f"Finished at minute {ops['finished']}" if ops["finished"] is not None else "Hold: more help needed" if ops["hold"]
             else "A new plan needs your approval" if ops["pending"] else f"Everyone out by minute {out}")
    st.markdown(f'<div class="headline {"hold" if ops["hold"] else ""}"><div><h1>{e(title)}</h1><p><b>{done} of {len(rows)} jobs done.</b> '
                f'Teams start only when the job before them is confirmed.</p></div><div class="chips"><span class="chip green">Approved by '
                f'{e(ss["approved"]["by"])} at {e(ss["approved"]["at"])}</span></div></div>', unsafe_allow_html=True)
    left, right = st.columns([1.9, 1], gap="medium")
    with left, st.container(key="pane_live"):
        if ops["hold"]:
            st.error(f"**Teams that have not started must hold.** {live_view.plain(ops['hold'])}", icon="⛔")
        elif ops["pending"]:
            _ask(ops)
        with st.container(key="live_box"):
            _line(rows)
    with right, st.container(key="pane_feed"):
        with st.container(horizontal=True, vertical_alignment="center", key="clock_row"):
            c = ss["ops_clock"]
            st.markdown(f'<div class="clock">Minute {minute()}<small>{"Clock paused" if c["paused"] else "Demo clock, faster than real time" if c["speed"] > 1 else "Real time"}</small></div>',
                        unsafe_allow_html=True)
            st.space("stretch")
            st.selectbox("Clock", list(SPEEDS), index=1, key="ops_speed", on_change=_speed, label_visibility="collapsed", width=170)
        if ss["ops_failed"]:
            why = next(iter(ss["ops_failed"].values()))["why"]
            st.warning(f"{len(ss['ops_failed'])} messages were not sent ({why}). Call those teams.", icon="⚠️")
            st.button("Send again", key="send_again", icon=":material/refresh:", on_click=send_again)
        open_rows = [x for x in rows if x["status"] not in ("done", "problem")]
        if open_rows and ops["finished"] is None:
            st.markdown("#### A team answered by radio?")
            names = {x["option_id"]: f'{control.UNITS.get(x["unit"], x["unit"])}: {control._low(x["action"])}' for x in open_rows}
            pick = st.selectbox("Team", list(names), format_func=names.get, key="radio_job", label_visibility="collapsed")
            row = next(x for x in open_rows if x["option_id"] == pick)
            with st.container(horizontal=True, key="radio_row"):
                st.button("Reached", key="radio_reached", on_click=_radio, args=(row, "reached"))
                st.button("Done", key="radio_done", on_click=_radio, args=(row, "done"), disabled=row["status"] == "waiting")
                st.button("10 min late", key="radio_late", on_click=_radio, args=(row, "late", 10))
                st.button("Can't do it", key="radio_failed", on_click=_radio, args=(row, "failed"))
        st.markdown("#### Messages")
        st.markdown("".join(f'<div class="feed {x["tone"]}"><time>{x["at"]}</time><div>{e(x["text"])}'
                            + (f'<small>{e(x["sub"]).replace(chr(10), "<br>")}</small>' if x["sub"] else "") + "</div></div>" for x in ss["ops_feed"][:40]),
                    unsafe_allow_html=True)


def render(r, ss):
    if not ss.get("ops"):
        with st.container(key="pane_hold"):
            st.markdown("#### Nothing has been sent yet")
            st.markdown("Approve a plan, then press **Send to phones**. Each department gets only its own jobs.")
            ready = {d: bool(notify._env(n)) for d, n in {**notify.CHANNEL_NAMES, "replies": notify.REPLY_NAME}.items()}
            names = {**control.DEPTS, "replies": "Replies"}
            st.markdown("".join(f'<span class="chip {"green" if ok else "amber"}" style="margin:0 8px 8px 0">{names[d]}: '
                                f'{"channel set" if ok else "no channel in .env"}</span>' for d, ok in ready.items()), unsafe_allow_html=True)
        return
    st.fragment(_live, run_every=None if ss["ops"]["finished"] is not None else 2)()
