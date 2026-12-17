"""Which fact to ask about next. Plain code, no AI."""
import json
from pathlib import Path
from typing import Optional
from shared.shapes import Fact, Question

DONT_KNOW = {"Don't know": "unknown"}
AREA = json.loads((Path(__file__).resolve().parent.parent / "data" / "area.json").read_text(encoding="utf-8"))
OTHER = "other"
INCIDENT_ANSWERS = {t[0].upper() + t[1:]: t for t in AREA["incident_types"]} | {"Something else": OTHER, **DONT_KNOW}

# Most dangerous missing fact first. (fact, asked_by, text, tap answers, safer guess value, safer guess in words)
# Tap answers {} means free text.
QUESTIONS = [
    ("place", "everyone", "Where exactly is the incident?", {},
     "unknown", "Do not send anyone until the place is known"),
    ("incident_type", "everyone", "What kind of incident is it?", INCIDENT_ANSWERS,
     AREA["incident_types"][0], f"Treat it as {AREA['incident_types'][0]}"),
    ("people_inside", "fire_rescue", "Are people still inside the building?",
     {"Yes": "yes", "No": "no", **DONT_KNOW},
     "yes", "Assume people are inside"),
    ("power_line", "eb", "Is the power line to the houses live?",
     {"Live": "live", "Off": "off", **DONT_KNOW},
     "live", "Treat the line as live"),
    ("water_depth", "flood", "How deep is the water on the access road?",
     {"Dry": "dry", "Ankle": "ankle", "Knee": "knee", **DONT_KNOW},
     "knee", "Treat the water as knee-deep"),
    ("hospital_on_line", "eb", "Is a hospital fed by the same power line?",
     {"Yes": "yes", "No": "no", **DONT_KNOW},
     "yes", "Assume a hospital is on the line"),
    ("hospital_backup", "eb", "Is the hospital's backup power confirmed?",
     {"Yes": "confirmed", "No": "failed", **DONT_KNOW},
     "failed", "Treat the backup as failed"),
    ("closed_roads", "police", "Which roads are closed? (road ids, comma separated)", {},
     [], "Plan with no roads known closed; units must report blocked roads"),
    ("injured", "fire_rescue", "How many people are injured?", {},
     1, "Assume at least one person is injured"),
]

ORDER = [q[0] for q in QUESTIONS]
SAFER = {q[0]: (q[4], q[5]) for q in QUESTIONS}

# An "unknown" from these sources means someone already answered "Don't know": do not ask again.
ANSWERED_UNKNOWN = {"question", "form"}


def _needs_asking(fact: Optional[Fact]) -> bool:
    if fact is None:
        return True
    if fact.value != "unknown":
        return False
    return fact.source not in ANSWERED_UNKNOWN      # e.g. "change" (a doubted fact) or a caller who did not know


def next_question(facts: list[Fact]) -> Optional[Question]:
    by_name = {f.name: f for f in facts}
    if by_name.get("supported") and by_name["supported"].value == "no":
        return None                                  # outside the demo area: nothing to plan, nothing to ask
    for name, asked_by, text, answers, _, if_unknown in QUESTIONS:
        if name != "place" and by_name.get("incident_type") and by_name["incident_type"].value == OTHER:
            return None                              # not an incident this demo covers: ask nothing more
        if name == "hospital_backup":
            on_line = by_name.get("hospital_on_line")
            # ask only if a hospital is (or is assumed to be) on the line
            if on_line is not None and on_line.value == "no":
                continue
            if on_line is None or (on_line.value == "unknown" and _needs_asking(on_line)):
                continue                             # ask hospital_on_line first; it comes earlier in the order
        if _needs_asking(by_name.get(name)):
            return Question(fact=name, asked_by=asked_by, text=text, answers=answers, if_unknown=if_unknown)
    return None
