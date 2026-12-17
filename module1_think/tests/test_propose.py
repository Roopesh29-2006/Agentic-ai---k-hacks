import threading
import time
import unittest
from unittest import mock

from shared.fakes import _load
from shared.shapes import CascadeWarning, Change, Fact, TravelTime
from module1_think import agents, ai
from module1_think.api import propose

F, T = _load("facts", Fact), _load("times", TravelTime)
W1 = _load("warnings_first_try", CascadeWarning)          # both warnings are on EB_WHOLE
JUNCTION_ON_WHOLE = [w for w in W1 if w.hurts == "ambulance_route"]


def no_key():
    return mock.patch.object(ai, "_key", lambda: None)


def by_id(props):
    return {p.option_id: p for p in props}


def with_fact(name, value):
    return [f for f in F if f.name != name] + [Fact(name=name, value=value, source="question")]


class Fallback(unittest.TestCase):
    def test_first_try_is_eb_whole_and_says_fallback(self):
        with no_key():
            p = by_id(propose(F, T, [], [], []))
        self.assertIn("EB_WHOLE", p)
        self.assertIn("Fallback, AI not used", p["EB_WHOLE"].reason)

    def test_one_per_group(self):
        with no_key():
            ids = [p.option_id for p in propose(F, T, [], [], [])]
        groups = [next(o["group"] for o in agents.OPTIONS if o["option_id"] == i) for i in ids]
        self.assertEqual(len(groups), len(set(groups)))

    def test_reason_mentions_incident(self):
        with no_key():
            place = next(f.value for f in F if f.name == "place")       # from the shared sample facts
            for p in propose(F, T, [], [], []):
                self.assertIn(place, p.reason)


class RuleB_WarningByChain(unittest.TestCase):
    def test_eb_section_gets_junction_need_from_eb_whole_warning(self):
        with no_key():
            p = by_id(propose(F, T, W1, ["EB_WHOLE"], []))
        self.assertNotIn("EB_WHOLE", p)
        self.assertIn("manned:junction_1", p["EB_SECTION"].needs)

    def test_unrelated_warning_not_applied(self):
        with no_key():
            p = by_id(propose(F, T, W1, ["EB_WHOLE"], []))
        self.assertNotIn("backup_confirmed:hospital_1", p["EB_SECTION"].needs)   # section_1 not in hospital chain


class RuleC_FixNeedOnlyIfGiven(unittest.TestCase):
    def test_unfixable_need_switches_option(self):
        # backup_confirmed:hospital_1 is given by no option -> choose EB_SECTION instead
        with no_key():
            p = by_id(propose(F, T, W1, [], []))
        self.assertNotIn("EB_WHOLE", p)
        self.assertIn("Switched from EB_WHOLE", p["EB_SECTION"].reason)

    def test_fixable_need_is_added(self):
        with no_key():
            p = by_id(propose(F, T, JUNCTION_ON_WHOLE, [], []))
        self.assertIn("manned:junction_1", p["EB_WHOLE"].needs)       # POL_HOLD gives it

    def test_no_other_option_keeps_need_for_planner(self):
        w = CascadeWarning(option_id="FLD_PUMP", chain=["access_road"], hurts="access_road",
                           fix_need="dry:access_road", text="Pumping floods the lane.")
        # remove the only other option in FLD_ROUTE by rejecting it
        with no_key():
            p = by_id(propose(F, T, [w], ["FLD_DETOUR"], []))
        self.assertIn("dry:access_road", p["FLD_PUMP"].needs)
        self.assertIn("planner must report it", p["FLD_PUMP"].reason)

    def test_hospital_warning_answered_by_confirmed_backup(self):
        with no_key():
            p = by_id(propose(with_fact("hospital_backup", "confirmed"), T, W1, [], []))
        self.assertIn("EB_WHOLE", p)
        self.assertNotIn("backup_confirmed:hospital_1", p["EB_WHOLE"].needs)
        self.assertIn("manned:junction_1", p["EB_WHOLE"].needs)


