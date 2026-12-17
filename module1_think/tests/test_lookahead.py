"""Last person out if I choose X: worked out by code with the planner, given to agents, and checked."""
import json
import unittest
from unittest import mock

from shared import connect
from shared.fakes import _load
from shared.shapes import CascadeWarning, Change, Fact, TravelTime
from module1_think import agents, ai, talk
from module1_think.api import propose
from module1_think.tests.test_part1_choices import real_module3_planner
from module1_think.tests.test_talk import Script, fastest

F, T = _load("facts", Fact), _load("times", TravelTime)
W1 = _load("warnings_first_try", CascadeWarning)
REAL = real_module3_planner()


def with_planner(fn=None):
    return mock.patch.object(connect, "make_plan", fn or REAL)


class Table(unittest.TestCase):
    def setUp(self):
        if REAL is None:
            self.skipTest("origin/module3 not fetched")

    def views_sent(self, warnings=(), rejected=(), changes=(), facts=F):
        sent = {}

        def ask(system, user, schema, check=None):
            v = json.loads(user)
            sent.setdefault(v["department"], []).append(v)
            return None, "no key: test"
        with with_planner(), mock.patch.object(ai, "ask_json", ask):
            propose(facts, T, list(warnings), list(rejected), list(changes))
        return sent

    def test_every_choice_option_gets_a_minute(self):
        eb = self.views_sent()["eb"][0]
        lpo = {o["option_id"]: o.get("last_person_out") for o in eb["options"]}
        self.assertTrue(all(isinstance(lpo[o], int) for o in ("EB_WHOLE", "EB_SECTION", "EB_POLE")), lpo)
        self.assertIsNone(lpo["EB_TEST"])                       # no choice in that group: not worked out
        self.assertLess(lpo["EB_WHOLE"], lpo["EB_POLE"])        # first try: no warnings known yet

    def test_matches_the_real_plan(self):
        with mock.patch.object(ai, "_key", lambda: None), with_planner():
            props = propose(F, T, [], [], [])
        eb = agents.LAST_PICKS and next(o for o in talk_view("eb")["options"] if o["option_id"] == "EB_WHOLE")
        self.assertEqual(eb["last_person_out"], REAL(props, T, []).last_person_out)

    def test_known_warnings_are_handled(self):
        # with the first-try warnings and no police, the section cut's junction fix is impossible
        eb = self.views_sent(W1, ["EB_WHOLE"], [Change(kind="remove_unit", target="police_1"),
                                                  Change(kind="remove_unit", target="police_2")])["eb"][0]
        sec = next(o for o in eb["options"] if o["option_id"] == "EB_SECTION")
        self.assertIsNone(sec["last_person_out"])
        self.assertIn("cannot be fixed", sec["last_person_out_note"])

    def test_no_choice_no_ai_call(self):
        s = Script()
        with with_planner(), mock.patch.object(ai, "ask_json", s):
            propose(F, T, [], ["FLD_PUMP"], [])
        self.assertNotIn((1, "flood"), s.calls)
        self.assertTrue(any("no choice to make" in e["text"] for e in agents.LAST_TALK if e["from"] == "Flood team"))

    def test_fake_planner_is_said(self):
        from shared import fakes

        def sample_planner(*a):                                 # as if Module 3 were not merged in
            connect.STATUS["make_plan"] = "FAKE"
            return fakes.make_plan(*a)
        with mock.patch.object(ai, "_key", lambda: None), with_planner(sample_planner):
            propose(F, T, [], [], [])
        self.assertTrue(any("Last person out not shown" in e["text"] for e in agents.LAST_TALK))

    def test_planner_failure_is_said(self):
        def boom(*a):
            raise RuntimeError("x")
        eb = None
        sent = {}

        def ask(system, user, schema, check=None):
            sent[json.loads(user)["department"]] = json.loads(user)
            return None, "no key: test"
        with with_planner(boom), mock.patch.object(ai, "ask_json", ask):
            propose(F, T, [], [], [])
        eb = next(o for o in sent["eb"]["options"] if o["option_id"] == "EB_WHOLE")
        self.assertIsNone(eb["last_person_out"])
        self.assertIn("planner failed (RuntimeError)", eb["last_person_out_note"])

    def test_round_3_recomputed_with_promises(self):
        seen = []

        def eb_r1(view):
            a = fastest(view)
            a["request"] = {"to": "police", "need": "manned:junction_1", "by_minute": 9, "why": "x"}
            return a

        def eb_r3(view):
            seen.append({o["option_id"]: o.get("last_person_out") for o in view["options"]})
            return fastest(view)
        s = Script(r1={"eb": eb_r1}, r2={"police": {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1",
                                                     "minute": 9, "text": "ok"}}, r3={"eb": eb_r3})
        with with_planner(), mock.patch.object(ai, "ask_json", s):
            propose(F, T, W1, [], [])
        self.assertTrue(seen and isinstance(seen[0]["EB_POLE"], int))


def talk_view(dept):
    return talk.LAST["talk"].views[dept]


class Claims(unittest.TestCase):
    def setUp(self):
        if REAL is None:
            self.skipTest("origin/module3 not fetched")

    def run_fire(self, amb_a, main, danger, facts=F):
        def fire(view):
            a = fastest(view)
            a["picks"]["AMB_A"] = {"option_id": amb_a, "unit": "ambulance_1", "main_reason": main,
                                   "danger": danger, "reason": "AI SAYS"}
            return a
        with with_planner(), mock.patch.object(ai, "ask_json", Script(r1={"fire_rescue": fire})):
            return {p.option_id: p for p in propose(facts, T, [], [], [])}

    def test_real_danger_accepted(self):
        p = self.run_fire("AMB_A_FAR", "avoids_danger", agents.NEAR_HOSPITAL_DANGER)
        self.assertIn("AI SAYS", p["AMB_A_FAR"].reason)
        self.assertIn("avoids_danger (the near hospital's backup power is not confirmed), checked: true",
                      p["AMB_A_FAR"].reason)

    def test_danger_not_real_when_backup_confirmed(self):
        fb = [f.model_copy(update={"value": "confirmed"}) if f.name == "hospital_backup" else f for f in F]
        p = self.run_fire("AMB_A_FAR", "avoids_danger", agents.NEAR_HOSPITAL_DANGER, fb)
        self.assertNotIn("AI SAYS", p["AMB_A_FAR"].reason)
        self.assertIn("not a real danger", p["AMB_A_FAR"].reason)

    def test_made_up_danger_rejected(self):
        p = self.run_fire("AMB_A_FAR", "avoids_danger", "aliens")
        self.assertIn("not a real danger", p["AMB_A_FAR"].reason)

    def test_lowest_last_out_checked(self):
        p = self.run_fire("AMB_A", "lowest_last_out", "none")
        self.assertIn("main_reason: lowest_last_out, checked: true", p["AMB_A"].reason)

    def test_fixable_warning_is_not_a_danger(self):
        v = agents.agent_view("eb", F, T, W1, ["EB_WHOLE"], [])
        names = [d["name"] for d in v["dangers"].get("EB_CUT", [])]
        self.assertFalse(any("signal" in n.lower() for n in names), names)   # police can hold the junction
        v = agents.agent_view("eb", F, T, W1, ["EB_WHOLE"], [Change(kind="remove_unit", target="police_1"),
                                                             Change(kind="remove_unit", target="police_2")])
        self.assertTrue(v["dangers"].get("EB_CUT"))


if __name__ == "__main__":
    unittest.main()
