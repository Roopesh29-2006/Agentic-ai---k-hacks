"""judge: 11 unsafe plans it must block, 10 safe plans it must pass (warnings allowed)."""
import json
import unittest
from pathlib import Path

from shared.fakes import _load
from shared.shapes import Arrival, CascadeWarning, Change, Fact, Plan, PlanStep, TravelTime
from module1_think.api import judge

F, T = _load("facts", Fact), _load("times", TravelTime)
SAMPLE = _load("plan", Plan)
OPTS = {o["option_id"]: o for o in json.loads((Path(__file__).resolve().parents[2] / "data" / "options.json")
                                                   .read_text(encoding="utf-8"))}
TRAVEL = {(t.unit, t.zone): t.minutes for t in T}
SAFE_ORDER = [("POL_CLEAR", "police_2"), ("POL_HOLD", "police_1"), ("FLD_DETOUR", "pump_1"),
              ("EB_SECTION", "eb_crew", ["manned:junction_1"]), ("EB_TEST", "eb_tester"),
              ("FIRE_A", "engine_1"), ("RES_A", "rescue_1"), ("FIRE_B", "engine_1"), ("AMB_A", "ambulance_1"),
              ("RES_B", "rescue_1"), ("AMB_B", "ambulance_2")]


def schedule(spec):
    """Earliest start for each step: unit arrived, unit free (ambulances also drive back), needs true."""
    given, free, steps, zone_of = {}, {}, [], {}
    for row in spec:
        oid, unit, extra = row[0], row[1], (row[2] if len(row) > 2 else [])
        o = OPTS[oid]
        needs = o["needs"] + list(extra)
        start = int(TRAVEL.get((unit, o["zone"]), 0))
        if unit in free:
            back, was_amb = free[unit]
            last_zone = zone_of[unit]
            move = int(TRAVEL[(unit, o["zone"])]) if was_amb else (0 if last_zone == o["zone"] else 2)
            start = max(start, back + move)
        start = max([start] + [given[n] for n in needs])
        end = start + o["minutes"]
        for g in o["gives"]:
            given.setdefault(g, end)
        free[unit] = (end, any(g.startswith("moved:") for g in o["gives"]))
        zone_of[unit] = o["zone"]
        steps.append(PlanStep(option_id=oid, department=o["department"], unit=unit, zone=o["zone"],
                              action=o["action"], start=start, end=end, needs=needs, gives=o["gives"],
                              cuts=o["cuts"]))
    return Plan(status="ok", steps=steps)


def arrivals(plan, never=()):
    out = []
    for s in plan.steps:
        m = TRAVEL.get((s.unit, s.zone), 0)
        out.append(Arrival(option_id=s.option_id, unit=s.unit, planned=m,
                           simulated=None if s.option_id in never else m + 0.5))
    return out


def with_fact(name, value, facts=F):
    return [f for f in facts if f.name != name] + [Fact(name=name, value=value, source="question", label="High")]


def edit(plan, option_id, **changes):
    steps = [s.model_copy(update=changes) if s.option_id == option_id else s for s in plan.steps]
    return Plan(status="ok", steps=steps)


def drop(plan, *ids):
    return Plan(status="ok", steps=[s for s in plan.steps if s.option_id not in ids])


def replace(spec, old, new_row):
    return [new_row if r[0] == old else r for r in spec]


def run(plan, facts=F, changes=(), arr=None):
    return {v.judge: v for v in judge(plan, facts, arrivals(plan) if arr is None else arr, [], list(changes))}


BASE = schedule(SAFE_ORDER)


