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
            for p in propose(F, T, [], [], []):
                self.assertIn("River Road", p.reason)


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
    def view(self, dept="eb"):
        return agents.agent_view(dept, F, T, [], [], [])

    @staticmethod
    def slots(*picks):
        return {"picks": {f"slot{i}": p for i, p in enumerate(picks)}}

    def test_invented_option_refused(self):
        with self.assertRaises(ValueError):
            agents.make_check(self.view())(self.slots({"option_id": "EB_MAGIC", "unit": "eb_crew", "reason": "x"}))

    def test_generic_reason_refused(self):
        bad = self.slots({"option_id": "EB_SECTION", "unit": "eb_crew", "reason": "This is the best option."},
                         {"option_id": "EB_TEST", "unit": "eb_tester", "reason": "Safety first."})
        with self.assertRaises(ValueError):
            agents.make_check(self.view())(bad)

    def test_good_answer_passes(self):
        ok = self.slots({"option_id": "EB_SECTION", "unit": "eb_crew",
                         "reason": "Hospital on the line has no confirmed backup, so cut only section_1."},
                        {"option_id": "EB_TEST", "unit": "eb_tester",
                         "reason": "The line is live at River Road; a second person must test it."})
        agents.make_check(self.view())(ok)

    def test_schema_has_one_required_slot_per_group(self):
        sch = agents.schema(agents.agent_view("police", F, T, [], [], []))["properties"]["picks"]
        self.assertEqual(sch["required"], ["POL_CLEAR", "POL_HOLD"])
        self.assertEqual(sch["properties"]["POL_HOLD"]["properties"]["option_id"]["enum"], ["POL_HOLD"])

    def test_two_picks_in_one_group_refused(self):
        bad = self.slots({"option_id": "EB_SECTION", "unit": "eb_crew", "reason": "River Road"},
                         {"option_id": "EB_WHOLE", "unit": "eb_control", "reason": "River Road"},
                         {"option_id": "EB_TEST", "unit": "eb_tester", "reason": "River Road"})
        with self.assertRaises(ValueError):
            agents.make_check(self.view())(bad)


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
