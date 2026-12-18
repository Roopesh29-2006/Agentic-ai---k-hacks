"""The --ai on run: who answered is recorded, AI accuracy is only over AI answers, pacing and the early stop.
No network: the model call is replaced, and the key is a fake value patched in for the test only."""
import io
import re
import unittest
from contextlib import ExitStack
from unittest import mock

from evaluation import accuracy
from module1_think import ai

REPORTS = [
    {"text": "Water is up to the knee on River View Road and an old couple is trapped inside house A",
     "expect": {"incident_type": "flood rescue", "place": "River View Road", "people_inside": "yes"}},
    {"text": "Fire in house A on River View Road, people trapped",
     "expect": {"incident_type": "fire", "place": "River View Road"}},
    {"text": "Water on River View Road, cars cannot pass", "expect": {"place": "River View Road"}},
]


class Failed(Exception):
    code = 500


class Limit(Exception):
    code = 429


class LiveRun(unittest.TestCase):
    def run_reading(self, err, reports=REPORTS):
        calls, sleeps = [], []

        def call(model, *a):
            calls.append(model)
            raise err
        with ExitStack() as s:
            s.enter_context(mock.patch.object(ai, "_key", lambda: "test-key"))
            s.enter_context(mock.patch.object(ai, "_groq_key", lambda: None))
            s.enter_context(mock.patch.object(ai, "_get_client", lambda: None))
            s.enter_context(mock.patch.object(ai, "_call", call))
            s.enter_context(mock.patch.object(accuracy, "_reports", lambda: reports))
            run = accuracy.evaluate("on", "reading", sleep=sleeps.append, out=io.StringIO())
        ai._limit_until = 0.0
        ai._model_limited.clear()
        return run, calls, sleeps

    def test_every_ai_call_fails_reports_zero_and_no_ai_accuracy(self):
        run, calls, _ = self.run_reading(Failed("server error"))
        self.assertTrue(calls)                                   # the AI really was asked
        self.assertTrue(all(r["who"] == "backup" for r in run["reading"]))
        summary = accuracy.summarize_reading(run["reading"], run["reading_base"])
        self.assertEqual((summary["ai_answered"], summary["ai_correct"], summary["ai_fields"]), (0, None, None))
        text = accuracy.write(run)
        self.assertIn(f"AI answered 0 of {len(REPORTS)}", text)
        self.assertIsNone(re.search(r"With AI:[^\n]*\d+%", text))      # no AI accuracy number
        self.assertIn("With AI: not measured", text)
        for line in text.splitlines():                                 # every per-fact AI cell is empty
            if line.startswith("| ") and not line.startswith(("| Fact", "| ---")):
                self.assertEqual(line.split("|")[2].strip(), "n/a", line)
        self.assertIn("Backup rules on all reports", text)            # the baseline is still there
        self.assertNotIn(accuracy.STOPPED_TEXT, text.lower())

    def test_429_waits_30_s_and_asks_once_more(self):
        run, calls, sleeps = self.run_reading(Limit("RESOURCE_EXHAUSTED"), REPORTS[:1])
        self.assertEqual(calls, [ai.MODEL, ai.BACKUP_MODEL] * 2)    # each model once, then once more after the wait
        self.assertEqual(sleeps.count(accuracy.LIMIT_WAIT_SECONDS), 1)
        self.assertEqual(run["n429"], 4)

    def test_paced_between_calls(self):
        _, calls, sleeps = self.run_reading(Failed("server error"), REPORTS[:2])
        gaps = [s for s in sleeps if s != accuracy.LIMIT_WAIT_SECONDS]
        self.assertEqual(len(gaps), 1)                               # before the second question
        self.assertTrue(0 < gaps[0] <= accuracy.PACE_SECONDS)

    def test_five_failures_in_a_row_stop_and_mark_partial(self):
        reports = [dict(REPORTS[2], text=f"Water on River View Road, cars cannot pass ({i})") for i in range(7)]
        run, calls, _ = self.run_reading(Failed("server error"), reports)
        self.assertTrue(run["stopped"])
        self.assertEqual(len(run["reading"]), accuracy.STOP_AFTER)   # stopped after the fifth report
        self.assertEqual(len(calls), 2 * accuracy.STOP_AFTER)         # no calls after the stop
        text = accuracy.write(run)
        self.assertIn(accuracy.STOPPED_TEXT.capitalize(), text)
        self.assertIn("partial", text)


class Agents(unittest.TestCase):
    def plan(self, who, out=30, options=("A",)):
        picks = [{"department": "police", "option_id": "A", "who": w} for w in who]
        n = sum(w == "ai" for w in who)
        return {"status": "ok", "tries": 1, "first_blocked": False, "final_unsafe": False, "out": out, "options": list(options),
                "picks": picks, "ai_picks": n, "who": "ai" if n == len(who) else "backup" if not n else "mixed", "seconds": 1}

    def test_no_ai_picks_no_ai_numbers(self):
        best = {"best": 25, "best_options": ["A"], "safe_combinations": 1, "lookup": {("A",): 30}}
        run = {"mode": "on", "only": "agents", "reading": None, "calls": 8, "n429": 0, "stopped": False,
               "agents": {"flood rescue": [self.plan(["backup"] * 4), self.plan(["backup"] * 4)]},
               "agents_base": {"flood rescue": [self.plan(["backup"] * 4)]}, "best": {"flood rescue": best}}
        text = accuracy.write(run)
        self.assertIn("AI answered 0 of 8", text)
        ai_row = next(l for l in text.splitlines() if "With AI (every pick by AI)" in l)
        self.assertIn("not measured", ai_row)
        self.assertNotRegex(ai_row, r"\d+%")
        self.assertIn("Backup rules (baseline) | 1 |", text)

    def test_mixed_plans_counted_in_neither_row(self):
        A = accuracy.summarize_agents({"flood rescue": [self.plan(["ai", "ai"]), self.plan(["ai", "backup"], out=40)]},
                                      {"flood rescue": [self.plan(["backup", "backup"])]}, {})
        a = A["flood rescue"]
        self.assertEqual((a["ai_picks"], a["picks"], a["mixed"], a["ai"]["plans"], a["ai"]["out"]), (3, 4, 1, 1, [30]))


if __name__ == "__main__":
    unittest.main()
