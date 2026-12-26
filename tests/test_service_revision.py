import unittest

from ops.service_revision import assess, plan


class ServiceRevisionTests(unittest.TestCase):
    def test_no_visual_only_edits(self):
        dims = {
            "wire": 0.8,
            "pin": 5,
            "drill": 0.06,
            "head": 8,
            "cap": 2,
            "hub": 21,
            "tail": 3,
        }
        process = {
            "measurements": {
                "formed_mm3": [1, 1],
                "wire": {"center": [11.2, 17.5]},
                "cross": {"diameter": 5.12},
            },
            "request": {},
            "whole_drive_half_degree": "blocked",
            "formed_straight_insertion": "blocked",
        }
        self.assertAlmostEqual(plan(dims, process)["stem_radius_mm"], 2.525)
        process["measurements"]["formed_mm3"][0] = 0
        with self.assertRaisesRegex(ValueError, "confirmed"):
            plan(dims, process)

    def test_missing_pair_rejected(self):
        req = {
            "center_mm": [11.2, 17.5],
            "stem_radius_mm": 2.525,
            "signatures": {"pin": [], "keeper": [], "hub": []},
        }
        with self.assertRaisesRegex(ValueError, "changed pair"):
            assess(
                {"center_mm": req["center_mm"], "stem_mm": 5.05, "modified_pairs": {}},
                req,
                12,
            )
