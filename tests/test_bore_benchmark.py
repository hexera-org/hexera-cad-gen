import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from ops import bore_benchmark as bench


class TransferTests(unittest.TestCase):
    def test_step_holdouts_and_replay(self):
        with TemporaryDirectory() as tmp:
            package = Path(tmp)
            result = bench.run(package, {"status": "unavailable"}, None)
            self.assertEqual(len(result["rows"]), 48)
            self.assertEqual(result["location_witnesses"]["located"], 20)
            self.assertEqual(result["location_witnesses"]["defects"], 20)
            self.assertFalse(set(result["test"]) & set(result["train"]))
            self.assertEqual(result["models"]["adapted"]["score"]["examples"], 24)
            self.assertNotEqual(
                result["models"]["ridge"]["weights"],
                result["models"]["adapted"]["weights"],
            )
            self.assertEqual(bench.verify(package, False), result)
            (package / "Benchmark/fork-blind.png").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "raster"):
                bench.verify(package, False)

    def test_score_never_credits_abstention(self):
        result = bench.score([0, 0, 1, 1, 1], [0, 1, None, 0, 1])
        self.assertEqual(result["correct"], 2)
        self.assertEqual(result["false_clears"], 1)
        self.assertEqual(result["false_alarms"], 1)
        self.assertEqual(result["abstentions"], 1)
        self.assertAlmostEqual(result["defect_recall"], 1 / 3)
