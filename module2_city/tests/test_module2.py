"""Module 2 on many incident cases, not only the sample story.

    python -m unittest module2_city.tests.test_module2      (about 2 minutes, SUMO runs a few times)
"""
import unittest

from shared.fakes import _load
from shared.shapes import Fact, Plan, PlanStep, Proposal, TravelTime
from module2_city import city
from module2_city.api import confirm_run, find_cascades, run_baseline, score, travel_times
from module2_city.scoring import houses, unsafe_steps

FACTS = _load("facts", Fact)
PLAN = _load("plan", Plan)
TIMES = _load("times", TravelTime)
FLOODED = [f"road_{i}" for i in range(1, 9)]
ALL_ROADS = [f"road_{i}" for i in range(1, 13)]


def facts(**changes):
    out = [f.model_copy() for f in FACTS]
    for f in out:
        if f.name in changes:
            f.value = changes[f.name]
    return out


def cut(option, items):
    return Proposal(option_id=option, department="eb", action="cut", unit="eb_crew", zone="section_1",
                    minutes=1, cuts=items)


def step(option, unit, zone, start, end, dept="fire_rescue", gives=(), cuts=()):
    return PlanStep(option_id=option, department=dept, unit=unit, zone=zone, action="x", start=start,
                    end=end, gives=list(gives), cuts=list(cuts))


class Cascades(unittest.TestCase):
    def hurts(self, items):
        return {w.hurts: w for w in find_cascades([cut("X", items)])}

    def test_whole_feeder_hits_hospital_and_ambulance_route(self):
        w = self.hurts(["feeder_1"])
        self.assertEqual(w["hospital_1"].fix_need, "backup_confirmed:hospital_1")
        self.assertEqual(w["ambulance_route"].fix_need, "manned:junction_1")

    def test_section_only_hits_ambulance_route(self):
        self.assertEqual(set(self.hurts(["section_1"])), {"ambulance_route"})

    def test_cut_in_the_middle_of_a_chain(self):
        self.assertIn("ambulance_route", self.hurts(["signals_1"]))

    def test_unknown_item_is_never_silent(self):
        w = self.hurts(["feeder_9"])["feeder_9"]
        self.assertTrue(w.no_data)

    def test_no_cuts_no_warnings(self):
        self.assertEqual(find_cascades([cut("X", [])]), [])
        self.assertEqual(find_cascades([]), [])

    def test_one_warning_per_harm_per_option(self):
        ws = find_cascades([cut("X", ["feeder_1", "section_1"])])
        self.assertEqual(len(ws), 2)


class Scoring(unittest.TestCase):
    def test_sample_plan_is_safe(self):
        self.assertEqual(score(PLAN, FACTS).unsafe_entries, 0)

    def test_power_off_claim_is_not_enough(self):
        p = PLAN.model_copy(deep=True)
        p.steps = [s for s in p.steps if s.option_id != "EB_TEST"]
        self.assertGreater(score(p, facts(power_line="off")).unsafe_entries, 0)

    def test_rescue_before_fire_out_is_unsafe(self):
        p = PLAN.model_copy(deep=True)
        for s in p.steps:
            if s.option_id == "RES_A":
                s.start = 20
        self.assertIn(("RES_A", "fire in house_a"), unsafe_steps(p, FACTS))

    def test_fire_without_flooding(self):
        p = PLAN.model_copy(deep=True)
        p.steps = [s for s in p.steps if s.option_id != "FLD_DETOUR"]
        self.assertEqual(score(p, facts(water_depth="dry")).unsafe_entries, 0)
        self.assertGreater(score(p, facts(water_depth="knee")).unsafe_entries, 0)

    def test_new_house_found_from_the_plan(self):
        p = Plan(status="ok", steps=[step("RES_C", "rescue_1", "house_c", 5, 9, gives=["people_out:house_c"])])
        self.assertIn("house_c", houses(p))
        self.assertGreater(score(p, FACTS).unsafe_entries, 0)       # not confirmed dead, not out
        self.assertIsNone(score(p, FACTS).last_person_out)          # houses a and b never emptied

    def test_empty_plan(self):
        s = score(Plan(status="no_safe_plan"), FACTS)
        self.assertEqual((s.unsafe_entries, s.last_person_out, s.worst_wait), (0, None, None))


