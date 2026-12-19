import tempfile
import unittest
from pathlib import Path

from forge.equivalence import run


class Equivalence(unittest.TestCase):
    def test_nominal_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = run(Path(tmp) / "pairs", workers=3)
            self.assertEqual(len(report["groups"]), 3)
            self.assertTrue(report["passed"], report)
            for group in report["groups"]:
                self.assertGreaterEqual(group["relative_count_spread"], 0)
                self.assertIsNone(group["elements"]["offset"])
                self.assertGreater(
                    group["differences"]["offset"]["relative_difference"], 1e-7
                )
                for op in ("swap", "extend"):
                    self.assertLessEqual(
                        group["differences"][op]["relative_difference"], 1e-7
                    )
