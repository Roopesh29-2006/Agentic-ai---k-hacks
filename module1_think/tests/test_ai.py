import unittest
from unittest import mock
from module1_think import ai


class LimitErr(Exception):
    code = 429


class AskJson(unittest.TestCase):
    def setUp(self):
        ai._cache.clear()
        ai._limit_until = 0.0
        self.p = [mock.patch.object(ai, "_key", lambda: "test-key"),
                  mock.patch.object(ai, "_get_client", lambda: None)]
        for p in self.p:
            p.start()

    def tearDown(self):
        mock.patch.stopall()
        ai._limit_until = 0.0

    def test_limit_stops_at_once(self):
        calls = []
        def call(model, *a):
            calls.append(model)
            raise LimitErr("RESOURCE_EXHAUSTED")
        with mock.patch.object(ai, "_call", call):
            ans, note = ai.ask_json("s", "u", {})
        self.assertIsNone(ans)
        self.assertEqual(calls, [ai.MODEL])                    # no retry
        self.assertIn("limit", note)

    def test_second_try_uses_backup_model(self):
        calls = []
        def call(model, *a):
            calls.append(model)
            if model == ai.MODEL:
                raise ValueError("broken json")
            return {"ok": 1}
        with mock.patch.object(ai, "_call", call):
            ans, note = ai.ask_json("s", "u", {})
        self.assertEqual((ans, calls), ({"ok": 1}, [ai.MODEL, ai.BACKUP_MODEL]))

    def test_reuse_only_for_same_inputs(self):
        calls = []
        def call(model, system, user, schema):
            calls.append(user)
            return {"u": user}
        with mock.patch.object(ai, "_call", call):
            ai.ask_json("s", "same", {})
            ai.ask_json("s", "same", {})
            ai.ask_json("s", "changed", {})
        self.assertEqual(calls, ["same", "changed"])

    def test_failure_note_never_contains_key(self):
        def call(*a):
            raise RuntimeError("test-key leaked")
        with mock.patch.object(ai, "_call", call):
            ans, note = ai.ask_json("s", "u", {})
        self.assertIsNone(ans)
        self.assertNotIn("test-key", note)


if __name__ == "__main__":
    unittest.main()
