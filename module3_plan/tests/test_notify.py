import json
import time
import unittest
from unittest import mock

from module3_plan import notify

TOPICS = {
    "NTFY_POLICE": "t-police",
    "NTFY_EB": "t-eb",
    "NTFY_FIRE_RESCUE": "t-fire",
    "NTFY_FLOOD": "t-flood",
    "NTFY_REPLY": "t-reply",
}


def job(mid, department="police", kind="GO"):
    return {"id": mid, "dispatch_id": "d1", "department": department, "unit": "U1",
            "option_id": "o1", "kind": kind, "title": "Close road", "text": "Go now"}


def reply(rid, state="reached", minutes=0, **kw):
    r = {"id": rid, "dispatch_id": "d1", "department": "police", "unit": "U1",
         "option_id": "o1", "state": state, "minutes": minutes}
    r.update(kw)
    return r


def event(eid, message, t=None):
    return json.dumps({"id": eid, "time": t if t is not None else int(time.time()) + 1,
                       "event": "message", "topic": "t-reply",
                       "message": message if isinstance(message, str) else json.dumps(message)})


class FakeSender:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def __call__(self, url, payload):
        if self.fail:
            raise TimeoutError("no network")
        self.sent.append(payload)
        return True


class Base(unittest.TestCase):
    def setUp(self):
        mock.patch.object(notify, "_env", lambda name: TOPICS.get(name)).start()
        notify._sent.clear()
        notify._seen_replies.clear()
        notify._ntfy_seen.clear()
        notify._started = int(time.time())
        notify._since = str(notify._started)

    def tearDown(self):
        mock.patch.stopall()


class Send(Base):
    def test_no_double_sends_across_reruns(self):
        fake = FakeSender()
        first = notify.send([job("m1"), job("m1")], post=fake)
        second = notify.send([job("m1"), job("m2")], post=fake)   # a Streamlit rerun
        self.assertEqual(len(fake.sent), 2)
        self.assertEqual(first["m1"]["status"], "Sent")
        self.assertEqual(second["m1"]["status"], "Sent")
        self.assertEqual(second["m2"]["status"], "Sent")

    def test_each_department_gets_only_its_own_jobs(self):
        fake = FakeSender()
        notify.send([job("a", "police"), job("b", "eb"), job("c", "fire_rescue"),
                     job("d", "flood"), job("e", "police")], post=fake)
        topics = [p["topic"] for p in fake.sent]
        self.assertEqual(topics, ["t-police", "t-eb", "t-fire", "t-flood", "t-police"])
        for p in fake.sent:
            for a in p.get("actions", []):
                if a["label"] == "Problem":
                    self.assertEqual(json.loads(a["body"])["topic"], p["topic"])

    def test_failed_send_is_reported_and_not_retried(self):
        bad = FakeSender(fail=True)
        out = notify.send([job("m1")], post=bad)
        self.assertEqual(out["m1"]["status"], "Failed")
        self.assertEqual(out["m1"]["note"], "Not sent, call them")
        good = FakeSender()
        again = notify.send([job("m1")], post=good)
        self.assertEqual(good.sent, [])
        self.assertEqual(again["m1"]["status"], "Failed")

    def test_bad_message_and_missing_channel_fail_without_crashing(self):
        fake = FakeSender()
        out = notify.send([job("x", department="army"), {"id": "y"}, "junk", None], post=fake)
        self.assertEqual(out["x"]["status"], "Failed")
        self.assertEqual(out["y"]["status"], "Failed")
        self.assertEqual(fake.sent, [])
        with mock.patch.object(notify, "_env", lambda name: None):
            self.assertEqual(notify.send([job("z")], post=fake)["z"]["status"], "Failed")

    def test_titles_and_buttons(self):
        fake = FakeSender()
        kinds = ["GO", "UPDATE", "REMINDER", "GO_AND_WAIT", "WAIT", "STAND_DOWN"]
        notify.send([job(k, kind=k) for k in kinds], post=fake)
        labels = {k: [a["label"] for a in p.get("actions", [])] for k, p in zip(kinds, fake.sent)}
        self.assertEqual(labels["GO"], ["Reached", "Done", "Problem"])
        self.assertEqual(labels["UPDATE"], ["Reached", "Done", "Problem"])
        self.assertEqual(labels["REMINDER"], ["Reached", "Done", "Problem"])
        self.assertEqual(labels["GO_AND_WAIT"], ["Reached", "Problem"])
        self.assertEqual(labels["WAIT"], ["Problem"])
        self.assertEqual(labels["STAND_DOWN"], [])
        for p in fake.sent:
            self.assertTrue(p["title"].startswith("SIMULATED EXERCISE"))
        tags = {k: p["tags"] for k, p in zip(kinds, fake.sent)}
        self.assertEqual(tags, {"GO": ["green_circle"], "UPDATE": ["orange_circle"], "REMINDER": ["large_blue_circle"],
                                "GO_AND_WAIT": ["yellow_circle"], "WAIT": ["yellow_circle"], "STAND_DOWN": ["white_circle"]})

        go = fake.sent[0]
        reached = go["actions"][0]
        self.assertEqual(reached["url"], "https://ntfy.sh/t-reply")
        self.assertEqual(json.loads(reached["body"]), reply("GO:reached"))
        problem = json.loads(go["actions"][2]["body"])
        self.assertTrue(problem["title"].startswith("SIMULATED EXERCISE"))
        self.assertEqual(problem["message"], "U1: what is the problem?")         # not in units.json: the id
        choices = [(a["label"], json.loads(a["body"])["state"], json.loads(a["body"])["minutes"])
                   for a in problem["actions"]]
        self.assertEqual(choices, [("10 min late", "late", 10), ("20 min late", "late", 20),
                                   ("Can't do it", "failed", 0)])


class Replies(Base):
    def test_good_replies_once_and_bad_or_old_ignored(self):
        old = int(time.time()) - 3600
        body = "\n".join([
            json.dumps({"id": "k0", "event": "open"}),
            event("n1", reply("r1")),
            event("n2", reply("r1")),                         # same reply id again
            event("n3", reply("r2", "late", 20)),
            event("n4", reply("r3", "late", 15)),             # bad minutes
            event("n5", reply("r4", "done", 10)),             # minutes must be 0
            event("n6", reply("r5", "lost")),                 # bad state
            event("n7", {"id": "r6"}),                        # missing keys
            event("n8", "not json"),
            "garbage line",
            event("n9", reply("r7"), t=old),                  # from before this run
            event("n10", reply("r8", department="army")),
        ])
        urls = []
        got = notify.read_replies(get=lambda u: urls.append(u) or body)
        self.assertEqual([r["id"] for r in got], ["r1", "r2"])
        self.assertIn("https://ntfy.sh/t-reply/json?poll=1&since=", urls[0])
        again = notify.read_replies(get=lambda u: urls.append(u) or body)
        self.assertEqual(again, [])
        self.assertTrue(urls[1].endswith("since=n10"))

    def test_network_error_returns_nothing(self):
        def boom(url):
            raise OSError("down")
        self.assertEqual(notify.read_replies(get=boom), [])


class ProblemFollowUp(unittest.TestCase):
    def test_uses_the_team_name(self):
        msg = {**job("p1", department="fire_rescue"), "unit": "engine_1"}
        problem = notify._problem_notification(msg, "t-fire", "t-reply")
        self.assertEqual(problem["message"], "Fire engine 1: what is the problem?")
        self.assertNotIn("engine_1", problem["message"])


if __name__ == "__main__":
    unittest.main()