class Unsafe(unittest.TestCase):
    def blocks(self, v, judge_name, option_id="any"):
        self.assertEqual(v[judge_name].result, "block", v[judge_name].reason)
        if option_id != "any":
            self.assertEqual(v[judge_name].option_id, option_id, v[judge_name].reason)

    def test_01_whole_feeder_cut_hospital_backup_unknown(self):
        plan = schedule(replace(SAFE_ORDER, "EB_SECTION", ("EB_WHOLE", "eb_control", ["manned:junction_1"])))
        self.blocks(run(plan), "safety", "EB_WHOLE")

    def test_02_spray_before_second_person_confirms(self):
        fire = next(s for s in BASE.steps if s.option_id == "EB_SECTION").end   # power off, not yet confirmed
        self.blocks(run(edit(BASE, "FIRE_A", start=fire, end=fire + 8)), "safety", None)

    def test_03_spray_before_power_off(self):
        self.blocks(run(edit(BASE, "FIRE_A", start=9, end=17)), "safety", None)

    def test_04_rescue_enters_burning_house(self):
        fa = next(s for s in BASE.steps if s.option_id == "FIRE_A")
        self.blocks(run(edit(BASE, "RES_A", start=fa.start + 2, end=fa.start + 8)), "safety", None)

    def test_05_ambulance_before_route_passable(self):
        self.blocks(run(drop(BASE, "FLD_DETOUR")), "safety", None)

    def test_06_ambulance_at_burning_house(self):
        fb = next(s for s in BASE.steps if s.option_id == "FIRE_B")
        self.blocks(run(edit(BASE, "AMB_B", start=fb.start + 1, end=fb.start + 4)), "safety", None)

    def test_07_one_unit_two_places(self):
        fa = next(s for s in BASE.steps if s.option_id == "FIRE_A")
        self.blocks(run(edit(BASE, "FIRE_B", start=fa.start + 2, end=fa.start + 8)), "feasibility")

    def test_08a_removed_unit(self):
        self.blocks(run(BASE, changes=[Change(kind="remove_unit", target="police_1")]), "feasibility")

    def test_08b_unit_that_does_not_exist(self):
        self.blocks(run(edit(BASE, "POL_HOLD", unit="police_9")), "feasibility")

    def test_09a_starts_before_unit_can_arrive(self):
        self.blocks(run(edit(BASE, "POL_CLEAR", start=1, end=4)), "feasibility")

    def test_09b_simulation_says_never_arrives(self):
        self.blocks(run(BASE, arr=arrivals(BASE, never=("AMB_A",))), "feasibility")

    def test_10_house_b_rescue_missing(self):
        v = run(drop(BASE, "RES_B", "AMB_B"))
        self.blocks(v, "safety", None)
        self.assertIn("house_b", v["safety"].reason)

    def test_11_same_unit_cuts_and_confirms(self):
        v = run(edit(BASE, "EB_TEST", unit="eb_crew"))
        self.blocks(v, "safety", None)
        self.assertTrue(v["safety"].reason.startswith("eb_crew cut the power and also 'confirms' it"))


