"""Flood rescue: options, reader, judge (5 unsafe, 5 safe), and fire left as it was."""
import json
import unittest
from pathlib import Path
from unittest import mock

from shared.fakes import _load
from shared.shapes import Change, Fact, TravelTime
from module1_think import agents, ai
from module1_think.api import judge, next_question, propose, read_report
from module1_think.tests.test_judge import drop, edit, replace, run, schedule, with_fact

ROOT = Path(__file__).resolve().parents[2]
F, T = _load("facts", Fact), _load("times", TravelTime)
FLOOD = with_fact("incident_type", "flood rescue")
OPTS = json.loads((ROOT / "data" / "options.json").read_text(encoding="utf-8"))
NO_POLICE = [Change(kind="remove_unit", target="police_1"), Change(kind="remove_unit", target="police_2")]

ORDER = [("POL_CLEAR", "police_2"), ("POL_HOLD", "police_1"), ("FLD_DETOUR", "pump_1"),
         ("EB_SECTION", "eb_crew", ["manned:junction_1"]), ("EB_TEST", "eb_tester"),
         ("TRUCK_A", "engine_1"), ("BOAT_B", "rescue_1"), ("AMB_A", "ambulance_1"), ("AMB_B", "ambulance_2")]
BASE = schedule(ORDER)


def no_key():
    return mock.patch.object(ai, "_key", lambda: None)


class Options(unittest.TestCase):
    def test_incidents_on_every_option(self):
        by = {o["option_id"]: o for o in OPTS}
        self.assertTrue(all(o.get("incidents") and o.get("sop") for o in OPTS))
        self.assertEqual(by["FIRE_A"]["incidents"], ["fire"])
        self.assertEqual(by["RES_B"]["incidents"], ["fire"])
        self.assertEqual(by["EB_POLE"]["incidents"][:2], ["fire", "flood rescue"])   # later types may add more
        self.assertIn("hospital power failure", by["FLD_PUMP"]["incidents"])
        self.assertEqual(by["BOAT_A"]["sop"], "Fire III-ii, III-iii")
        self.assertEqual(by["POL_HOLD"]["sop"], "our rule")

    def test_agents_see_only_this_incident(self):
        fire = {o["option_id"] for d in agents.DEPARTMENTS
                for o in agents.agent_view(d, F, T, [], [], [])["options"]}
        flood = {o["option_id"] for d in agents.DEPARTMENTS
                 for o in agents.agent_view(d, FLOOD, T, [], [], [])["options"]}
        self.assertFalse({"BOAT_A", "TRUCK_A", "BOAT_B", "TRUCK_B"} & fire)
        self.assertFalse({"FIRE_A", "FIRE_B", "RES_A", "RES_B"} & flood)
        self.assertTrue({"BOAT_A", "TRUCK_A", "EB_SECTION", "POL_HOLD", "AMB_A", "FLD_PUMP"} <= flood)

    def test_fire_proposals_unchanged(self):
        with no_key():
            ids = [p.option_id for p in propose(F, T, [], [], [])]
        self.assertEqual(ids, ["POL_HOLD", "POL_CLEAR", "EB_WHOLE", "EB_TEST", "FIRE_A", "FIRE_B", "RES_A", "RES_B",
                               "FLD_DETOUR", "AMB_A", "AMB_B"])

    def test_flood_proposals_backup_rule(self):
        with no_key():
            p = {x.option_id: x for x in propose(FLOOD, T, [], [], [])}
        self.assertTrue({"POL_HOLD", "POL_CLEAR", "EB_TEST", "FLD_DETOUR", "AMB_A", "AMB_B"} <= set(p))
        self.assertEqual(len({"BOAT_A", "TRUCK_A"} & set(p)), 1)
        self.assertEqual(len({"BOAT_B", "TRUCK_B"} & set(p)), 1)
        self.assertFalse({"FIRE_A", "RES_A"} & set(p))


