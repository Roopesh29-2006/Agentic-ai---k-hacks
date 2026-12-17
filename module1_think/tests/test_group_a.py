"""Group A: units and needs in propose, checked with real travel times and Module 3's planner v2."""
import unittest
from unittest import mock

from shared.fakes import _load
from shared.shapes import Arrival, CascadeWarning, Change, Fact, TravelTime
from module1_think import agents, ai
from module1_think.api import judge, propose
from module1_think.tests.planner_v2 import make_plan

F, T = _load("facts", Fact), _load("times", TravelTime)
W1 = _load("warnings_first_try", CascadeWarning)
NO_P1 = [Change(kind="remove_unit", target="police_1")]
NO_POLICE = NO_P1 + [Change(kind="remove_unit", target="police_2")]
TRAVEL = {(t.unit, t.zone): t.minutes for t in T}


def no_key():
    return mock.patch.object(ai, "_key", lambda: None)


def by_id(props):
    return {p.option_id: p for p in props}


def arrivals(plan):
    return [Arrival(option_id=s.option_id, unit=s.unit, planned=TRAVEL[(s.unit, s.zone)],
                    simulated=TRAVEL[(s.unit, s.zone)]) for s in plan.steps]


def ai_picks_same_unit(system, *a, **k):
    """The AI puts one unit on both jobs; code must spread them."""
    same = {"police agent": {"POL_CLEAR": ("POL_CLEAR", "police_2"), "POL_HOLD": ("POL_HOLD", "police_2")},
            "fire_rescue agent": {"AMB_A": ("AMB_A", "ambulance_1"), "AMB_B": ("AMB_B", "ambulance_1")}}
    for who, picks in same.items():
        if who in system:
            view = __import__("json").loads(a[0])
            out = {g: {"option_id": o, "unit": u, "main_reason": "fastest", "reason": "test"} for g, (o, u) in
                   picks.items()}
            for o in view["options"]:            # other groups: first option, first unit
                out.setdefault(o["group"], {"option_id": o["option_id"], "unit": o["available_units"][0]["unit"],
                                            "main_reason": "only_unit_left", "reason": "test"})
            return {"picks": out}, "test"
    return None, "no key: test"


class A1_DifferentFreeUnits(unittest.TestCase):
    def test_ai_same_police_unit_is_spread(self):
        with mock.patch.object(ai, "ask_json", ai_picks_same_unit):
            p = by_id(propose(F, T, [], [], []))
        self.assertEqual({p["POL_CLEAR"].unit, p["POL_HOLD"].unit}, {"police_1", "police_2"})
        self.assertEqual({p["AMB_A"].unit, p["AMB_B"].unit}, {"ambulance_1", "ambulance_2"})

    def test_real_travel_times_two_units_finish_sooner(self):
        with no_key():
            props = propose(F, T, [], [], [])
        plan = make_plan(props, T, [])
        police = {s.option_id: s for s in plan.steps if s.department == "police"}
        # police_2 clears (3 + 3), police_1 holds (4 + 1): both done by minute 6, in parallel
        self.assertLessEqual(max(s.end for s in police.values()), 6)
        self.assertNotEqual(police["POL_CLEAR"].unit, police["POL_HOLD"].unit)


class A2_OneUnitDoesBoth(unittest.TestCase):
    def test_police_2_does_both_hold_last(self):
        with no_key():
            props = propose(F, T, W1, ["EB_WHOLE"], NO_P1)
        p = by_id(props)
        self.assertEqual((p["POL_CLEAR"].unit, p["POL_HOLD"].unit), ("police_2", "police_2"))
        plan = make_plan(props, T, NO_P1)
        self.assertEqual(plan.status, "ok", plan.problems)
        jobs = [s.option_id for s in sorted(plan.steps, key=lambda s: s.start) if s.unit == "police_2"]
        self.assertEqual(jobs, ["POL_CLEAR", "POL_HOLD"])                 # holding job last
        v = {x.judge: x for x in judge(plan, F, arrivals(plan), W1, NO_P1)}
        self.assertNotEqual(v["safety"].result, "block", v["safety"].reason)
        self.assertNotEqual(v["feasibility"].result, "block", v["feasibility"].reason)


