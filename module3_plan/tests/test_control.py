"""The phone loop, with the real planner and judges and the backup rules (no AI, no internet)."""
import json
import math
import random
import re
import unittest
from unittest import mock

from shared import fakes
from shared.connect import run_pipeline
from shared.shapes import Fact, Plan, PlanStep
from module3_plan import control
from module1_think import ai


def facts(kind):
    return [f.model_copy(update={"value": kind}) if f.name == "incident_type" else f for f in fakes._load("facts", Fact)]


class Phones(unittest.TestCase):
    """One real flood plan (no AI), and helpers to answer for the teams."""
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


class Loop(Phones):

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



class Messages(Phones):
    """What the phones read: clock times, short polite lines, the right title, no invented safety facts."""

    def go(self):
        self.n = 0
        return control.start(self.flood, started_at="21:00")

    def clock(self, minute):
        t = 21 * 60 + math.ceil(minute)
        return f"{t // 60:02d}:{t % 60:02d}"

    def every_kind(self):
        """Messages from a run that sends GO, WAIT, UPDATE, REMINDER, STAND_DOWN and a hold."""
        st, msgs = self.go()
        msgs = list(msgs)
        now = self.run_to(st, "EB_SECTION")
        msgs += self.say(st, "EB_SECTION", "late", now + 1, 10)["messages"]
        msgs += control.tick(st, st["due"]["EB_SECTION"] + control.REMIND_AFTER)["messages"]
        now = self.run_to(st, self.rescue(st), now)
        self.say(st, self.rescue(st), "failed", now + 1)
        msgs += control.approve(st, "Arun", now + 2)["messages"]
        boat = next(i for i in st["go"] if i.startswith("BOAT"))
        msgs += self.say(st, boat, "failed", now + 3)["messages"]
        return st, msgs

    def test_every_kind_is_covered(self):
        _, msgs = self.every_kind()
        self.assertEqual({m["kind"] for m in msgs}, {"GO", "WAIT", "UPDATE", "REMINDER", "STAND_DOWN"})

    def test_no_minute_on_phones(self):
        _, msgs = self.every_kind()
        for m in msgs:
            self.assertIsNone(re.search(r"\bminute\b", m["title"] + " " + m["text"], re.I), m)

    def test_short_bodies_and_friendly_titles(self):
        _, msgs = self.every_kind()
        for m in msgs:
            self.assertLessEqual(len(m["text"].splitlines()), 4, m)
            self.assertEqual(m["title"], f"{control.STATUS[m['kind']]} · {control.UNITS[m['unit']]}")
            plain = m["title"] + "\n" + m["text"]
            for x in SAFETY_MARKS:
                plain = plain.replace("\n" + x + " ", "\n")          # allowed only as the first sign of a safety line
            self.assertNotRegex(plain, "[\U0001F300-\U0001FAFF\u2600-\u27BF]")   # no emoji, except at the start of a safety line
            self.assertNotRegex(m["title"], "[\U0001F300-\U0001FAFF\u2600-\u27BF]")
            self.assertFalse(re.search(r"\b(GO|WAIT|HOLD|STAND DOWN|NOT|NEW JOB)\b", m["text"]), m)       # no shouting

    def test_go_shape_and_clock_time(self):
        st, msgs = self.go()
        steps = {s["option_id"]: s for s in st["plan"]["steps"]}
        for m in [m for m in msgs if m["kind"] == "GO"]:
            s = steps[m["option_id"]]
            lines = m["text"].splitlines()
            act, place = s["action"].rstrip("."), control.ZONES[s["zone"]]
            want = act[:1].upper() + act[1:] + ("" if place.lower() in act.lower() else f" at {place}")
            self.assertEqual(lines[0], want)
            self.assertFalse(lines[0].startswith("Please "))
            self.assertEqual(lines[-1], f"Aim to finish by {self.clock(s['end'])} · Tap Done when finished")

    def test_safety_line_only_when_confirmed(self):
        st, msgs = self.go()
        for m in [m for m in msgs if m["kind"] == "GO"]:
            self.assertNotIn("\u26a1", m["text"])                       # nothing is confirmed yet
        now = self.run_to(st, "EB_TEST")
        out = self.say(st, "EB_TEST", "done", st["due"]["EB_TEST"])
        truck = next(m for m in out["messages"] if m["kind"] == "GO" and m["option_id"].startswith("TRUCK"))
        at = self.clock(st["reports"]["EB_TEST"]["at"])
        self.assertIn(f"\u26a1 Power at {control.ZONES[truck_zone(st, truck)]} is off (Second EB tester checked at {at})",
                      truck["text"].splitlines()[1])
        plan = control._plan(st)
        step = next(s for s in plan.steps if s.option_id == truck["option_id"])
        del st["reports"]["EB_TEST"]
        self.assertNotIn("\u26a1", "\n".join(control._go(st, plan, step)))  # the same job, power not confirmed: no line
        police = next(s for s in plan.steps if s.option_id == "POL_CLEAR")
        self.assertNotIn("\u26a1", "\n".join(control._go(st, plan, police)))   # needs no safety fact

    def test_wait_shape(self):
        st, msgs = self.go()
        for m in [m for m in msgs if m["kind"] == "WAIT"]:
            lines = m["text"].splitlines()
            self.assertTrue(lines[0].startswith("Next: "), lines)
            self.assertRegex(lines[-1], r"^Start after .+ \(about \d\d:\d\d\)$")
            first = control._before(control._plan(st), next(s for s in control._plan(st).steps if s.option_id == m["option_id"])) is None
            self.assertEqual("You can drive there now and wait at a safe distance" in lines, first)

    def test_update_gives_the_late_job(self):
        st, _ = self.go()
        now = self.run_to(st, "EB_SECTION")
        out = self.say(st, "EB_SECTION", "late", now + 1, 10)
        ups = [m for m in out["messages"] if m["kind"] == "UPDATE"]
        self.assertTrue(ups)
        for m in ups:
            first, reason = m["text"].splitlines()
            self.assertRegex(first, r"^Your start moved to \d\d:\d\d \(was \d\d:\d\d\)$")
            self.assertRegex(reason, r"^EB field crew needs \d+ more minutes$")

    def test_stand_down_names_the_approver(self):
        st, _ = self.go()
        now = self.run_to(st, self.rescue(st))
        self.say(st, self.rescue(st), "failed", now + 1)
        out = control.approve(st, "Arun", now + 2)
        down = [m for m in out["messages"] if m["kind"] == "STAND_DOWN"]
        self.assertTrue(down)
        for m in down:
            self.assertEqual(m["text"].splitlines()[1], f"Approved by Arun at {self.clock(now + 2)}")
            self.assertRegex(m["text"].splitlines()[0], r"^The new plan no longer needs you at .+\. Thank you\.$")

    def test_reminder_shape(self):
        st, _ = self.go()
        i = min(st["go"], key=lambda x: st["due"][x])
        m = next(m for m in control.tick(st, st["due"][i] + 2)["messages"] if m["kind"] == "REMINDER")
        self.assertRegex(m["text"], rf"^.+ was due by {self.clock(st['due'][i])}\. Tap Done, Late or Can't do it\.$")

    def test_old_state_without_start_time_gets_one(self):
        st, _ = self.go()
        del st["started_at"]
        self.assertRegex(control._clock(st, 5), r"^\d\d:\d\d$")
        self.assertIn("started_at", st)