class Units(unittest.TestCase):
    def test_removed_and_reserved_units_never_used(self):
        ch = [Change(kind="remove_unit", target="police_1"), Change(kind="reserve_unit", target="ambulance_1")]
        with no_key():
            used = {p.unit for p in propose(F, T, [], [], ch)}
        self.assertFalse(used & {"police_1", "ambulance_1"})

    def test_option_left_out_when_no_unit(self):
        with no_key():
            p = by_id(propose(F, T, [], [], [Change(kind="remove_unit", target="engine_1")]))
        self.assertNotIn("FIRE_A", p)
        self.assertNotIn("FIRE_B", p)


class AIAnswerChecked(unittest.TestCase):
    def view(self, dept="eb", warnings=()):
        return agents.agent_view(dept, F, T, list(warnings), [], [])

    @staticmethod
    def slots(*picks):
        return {"picks": {f"slot{i}": p for i, p in enumerate(picks)}}

    def test_invented_option_refused(self):
        with self.assertRaises(ValueError):
            agents.make_check(self.view())(self.slots(
                {"option_id": "EB_MAGIC", "unit": "eb_crew", "main_reason": "fastest", "reason": "x"}))

    def test_schema_has_one_required_slot_per_group(self):
        sch = agents.schema(self.view("police"))["properties"]["picks"]
        self.assertEqual(sch["required"], ["POL_CLEAR", "POL_HOLD"])
        self.assertEqual(sch["properties"]["POL_HOLD"]["properties"]["option_id"]["enum"], ["POL_HOLD", "POL_POWER"])

    def test_two_picks_in_one_group_refused(self):
        bad = self.slots(*[{"option_id": o, "unit": u, "main_reason": "fastest", "reason": "r"} for o, u in
                           [("EB_SECTION", "eb_crew"), ("EB_WHOLE", "eb_control"), ("EB_TEST", "eb_tester")]])
        with self.assertRaises(ValueError):
            agents.make_check(self.view())(bad)


class MainReason(unittest.TestCase):
    def test_ready_at_minute_is_travel_plus_work(self):
        v = agents.agent_view("eb", F, T, [], [], [])
        o = {x["option_id"]: x for x in v["options"]}
        self.assertEqual((o["EB_WHOLE"]["ready_at_minute"], o["EB_SECTION"]["ready_at_minute"]), (1, 14))

    def test_fastest_checked(self):
        v = agents.agent_view("eb", F, T, [], [], [])
        self.assertTrue(agents.reason_is_true("fastest", v, "EB_WHOLE", "eb_control"))
        self.assertFalse(agents.reason_is_true("fastest", v, "EB_SECTION", "eb_crew"))

    def test_avoids_warning_false_when_both_options_warned(self):
        # scenario 4: EB_SECTION also darkens the junction (section_1 -> signals_1 -> junction_1)
        v = agents.agent_view("eb", with_fact("hospital_backup", "confirmed"), T, W1, [], [])
        self.assertFalse(agents.reason_is_true("avoids_warning", v, "EB_SECTION", "eb_crew"))

    def test_avoids_warning_true(self):
        hosp_only = [w for w in W1 if w.hurts == "hospital_1"]
        v = agents.agent_view("eb", F, T, hosp_only, [], [])
        self.assertTrue(agents.reason_is_true("avoids_warning", v, "EB_SECTION", "eb_crew"))

    def test_false_main_reason_keeps_choice_but_code_writes_reason(self):
        ans = {"picks": {"EB_CUT": {"option_id": "EB_SECTION", "unit": "eb_crew", "main_reason": "fastest",
                                    "reason": "Made-up reason."},
                         "EB_TEST": {"option_id": "EB_TEST", "unit": "eb_tester", "main_reason": "only_option_left",
                                     "reason": "Only tester option."}}}
        def ask(system, *a, **k):
            return (ans, "test-model") if "eb agent" in system else (None, "no key: test")
        with mock.patch.object(ai, "ask_json", ask):
            p = by_id(propose(F, T, [], [], []))
        self.assertIn("EB_SECTION", p)                                    # choice kept
        self.assertTrue(p["EB_SECTION"].reason.startswith("Reason written by code"))
        self.assertNotIn("Made-up", p["EB_SECTION"].reason)
        self.assertIn("checked: true", p["EB_TEST"].reason)

    def test_eb_does_not_see_hospital_facts(self):
        names = {f["name"] for f in agents.agent_view("eb", F, T, [], [], [])["facts"]}
        self.assertFalse(names & {"hospital_on_line", "hospital_backup"})
        self.assertIn("hospital_on_line", {f["name"] for f in agents.agent_view("police", F, T, [], [], [])["facts"]})

    def test_fallback_lowest_ready_at(self):
        with no_key():
            p = by_id(propose(F, T, [], [], []))
        self.assertIn("FLD_DETOUR", p)                 # 5 + 4 = 9 beats pump 5 + 20 = 25
        self.assertEqual({p["POL_HOLD"].unit, p["POL_CLEAR"].unit}, {"police_1", "police_2"})   # both units work

    def test_fallback_reason_logged(self):
        with no_key():
            propose(F, T, [], [], [])
        self.assertTrue(all(v.startswith("fallback (no key") for v in agents.LAST_RUN.values()))


