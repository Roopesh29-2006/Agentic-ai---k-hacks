"""Part 2: agents look things up and talk. A scripted AI stands in for Gemini, so every round is checkable."""
import re
import unittest
from unittest import mock

from shared.fakes import _load
from shared.shapes import CascadeWarning, Change, Fact, TravelTime
from module1_think import agents, ai, talk
from module1_think.api import propose

F, T = _load("facts", Fact), _load("times", TravelTime)
W1 = _load("warnings_first_try", CascadeWarning)
NO_POLICE = [Change(kind="remove_unit", target="police_1"), Change(kind="remove_unit", target="police_2")]
ONLY_P2 = [Change(kind="remove_unit", target="police_1")]


def fastest(view):
    """A plain draft: per group, the lowest ready-at option and unit."""
    return {"picks": {p["option_id"] and agents._opt(view, p["option_id"])["group"]: {
        "option_id": p["option_id"], "unit": p["unit"], "main_reason": p["main_reason"], "reason": "AI draft"}
        for p in agents.fallback_picks(view, "x")}, "lookups": [], "request": {"to": "none", "need": "none",
                                                                               "by_minute": 0, "why": ""}}


class Script:
    """Answers per (round, department). r1/r3: dept -> fn(view) or dict; r2: dept -> dict."""
    def __init__(self, r1=None, r2=None, r3=None, fail=()):
        self.r1, self.r2, self.r3, self.fail = r1 or {}, r2 or {}, r3 or {}, set(fail)
        self.calls = []

    def __call__(self, system, user, schema, check=None):
        import json
        view = json.loads(user)
        if "round 1 of 3" in system:
            rnd, dept = 1, view["department"]
        elif "round 3 of 3" in system:
            rnd, dept = 3, view["department"]
        else:
            rnd, dept = 2, view["department"]
        self.calls.append((rnd, dept))
        if (rnd, dept) in self.fail:
            return None, "too slow: test"
        table = {1: self.r1, 2: self.r2, 3: self.r3}[rnd]
        ans = table.get(dept, fastest if rnd != 2 else None)
        if ans is None:
            return None, "broken answer: test"
        ans = ans(view) if callable(ans) else ans
        if rnd == 3:
            ans = {"picks": ans["picks"]}
        if check:
            check(ans)
        return ans, "gemini-test"


def eb_asks_police(by=7, look=()):
    def r1(view):
        a = fastest(view)
        a["picks"]["EB_CUT"] = {"option_id": "EB_SECTION", "unit": "eb_crew", "main_reason": "other",
                                "reason": "Section cut, with the junction held."}
        a["lookups"] = list(look)
        a["request"] = {"to": "police", "need": "manned:junction_1", "by_minute": by,
                        "why": "The section cut darkens the junction signals."}
        return a
    return r1


def eb_final(option):
    def r3(view):
        a = fastest(view)
        a["picks"]["EB_CUT"] = {"option_id": option, "unit": "eb_crew", "main_reason": "other", "reason": "final"}
        return a
    return r3


def run(script, warnings=W1, rejected=("EB_WHOLE",), changes=()):
    with mock.patch.object(ai, "ask_json", script):
        props = propose(F, T, list(warnings), list(rejected), list(changes))
    return {p.option_id: p for p in props}, list(agents.LAST_TALK)


def entries(log, **kw):
    return [e for e in log if all(e[k] == v for k, v in kw.items())]


class Shape(unittest.TestCase):
    def test_every_entry_has_the_fields(self):
        _, log = run(Script(r1={"eb": eb_asks_police(look=["what_depends_on feeder_1"])}))
        self.assertTrue(log)
        for e in log:
            self.assertEqual(set(e), {"round", "from", "to", "kind", "text", "checked", "by_ai"})
            self.assertIn(e["kind"], ("lookup", "request", "answer", "decision"))
            self.assertIn(e["checked"], (True, False, None))
            self.assertIn(e["round"], (1, 2, 3))

    def test_fresh_each_run(self):
        run(Script(r1={"eb": eb_asks_police()}))
        _, log = run(Script())
        self.assertFalse(entries(log, kind="request"))

    def test_plain_text_no_ids(self):
        _, log = run(Script(r1={"eb": eb_asks_police(look=["travel_time police_1 junction_1", "who_is_free police"])},
                            r2={"police": {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1", "minute": 5,
                                           "text": "police_1 will do POL_HOLD at junction_1"}}))
        ids = r"\b(police_[12]|junction_1|eb_crew|POL_HOLD|EB_SECTION|manned:junction_1)\b"
        for e in log:
            self.assertIsNone(re.search(ids, e["text"]), e["text"])


