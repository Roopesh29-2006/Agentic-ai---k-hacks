"""The phone loop, with the real planner and judges and the backup rules (no AI, no internet)."""
import json
import random
import unittest
from unittest import mock

from shared import fakes
from shared.connect import run_pipeline
from shared.shapes import Fact, Plan
from module3_plan import control
from module1_think import ai


def facts(kind):
    return [f.model_copy(update={"value": kind}) if f.name == "incident_type" else f for f in fakes._load("facts", Fact)]


class Loop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.off = [mock.patch.object(ai, n, return_value=None) for n in ("_key", "_groq_key")]
        for p in cls.off:
            p.start()
        cls.flood = run_pipeline(facts("flood rescue"), [], "Test")

    @classmethod
    def tearDownClass(cls):
        for p in cls.off:
            p.stop()

    def go(self):
        self.n = 0
        return control.start(self.flood)

    def say(self, st, i, state, now, minutes=0):
        self.n += 1
        s = next(x for x in st["plan"]["steps"] if x["option_id"] == i)
        return control.on_reply(st, {"id": f"r{self.n}", "dispatch_id": st["dispatch_id"], "department": s["department"],
                                     "unit": s["unit"], "option_id": i, "state": state, "minutes": minutes}, now)

    def safe(self, st, out):
        """Every GO must have all its needs confirmed done, and the team must be free."""
        done = {i for i, r in st["reports"].items() if r["state"] == "done"}
        steps = st["plan"]["steps"]
        true = {g for s in steps if s["option_id"] in done for g in s["gives"]}
        for m in out["messages"]:
            if m["kind"] == "GO":
                s = next(x for x in steps if x["option_id"] == m["option_id"])
                self.assertTrue(set(s["needs"]) <= true, (m, true))
                busy = [x for x in steps if x["unit"] == s["unit"] and x["option_id"] in st["go"] and x["option_id"] not in done | {s["option_id"]}]
                self.assertFalse(busy, (m, busy))

    def run_to(self, st, stop, now=0):
        """Answer Done for each released job until `stop` is released. Returns the minute."""
        for _ in range(40):
            if stop in st["go"]:
                return now
            i = min((x for x in st["go"] if st["reports"].get(x, {}).get("state") != "done"), key=lambda x: st["due"][x])
            now = max(now, st["due"][i])
            self.safe(st, self.say(st, i, "done", now))
        self.fail("never released " + stop)

    def rescue(self, st):
        return next(s["option_id"] for s in st["plan"]["steps"] if s["option_id"].startswith("TRUCK"))

    def test_start_tells_every_job_once(self):
        st, msgs = self.go()
        self.assertEqual(sorted(m["option_id"] for m in msgs), sorted(s["option_id"] for s in st["plan"]["steps"]))
        self.safe(st, {"messages": msgs})
        self.assertIn("WAIT", {m["kind"] for m in msgs})
        json.dumps(st)

    def test_no_rescue_before_power_confirmed(self):
        st, _ = self.go()
        self.run_to(st, "EB_TEST")
        self.assertNotIn(self.rescue(st), st["go"])
        out = self.say(st, "EB_TEST", "done", st["due"]["EB_TEST"])
        self.assertIn("GO", {m["kind"] for m in out["messages"] if m["option_id"].startswith("TRUCK")})

    def test_done_before_go_is_refused(self):
        st, _ = self.go()
        out = self.say(st, "EB_TEST", "done", 1)
        self.assertTrue(out["ignored"])
        self.assertNotIn("EB_TEST", st["reports"])

    def test_double_old_and_unknown_replies(self):
        st, _ = self.go()
        s = next(x for x in st["plan"]["steps"] if x["option_id"] in st["go"])
        r = {"id": "a", "dispatch_id": st["dispatch_id"], "department": s["department"], "unit": s["unit"], "option_id": s["option_id"], "state": "done", "minutes": 0}
        self.assertFalse(control.on_reply(st, r, 5)["ignored"])
        before = json.dumps(st)
        self.assertTrue(control.on_reply(st, r, 5)["ignored"])
        self.assertTrue(control.on_reply(st, {**r, "id": "b", "dispatch_id": "old"}, 5)["ignored"])
        self.assertTrue(control.on_reply(st, {**r, "id": "c", "option_id": "NOPE"}, 5)["ignored"])
        self.assertEqual(before, json.dumps(st))

    def test_eb_late_moves_the_rest(self):
        st, _ = self.go()
        was = st["plan"]["last_person_out"]
        now = self.run_to(st, "EB_SECTION")
        out = self.say(st, "EB_SECTION", "late", now + 1, 10)
        self.assertFalse(out["needs_approval"])
        self.assertGreaterEqual(st["plan"]["last_person_out"], was + 8)
        self.assertIn("UPDATE", {m["kind"] for m in out["messages"]})

    def test_engine_fails_boat_takes_over(self):
        st, _ = self.go()
        now = self.run_to(st, self.rescue(st))
        out = self.say(st, self.rescue(st), "failed", now + 1)
        self.assertTrue(out["needs_approval"])
        self.assertEqual(out["messages"], [])                     # nothing is sent before the operator approves
        out = control.approve(st, "Arun", now + 2)
        kinds = {(m["unit"], m["kind"]) for m in out["messages"]}
        self.assertIn(("rescue_1", "GO"), kinds)
        self.assertIn(("engine_1", "STAND_DOWN"), kinds)
        self.safe(st, out)
        self.assertIsNone(st["hold"])

    def test_fast_taps_still_replan(self):
        """In a demo people answer within seconds. Faster than planned must not read as an impossible plan."""
        st, _ = self.go()
        truck, now = self.rescue(st), 0
        for _ in range(12):
            if truck in st["go"]:
                break
            now += 1
            self.say(st, next(i for i in st["go"] if i not in st["reports"]), "done", now // 3)
        out = self.say(st, truck, "failed", now // 3)
        self.assertTrue(out["needs_approval"], out["reason"])

    def test_police_fail(self):
        st, _ = self.go()
        out = self.say(st, "POL_HOLD", "failed", 1)
        self.assertTrue(out["needs_approval"] or out["hold"])
        self.assertEqual([m for m in out["messages"] if m["kind"] == "GO"], [])

    def test_no_help_left_holds(self):
        st, _ = self.go()
        now = self.run_to(st, self.rescue(st))
        self.say(st, self.rescue(st), "failed", now)
        control.approve(st, "Arun", now)
        boat = next(i for i in st["go"] if i.startswith("BOAT"))
        out = self.say(st, boat, "failed", now + 2)
        self.assertTrue(out["hold"])
        self.assertFalse(out["needs_approval"])

    def test_silent_team(self):
        st, _ = self.go()
        i = min(st["go"], key=lambda x: st["due"][x])
        first = control.tick(st, st["due"][i] + 2)
        self.assertIn("REMINDER", {m["kind"] for m in first["messages"]})
        again = control.tick(st, st["due"][i] + 3)
        self.assertNotIn("REMINDER", {m["kind"] for m in again["messages"] if m["option_id"] == i})
        self.assertIn("Call them", control.tick(st, st["due"][i] + 4)["reason"])

    def test_random_shifts_end_safely(self):
        rnd = random.Random(7)
        finished = held = 0
        for _ in range(60):
            st, msgs = self.go()
            self.safe(st, {"messages": msgs})
            now = 0
            fast = rnd.random() < .4                        # some crews answer far quicker than planned
            for _ in range(150):
                now += 0 if fast and rnd.random() < .6 else rnd.randint(0, 3)
                self.safe(st, control.tick(st, now))
                if st["pending"]:
                    self.safe(st, control.approve(st, "Arun", now))
                    Plan(**st["plan"])
                open_jobs = [i for i in st["go"] if st["reports"].get(i, {}).get("state") not in ("done", "failed")]
                if st["finished"] is not None or st["hold"]:
                    break
                self.assertTrue(open_jobs, "stuck: nobody is working and nothing is released")
                what = rnd.choices(["done", "reached", "late", "failed"], [60, 15, 15, 4])[0]
                self.safe(st, self.say(st, rnd.choice(open_jobs), what, now, rnd.choice([10, 20]) if what == "late" else 0))
            finished += st["finished"] is not None
            held += bool(st["hold"])
        self.assertEqual(finished + held, 60)
        self.assertGreater(finished, 25)


if __name__ == "__main__":
    unittest.main()
