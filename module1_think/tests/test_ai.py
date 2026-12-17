import unittest
from unittest import mock
from module1_think import ai


class LimitErr(Exception):
    code = 429


class BusyErr(Exception):
    code = 503


class GatewayErr(Exception):
    code = 504


class AskJson(unittest.TestCase):
    def setUp(self):
        ai._cache = {}
        ai.reset_stats()
        ai._limit_until = 0.0; ai._model_limited.clear()
        self.p = [mock.patch.object(ai, "_key", lambda: "test-key"),
                  mock.patch.object(ai, "_get_client", lambda: None)]
        for p in self.p:
            p.start()

    def tearDown(self):
        mock.patch.stopall()
        ai._limit_until = 0.0; ai._model_limited.clear()

    def test_limit_moves_to_backup_then_stops(self):
        calls = []
        def call(model, *a):
            calls.append(model)
            raise LimitErr("RESOURCE_EXHAUSTED")
        with mock.patch.object(ai, "_call", call):
            ans, note = ai.ask_json("s", "u", {})
            ans2, _ = ai.ask_json("s", "u2", {})
        self.assertIsNone(ans)
        self.assertEqual(calls, [ai.MODEL, ai.BACKUP_MODEL])  # each model once: own quota; then no retry
        self.assertIn("limit", note)
        self.assertIsNone(ans2)

    def test_limited_model_rests_backup_answers(self):
        calls = []
        def call(model, *a):
            calls.append(model)
            if model == ai.MODEL:
                raise LimitErr("RESOURCE_EXHAUSTED")
            return {"ok": 1}
        with mock.patch.object(ai, "_call", call):
            ans, note = ai.ask_json("s", "u", {})
            ai.ask_json("s", "u2", {})
        self.assertEqual(ans, {"ok": 1})
        self.assertEqual(calls, [ai.MODEL, ai.BACKUP_MODEL, ai.BACKUP_MODEL])   # the limited model rests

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
        import os
        calls = []
        def call(model, system, user, schema):
            calls.append(user)
            return {"u": user}
        with mock.patch.object(ai, "_call", call), mock.patch.dict(os.environ, {"AI_CACHE": "on"}):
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

    def test_busy_503_retries_same_model_once_then_backup(self):
        calls = []
        def call(model, *a):
            calls.append(model)
            raise BusyErr("503 UNAVAILABLE")
        with mock.patch.object(ai, "_call", call), mock.patch.object(ai.time, "sleep") as sleep:
            ans, note = ai.ask_json("s", "u", {})
        self.assertIsNone(ans)
        self.assertEqual(calls, [ai.MODEL, ai.MODEL, ai.BACKUP_MODEL, ai.BACKUP_MODEL])
        sleep.assert_called_with(ai.BUSY_WAIT_SECONDS)
        self.assertEqual(ai.STATS["calls"], 4)

    def test_busy_then_answer_on_same_model(self):
        calls = []
        def call(model, *a):
            calls.append(model)
            if len(calls) == 1:
                raise BusyErr("503 UNAVAILABLE")
            return {"ok": 1}
        with mock.patch.object(ai, "_call", call), mock.patch.object(ai.time, "sleep"):
            ans, note = ai.ask_json("s", "u", {})
        self.assertEqual((ans, note, calls), ({"ok": 1}, ai.MODEL, [ai.MODEL, ai.MODEL]))

    def test_no_retry_on_504_or_429(self):
        for err in (GatewayErr("504 DEADLINE_EXCEEDED"), LimitErr("RESOURCE_EXHAUSTED")):
            ai._model_limited.clear(); ai._limit_until = 0.0
            calls = []
            def call(model, *a):
                calls.append(model)
                raise err
            with mock.patch.object(ai, "_call", call), mock.patch.object(ai.time, "sleep") as sleep:
                ai.ask_json("s", f"u {err}", {})
            self.assertEqual(calls, [ai.MODEL, ai.BACKUP_MODEL], err)
            sleep.assert_not_called()


