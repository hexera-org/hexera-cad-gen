import unittest

from ops import plate_depth


class PlateDepthTests(unittest.TestCase):
    def test_no_duplicate_transfer_credit(self):
        def row(split, h):
            return {
                "input_id": h,
                "split": split,
                "target": [2],
                "ranked": {"encoder": 1, "pixel": 2},
            }

        rows = [
            row("initial", "a"),
            row("transfer", "a"),
            row("transfer", "b"),
            row("transfer", "b"),
        ]
        result = plate_depth.audit(rows)
        self.assertEqual(result["novel_transfer_inputs"], 1)
        self.assertEqual(result["reused_from_initial"], 1)
        self.assertEqual(result["novel_ranked_hits"], {"encoder": 0, "pixel": 1})
        rows[-1]["target"] = [3]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            plate_depth.audit(rows)

    def test_bounded_targets_include_missing_and_added(self):
        change = {
            "added": {"pieces": 1, "largest_centroid_mm": [0, 0, -1]},
            "removed": {"pieces": 2, "largest_centroid_mm": [8, 0, -2]},
        }
        points = [[0, 0], [6, 6], [8, 0], [0, 9]]
        queries = plate_depth.targets(change, points, [0, 1, 3], 6.0)
        self.assertEqual(
            [q["focus_mm"] for q in queries], [[0, 0, -1], [8, 0, -2], [6, 6, -3]]
        )
        empty = {"added": {"pieces": 0}, "removed": {"pieces": 0}}
        self.assertEqual(
            plate_depth.detail(None, None, None, empty, points, [], 6.0), (None, None)
        )

    def test_subpixel_residual_retains_overview_and_adds_zoom(self):
        piece = {
            "pieces": 1,
            "largest_bounds_mm": [-1, -1, -3, 1, 1, -2.965],
            "largest_centroid_mm": [0, 0, -2.9825],
        }
        views = plate_depth.targets(
            {"added": piece, "removed": {"pieces": 0}}, [], [], 7
        )
        self.assertEqual(len(views), 2)
        self.assertEqual(views[0]["width_mm"], 8)
        self.assertAlmostEqual(views[1]["width_mm"], 0.84)
