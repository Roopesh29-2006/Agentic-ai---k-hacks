"""Part 1: real choices (POL_POWER, far-hospital ambulances), judged and checked by code."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from shared.fakes import _load
from shared.shapes import Arrival, CascadeWarning, Change, Fact, TravelTime
from module1_think import agents, ai
from module1_think.api import judge, propose
from module1_think.tests.test_judge import BASE, SAFE_ORDER, arrivals, replace, run, schedule, with_fact

ROOT = Path(__file__).resolve().parents[2]
F, T = _load("facts", Fact), _load("times", TravelTime)
OPTS = json.loads((ROOT / "data" / "options.json").read_text(encoding="utf-8"))


def real_module3_planner():
    """Module 3's make_plan as it is on origin/module3, loaded without changing it. None if not fetched."""
    try:
        src = subprocess.run(["git", "show", "origin/module3:module3_plan/planner.py"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    path = Path(tempfile.mkdtemp()) / "module3_real_planner.py"
    path.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("module3_real_planner", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.make_plan


class NewOptions(unittest.TestCase):
    def test_existing_option_stays_first_in_group(self):
        first = {}
        for o in OPTS:
            first.setdefault(o["group"], o["option_id"])
        self.assertEqual((first["POL_HOLD"], first["AMB_A"], first["AMB_B"]), ("POL_HOLD", "AMB_A", "AMB_B"))

    def test_shapes(self):
        o = {x["option_id"]: x for x in OPTS}
        self.assertEqual((o["POL_POWER"]["minutes"], o["POL_POWER"]["gives"], o["POL_POWER"]["zone"]),
                         (8, ["manned:junction_1"], "junction_1"))
        for a in ("AMB_A", "AMB_B"):
            far = o[f"{a}_FAR"]
            self.assertEqual((far["units"], far["zone"], far["needs"], far["gives"], far["minutes"]),
                             (o[a]["units"], o[a]["zone"], o[a]["needs"], o[a]["gives"], 8))


class JudgeHolds(unittest.TestCase):
    LEAVE = [("POL_X", "police_1"), ("EB_SECTION", "eb_crew", ["manned:junction_1"]), ("POL_CLEAR", "police_1")]

    def spec(self, hold):
        rest = [r for r in SAFE_ORDER if r[0] not in ("POL_HOLD", "POL_CLEAR", "EB_SECTION")]
        return [((hold,) + r[1:]) if r[0] == "POL_X" else r for r in self.LEAVE] + rest

    def test_power_unit_keeps_junction_safe_after_team_leaves(self):
        v = run(schedule(self.spec("POL_POWER")))
        self.assertNotEqual(v["safety"].result, "block", v["safety"].reason)
        self.assertNotEqual(v["feasibility"].result, "block", v["feasibility"].reason)

    def test_hold_by_hand_needs_team_to_stay(self):
        v = run(schedule(self.spec("POL_HOLD")))
        self.assertEqual(v["safety"].result, "block")
        self.assertIn("held and then left", v["safety"].reason)


class JudgeNearHospital(unittest.TestCase):
    def test_near_hospital_backup_unknown_warns(self):
        v = run(BASE)["side_effects"]
        self.assertEqual(v.result, "warn")
        self.assertIn("near hospital", v.reason)

    def test_far_hospital_no_warning(self):
        plan = schedule(replace(replace(SAFE_ORDER, "AMB_A", ("AMB_A_FAR", "ambulance_1")),
                                "AMB_B", ("AMB_B_FAR", "ambulance_2")))
        v = run(plan)
        self.assertNotIn("near hospital", v["side_effects"].reason)
        self.assertNotEqual(v["feasibility"].result, "block", v["feasibility"].reason)

    def test_backup_confirmed_no_warning(self):
        self.assertNotIn("near hospital", run(BASE, facts=with_fact("hospital_backup", "confirmed"))["side_effects"].reason)


class NewMainReasons(unittest.TestCase):
    def test_frees_unit(self):
        v = agents.agent_view("police", F, T, [], [], [])
        self.assertTrue(agents.reason_is_true("frees_unit", v, "POL_POWER", "police_2"))
        self.assertFalse(agents.reason_is_true("frees_unit", v, "POL_HOLD", "police_2"))

    def test_safer_destination(self):
        v = agents.agent_view("fire_rescue", F, T, [], [], [])
        self.assertTrue(agents.reason_is_true("safer_destination", v, "AMB_A_FAR", "ambulance_1"))
        self.assertFalse(agents.reason_is_true("safer_destination", v, "AMB_A", "ambulance_1"))
        ok = agents.agent_view("fire_rescue", with_fact("hospital_backup", "confirmed"), T, [], [], [])
        self.assertFalse(agents.reason_is_true("safer_destination", ok, "AMB_A_FAR", "ambulance_1"))

    def test_trade_offs_shown_to_agent(self):
        v = agents.agent_view("police", F, T, [], [], [])
        self.assertIn("free afterwards", next(o for o in v["options"] if o["option_id"] == "POL_POWER")["trade_off"])

    def test_ai_choice_with_true_new_reason_kept(self):
        def ask(system, *a, **k):
            if "fire_rescue agent" in system:
                view = json.loads(a[0])
                picks = {o["group"]: {"option_id": o["option_id"], "unit": o["available_units"][0]["unit"],
                                      "main_reason": "only_unit_left", "reason": "x"} for o in view["options"]}
                picks["AMB_A"] = {"option_id": "AMB_A_FAR", "unit": "ambulance_1", "main_reason": "safer_destination",
                                  "reason": "Hospital backup unknown, use the far hospital."}
                return {"picks": picks}, "t"
            return None, "no key: test"
        with mock.patch.object(ai, "ask_json", ask):
            p = {x.option_id: x for x in propose(F, T, [], [], [])}
        self.assertIn("AMB_A_FAR", p)
        self.assertIn("main_reason: safer_destination, checked: true", p["AMB_A_FAR"].reason)

    def test_no_key_backup_rule_unchanged(self):
        with mock.patch.object(ai, "_key", lambda: None):
            ids = {x.option_id for x in propose(F, T, [], [], [])}
        self.assertTrue({"POL_HOLD", "AMB_A", "AMB_B", "EB_WHOLE"} <= ids)
        self.assertFalse({"POL_POWER", "AMB_A_FAR", "AMB_B_FAR"} & ids)


class RealModule3Planner(unittest.TestCase):
    def setUp(self):
        self.make_plan = real_module3_planner()
        if self.make_plan is None:
            self.skipTest("origin/module3 not fetched")

    def test_police_2_alone_with_power_unit(self):
        ch = [Change(kind="remove_unit", target="police_1")]
        with mock.patch.object(ai, "_key", lambda: None):
            props = propose(F, T, _load("warnings_first_try", CascadeWarning), ["EB_WHOLE"], ch)
        props = [p if p.option_id != "POL_HOLD" else p.model_copy(update={
            "option_id": "POL_POWER", "minutes": 8, "action": "Bring a portable power unit for the junction signals"})
                 for p in props]
        plan = self.make_plan(props, T, ch)
        self.assertEqual(plan.status, "ok", plan.problems)
        arr = [Arrival(option_id=s.option_id, unit=s.unit, planned=next(t.minutes for t in T if t.unit == s.unit
                                                                          and t.zone == s.zone),
                       simulated=None) for s in plan.steps]
        arr = [a.model_copy(update={"simulated": a.planned}) for a in arr]
        v = {x.judge: x for x in judge(plan, F, arr, [], ch)}
        self.assertNotEqual(v["safety"].result, "block", v["safety"].reason)
        self.assertNotEqual(v["feasibility"].result, "block", v["feasibility"].reason)


if __name__ == "__main__":
    unittest.main()
