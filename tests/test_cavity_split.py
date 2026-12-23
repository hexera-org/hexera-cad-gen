import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import redesign, session
from data_gen.strict import loads

from .test_cavities import BOUNDS, EXAMPLE, EXAMPLES, FINE


class SplitTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = {"bounds": BOUNDS, "parameters": {}}
        self.base = deepcopy(EXAMPLE["program"])
        self.action = loads((EXAMPLES / "cavity-split.json").read_bytes())
        self.move = self.action["relocate"]

    def act(self):
        return session.act(self.action, self.base, self.public, self.root)

    def test_smallest_split_preserves_depth_expression_and_sibling(self):
        self.public["parameters"] = {"seat_z": [6, 6.25]}
        self.base[2]["shape"][3] = "=seat_z"
        program, row = self.act()
        trials = row["trials"]
        self.assertEqual(row["selected"], 10)
        self.assertTrue(all(t["status"] == "fail" for t in trials[:10]))
        self.assertEqual([t["relief_trial"] for t in trials[10:]], [7, 8, 9])
        for trial, score in zip(trials[10:], (136.8, 144, 151.2), strict=True):
            self.assertAlmostEqual(trial["score"][0], score)
        chosen = trials[10]
        self.assertEqual(chosen["shift_mm"], [0.5, 0, 0])
        self.assertEqual(chosen["extension_mm"], 0.3)
        for f, seat in zip(chosen["settings"], (36, 33.75), strict=True):
            self.assertAlmostEqual(f["wall_removed_mm3"], 64.8)
            self.assertAlmostEqual(f["seat_removed_mm3"], seat)
            self.assertAlmostEqual(f["removed_mm3"], 64.8 + seat)
            self.assertAlmostEqual(f["added_mm3"], seat)
            self.assertAlmostEqual(
                min(m["clearance_mm"] for m in f["holder_margins"]), 0.05
            )
            self.assertEqual(f["outside_mm3"], 0)
        expected = deepcopy(self.base)
        expected[1]["shape"][6] = expected[1]["shape"][-2] = 3.7
        expected[2]["shape"][1] = 10.5
        self.assertEqual(program, expected)

    def test_requires_explicit_split(self):
        del self.move["split"]
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual((row["selected"], len(row["trials"])), (0, 7))

    def test_adaptive_asymmetric_windows(self):
        self.action = loads((EXAMPLES / "cavity-adaptive.json").read_bytes())
        program, row = self.act()
        self.assertEqual(
            row["allocation"],
            {
                "target_mm": 0.8,
                "wall_limit_mm": 0.17,
                "seat_limit_mm": 0.65,
                "extensions_mm": [0.15, 0.16, 0.17],
            },
        )
        self.assertEqual(row["selected"], 10)
        self.assertAlmostEqual(program[1]["shape"][6], 3.85)
        self.assertAlmostEqual(program[2]["shape"][1], 10.65)
        for trial, score in zip(row["trials"][10:], (126, 126.72, 127.44), strict=True):
            self.assertAlmostEqual(trial["score"][0], score)
            f = trial["settings"][0]
            self.assertEqual(f["outside_mm3"], 0)
            self.assertAlmostEqual(
                min(m["clearance_mm"] for m in f["holder_margins"]), 0.05
            )

    def test_adaptive_intersects_settings_and_both_seat_faces(self):
        self.public["parameters"] = {"width": [14, 14.2]}
        self.base[2]["shape"][4] = "=width"
        self.move["adaptive"] = True
        program, row = self.act()
        self.assertEqual(row["allocation"]["seat_limit_mm"], 0.3)
        self.assertEqual(row["allocation"]["extensions_mm"], [0.5])
        self.assertEqual(row["selected"], 8)
        self.assertEqual(program[2]["shape"][4], "=width")

    def test_adaptive_insufficient_combined_reach(self):
        self.move["adaptive"] = True
        self.move["windows"][0][4] = 0.29
        program, row = self.act()
        self.assertEqual(row["allocation"]["extensions_mm"], [])
        self.assertEqual(len(row["trials"]), 7)
        self.assertEqual(program, self.base)

    def test_window_reach_respects_gaps_and_tiled_faces(self):
        windows = [
            ["box", 1, 0, 0, 1, 2, 1],
            ["box", 0, 0, 0, 1, 1, 1],
            ["box", 0, 1, 0, 1, 1, 1],
        ]

        def reach():
            return redesign._window_reach(windows, [2, 0, 0], [2, 2, 1], 0, -1, 2)

        self.assertEqual(reach(), 2)
        windows[-1][4] = 0.9
        self.assertEqual(reach(), 1)
        windows[0][5] = 1.99
        self.assertEqual(reach(), 0)

    def test_open_ends_exclude_single_feature_moves(self):
        self.assertEqual(redesign._allocations(0.8, 1, 1), [0.2, 0.4, 0.6])
        self.assertEqual(redesign._allocations(0.8, 0, 1), [])
        self.assertEqual(redesign._allocations(0.8, 1, 0), [])

    def test_adaptive_rejects_nonbox_windows(self):
        self.move.update(adaptive=True, windows=[["sphere", 10, 12, 6, 1]])
        with self.assertRaisesRegex(ValueError, "box windows"):
            self.act()

    def test_adaptive_requires_boolean_and_split(self):
        for adaptive, split in [(1, True), (True, False)]:
            self.move.update(adaptive=adaptive, split=split)
            with (
                patch.object(redesign, "attempt") as worker,
                self.assertRaises(ValueError),
            ):
                self.act()
            worker.assert_not_called()

    def test_narrow_seat_windows_change_winner(self):
        for window in self.move["windows"]:
            window[4] = 0.41
        _, row = self.act()
        self.assertEqual(row["trials"][10]["failed"], ["relocate.windows"])
        self.assertEqual(row["selected"], 11)

    def test_no_followups_from_unauthorized_walls(self):
        self.action["change_windows"] = [["box", 3.75, 4, 10, 0.25, 36, 6]]
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 10)
        for t in row["trials"][7:]:
            self.assertEqual(t["failed"], ["change_windows"])

    def test_changed_blocked_child_cannot_seed_a_split(self):
        floor = redesign._floor

        def redirect(case, *args):
            result = floor(case, *args)
            if result.get("wall") == 5 and case["steps"][1]["shape"][6] < 4:
                result["defect"]["level"] = 2
            return result

        with patch.object(redesign, "_floor", side_effect=redirect):
            program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 10)

    def test_corrupt_final_balance_blocks_selection(self):
        compare = redesign.repair.difference

        def damage(*args):
            diff = compare(*args)
            if len(args[4]["windows"]) == 3:
                diff["removed"]["volume_mm3"] -= 1
            return diff

        with patch.object(redesign.repair, "difference", side_effect=damage):
            program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual([t["status"] for t in row["trials"][10:]], ["unverified"] * 3)

    def test_tooling_first(self):
        self.action["discover_access"]["tools"].append(FINE)
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual((row["status"], len(row["trials"])), ("pass", 1))

    def test_split_must_be_boolean(self):
        self.move["split"] = 1
        with patch.object(redesign, "attempt") as worker, self.assertRaises(ValueError):
            self.act()
        worker.assert_not_called()