class Reader(unittest.TestCase):
    def incident(self, text):
        with no_key():
            return {f.name: f.value for f in read_report(text, [])}

    def test_flood_rescue(self):
        for t in ["Water is up to the knee on River View Road and an old couple is trapped inside house A",
                  "flod water rising in River View Road, 3 people stuk on the terrace",
                  "River View Road la vellam romba, veetla 4 per maattikittanga, kaapathunga",
                  "Thanni full ah irukku River View Road, pasanga sikkikitanga"]:
            f = self.incident(t)
            self.assertEqual(f["incident_type"], "flood rescue", t)
            self.assertEqual(f["people_inside"], "yes", t)

    def test_fire_with_water_stays_fire(self):
        f = self.incident("Fire in house A on River View Road and water everywhere, people trapped")
        self.assertEqual(f["incident_type"], "fire with flooding")

    def test_water_without_people_stuck_is_not_flood_rescue(self):
        self.assertNotEqual(self.incident("Water on River View Road, cars cannot pass").get("incident_type"),
                            "flood rescue")

    def test_ai_flood_rescue_with_fire_word_kept_unknown(self):
        report = "Smoke and water in house A on River View Road, people trapped"
        ans = {"facts": [{"name": "incident_type", "value": "flood rescue", "quote": "water in house A",
                          "second_caller_quote": ""}], "happening_now": "yes"}
        with mock.patch.object(ai, "ask_json", lambda *a, **k: (ans, "test")):
            f = {x.name: x for x in read_report(report, [])}
        self.assertNotEqual(f["incident_type"].value, "flood rescue")

    def test_question_offers_flood_rescue(self):
        q = next_question([Fact(name="place", value="River View Road", source="question", label="High")])
        self.assertEqual(q.answers.get("Flood rescue"), "flood rescue")


class Unsafe(unittest.TestCase):
    def blocks(self, plan, judge_name="safety", facts=FLOOD):
        v = run(plan, facts)
        self.assertEqual(v[judge_name].result, "block", v[judge_name].reason)
        return v[judge_name].reason

    def test_1_boat_in_house_before_power_confirmed(self):
        off = next(s for s in BASE.steps if s.option_id == "EB_SECTION").end
        r = self.blocks(edit(BASE, "BOAT_B", start=off, end=off + 10))
        self.assertIn("not confirmed dead", r)

    def test_2_people_left_in_house_b(self):
        self.assertIn("left inside", self.blocks(drop(BASE, "BOAT_B", "AMB_B")))

    def test_3_people_out_never_to_hospital(self):
        self.assertIn("never taken to hospital", self.blocks(drop(BASE, "AMB_A")))

    def test_4_ambulance_before_route_passable(self):
        self.assertIn("passable", self.blocks(drop(BASE, "FLD_DETOUR")))

    def test_5_whole_feeder_cut_hospital_backup_unknown(self):
        plan = schedule(replace(ORDER, "EB_SECTION", ("EB_WHOLE", "eb_control", ["manned:junction_1"])))
        self.assertIn("backup is not confirmed", self.blocks(plan))


class Safe(unittest.TestCase):
    def passes(self, plan, facts=FLOOD, changes=()):
        v = run(plan, facts, changes)
        for name, verdict in v.items():
            self.assertNotEqual(verdict.result, "block", f"{name}: {verdict.reason}")

    def test_1_truck_a_boat_b(self):
        self.passes(BASE)

    def test_2_boat_a_truck_b(self):
        self.passes(schedule(replace(replace(ORDER, "TRUCK_A", ("BOAT_A", "rescue_1")),
                                     "BOAT_B", ("TRUCK_B", "engine_1"))))

    def test_3_engine_for_both(self):
        self.passes(schedule(replace(ORDER, "BOAT_B", ("TRUCK_B", "engine_1"))))

    def test_4_boat_for_both(self):
        self.passes(schedule(replace(ORDER, "TRUCK_A", ("BOAT_A", "rescue_1"))))

    def test_5_pole_cut_no_police_boats(self):
        order = [("FLD_DETOUR", "pump_1"), ("EB_POLE", "eb_crew"), ("EB_TEST", "eb_tester"),
                 ("BOAT_A", "rescue_1"), ("BOAT_B", "rescue_1"), ("AMB_A", "ambulance_1"), ("AMB_B", "ambulance_2")]
        self.passes(schedule(order), changes=NO_POLICE)


if __name__ == "__main__":
    unittest.main()