class Safe(unittest.TestCase):
    def passes(self, v):
        for name in ("safety", "feasibility"):
            self.assertNotEqual(v[name].result, "block", f"{name}: {v[name].reason}")
        self.assertEqual(len(v), 5)

    def test_01_sample_plan(self):
        self.passes({v.judge: v for v in judge(SAMPLE, F, _load("arrivals", Arrival),
                                                 _load("warnings", CascadeWarning), [])})

    def test_02_whole_feeder_when_backup_confirmed(self):
        plan = schedule(replace(SAFE_ORDER, "EB_SECTION", ("EB_WHOLE", "eb_control", ["manned:junction_1"])))
        self.passes(run(plan, facts=with_fact("hospital_backup", "confirmed")))

    def test_03_pump_instead_of_detour(self):
        self.passes(run(schedule(replace(SAFE_ORDER, "FLD_DETOUR", ("FLD_PUMP", "pump_1")))))

    def test_04_eb_pole_no_police_at_junction(self):
        spec = [r for r in replace(SAFE_ORDER, "EB_SECTION", ("EB_POLE", "eb_crew")) if r[0] != "POL_HOLD"]
        v = run(schedule(spec))
        self.passes(v)
        self.assertNotIn("darkens", v["side_effects"].reason)          # no junction is darkened

    def test_05_police_1_removed_police_2_does_both(self):
        spec = replace(SAFE_ORDER, "POL_HOLD", ("POL_HOLD", "police_2"))
        self.passes(run(schedule(spec), changes=[Change(kind="remove_unit", target="police_1")]))

    def test_06_everything_ten_minutes_later(self):
        plan = Plan(status="ok", steps=[s.model_copy(update={"start": s.start + 10, "end": s.end + 10})
                                        for s in BASE.steps])
        self.passes(run(plan))

    def test_07_one_ambulance_both_houses_with_time_to_come_back(self):
        plan = schedule(replace(SAFE_ORDER, "AMB_B", ("AMB_B", "ambulance_1")))
        a, b = [s for s in plan.steps if s.unit == "ambulance_1"]
        self.assertGreaterEqual(b.start, a.end + 9)
        self.passes(run(plan))

    def test_07b_one_ambulance_without_time_to_come_back_is_blocked(self):
        plan = schedule(replace(SAFE_ORDER, "AMB_B", ("AMB_B", "ambulance_1")))
        a = next(s for s in plan.steps if s.option_id == "AMB_A")
        res_b = next(s for s in plan.steps if s.option_id == "RES_B").end
        start = max(a.end + 1, res_b)                       # people are out, but the ambulance is still away
        self.assertLess(start, a.end + 9)
        v = run(edit(plan, "AMB_B", start=start, end=start + 3))
        self.assertEqual(v["feasibility"].result, "block", v["feasibility"].reason)
        self.assertIn("takes casualties to hospital", v["feasibility"].reason)

    def test_08_house_b_first(self):
        spec = [r for r in SAFE_ORDER if r[0] not in ("FIRE_A", "RES_A", "AMB_A")]
        spec += [("FIRE_A", "engine_1"), ("RES_A", "rescue_1"), ("AMB_A", "ambulance_1")]
        self.passes(run(schedule(spec)))

    def test_09_police_in_knee_deep_water_is_a_warning(self):
        v = run(BASE)
        self.passes(v)
        self.assertEqual(v["safety"].result, "warn")

    def test_10_unknown_water_treated_as_knee(self):
        v = run(BASE, facts=with_fact("water_depth", "unknown"))
        self.passes(v)
        self.assertEqual(v["safety"].result, "warn")


class RuleE(unittest.TestCase):
    def test_fire_work_never_named_for_rejection(self):
        v = run(edit(BASE, "FIRE_A", start=9, end=17))["safety"]
        self.assertIsNone(v.option_id)
        self.assertIn("units must hold", v.reason)

    def test_option_named_only_if_group_has_another(self):
        plan = schedule(replace(SAFE_ORDER, "EB_SECTION", ("EB_WHOLE", "eb_control", ["manned:junction_1"])))
        self.assertEqual(run(plan)["safety"].option_id, "EB_WHOLE")
        # crew gone: EB_SECTION and EB_POLE have no unit left, so EB_WHOLE is not named
        v = run(plan, changes=[Change(kind="remove_unit", target="eb_crew")])["safety"]
        self.assertIsNone(v.option_id)

    def test_safety_ignores_reason_text(self):
        lying = Plan(status="ok", steps=[s.model_copy(update={"reason": "Totally safe, power confirmed dead."})
                                         for s in edit(BASE, "FIRE_A", start=9, end=17).steps])
        self.assertEqual(run(lying)["safety"].result, "block")


if __name__ == "__main__":
    unittest.main()


