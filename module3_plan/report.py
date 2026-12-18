"""Full incident report: numbers, charts and sections, shown in a pop-up and exported as one HTML file.
Charts use Altair (it comes with Streamlit), so no extra install is needed."""
import html
import json
from datetime import datetime

import altair as alt
import pandas as pd

from module2_city.cascades import describe   # a warning's chain with owners
from shared.shapes import Plan
from .pipeline import PLAIN, load_json

DEPTS = {"police": "Police", "eb": "EB (power)", "fire_rescue": "Fire and Rescue", "flood": "Flood"}
DEPT_COLOR = {"police": "#2563eb", "eb": "#f59e0b", "fire_rescue": "#dc2626", "flood": "#0d9488"}
ACCENT, MUTED = "#4f46e5", "#9ca3af"
JUDGE_NAMES = {"safety": "Safety", "feasibility": "Can it be done", "fairness": "Fairness",
               "data_trust": "Trust in the facts", "side_effects": "Side effects"}
UNITS = {u["id"]: u for u in load_json("units.json")}
ZONES = {z["id"]: z["name"] for z in load_json("zones.json")}
FONT = "Plus Jakarta Sans"
e = html.escape


def unit_name(u):
    return UNITS.get(u, {}).get("name", u)


def zone_name(z):
    return ZONES.get(z, z)


# ---------- numbers ----------
def rescue_steps(plan: Plan):
    return [s for s in plan.steps if any(g.startswith("people_out:") for g in s.gives)]


def last_out(plan: Plan):
    if plan.status != "ok":
        return None
    if plan.last_person_out is not None:
        return plan.last_person_out
    rs = rescue_steps(plan)
    return max(s.end for s in rs) if rs else None


def total_wait(plan: Plan):
    """Minutes people wait, added over every zone: the sum of the times each zone's people are out."""
    rs = rescue_steps(plan) if plan.status == "ok" else []
    return sum(s.end for s in rs) if rs else None


def improvement(ours, alone):
    if ours is None or alone in (None, 0):
        return None
    return round((alone - ours) / alone * 100)


def gather(r: dict, rows: list[dict], approved: dict | None, ui_notices: list[str]) -> dict:
    """Everything the report shows, worked out once."""
    plan = r["plan"]
    facts = {f.name: f.value for f in r["facts"]}
    c = r.get("compare") or {}
    alone = Plan(**c["alone_plan"]) if c.get("alone_plan") else None
    when = r.get("saved_at") or datetime.now().strftime("%Y-%m-%d %H:%M")
    if r["status"] == "ok":
        status = ("Approved" if approved else "Safe plan", "ok")
    elif r["status"] == "hold":
        status = ("No safe plan" if plan.status == "no_safe_plan" else "Hold", "bad" if plan.status == "no_safe_plan" else "hold")
    else:
        status = ("Outside the demo area", "bad")
    notices = list(dict.fromkeys(list(r.get("notices", [])) + list(c.get("notes", [])) + list(ui_notices)))
    return {
        "r": r, "plan": plan, "rows": rows, "approved": approved, "status": status, "when": when,
        "incident": facts.get("incident_type", "unknown"), "place": facts.get("place", "unknown"),
        "operator": (approved or {}).get("by") or r.get("operator") or "—",
        "kpi": {"last": last_out(plan), "wait": total_wait(plan),
                "units": len({s.unit for s in plan.steps}), "tries": r.get("tries", 0)},
        "alone": {"last": last_out(alone) if alone else None, "wait": total_wait(alone) if alone else None,
                  "known": alone is not None},
        "notices": notices, "samples": [PLAIN.get(n, n) for n in r.get("samples_used", [])],
        "replay": bool(r.get("replay")),
    }


# ---------- charts ----------
def _style(chart):
    return (chart.configure(font=FONT).configure_axis(labelColor="#6b7280", titleColor="#6b7280", gridColor="#eef0f3",
                                                      domainColor="#e5e7eb", tickColor="#e5e7eb", labelFontSize=12)
            .configure_legend(labelColor="#374151", labelFontSize=12, symbolType="circle")
            .configure_view(stroke=None))


def _dept_scale():
    return alt.Scale(domain=list(DEPTS.values()), range=list(DEPT_COLOR.values()))