class Safety(unittest.TestCase):
    """GO safety lines on small hand-made plans: only facts whose job was reported Done, at most two lines."""
    def step(self, i, unit, zone, action, needs=(), gives=(), start=0, end=5):
        return PlanStep(option_id=i, department="fire_rescue", unit=unit, zone=zone, action=action, start=start, end=end,
                        needs=list(needs), gives=list(gives))

    def state(self, done):
        return {"started_at": "21:00", "reports": {i: {"state": "done", "at": at} for i, at in done.items()}}

    def plan(self, *steps):
        return Plan(status="ok", steps=list(steps))

    def test_first_line_as_written_and_place_once(self):
        f = control._first_line
        self.assertEqual(f(self.step("A", "engine_1", "house_a", "Bring people out of house A")), "Bring people out of house A")
        self.assertEqual(f(self.step("A", "police_2", "junction_1", "direct traffic by hand.")),
                         f"Direct traffic by hand at {control.ZONES['junction_1']}")
        self.assertEqual(f(self.step("A", "police_1", "access_road", "Clear the ACCESS ROAD")), "Clear the ACCESS ROAD")

    def test_fire_out_only_when_done(self):
        fire = self.step("FIRE_A", "engine_1", "house_a", "Put out the fire in house A", gives=["fire_out:house_a"], end=12)
        res = self.step("RES_A", "rescue_1", "house_a", "Bring people out of house A", needs=["fire_out:house_a"], start=12, end=18)
        plan = self.plan(fire, res)
        self.assertEqual(control._safety(self.state({"FIRE_A": 13}), plan, res),
                         [f"\U0001f525 Fire at {control.ZONES['house_a']} is out ({control.UNITS['engine_1']} at 21:13)"])
        self.assertEqual(control._safety(self.state({}), plan, res), [])               # not reported Done: no line

    def test_route_only_when_done(self):
        route = self.step("FLD_DETOUR", "pump_1", "junction_1", "Check and mark a dry detour", gives=["passable:ambulance_route"], end=7)
        amb = self.step("AMB_B", "ambulance_2", "house_b", "Take casualties from house B to hospital",
                        needs=["passable:ambulance_route"], start=20, end=23)
        plan = self.plan(route, amb)
        self.assertEqual(control._safety(self.state({"FLD_DETOUR": 7}), plan, amb),
                         [f"\U0001f691 Route to {control.ZONES['hospital_1']} checked passable ({control.UNITS['pump_1']} at 21:07)"])
        self.assertEqual(control._safety(self.state({}), plan, amb), [])

    def test_route_to_a_hospital_the_data_does_not_name(self):
        route = self.step("FLD_DETOUR", "pump_1", "junction_1", "Check and mark a dry detour", gives=["passable:ambulance_route"], end=7)
        far = self.step("AMB_B_FAR", "ambulance_2", "house_b", "Take casualties to a hospital outside the power cut",
                        needs=["passable:ambulance_route"], start=20, end=30)
        self.assertEqual(control._safety(self.state({"FLD_DETOUR": 7}), self.plan(route, far), far),
                         [f"\U0001f691 Route to hospital checked passable ({control.UNITS['pump_1']} at 21:07)"])
        near = far.model_copy(update={"option_id": "AMB_B"})
        with mock.patch("module2_city.playbooks.hazards_for", lambda facts: {}):          # no hospital in the data
            self.assertEqual(control._hospital(self.state({}), near), "hospital")

    def test_power_cut_and_power_checked_wording(self):
        cut = self.step("EB_SECTION", "eb_crew", "section_1", "Cut only the section", gives=["power_off:houses"], end=6)
        test = self.step("EB_TEST", "eb_tester", "section_1", "Test that the line is dead (second check)",
                         needs=["power_off:houses"], gives=["power_confirmed:houses"], start=6, end=9)
        fire = self.step("FIRE_A", "engine_1", "house_a", "Put out the fire in house A", needs=["power_confirmed:houses"], start=9, end=15)
        plan, st = self.plan(cut, test, fire), self.state({"EB_SECTION": 6, "EB_TEST": 9})
        self.assertEqual(control._safety(st, plan, test),
                         [f"\u26a1 Power at {control.ZONES['section_1']} was cut ({control.UNITS['eb_crew']} at 21:06)"])
        self.assertEqual(control._safety(st, plan, fire),
                         [f"\u26a1 Power at {control.ZONES['house_a']} is off ({control.UNITS['eb_tester']} checked at 21:09)"])

    def test_at_most_two_lines_and_four_in_all(self):
        steps = [self.step("EB_TEST", "eb_tester", "section_1", "Test the line", gives=["power_confirmed:houses"], end=3),
                 self.step("FIRE_A", "engine_1", "house_a", "Put out the fire in house A", gives=["fire_out:house_a"], end=8),
                 self.step("FLD_DETOUR", "pump_1", "junction_1", "Check a detour", gives=["passable:ambulance_route"], end=4)]
        go = self.step("X", "rescue_1", "house_a", "Rescue in house A",
                       needs=["power_confirmed:houses", "fire_out:house_a", "passable:ambulance_route"], start=9, end=15)
        st = self.state({"EB_TEST": 3, "FIRE_A": 8, "FLD_DETOUR": 4})
        lines = control._safety(st, self.plan(*steps, go), go)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("\u26a1 Power"))
        self.assertIn("\U0001f525 Fire", lines[1])                                   # the third fact is joined, not lost
        self.assertIn("\U0001f691 Route", lines[1])
        self.assertLessEqual(len(control._go(st, self.plan(*steps, go), go)), 4)
        del st["reports"]["FIRE_A"]
        self.assertEqual(len(control._safety(st, self.plan(*steps, go), go)), 2)       # power and route only
        self.assertFalse(any("Fire" in x for x in control._safety(st, self.plan(*steps, go), go)))


SAFETY_MARKS = ("\u26a1", "\U0001f525", "\U0001f691")


def truck_zone(st, msg):
    return next(s["zone"] for s in st["plan"]["steps"] if s["option_id"] == msg["option_id"])


if __name__ == "__main__":
    unittest.main()
