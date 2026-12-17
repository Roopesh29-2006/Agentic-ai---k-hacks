"""The shapes every module passes around. FROZEN: change only if all three agree."""
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

Department = Literal["police", "eb", "fire_rescue", "flood"]
Label = Literal["High", "Medium", "Low"]


class Fact(BaseModel):
    name: str                          # see FACT_NAMES
    value: Any                         # "unknown" when nobody knows
    source: str                        # "caller", "form", "question", "field officer"...
    second_source: Optional[str] = None
    time: str = "21:00"                # HH:MM
    label: Label = "Medium"
    estimated: bool = False


# name -> the values it may hold. Any fact may also be "unknown".
FACT_NAMES = {
    "supported": "yes / no (no = outside data/area.json, so do not plan)",
    "incident_type": "fire with flooding / fire / other text",
    "place": "free text",
    "people_inside": "yes / no",
    "injured": "a whole number",
    "power_line": "live / off",
    "hospital_on_line": "yes / no",
    "hospital_backup": "confirmed / failed",
    "water_depth": "dry / ankle / knee",
    "water_rising": "yes / no",
    "closed_roads": "list of road ids from data/roads.json",
    "crowd": "yes / no",
}


class Question(BaseModel):
    fact: str
    asked_by: str                      # "everyone" or a department
    text: str
    answers: dict[str, Any]            # tap answer -> value to store; {} means free text
    if_unknown: str                    # the safer guess, in plain words


class Change(BaseModel):
    kind: Literal["close_road", "remove_unit", "dark_junction", "doubt_fact", "reserve_unit"]
    target: str                        # road id, unit id, junction id or fact name
    note: str = ""


class TravelTime(BaseModel):
    unit: str
    zone: str
    minutes: Optional[float]           # None = cannot get there
    route: list[str] = Field(default_factory=list)


class Proposal(BaseModel):
    option_id: str                     # id in data/options.json
    department: Department
    action: str
    unit: str
    zone: str
    minutes: int                       # work time, travel not included
    needs: list[str] = Field(default_factory=list)   # "condition:place" that must be true first
    gives: list[str] = Field(default_factory=list)   # "condition:place" that is true afterwards
    cuts: list[str] = Field(default_factory=list)    # what it switches off, e.g. "feeder_1"
    reason: str = ""


class CascadeWarning(BaseModel):
    option_id: str                     # the proposal that causes it
    chain: list[str]                   # ["feeder_1", "hospital_1", "ventilators"]
    hurts: str
    fix_need: Optional[str] = None     # add this to that proposal's "needs" to make it safe
    no_data: bool = False              # True = we know nothing about this item
    text: str


class PlanStep(BaseModel):
    option_id: str
    department: Department
    unit: str
    zone: str
    action: str
    start: int                         # minutes after the report
    end: int
    needs: list[str] = Field(default_factory=list)
    gives: list[str] = Field(default_factory=list)
    cuts: list[str] = Field(default_factory=list)
    route: list[str] = Field(default_factory=list)
    reason: str = ""


class Plan(BaseModel):
    status: Literal["ok", "no_safe_plan"]
    steps: list[PlanStep] = Field(default_factory=list)
    last_person_out: Optional[int] = None
    worst_zone: Optional[str] = None
    worst_wait: Optional[int] = None
    problems: list[str] = Field(default_factory=list)


class Arrival(BaseModel):
    option_id: str
    unit: str
    planned: float                     # minutes
    simulated: Optional[float]         # minutes from SUMO, None = never arrived


class Verdict(BaseModel):
    judge: Literal["safety", "feasibility", "fairness", "data_trust", "side_effects"]
    result: Literal["pass", "warn", "block"]
    option_id: Optional[str] = None    # the option to reject when blocked
    reason: str


class Scores(BaseModel):
    unsafe_entries: int
    last_person_out: Optional[int]
    worst_wait: Optional[int]


class LogRow(BaseModel):
    time: str
    who: str                           # agent, judge, planner or the operator's name
    step: str
    decision: str
    inputs: list[str] = Field(default_factory=list)
    options: list[str] = Field(default_factory=list)
    result: str = ""