class Promises(unittest.TestCase):
    def test_true_promise_accepted_and_binds_when_used(self):
        script = Script(r1={"eb": eb_asks_police()},
                        r2={"police": {"answer": "yes", "option_id": "POL_POWER", "unit": "police_1", "minute": 12,
                                       "text": "We bring a portable power unit."}},
                        r3={"eb": eb_final("EB_SECTION")})
        p, log = run(script, rejected=["EB_WHOLE"])
        ans = entries(log, kind="answer", **{"from": "Police", "to": "EB"})
        self.assertIs(ans[0]["checked"], True)                   # 12 > asked minute 7: an honest late yes ...
        self.assertIn("Counter-offer (said yes, but later than asked)", ans[0]["text"])   # ... is a counter-offer
        # the same promise as a counter-offer is true
        script.r2["police"] = {**script.r2["police"], "answer": "counter"}
        p, log = run(script, rejected=["EB_WHOLE"])
        self.assertTrue(entries(log, kind="answer", **{"from": "Police"})[0]["checked"])
        self.assertIn("POL_POWER", p)
        self.assertEqual(p["POL_POWER"].unit, "police_1")
        self.assertIn("promised EB", p["POL_POWER"].reason)
        self.assertNotIn("POL_HOLD", p)
        self.assertTrue(entries(log, kind="decision", **{"from": "Police", "to": "EB"}))

    def test_false_promise_caught(self):
        # police_1 needs 4 min travel + 1 min work: minute 2 is impossible
        script = Script(r1={"eb": eb_asks_police()},
                        r2={"police": {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1", "minute": 2,
                                       "text": "Easy."}},
                        r3={"eb": eb_final("EB_SECTION")})
        p, log = run(script)
        a = entries(log, kind="answer", **{"from": "Police", "to": "EB"})[0]
        self.assertIs(a["checked"], False)
        self.assertIn("REJECTED by code", a["text"])
        self.assertIn("minute 5", a["text"])
        self.assertFalse(any("promised" in x.reason for x in p.values()))

    def test_promise_of_removed_unit_caught(self):
        script = Script(r1={"eb": eb_asks_police()},
                        r2={"police": {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1", "minute": 6,
                                       "text": "Team 1 will hold it."}})
        _, log = run(script, changes=ONLY_P2)
        a = entries(log, kind="answer", **{"from": "Police"})[0]
        self.assertIs(a["checked"], False)
        self.assertIn("not available", a["text"])

    def test_promise_dropped_when_asker_no_longer_needs_it(self):
        script = Script(r1={"eb": eb_asks_police()},
                        r2={"police": {"answer": "counter", "option_id": "POL_POWER", "unit": "police_1",
                                       "minute": 12, "text": "Portable power by minute 12."}},
                        r3={"eb": eb_final("EB_POLE")})
        p, log = run(script)
        self.assertIn("EB_POLE", p)
        self.assertIn("POL_HOLD", p)                              # police keep their own draft
        self.assertNotIn("POL_POWER", p)
        self.assertTrue(any("no longer needs" in e["text"] for e in entries(log, kind="decision")))

    def test_rejected_option_cannot_be_promised(self):
        t = talk.Talk(F, T, W1, ["EB_WHOLE", "POL_HOLD"], [])
        t.drafts = t.working = {d: list(p) for d, p in t.backup.items()}
        ok, why = t.check_promise("police", {"need": "manned:junction_1", "by_minute": 9},
                                  {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1", "minute": 5})
        self.assertIs(ok, False)
        self.assertIn("rejected", why)


class NoFreeUnit(unittest.TestCase):
    def test_no_police_left_gets_code_no(self):
        s = Script(r1={"eb": eb_asks_police()})
        _, log = run(s, changes=NO_POLICE)
        a = entries(log, kind="answer", to="EB")[0]
        self.assertTrue(a["text"].startswith("No."))
        self.assertIs(a["by_ai"], False)
        self.assertNotIn((2, "police"), s.calls)                  # no AI call for a sure "no"

    def test_only_unit_busy_holding_gets_no(self):
        def police(view):                                         # police_2 does both, holding the junction
            a = fastest(view)
            a["picks"]["POL_HOLD"] = {"option_id": "POL_HOLD", "unit": "police_2", "main_reason": "other",
                                      "reason": "x"}
            return a

        def fire(view):
            a = fastest(view)
            a["request"] = {"to": "police", "need": "clear:access_road", "by_minute": 10, "why": "Engines need it."}
            return a
        s = Script(r1={"police": police, "fire_rescue": fire})
        _, log = run(s, changes=ONLY_P2)
        a = entries(log, kind="answer", to="Fire and Rescue")[0]
        self.assertTrue(a["text"].startswith("No."), a["text"])
        self.assertIs(a["by_ai"], False)


class Lookups(unittest.TestCase):
    def test_eb_never_learns_about_the_hospital(self):
        _, log = run(Script(r1={"eb": eb_asks_police(look=["what_depends_on feeder_1", "who_is_free police"])}))
        txt = " ".join(e["text"] for e in log if e["to"] == "EB" or e["from"] == "city data")
        self.assertNotIn("ospital", txt)
        self.assertNotIn("ventilator", txt)
        self.assertIn("The city check will tell you", txt)

    def test_lookup_answers_from_data(self):
        _, log = run(Script(r1={"eb": eb_asks_police(look=["travel_time police_2 junction_1"])}))
        self.assertTrue(any(e["text"] == "3 minutes." for e in entries(log, kind="answer", **{"from": "city data"})))

    def test_new_lookup_triggers_round_3_only_for_that_agent(self):
        def flood(view):
            a = fastest(view)
            a["lookups"] = ["who_is_free police"]
            return a
        s = Script(r1={"flood": flood})
        run(s)
        self.assertEqual([c for c in s.calls if c[0] == 3], [(3, "flood")])

    def test_old_news_lookup_no_round_3(self):
        def police(view):
            a = fastest(view)
            a["lookups"] = ["who_is_free police"]                 # its own department: nothing new
            return a
        s = Script(r1={"police": police})
        run(s)
        self.assertFalse([c for c in s.calls if c[0] == 3])


class Budget(unittest.TestCase):
    def test_budget_and_2_kept_for_finals(self):
        def fire(view):
            a = fastest(view)
            a["request"] = {"to": "eb", "need": "power_confirmed:houses", "by_minute": 30, "why": "x"}
            return a

        def flood(view):                                          # learns something new: wants a final call
            a = fastest(view)
            a["lookups"] = ["who_is_free police"]
            return a
        s = Script(r1={"eb": eb_asks_police(), "fire_rescue": fire, "flood": flood},
                   r2={d: (lambda v: {"answer": "no", "option_id": v["options"][0]["option_id"],
                                      "unit": v["options"][0]["available_units"][0]["unit"], "minute": 0,
                                      "text": "Busy."}) for d in ("police", "eb")})
        with mock.patch.object(talk, "MAX_CALLS", 7):
            _, log = run(s)
        self.assertLessEqual(len(s.calls), 7)
        self.assertEqual(agents.LAST_STATS["ai_calls"], len(s.calls))
        self.assertEqual(len([c for c in s.calls if c[0] == 2]), 1)    # 7 - 4 drafts - 2 kept for finals
        self.assertEqual(len([c for c in s.calls if c[0] == 3]), 2)    # 3 want a final call, 2 get one
        self.assertTrue(any("no AI calls left" in e["text"] for e in log))

    def test_request_nobody_needs_is_dropped_without_a_call(self):
        def police(view):                                         # police options need nothing from EB
            a = fastest(view)
            a["request"] = {"to": "eb", "need": "power_off:houses", "by_minute": 5, "why": "x"}
            return a
        s = Script(r1={"police": police})
        _, log = run(s)
        r = entries(log, kind="request", **{"from": "Police"})[0]
        self.assertIn("DROPPED by code: none of your options needs it", r["text"])
        self.assertIs(r["checked"], False)
        self.assertNotIn((2, "eb"), s.calls)
        self.assertFalse(entries(log, kind="answer", to="Police"))


class AIOff(unittest.TestCase):
    def test_no_key_everything_works(self):
        with mock.patch.object(ai, "_key", lambda: None):
            p = {x.option_id: x for x in propose(F, T, W1, ["EB_WHOLE"], [])}
        log = agents.LAST_TALK
        self.assertTrue(p)
        self.assertTrue(all(e["by_ai"] is False for e in log))
        self.assertTrue(all("no talking" in e["text"] for e in log if e["from"] != "code"))
        self.assertFalse(entries(log, kind="request"))

    def test_limit_in_round_1_skips_talking(self):
        def lim(*a, **k):
            return None, "limit: AI limit reached (test); fallback used at once"
        with mock.patch.object(ai, "ask_json", lim):
            propose(F, T, W1, ["EB_WHOLE"], [])
        self.assertFalse([e for e in agents.LAST_TALK if e["round"] > 1])

    def test_one_slow_agent_others_still_talk(self):
        s = Script(r1={"eb": eb_asks_police()}, fail=[(1, "police")],
                   r3={"eb": eb_final("EB_SECTION")})
        _, log = run(s)
        a = entries(log, kind="answer", **{"from": "Police"})[0]
        self.assertIs(a["by_ai"], False)                           # police answered by the backup rule
        self.assertIn("Backup rule", a["text"])
        self.assertNotIn((2, "police"), s.calls)


if __name__ == "__main__":
    unittest.main()


class PromiseCountsNeeds(unittest.TestCase):
    def test_test_before_the_cut_is_a_false_promise(self):
        # EB_WHOLE rejected: EB's draft is the section cut, crew ready at minute 14; the test can end at 17, not 9
        def fire(view):
            a = fastest(view)
            a["request"] = {"to": "eb", "need": "power_confirmed:houses", "by_minute": 10, "why": "Engines wait."}
            return a
        s = Script(r1={"fire_rescue": fire},
                   r2={"eb": {"answer": "counter", "option_id": "EB_TEST", "unit": "eb_tester", "minute": 9,
                              "text": "Tester there at 9."}})
        _, log = run(s, rejected=["EB_WHOLE"])
        a = entries(log, kind="answer", **{"from": "EB"})[0]
        self.assertIs(a["checked"], False)
        self.assertIn("minute 17", a["text"])

    def test_code_answer_uses_the_real_minute(self):
        def fire(view):
            a = fastest(view)
            a["request"] = {"to": "eb", "need": "power_confirmed:houses", "by_minute": 10, "why": "Engines wait."}
            return a
        s = Script(r1={"fire_rescue": fire}, fail=[(1, "eb")])
        _, log = run(s, rejected=["EB_WHOLE"])
        a = entries(log, kind="answer", **{"from": "EB"})[0]
        self.assertIn("Counter-offer", a["text"])
        self.assertIn("by minute 17", a["text"])
        self.assertTrue(a["checked"])


class PromisesBookUnits(unittest.TestCase):
    def two_asks(self):
        def eb(view):
            a = eb_asks_police()(view)
            return a

        def fire(view):
            a = fastest(view)
            a["request"] = {"to": "police", "need": "clear:access_road", "by_minute": 10, "why": "Engines."}
            return a
        return eb, fire

    def test_same_unit_cannot_be_promised_twice(self):
        eb, fire = self.two_asks()
        def police_r2(view):                                         # answers run in parallel: go by the request
            if view["request"]["need"] == "manned:junction_1":
                return {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1", "minute": 5,
                        "text": "Team 1 holds."}
            return {"answer": "yes", "option_id": "POL_CLEAR", "unit": "police_1", "minute": 7,
                    "text": "Team 1 clears too."}
        s = Script(r1={"eb": eb, "fire_rescue": fire}, r2={"police": police_r2}, r3={"eb": eb_final("EB_SECTION")})
        _, log = run(s)
        ans = entries(log, kind="answer", **{"from": "Police"})
        self.assertEqual(len(ans), 2)
        self.assertTrue(ans[0]["checked"])
        self.assertIs(ans[1]["checked"], False)                       # team 1 must stay at the junction
        self.assertIn("busy holding another place", ans[1]["text"])

    def test_code_answer_sees_earlier_promise(self):
        eb, fire = self.two_asks()
        s = Script(r1={"eb": eb, "fire_rescue": fire},
                   r2={"police": {"answer": "yes", "option_id": "POL_HOLD", "unit": "police_1", "minute": 5,
                                  "text": "Team 1 holds."}})
        orig_take = talk.Talk.take
        n = {"r2": 0}

        def take(self, keep=0):                                       # only one AI answer allowed in round 2
            if keep == talk.KEEP_FOR_FINAL:
                n["r2"] += 1
                if n["r2"] > 1:
                    return False
            return orig_take(self, keep)
        with mock.patch.object(talk.Talk, "take", take):
            _, log = run(s)
        ans = entries(log, kind="answer", **{"from": "Police"})
        code = next(a for a in ans if a["by_ai"] is False)
        self.assertNotIn("Traffic police team 1", code["text"])        # team 1 is promised to EB
        self.assertIn("Traffic police team 2", code["text"])

    def test_dropped_promise_gives_back_own_draft(self):
        s = Script(r1={"eb": eb_asks_police()},
                   r2={"police": {"answer": "yes", "option_id": "POL_POWER", "unit": "police_1", "minute": 12,
                                  "text": "Portable power."}},
                   r3={"eb": eb_final("EB_POLE")})
        p, _ = run(s)
        self.assertIn("POL_HOLD", p)
        self.assertNotIn("POL_POWER", p)