class Baseline(unittest.TestCase):
    def test_works_with_any_times(self):
        b = run_baseline(FACTS, TIMES)
        self.assertEqual(b.status, "ok")
        self.assertTrue(any(s.option_id == "EB_WHOLE" for s in b.steps))

    def test_police_wait_for_the_dark(self):
        hold = next(s for s in run_baseline(FACTS, TIMES).steps if s.option_id == "POL_HOLD")
        cut_end = next(s for s in run_baseline(FACTS, TIMES).steps if s.option_id == "EB_WHOLE").end
        self.assertGreaterEqual(hold.start, cut_end + 5)

    def test_unreachable_unit_is_reported(self):
        t = [x.model_copy() for x in TIMES]
        for x in t:
            if x.unit == "engine_1":
                x.minutes = None
        b = run_baseline(FACTS, t)
        self.assertTrue(any("engine_1 cannot reach" in p for p in b.problems))
        self.assertIsNone(score(b, FACTS).last_person_out)

    def test_odd_closed_roads_fact(self):
        run_baseline(facts(closed_roads="unknown"), TIMES)
        run_baseline([f for f in FACTS if f.name != "closed_roads"], TIMES)

    def test_baseline_is_less_safe(self):
        self.assertGreater(score(run_baseline(FACTS, TIMES), FACTS).unsafe_entries, 0)


class Simulation(unittest.TestCase):
    """These run SUMO."""

    def minutes(self, closed, dark=()):
        return {(t.unit, t.zone): t.minutes for t in travel_times(closed, list(dark))}

    def test_every_unit_reaches_every_zone_with_flooded_roads(self):
        m = self.minutes(FLOODED)
        self.assertEqual([k for k, v in m.items() if v is None], [])

    def test_dark_junction_is_slower(self):
        normal, dark = self.minutes(FLOODED), self.minutes(FLOODED, ["junction_1"])
        self.assertGreater(dark[("engine_1", "house_a")], normal[("engine_1", "house_a")] + 2)

    def test_unit_parked_on_a_closed_road_still_leaves(self):
        m = self.minutes(["road_10"])                       # police_2 and ambulance_1 wait on it
        self.assertIsNotNone(m[("police_2", "house_a")])
        self.assertTrue(any("drive off" in n for n in city.NOTES))

    def test_zone_on_a_closed_road_is_unreachable(self):
        m = self.minutes(["road_11"])                       # the access road itself
        self.assertIsNone(m[("engine_1", "access_road")])
        self.assertIsNotNone(m[("engine_1", "house_a")])

    def test_everything_closed_does_not_crash(self):
        m = self.minutes(ALL_ROADS)
        self.assertTrue(any(v is None for v in m.values()))

    def test_unknown_ids_are_reported_not_fatal(self):
        m = self.minutes(["road_99"], ["junction_9"])
        self.assertTrue(all(v is not None for v in m.values()))

    def test_confirm_run_sample_and_odd_plans(self):
        a = confirm_run(PLAN, FLOODED)
        self.assertEqual(len(a), len(PLAN.steps))
        self.assertTrue(all(x.simulated is not None for x in a))
        self.assertEqual(confirm_run(Plan(status="no_safe_plan"), FLOODED), [])
        odd = Plan(status="ok", steps=[step("X", "police_9", "house_a", 0, 1)])
        self.assertIsNone(confirm_run(odd, FLOODED)[0].simulated)

    def test_police_leaving_junction_makes_it_dark(self):
        p = Plan(status="ok", steps=[
            step("POL_HOLD", "police_1", "junction_1", 1, 2, "police", gives=["manned:junction_1"]),
            step("POL_CLEAR", "police_1", "access_road", 3, 6, "police"),
            step("EB_SECTION", "eb_crew", "section_1", 8, 13, "eb", cuts=["section_1"])])
        self.assertEqual(city.dark_windows(p), {"junction_1": [(13, None)]})


class Estimate(unittest.TestCase):
    """Roads nobody reported on: estimated from the closed roads near them, not assumed open."""

    def test_nearby_road_is_likely_hit_far_road_is_not(self):
        from module2_city.estimate import road_estimates, slow_edges
        est = road_estimates(["road_11"])
        self.assertNotIn("road_11", est)
        self.assertGreater(est["road_9"]["p"], 0.8)          # touches the closed road
        self.assertLess(est.get("road_3", {"p": 0})["p"], 0.15)  # far away
        self.assertTrue(all(0.5 <= s["factor"] < 1 for s in slow_edges(["road_11"])))

    def test_more_closures_change_the_estimate(self):
        from module2_city.estimate import road_estimates
        self.assertEqual(road_estimates([]), {})
        one = road_estimates(["road_9"])["road_4"]["p"]
        two = road_estimates(["road_9", "road_10"])["road_4"]["p"]
        self.assertGreater(two, one)


if __name__ == "__main__":
    unittest.main()