class RuleG_Parallel(unittest.TestCase):
    def test_four_agents_run_in_parallel(self):
        active, peak, lock = [0], [0], threading.Lock()

        def slow(*a, **k):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.3)
            with lock:
                active[0] -= 1
            return None, "test: slow"
        with mock.patch.object(ai, "ask_json", slow):
            start = time.time()
            propose(F, T, [], [], [])
        self.assertEqual(peak[0], 4)
        self.assertLess(time.time() - start, 0.9)

    def test_settings(self):
        self.assertEqual((ai.TIMEOUT_SECONDS, ai.TRIES), (6, 2))

    def test_unchanged_agent_view_is_identical(self):
        # removing police_1 changes only the police view, so only police asks Gemini again
        before = {d: agents.agent_view(d, F, T, [], [], []) for d in agents.DEPARTMENTS}
        after = {d: agents.agent_view(d, F, T, [], [], [Change(kind="remove_unit", target="police_1")])
                 for d in agents.DEPARTMENTS}
        self.assertEqual([d for d in agents.DEPARTMENTS if before[d] != after[d]], ["police"])


if __name__ == "__main__":
    unittest.main()


class BothUnits(unittest.TestCase):
    def test_two_jobs_two_units(self):
        with no_key():
            p = by_id(propose(F, T, [], [], []))
        self.assertNotEqual(p["POL_HOLD"].unit, p["POL_CLEAR"].unit)
        self.assertNotEqual(p["AMB_A"].unit, p["AMB_B"].unit)
        self.assertTrue(any("both units work at the same time" in x.reason for x in p.values()))

    def test_one_unit_left_does_both(self):
        with no_key():
            p = by_id(propose(F, T, [], [], [Change(kind="remove_unit", target="police_1")]))
        self.assertEqual((p["POL_HOLD"].unit, p["POL_CLEAR"].unit), ("police_2", "police_2"))


class EbPole(unittest.TestCase):
    def test_eb_pole_offered_and_not_warned_by_junction_chain(self):
        v = agents.agent_view("eb", F, T, W1, ["EB_WHOLE"], [])
        pole = next(o for o in v["options"] if o["option_id"] == "EB_POLE")
        self.assertEqual(pole["warnings_hit"], [])
        self.assertEqual(pole["ready_at_minute"], 18)                  # 8 travel + 10 work

    def test_no_key_after_rejection_still_eb_section(self):
        with no_key():
            p = by_id(propose(F, T, W1, ["EB_WHOLE"], []))
        self.assertIn("EB_SECTION", p)                                 # 14 beats EB_POLE 18