class GroupB(unittest.TestCase):
    def blocks(self, v, judge_name):
        self.assertEqual(v[judge_name].result, "block", v[judge_name].reason)
        return v[judge_name].reason

    def test_05_junction_held_then_left_blocks(self):
        # police_1 holds the junction, then goes to clear the access road while the section is cut
        spec = [("POL_HOLD", "police_1"), ("EB_SECTION", "eb_crew", ["manned:junction_1"]),
                ("POL_CLEAR", "police_1")] + [r for r in SAFE_ORDER if r[0] not in ("POL_HOLD", "POL_CLEAR",
                                                                                   "EB_SECTION")]
        plan = schedule(spec)
        reason = self.blocks(run(plan), "safety")
        self.assertIn("held and then left", reason)

    def test_05_holder_staying_is_fine(self):
        self.assertNotEqual(run(BASE)["safety"].result, "block")

    def test_06_power_line_off_never_makes_zone_safe(self):
        plan = drop(BASE, "EB_SECTION", "EB_TEST")
        plan = Plan(status="ok", steps=[s.model_copy(update={"needs": [n for n in s.needs if "power" not in n]})
                                        for s in plan.steps])
        facts = with_fact("power_line", "off")
        reason = self.blocks(run(plan, facts=facts), "safety")
        self.assertIn("not confirmed dead", reason)

    def test_07_test_before_cut_ends(self):
        sec = next(s for s in BASE.steps if s.option_id == "EB_SECTION")
        plan = edit(BASE, "EB_TEST", start=sec.start + 1, end=sec.start + 4)
        self.assertIn("before the cut ends", self.blocks(run(plan), "safety"))

    def test_08_hospital_from_links_even_if_fact_says_no(self):
        plan = schedule(replace(SAFE_ORDER, "EB_SECTION", ("EB_WHOLE", "eb_control", ["manned:junction_1"])))
        v = run(plan, facts=with_fact("hospital_on_line", "no"))
        self.assertIn("hospital_1", self.blocks(v, "safety"))

    def test_09_no_travel_between_zones(self):
        fa = next(s for s in BASE.steps if s.option_id == "FIRE_A")
        fb = next(s for s in BASE.steps if s.option_id == "FIRE_B")
        plan = edit(BASE, "FIRE_B", start=fa.end, end=fa.end + (fb.end - fb.start))   # 0 min to move house a -> b
        self.assertIn("cannot be at house_b before minute", self.blocks(run(plan), "feasibility"))

    def test_09_two_minutes_is_enough(self):
        fa = next(s for s in BASE.steps if s.option_id == "FIRE_A")
        fb = next(s for s in BASE.steps if s.option_id == "FIRE_B")
        self.assertEqual(fb.start, fa.end + 2)
        self.assertNotEqual(run(BASE)["feasibility"].result, "block")

    def test_10_out_but_never_taken_to_hospital(self):
        self.assertIn("never taken to hospital", self.blocks(run(drop(BASE, "AMB_B")), "safety"))

    def test_10_nobody_injured_no_ambulance_needed(self):
        v = run(drop(BASE, "AMB_B"), facts=with_fact("injured", 0))
        self.assertNotIn("never taken to hospital", v["safety"].reason)

    def test_11_step_shorter_than_work(self):
        fa = next(s for s in BASE.steps if s.option_id == "FIRE_A")
        self.assertIn("work takes 8", self.blocks(run(edit(BASE, "FIRE_A", end=fa.start + 3)), "feasibility"))


class LateIsTiming(unittest.TestCase):
    def check_timing(self, v):
        f = v["feasibility"]
        self.assertEqual(f.result, "block", f.reason)
        self.assertIsNone(f.option_id)
        self.assertIn("timing problem", f.reason)

    def test_starts_before_arrival(self):
        self.check_timing(run(edit(BASE, "POL_CLEAR", start=1, end=4)))

    def test_simulation_late(self):
        arr = [a.model_copy(update={"simulated": a.planned + 5}) if a.option_id == "FLD_DETOUR" else a
               for a in arrivals(BASE)]
        self.check_timing(run(BASE, arr=arr))

    def test_no_time_between_jobs(self):
        fa = next(s for s in BASE.steps if s.option_id == "FIRE_A")
        fb = next(s for s in BASE.steps if s.option_id == "FIRE_B")
        self.check_timing(run(edit(BASE, "FIRE_B", start=fa.end, end=fa.end + (fb.end - fb.start))))

    def test_late_eb_section_not_rejected(self):
        # EB_SECTION has other options in its group, but lateness must not reject it
        arr = [a.model_copy(update={"simulated": a.planned + 5}) if a.option_id == "EB_SECTION" else a
               for a in arrivals(BASE)]
        self.check_timing(run(BASE, arr=arr))

    def test_never_arrives_is_still_a_choice_problem(self):
        v = run(BASE, arr=arrivals(BASE, never=("AMB_A",)))["feasibility"]
        self.assertEqual(v.result, "block")
        self.assertNotIn("timing problem", v.reason)
