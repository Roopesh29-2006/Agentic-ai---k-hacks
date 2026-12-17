"""python -m unittest discover -s module1_think/tests -t ."""
import unittest
from shared.shapes import Fact
from module1_think.api import next_question
from module1_think import questions

questions.USE_AI = False      # these tests check the plain order; the AI wording is tested in test_questions_ai


def fact(name, value, source="caller"):
    return Fact(name=name, value=value, source=source)


ALL_KNOWN = [fact("place", "River View Road"), fact("incident_type", "fire"), fact("people_inside", "yes"), fact("power_line", "live"),
             fact("water_depth", "knee"), fact("hospital_on_line", "yes"),
             fact("hospital_backup", "confirmed"), fact("closed_roads", []), fact("injured", 7)]


def without(*names):
    return [f for f in ALL_KNOWN if f.name not in names]


class Order(unittest.TestCase):
    def test_empty_asks_place_first(self):
        self.assertEqual(next_question([]).fact, "place")

    def test_order_is_most_dangerous_first(self):
        expected = ["place", "incident_type", "people_inside", "power_line", "water_depth", "hospital_on_line",
                    "hospital_backup", "closed_roads", "injured"]
        facts, asked = [], []
        while (q := next_question(facts)) is not None:
            asked.append(q.fact)
            facts.append(fact(q.fact, {"hospital_on_line": "yes"}.get(q.fact, "x")))
        self.assertEqual(asked, expected)

    def test_all_known_asks_nothing(self):
        self.assertIsNone(next_question(ALL_KNOWN))

    def test_backup_skipped_when_no_hospital(self):
        facts = without("hospital_on_line", "hospital_backup") + [fact("hospital_on_line", "no")]
        self.assertIsNone(next_question(facts))

    def test_backup_asked_when_hospital_unknown_answered(self):
        # "Don't know" on hospital_on_line -> safer guess is "yes", so backup is still asked
        facts = without("hospital_on_line", "hospital_backup") + [fact("hospital_on_line", "unknown", "question")]
        self.assertEqual(next_question(facts).fact, "hospital_backup")

    def test_outside_area_asks_nothing(self):
        self.assertIsNone(next_question([fact("supported", "no", "area check")]))

    def test_tap_answers_include_dont_know(self):
        q = next_question(without("power_line"))
        self.assertEqual(q.answers.get("Don't know"), "unknown")


class IncidentType(unittest.TestCase):
    def test_asked_right_after_place(self):
        self.assertEqual(next_question([fact("place", "River View Road")]).fact, "incident_type")

    def test_tap_answers_from_area_plus_other(self):
        q = next_question([fact("place", "River View Road")])
        from module1_think.questions import AREA
        self.assertEqual(q.answers, {**{t[0].upper() + t[1:]: t for t in AREA["incident_types"]},
                                     "Something else": "other", "Don't know": "unknown"})
        self.assertEqual(list(q.answers)[:3], ["Fire with flooding", "Fire", "Flood rescue"])

    def test_other_asks_nothing_more(self):
        self.assertIsNone(next_question([fact("place", "River View Road"), fact("incident_type", "other", "question")]))

    def test_other_still_asks_place_if_missing(self):
        self.assertEqual(next_question([fact("incident_type", "other")]).fact, "place")


class ChangeA_DontKnowIsAnAnswer(unittest.TestCase):
    def test_unknown_from_question_not_asked_again(self):
        facts = without("power_line") + [fact("power_line", "unknown", "question")]
        self.assertIsNone(next_question(facts))

    def test_unknown_from_form_not_asked_again(self):
        facts = without("water_depth") + [fact("water_depth", "unknown", "form")]
        self.assertIsNone(next_question(facts))

    def test_unknown_from_change_asked_again(self):
        facts = without("power_line") + [fact("power_line", "unknown", "change")]
        self.assertEqual(next_question(facts).fact, "power_line")

    def test_sample_facts_backup_unknown_from_question(self):
        from shared.fakes import _load
        self.assertIsNone(next_question(_load("facts", Fact)))


if __name__ == "__main__":
    unittest.main()
