"""Regression checks for the website export. No GPU, credentials or internet needed."""
from __future__ import annotations

import csv
import io
import json
import unittest

import publish


class Measurements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generated = publish.comparisons()
        cls.report = json.loads(cls.generated["benchmarks.json"])
        cls.edits = [r for r in csv.DictReader(io.StringIO(cls.generated["samples.csv"]))
                     if r["study"] == "study-site-transform"]

    def test_tracked_data_matches_measurements(self):
        for filename, content in self.generated.items():
            self.assertEqual((publish.DEST / filename).read_bytes(), content.encode("utf-8"), filename)

    def test_timing_pairs_use_same_inputs_and_preserve_both_controls(self):
        result = publish.paired(self.edits, 8, 4, publish.CANDIDATES)
        self.assertEqual([r["requests"] for r in result], [32] * 3)
        self.assertEqual(result[1]["identical_visible_pairs"], 32)
        self.assertEqual(result[2]["identical_visible_pairs"], 32)
        self.assertLess(result[1]["mean_seconds"], result[2]["mean_seconds"])
        self.assertAlmostEqual(result[1]["perigee_time_saved_pct"], 41.32, places=2)
        self.assertEqual([s["build"] for s in self.report["suites"]], ["release trial", "release trial", "earlier"])

    def test_bad_pairs_and_contention_stop_export(self):
        for field, value in (("input_sha256", "different"), ("grade", "wrong"), ("shared_mib", "1024"),
                             ("other_engine_pct", "20"), ("wall_ms", "nan"), ("limit", "4")):
            bad = [dict(row) for row in self.edits]
            bad[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                publish.paired(bad, 8, 4, publish.CANDIDATES)
        for bad in [self.edits[:-1], self.edits + self.edits[:1], self.edits[1:] + self.edits[-1:]]:
            with self.assertRaises(ValueError):
                publish.paired(bad, 8, 4, publish.CANDIDATES)

    def test_portable_rounding_and_service_repeat(self):
        self.assertEqual(publish.pass_stats([49567.597, 51660.382])["mean_seconds"], 50.61399)
        service = self.report["windows_service"]
        for run in (service, service["repeat"]):
            self.assertEqual([r["correct"] for r in run["results"]], [8, 8])
            self.assertEqual([r["helper"] for r in run["results"]], [True, False])
            table = publish.rows(self.generated[run["source"]].encode("utf-8"))
            self.assertEqual(publish.packaged(table), run["results"])
            for field, value in (("total", "inf"), ("context", "8192"), ("case", "missing"),
                                 ("peak_shared_mib", "nan"), ("draft", "False"), ("correct", "False")):
                bad = [dict(r) for r in table]
                bad[1][field] = value
                with self.subTest(field=field, source=run["source"]), self.assertRaises(ValueError):
                    publish.packaged(bad)

    def test_speed_keeps_accuracy_and_hardware_context(self):
        self.assertEqual([r["correct_by_pass"] for r in self.report["math"]["results"]],
                         [[61, 61], [62, 62], [61, 61]])
        self.assertFalse(self.report["different_hardware"]["comparable_as_engines"])
        self.assertNotIn("perigee_throughput_ratio", json.dumps(self.report["different_hardware"]))
        self.assertEqual(sum(r["requests"] for r in self.report["windows_service"]["results"]), 16)
        self.assertEqual(sum(r["requests"] for r in self.report["sampling"]["results"]), 96)


if __name__ == "__main__":
    unittest.main()