class Models(unittest.TestCase):
    def test_models_from_env_with_defaults(self):
        import importlib, os
        try:
            with mock.patch.dict(os.environ, {"GEMINI_MODEL": "m-one", "GEMINI_BACKUP_MODEL": "m-two"}):
                importlib.reload(ai)
                self.assertEqual((ai.MODEL, ai.BACKUP_MODEL), ("m-one", "m-two"))
            with mock.patch.object(ai.Path, "exists", lambda self: False), \
                    mock.patch.dict(os.environ, {"GEMINI_MODEL": "", "GEMINI_BACKUP_MODEL": ""}):
                importlib.reload(ai)
                self.assertEqual((ai.MODEL, ai.BACKUP_MODEL), (ai.DEFAULT_MODEL, ai.DEFAULT_BACKUP_MODEL))
        finally:
            importlib.reload(ai)
            ai.CACHE_PATH, ai._cache, ai._groq_key = None, {}, (lambda: None)


class Cache(unittest.TestCase):
    def setUp(self):
        import os, tempfile
        self.dir = tempfile.TemporaryDirectory()
        ai.CACHE_PATH = __import__("pathlib").Path(self.dir.name) / "ai_cache.json"
        ai._cache = None
        ai._limit_until = 0.0; ai._model_limited.clear()
        mock.patch.object(ai, "_key", lambda: "test-key").start()
        mock.patch.object(ai, "_get_client", lambda: None).start()
        self.env = mock.patch.dict(os.environ, {"AI_CACHE": "on"})
        self.env.start()

    def tearDown(self):
        mock.patch.stopall()
        ai.CACHE_PATH, ai._cache = None, {}
        self.dir.cleanup()

    def test_saved_to_file_and_reused(self):
        import json
        calls = []
        with mock.patch.object(ai, "_call", lambda m, s, u, sc: calls.append(u) or {"u": u}):
            a1, n1 = ai.ask_json("s", "same", {})
            ai._cache = None                             # as if the app started again: read from the file
            a2, n2 = ai.ask_json("s", "same", {})
        self.assertEqual(calls, ["same"])
        self.assertEqual((a1, a2), ({"u": "same"}, {"u": "same"}))
        self.assertTrue(n2.startswith("saved answer"))
        saved = json.loads(ai.CACHE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(list(saved), [ai._cache_key(ai.MODEL, "s", "same", {})])

    def test_key_includes_model_prompt_and_schema(self):
        k = ai._cache_key("m", "s", "u", {"a": 1})
        self.assertEqual(len({k, ai._cache_key("m2", "s", "u", {"a": 1}), ai._cache_key("m", "s2", "u", {"a": 1}),
                              ai._cache_key("m", "s", "u2", {"a": 1}), ai._cache_key("m", "s", "u", {"a": 2})}), 5)

    def test_off_by_default(self):
        import os
        with mock.patch.dict(os.environ, {"AI_CACHE": ""}), mock.patch.object(ai.Path, "exists", lambda self: False):
            self.assertFalse(ai.cache_on())

    def test_off_never_reads_or_writes(self):
        import os
        calls = []
        with mock.patch.dict(os.environ, {"AI_CACHE": "off"}), \
                mock.patch.object(ai, "_call", lambda m, s, u, sc: calls.append(u) or {"ok": 1}):
            ai.ask_json("s", "u", {})
            _, note = ai.ask_json("s", "u", {})
        self.assertEqual(len(calls), 2)
        self.assertFalse(note.startswith("saved answer"))
        self.assertFalse(ai.CACHE_PATH.exists())

    def test_errors_and_broken_answers_never_saved(self):
        def bad(*a):
            raise BusyErr("503 UNAVAILABLE")
        def check(a):
            raise ValueError("broken")
        with mock.patch.object(ai.time, "sleep"):
            with mock.patch.object(ai, "_call", bad):
                ai.ask_json("s", "u", {})
            with mock.patch.object(ai, "_call", lambda *a: {"x": 1}):
                ai.ask_json("s", "u2", {}, check=check)
        self.assertFalse(ai.CACHE_PATH.exists())
        self.assertEqual(ai._load_cache(), {})


if __name__ == "__main__":
    unittest.main()
