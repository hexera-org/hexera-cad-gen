import unittest

from data_gen.cad.counterexample_worker import bracket
from ops.counterexamples import clip_screen


class CounterexampleTests(unittest.TestCase):
    def test_contact_threshold_and_missing_stop(self):
        report = bracket(lambda x: max(x - 0.4, 0), 1)
        self.assertLess(report["clear_to_threshold"], 0.400001)
        self.assertGreater(report["blocked"], 0.400001)
        self.assertLess(report["blocked"] - report["clear_to_threshold"], 0.001)
        for value in (0, 1):
            with self.assertRaisesRegex(ValueError, "unbracketed"):
                bracket(lambda x, value=value: value, 1)

    def test_spread_is_not_service_qualification(self):
        r = clip_screen(0.56)
        self.assertAlmostEqual(r["minimum_spread_mm"], 0.1)
        self.assertEqual(r["installation"], "unqualified")
        self.assertTrue(all(t["estimated_outer_fiber_strain"] > 0 for t in r["trials"]))
