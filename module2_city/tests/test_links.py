"""Hidden harm: links.json, every node's name and owner, and the water and drain chains when section_1 is cut."""
import json
import re
import unittest

from module2_city import cascades
from module2_city.common import DATA
from shared.shapes import Proposal

OWNERS = {"Police/Traffic", "EB/Energy", "Water board", "Corporation/Waste", "Hospital"}


def proposal(option_id):
    o = next(x for x in json.loads((DATA / "options.json").read_text(encoding="utf-8")) if x["option_id"] == option_id)
    return Proposal(option_id=o["option_id"], department=o["department"], action=o["action"], unit=o["units"][0],
                    zone=o["zone"], minutes=o["minutes"], needs=o["needs"], gives=o["gives"], cuts=o["cuts"], reason="test")


class Links(unittest.TestCase):
    def setUp(self):
        self.links = json.loads((DATA / "links.json").read_text(encoding="utf-8"))
        self.info = cascades.nodes()

    def test_links_load(self):
        self.assertIsInstance(self.links, list)
        for link in self.links:
            self.assertEqual(set(link), {"from", "to"}, link)
        pairs = {(x["from"], x["to"]) for x in self.links}
        self.assertLessEqual({("section_1", "water_pump_1"), ("water_pump_1", "drinking_water"), ("section_1", "drain_pump_1"),
                              ("drain_pump_1", "access_road"), ("garbage_drain_1", "drain_pump_1")}, pairs)

    def test_every_node_has_a_name_and_an_owner(self):
        used = {n for x in self.links for n in (x["from"], x["to"])}
        self.assertEqual(used, set(self.info))                   # every node described, nothing left over
        for n in used:
            self.assertTrue(self.info[n]["name"] and self.info[n]["name"] != n, n)
            self.assertIn(self.info[n]["owner"], OWNERS, n)

    def test_made_up_places_say_so_and_no_invented_counts(self):
        for n in ("water_pump_1", "drain_pump_1", "garbage_drain_1"):
            self.assertIn("(made up)", self.info[n]["name"], n)
        for n, i in self.info.items():
            words = i["name"] + " " + i.get("effect", "")
            self.assertIsNone(re.search(r"\b\d+\s+(homes?|people|persons?|families|houses)\b", words, re.I), n)

    def test_owners(self):
        o = {n: i["owner"] for n, i in self.info.items()}
        self.assertEqual((o["water_pump_1"], o["drinking_water"], o["drain_pump_1"], o["garbage_drain_1"], o["hospital_1"]),
                         ("Water board", "Water board", "Corporation/Waste", "Corporation/Waste", "Hospital"))


class Warnings(unittest.TestCase):
    def test_cutting_section_1_warns_about_water_and_the_drain(self):
        w = {x.hurts: x for x in cascades.find_cascades([proposal("EB_SECTION")])}
        self.assertEqual(w["drinking_water"].chain, ["section_1", "water_pump_1", "drinking_water"])
        self.assertEqual(w["access_road"].chain, ["section_1", "drain_pump_1", "access_road"])
        self.assertEqual(cascades.describe(w["drinking_water"].chain),
                         "Power section 1 \u2192 Drinking-water pumping station (made up, Water board) "
                         "\u2192 homes on River View Road lose water")
        self.assertEqual(cascades.describe(w["access_road"].chain),
                         "Power section 1 \u2192 Storm-water drain pump (made up, Corporation/Waste) \u2192 the access road floods deeper")
        self.assertIn("Tell: Water board.", w["drinking_water"].text)
        self.assertIn("Tell: Corporation/Waste, Police/Traffic.", w["access_road"].text)
        for k in ("drinking_water", "access_road"):
            self.assertIsNone(w[k].fix_need)                    # nothing in the plan can fix it: no new need for the planner
            self.assertEqual(w[k].option_id, "EB_SECTION")

    def test_old_warnings_unchanged(self):
        w = {x.hurts: x for x in cascades.find_cascades([proposal("EB_SECTION")])}
        self.assertEqual(w["ambulance_route"].text, "This cut darkens the signals at River Road junction on the ambulance route.")
        self.assertEqual(w["ambulance_route"].fix_need, "manned:junction_1")
        whole = {x.hurts: x for x in cascades.find_cascades([proposal("EB_WHOLE")])}
        self.assertEqual(whole["hospital_1"].fix_need, "backup_confirmed:hospital_1")
        self.assertIn("River Hospital", whole["hospital_1"].text)

    def test_pole_cut_reaches_no_water(self):
        hurts = {x.hurts for x in cascades.find_cascades([proposal("EB_POLE")])}
        self.assertFalse({"drinking_water", "access_road"} & hurts)

    def test_chain_words_for_an_old_chain(self):
        self.assertEqual(cascades.describe(["section_1", "signals_1", "junction_1", "ambulance_route"]),
                         "Power section 1 \u2192 Traffic signals at River Road junction (Police/Traffic) "
                         "\u2192 River Road junction (Police/Traffic) \u2192 Ambulance route (Police/Traffic)")


if __name__ == "__main__":
    unittest.main()