def gantt_chart(plan: Plan):
    if not plan.steps:
        return None
    df = pd.DataFrame([{"unit": unit_name(s.unit), "department": DEPTS[s.department], "step": s.option_id,
                        "what": s.action, "where": zone_name(s.zone), "start": s.start, "end": s.end}
                       for s in plan.steps])
    order = list(dict.fromkeys(df["unit"]))
    bars = alt.Chart(df).mark_bar(cornerRadius=4, height=18, stroke="#ffffff", strokeWidth=2).encode(
        x=alt.X("start:Q", title="Minutes after the report"), x2="end:Q",
        y=alt.Y("unit:N", sort=order, title=None),
        color=alt.Color("department:N", scale=_dept_scale(), legend=alt.Legend(orient="top", title=None)),
        tooltip=["step", "what", "unit", "where", "start", "end"])
    labels = alt.Chart(df).mark_text(align="left", dx=5, fontSize=11, color="#374151", font="JetBrains Mono").encode(
        x="end:Q", y=alt.Y("unit:N", sort=order), text="step:N")
    return _style((bars + labels).properties(height=34 * len(order) + 50, width="container"))


def people_out_chart(plan: Plan):
    rs = rescue_steps(plan) if plan.status == "ok" else []
    if not rs:
        return None
    df = pd.DataFrame([{"zone": zone_name(s.zone), "minute": s.end, "step": s.option_id} for s in rs])
    base = alt.Chart(df).encode(x=alt.X("zone:N", title=None, sort="y", axis=alt.Axis(labelAngle=0)),
                                y=alt.Y("minute:Q", title="Minute everyone is out"))
    bars = base.mark_bar(color=ACCENT, cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=38).encode(
        tooltip=["zone", "minute", "step"])
    text = base.mark_text(dy=-8, fontSize=12, color="#374151").encode(text=alt.Text("minute:Q"))
    return _style((bars + text).properties(height=240, width="container"))