class A3_NoUnitCanClearRoad(unittest.TestCase):
    def test_need_removed_and_side_effects_warn(self):
        with no_key():
            props = propose(F, T, W1, ["EB_WHOLE"], NO_POLICE)
        p = by_id(props)
        self.assertNotIn("POL_CLEAR", p)
        self.assertNotIn("clear:access_road", p["FIRE_A"].needs)
        self.assertIn("need 'clear:access_road' removed", p["FIRE_A"].reason)
        plan = make_plan(props, T, NO_POLICE)
        self.assertEqual(plan.status, "ok", plan.problems)
        v = {x.judge: x for x in judge(plan, F, arrivals(plan), W1, NO_POLICE)}
        self.assertEqual(v["side_effects"].result, "warn")
        self.assertIn("without 'clear:access_road'", v["side_effects"].reason)

    def test_hard_needs_never_removed(self):
        with no_key():
            p = by_id(propose(F, T, [], [], [Change(kind="remove_unit", target="eb_tester")]))
        self.assertIn("power_confirmed:houses", p["FIRE_A"].needs)       # rule 1 is hard


class A4_FixNeedOnlyIfAvailable(unittest.TestCase):
    def test_no_police_eb_chooses_pole(self):
        with no_key():
            p = by_id(propose(F, T, W1, ["EB_WHOLE"], NO_POLICE))
        self.assertIn("EB_POLE", p)
        self.assertNotIn("manned:junction_1", p["EB_POLE"].needs)
        self.assertIn("no available unit can give manned:junction_1", p["EB_POLE"].reason)

    def test_no_police_before_rejection_also_pole(self):
        with no_key():
            p = by_id(propose(F, T, W1, [], NO_POLICE))
        self.assertIn("EB_POLE", p)

    def test_agent_is_told_fix_is_impossible(self):
        v = agents.agent_view("eb", F, T, W1, ["EB_WHOLE"], NO_POLICE)
        sec = next(o for o in v["options"] if o["option_id"] == "EB_SECTION")
        self.assertTrue(any("NOT possible" in w for w in sec["warnings_hit"]))

    def test_with_police_section_keeps_junction_need(self):
        with no_key():
            p = by_id(propose(F, T, W1, ["EB_WHOLE"], []))
        self.assertIn("manned:junction_1", p["EB_SECTION"].needs)


if __name__ == "__main__":
    unittest.main()


class CodeRewritesReasonWhenItChangesTheChoice(unittest.TestCase):
    def test_moved_unit_gets_code_sentence(self):
        def ask(system, *a, **k):
            if "police agent" in system:
                return {"picks": {"POL_CLEAR": {"option_id": "POL_CLEAR", "unit": "police_2", "main_reason": "fastest",
                                                "reason": "AI SENTENCE clear"},
                                  "POL_HOLD": {"option_id": "POL_HOLD", "unit": "police_2", "main_reason": "fastest",
                                               "reason": "AI SENTENCE Police 2 reaches the junction first."}}}, "t"
            return None, "no key: test"
        with mock.patch.object(ai, "ask_json", ask):
            p = by_id(propose(F, T, [], [], []))
        hold = p["POL_HOLD"]
        self.assertEqual(hold.unit, "police_1")
        self.assertNotIn("AI SENTENCE", hold.reason)
        self.assertTrue(hold.reason.startswith("Reason written by code: police_2 already has another job"))
        self.assertIn("Traffic police team 1 ready at minute 5", hold.reason)
        self.assertIn("AI SENTENCE clear", p["POL_CLEAR"].reason)          # untouched job keeps the AI sentence

    def test_moved_fallback_keeps_fallback_label(self):
        with no_key():
            p = by_id(propose(F, T, [], [], []))
        moved = [x for x in p.values() if "already has another job" in x.reason]
        self.assertTrue(moved)
        for x in moved:
            self.assertTrue(x.reason.startswith("Fallback, AI not used"))
            self.assertIn(x.unit.replace("_", " ").split()[0], x.reason.lower())

    def test_switched_option_drops_ai_sentence(self):
        def ask(system, *a, **k):
            if "eb agent" in system:
                return {"picks": {"EB_CUT": {"option_id": "EB_WHOLE", "unit": "eb_control", "main_reason": "fastest",
                                             "reason": "AI SENTENCE whole feeder"},
                                  "EB_TEST": {"option_id": "EB_TEST", "unit": "eb_tester",
                                              "main_reason": "only_option_left", "reason": "AI SENTENCE test"}}}, "t"
            return None, "no key: test"
        with mock.patch.object(ai, "ask_json", ask):
            p = by_id(propose(F, T, W1, [], []))
        switched = next(x for x in p.values() if x.department == "eb" and x.option_id != "EB_TEST")
        self.assertNotEqual(switched.option_id, "EB_WHOLE")
        self.assertTrue(switched.reason.startswith("Switched from EB_WHOLE by code"))
        self.assertNotIn("AI SENTENCE", switched.reason)
