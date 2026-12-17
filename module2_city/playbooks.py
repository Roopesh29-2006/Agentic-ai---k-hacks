"""Incident playbooks: which jobs, hazards and SOP duties go with each incident type.

    kind_of(facts)          -> incident type in data/playbooks.json ("fire" if unknown or not listed)
    options_for(facts)      -> the jobs (data/options.json) whose "incidents" include this incident
    hazards_for(facts)      -> the hazard list the safety checks read for this incident
    sop_for(facts, dept)    -> that department's SOP duties for this incident (plain lines)

Same rule as module 1's agents: "fire" and "fire with flooding" use the jobs tagged "fire", an
option with no "incidents" is a fire job, and fire types use the hazards in data/area.json.
Every call reads the files again, so an edit shows up without a restart.
"""
from .common import DATA, load_json

FILE = DATA / "playbooks.json"
DEFAULT = "fire"


def _book():
    return load_json(FILE)


def _fact(facts, name, default="unknown"):
    return next((f.value for f in facts or [] if f.name == name), default)


def types():
    return list(_book()["types"])


def kind_of(facts) -> str:
    t = str(_fact(facts, "incident_type", DEFAULT))
    return t if t in _book()["types"] else DEFAULT


def options_for(facts) -> list[dict]:
    kind = kind_of(facts)
    tag = "fire" if "fire" in kind else kind
    return [dict(o) for o in load_json(DATA / "options.json") if tag in o.get("incidents", ["fire"])]


def hazards_for(facts) -> dict:
    book = _book()
    hz = book["types"][kind_of(facts)]["hazards"]
    hz = load_json(DATA / "area.json").get("hazards", {}) if hz == "area.json" else hz
    return {k: (dict(v) if isinstance(v, dict) else v) for k, v in hz.items()}


def sop_for(facts, dept) -> list[str]:
    return list(_book()["types"][kind_of(facts)].get("sop", {}).get(dept, []))


def sources(facts) -> list[str]:
    return list(_book()["types"][kind_of(facts)].get("sources", []))