def compare_chart(g):
    ours, alone = g["kpi"], g["alone"]
    rows = []
    for label, k in (("Last person out (min)", "last"), ("Total waiting (min)", "wait")):
        for who, src in (("Our plan", ours), ("Departments alone", alone)):
            if src.get(k) is not None:
                rows.append({"measure": label, "plan": who, "minutes": src[k]})
    if not rows:
        return None
    df = pd.DataFrame(rows)
    base = alt.Chart(df).encode(
        x=alt.X("measure:N", title=None, axis=alt.Axis(labelAngle=0)), xOffset=alt.XOffset("plan:N", sort=["Our plan", "Departments alone"]),
        y=alt.Y("minutes:Q", title="Minutes"))
    bars = base.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=34).encode(
        color=alt.Color("plan:N", scale=alt.Scale(domain=["Our plan", "Departments alone"], range=[ACCENT, MUTED]),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["measure", "plan", "minutes"])
    text = base.mark_text(dy=-8, fontSize=12, color="#374151").encode(text="minutes:Q")
    return _style((bars + text).properties(height=260, width="container"))


def workload_chart(plan: Plan):
    if not plan.steps:
        return None
    work = {}
    for s in plan.steps:
        work[DEPTS[s.department]] = work.get(DEPTS[s.department], 0) + (s.end - s.start)
    total = sum(work.values()) or 1
    df = pd.DataFrame([{"department": d, "minutes": m, "share": f"{round(m / total * 100)}%"} for d, m in work.items()])
    arc = alt.Chart(df).mark_arc(innerRadius=58, outerRadius=100, stroke="#ffffff", strokeWidth=2).encode(
        theta="minutes:Q", color=alt.Color("department:N", scale=_dept_scale(), legend=alt.Legend(orient="right", title=None)),
        tooltip=["department", "minutes", "share"])
    return _style(arc.properties(height=240, width="container"))


def charts(g):
    return {"gantt": gantt_chart(g["plan"]), "people": people_out_chart(g["plan"]),
            "compare": compare_chart(g), "workload": workload_chart(g["plan"])}


# ---------- tables ----------
def dept_tables(plan: Plan):
    out = {}
    for d, name in DEPTS.items():
        steps = [s for s in plan.steps if s.department == d]
        if steps:
            out[name] = pd.DataFrame([{"step": s.option_id, "what": s.action, "unit": unit_name(s.unit),
                                       "where": zone_name(s.zone), "start": s.start, "end": s.end,
                                       "waits for": ", ".join(s.needs) or "nothing"} for s in steps])
    return out


def record_table(rows):
    if not rows:
        return pd.DataFrame(columns=["time", "who", "step", "decision", "from", "result"])
    return pd.DataFrame([{"time": x["time"], "who": x["who"], "step": x["step"], "decision": x["decision"],
                          "from": ", ".join(map(str, x.get("inputs") or []))[:120], "result": x.get("result", "")}
                         for x in rows])


def facts_table(r):
    return pd.DataFrame([{"fact": f.name, "value": str(f.value), "source": f.source,
                          "second source": f.second_source or "", "trust": f.label, "time": f.time} for f in r["facts"]])


def improvement_text(g):
    parts = []
    for label, k in (("last person out", "last"), ("total waiting", "wait")):
        o, a = g["kpi"][k], g["alone"][k]
        pct = improvement(o, a)
        if pct == 0:
            parts.append(f"{label}: same as departments alone")
        elif pct is not None:
            parts.append(f"{label} {abs(pct)}% {'better' if pct > 0 else 'worse'}")
        elif o is not None and g["alone"]["known"] and a is None:
            parts.append(f"{label}: departments alone never finish")
    return " · ".join(parts)


# ---------- the downloadable file ----------
REPORT_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&family=DM+Serif+Display&family=JetBrains+Mono:wght@400;500&display=swap');
body { font-family: 'Plus Jakarta Sans', system-ui, sans-serif; font-size: 15px; line-height: 1.6; color: #111827;
  background: #f8fafc; margin: 0; -webkit-font-smoothing: antialiased; }
main { max-width: 980px; margin: 0 auto; padding: 48px 28px 80px; }
h1, h2 { font-family: 'DM Serif Display', Georgia, serif; font-weight: 400; color: #111827; }
h1 { font-size: 40px; margin: 0 0 6px; } h2 { font-size: 24px; margin: 0 0 14px; }
.meta { color: #6b7280; font-size: 14px; } .meta b { color: #374151; font-weight: 600; }
.badge { display: inline-block; font-size: 12px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase;
  border-radius: 999px; padding: 3px 12px; margin-left: 8px; vertical-align: middle; }
.ok { background: #ecfdf5; color: #065f46; } .hold { background: #fffbeb; color: #92400e; } .bad { background: #fef2f2; color: #991b1b; }
.grey { background: #f1f5f9; color: #475569; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin: 28px 0; }
.kpi { background: #fff; border: 1px solid #e5e7eb; border-radius: 14px; padding: 16px 18px; }
.kpi span { display: block; font-size: 13px; font-weight: 500; color: #6b7280; }
.kpi b { font-size: 30px; font-weight: 700; font-variant-numeric: tabular-nums; }
.card { background: #fff; border: 1px solid #e5e7eb; border-radius: 16px; padding: 24px 26px; margin: 18px 0; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
.chart { width: 100%; }
table { width: 100%; border-collapse: collapse; font-size: 14px; margin: 6px 0 14px; }
th { text-align: left; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: .05em;
  border-bottom: 1px solid #e5e7eb; padding: 8px 10px; }
td { border-bottom: 1px solid #f1f5f9; padding: 8px 10px; vertical-align: top; }
code, .mono { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 13px; }
h3 { font-size: 15px; font-weight: 600; margin: 14px 0 4px; } .dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
.pass { background: #ecfdf5; color: #065f46; } .warn { background: #fffbeb; color: #92400e; } .block { background: #fef2f2; color: #991b1b; }
.hl { color: #059669; font-weight: 600; }
footer { color: #9ca3af; font-size: 12px; text-align: center; margin-top: 40px; }
@media (max-width: 720px) { .kpis { grid-template-columns: 1fr 1fr; } .grid2 { grid-template-columns: 1fr; } }
"""


def _table(df):
    if df is None or df.empty:
        return "<p class='meta'>Nothing to show.</p>"
    head = "".join(f"<th>{e(str(c))}</th>" for c in df.columns)
    body = "".join("<tr>" + "".join(f"<td>{e(str(v))}</td>" for v in row) + "</tr>" for row in df.itertuples(index=False))
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def to_html(g) -> str:
    r, plan = g["r"], g["plan"]
    ch = charts(g)
    specs = {k: json.loads(c.to_json()) for k, c in ch.items() if c is not None}
    k = g["kpi"]
    fmt = lambda v: "—" if v is None else v  # noqa: E731

    def chart_div(key, title):
        return f"<div><h3>{e(title)}</h3><div id='c_{key}' class='chart'></div></div>" if key in specs else \
               f"<div><h3>{e(title)}</h3><p class='meta'>No data.</p></div>"

    depts = "".join(f"<h3><span class='dot' style='background:{DEPT_COLOR[d]}'></span>{e(name)}</h3>" + _table(df)
                    for name, df in dept_tables(plan).items() for d in [next(x for x, n in DEPTS.items() if n == name)])
    warnings = "".join(f"<p><span class='badge warn'>{e(w.option_id)}</span> {e(w.text)}<br>"
                       f"<span class='meta'>Chain: {e(describe(w.chain))}"
                       f"{' · Fix: wait for ' + e(w.fix_need) if w.fix_need else ''}</span></p>"
                       for w in r["warnings"]) or "<p class='meta'>No knock-on effects found.</p>"
    judges = "".join(f"<tr><td><b>{e(JUDGE_NAMES.get(v.judge, v.judge))}</b></td><td><span class='badge {v.result}'>"
                     f"{v.result.upper()}</span></td><td><code>{e(v.option_id or '')}</code></td><td>{e(v.reason)}</td></tr>"
                     for v in r["verdicts"])
    hist = r.get("history", [])
    if len(hist) >= 2:
        first, last = hist[0], hist[-1]
        before, after = {p.option_id for p in first["proposals"]}, {p.option_id for p in last["proposals"]}
        blocks = "".join(f"<p><span class='badge block'>BLOCK</span> <b>{e(JUDGE_NAMES.get(v.judge, v.judge))}</b> on "
                         f"<code>{e(v.option_id or '')}</code>: {e(v.reason)}</p>" for v in first["verdicts"] if v.result == "block")
        first_try = (f"<div class='grid2'><div><h3>Try 1 · blocked</h3>{blocks}</div><div><h3>What changed</h3>"
                     f"<p>Rejected: <b>{e(', '.join(r.get('rejected', [])) or 'nothing')}</b><br>"
                     f"Taken out: <b>{e(', '.join(sorted(before - after)) or 'nothing')}</b><br>"
                     f"Brought in: <b>{e(', '.join(sorted(after - before)) or 'nothing')}</b><br>"
                     f"Tries made: <b>{r.get('tries', 0)}</b></p></div></div>")
    else:
        first_try = "<p class='meta'>The first try was not blocked.</p>"
    notices = "".join(f"<li>{e(n)}</li>" for n in g["notices"]) or "<li>None.</li>"
    imp = improvement_text(g)
    label, kind = g["status"]
    embeds = "".join(f"vegaEmbed('#c_{key}', {json.dumps(spec)}, {{actions:false, renderer:'svg'}});"
                     for key, spec in specs.items())
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Incident Response Report</title>
<style>{REPORT_CSS}</style>
<script src="https://cdn.jsdelivr.net/npm/vega@{alt.VEGA_VERSION}"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-lite@{alt.VEGALITE_VERSION}"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-embed@{alt.VEGAEMBED_VERSION}"></script></head><body><main>
<p class="meta">City Response Control Room{' · <b>REPLAY of a saved run, not live</b>' if g['replay'] else ''}</p>
<h1>Incident Response Report <span class="badge {kind}">{e(label)}</span></h1>
<p class="meta"><b>{e(str(g['incident']))}</b> · {e(str(g['place']))} · {e(g['when'])} · Operator: <b>{e(g['operator'])}</b>
{'' if not g['samples'] else '<span class="badge grey">Sample answers used</span>'}</p>
<div class="kpis"><div class="kpi"><span>Last person out (min)</span><b>{fmt(k['last'])}</b></div>
<div class="kpi"><span>Total waiting (min)</span><b>{fmt(k['wait'])}</b></div>
<div class="kpi"><span>Units used</span><b>{k['units']}</b></div><div class="kpi"><span>Tries needed</span><b>{k['tries']}</b></div></div>
<div class="card">{chart_div('gantt', 'Every unit’s jobs over time')}</div>
<div class="card grid2">{chart_div('people', 'When each zone’s people are out')}{chart_div('workload', 'Workload share by department')}</div>
<div class="card">{chart_div('compare', 'Our plan vs departments alone')}{f"<p class='hl'>{e(imp)}</p>" if imp else ''}</div>
<div class="card"><h2>Department plans</h2>{depts or "<p class='meta'>No steps.</p>"}</div>
<div class="card"><h2>Warnings</h2>{warnings}</div>
<div class="card"><h2>Judges’ verdicts</h2><table><tbody>{judges}</tbody></table></div>
<div class="card"><h2>First try and what changed</h2>{first_try}</div>
<div class="card"><h2>Decision record</h2>{_table(record_table(g['rows']))}<h3>Facts the decisions rested on</h3>{_table(facts_table(r))}</div>
<div class="card"><h2>Notices</h2><ul>{notices}</ul>
<p class="meta">Parts that used sample answers: {e(', '.join(g['samples']) or 'none')}</p></div>
<footer>Generated {e(datetime.now().strftime('%Y-%m-%d %H:%M'))} · All times and units in this demo are invented.
Charts need an internet connection to draw.</footer>
</main><script>{embeds}</script></body></html>"""
