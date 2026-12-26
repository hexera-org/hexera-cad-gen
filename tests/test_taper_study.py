import unittest

from ops import taper_study


class TaperStudyTests(unittest.TestCase):
    def test_only_after_confirmed_fit_contradiction(self):
        with self.assertRaisesRegex(ValueError, "authorized"):
            taper_study.plan({}, {}, {}, {"size_only_feasible": True})

    def test_witness_conflict_is_not_a_clearance(self):
        def samples(name, values):
            return [
                {name: v, "overlap_mm3": 0.0, "witness": {"inside_both": True}}
                for v in values
            ]

        record = {
            "seated_mm3": 0.0,
            "twist": samples("angle_deg", [-0.25, -0.05, 0.05, 0.25]),
            "axial_poses": samples("dx_mm", [-40, -20, -10, -4, -2, -1, -0.25, 0.25]),
            "offsets": samples("dy_mm", [-0.025, 0.025]),
        }
        report = {"interfaces": {"hub": record, "shaft": record}}
        result = taper_study.assess(report, {"slope": 0.025})
        self.assertEqual(result["release"], "HOLD")
        self.assertAlmostEqual(result["minimum_unseat_travel_for_running_fit_mm"], 1.4)
        self.assertFalse(result["both_interfaces_stop_at_005_deg"])
        self.assertEqual(len(result["boolean_disagreements"]), 8)
        record["twist"].pop()
        with self.assertRaisesRegex(ValueError, "missing taper"):
            taper_study.assess(report, {"slope": 0.025})
