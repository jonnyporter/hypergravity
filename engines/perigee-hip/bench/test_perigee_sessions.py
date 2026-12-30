import unittest
from unittest.mock import Mock

from perigee_sessions import session
from perigee_rewind import exercise


def trial(req):
    if "cmd" in req:
        return {"ms":10, "kept":8192, "bytes":1024}
    n = len(req["ids"])
    read = 0 if req["reuse"] else n
    return {"read":read, "kept": n-read, "ttft_ms":1, "wall_ms":4, "decode_ms":3,
            "tokens":[req["seed"] % 2048]*req["limit"], "eog":False}


class Sessions(unittest.TestCase):
    ids = {"needle8k":list(range(8192)), "code":[1]*180, "prose":[2]*165}

    def test_retry_and_seed(self):
        engine = Mock()
        engine.exchange.side_effect = trial
        results = {r["operation"]:r for r in session(engine,self.ids,15)}
        self.assertEqual(len(results),14)
        self.assertEqual(results["cold"]["read"],8192)
        self.assertEqual(results["retry"]["identical"],1)
        self.assertNotEqual(results["cold"]["input_sha256"], results["suffix"]["input_sha256"])
        self.assertEqual(results["restored_suffix"]["identical"],1)
        for kind in ("code","prose"):
            self.assertEqual(results["repeat_"+kind]["identical"],1)
            self.assertEqual(results["reseed_"+kind]["changed_seed_changed_output"],1)
            self.assertEqual(results["fresh_"+kind]["identical"],1)

    def test_rewind_uses_committed_length_and_compares_cold(self):
        def response(q):
            r = trial(q)
            if "cmd" in q:
                return r
            r.update(stopped=bool(q["cancel_after"]), restore_ms=0)
            if r["stopped"]:
                r.update(tokens=[],live=q["cancel_after"])
            return r

        engine = Mock()
        engine.exchange.side_effect = response
        rows = {r["operation"]:r for r in exercise(engine,"before",self.ids["needle8k"])}
        self.assertEqual(rows["cancel"]["read"],4096)
        self.assertEqual(len(rows),9)
        for op in ("resume","middle","late","earlier"):
            self.assertEqual(rows[op]["input_sha256"],rows["cold_"+op]["input_sha256"])
            self.assertEqual(rows["cold_"+op]["same_as_reuse"],1)
        self.assertEqual(len({row["input_sha256"] for row in rows.values()}),4)
        for bad in (dict(live=4097),dict(ttft_ms=-1),dict(stopped=False),dict(tokens=[1])):
            engine.exchange.side_effect = lambda req: response(req) | bad
            with self.assertRaises(ValueError):
                list(exercise(engine,"after",self.ids["needle8k"]))

    def test_bad_counts_or_timing_stop_the_run(self):
        for changes in (dict(kept=1,read=8191),dict(read=8123),dict(decode_ms=0),dict(eog=True),
                        dict(tokens=[1]*120),dict(tokens=[1]*129),dict(bytes=0)):
            engine = Mock()
            engine.exchange.side_effect = lambda request: trial(request) | changes
            with self.assertRaises(ValueError):
                list(session(engine,self.ids,10))
