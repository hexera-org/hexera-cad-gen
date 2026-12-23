import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import redesign, session
from data_gen.strict import loads

from .test_cavities import BOUNDS, EXAMPLE, EXAMPLES


class CompoundTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = {"bounds": BOUNDS, "parameters": {}}
        self.base = deepcopy(EXAMPLE["program"])
        self.action = loads((EXAMPLES / "cavity-compound.json").read_bytes())

    def act(self):
        return session.act(self.action, self.base, self.public, self.root)

    def test_round_verified_splits_preserving_parametric_seat(self):
        self.public["parameters"] = {"seat_z": [6, 6.25]}
        self.base[2]["shape"][3] = "=seat_z"
        program, row = self.act()
        trials = row["trials"]
        self.assertEqual(row["selected"], 13)
        self.assertEqual(
            [t["index"] for t in trials if t["status"] == "pass"],
            [13, 14, 16, 17, 19, 20],
        )
        self.assertEqual(trials[15]["failed"], ["rounding_windows"])
        chosen = trials[13]
        self.assertEqual(chosen["relief_trial"], 10)
        self.assertEqual(trials[10]["relief_trial"], 7)
        self.assertEqual(trials[7]["extension_mm"], 0.15)
        self.assertEqual(chosen["round_mm"], 2.05)
        self.assertEqual(program[1]["shape"][0], "arcprofile")
        self.assertEqual(program[2]["shape"][1], 10.65)
        self.assertEqual(program[2]["shape"][2:], self.base[2]["shape"][2:])
        self.assertEqual(program[3:], self.base[3:])
        self.assertAlmostEqual(chosen["score"][0], 147.53725861)
        for f, seat in zip(chosen["settings"], (46.8, 43.875), strict=True):
            self.assertAlmostEqual(f["wall_removed_mm3"], 32.4)
            self.assertAlmostEqual(f["seat_removed_mm3"], seat)
            self.assertAlmostEqual(f["restored_mm3"], 2.75933397)
            self.assertAlmostEqual(f["removed_mm3"], seat + 32.4 - f["restored_mm3"])
            self.assertAlmostEqual(
                f["added_mm3"], seat + f["rounding_added_mm3"] - f["restored_mm3"]
            )
            self.assertEqual(f["outside_mm3"], 0)
            self.assertLessEqual(f["largest_remnant_mm3"], 1)
            self.assertAlmostEqual(
                min(m["clearance_mm"] for m in f["holder_margins"]), 0.05
            )

    def test_rounding_permission_cannot_expand_seat_or_wall(self):
        self.action["rounding_windows"] = [["box", 0, 0, 0, 64, 44, 16]]
        self.action["relocate"]["windows"][1][4] = 0.6
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 7)
        self.assertEqual(row["trials"][1]["failed"], ["change_windows"])
        self.assertEqual(row["trials"][4]["failed"], ["relocate.windows"])

    def test_missing_corner_cannot_promote_failed_split(self):
        self.action["rounding_windows"].pop()
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(row["selected"], 0)
        self.assertEqual(row["trials"][13]["failed"], ["rounding_windows"])

    def test_seat_and_rounding_can_win_without_widening(self):
        self.action["relocate"]["windows"] = [["box", 9, 11, 6, 20, 20, 4]]
        program, row = self.act()
        chosen = row["trials"][row["selected"]]
        self.assertEqual(chosen["relief_trial"], 4)
        self.assertAlmostEqual(chosen["score"][0], 142.25592655)
        self.assertEqual(program[2]["shape"][1], 10.8)
        self.assertEqual(chosen["settings"][0]["wall_removed_mm3"], 0)
        self.assertAlmostEqual(chosen["settings"][0]["restored_mm3"], 0)

    def test_no_rounding_when_split_suffices(self):
        self.action["discover_access"]["maximum_remnant_mm3"] = 6
        program, row = self.act()
        self.assertEqual((row["selected"], len(row["trials"])), (10, 13))
        self.assertEqual(program[1]["shape"][0], "profile")
        self.assertTrue(row["trials"][10]["settings"][0]["holder_margins"])

    def test_damaged_split_cannot_seed_rounding(self):
        compare = redesign.repair.difference

        def damage(*args):
            diff = compare(*args)
            if len(args[4]["windows"]) == 3:
                diff["added"]["volume_mm3"] -= 1
            return diff

        with patch.object(redesign.repair, "difference", side_effect=damage):
            program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 13)
        self.assertEqual([t["status"] for t in row["trials"][10:]], ["unverified"] * 3)

    def test_equal_cancellation_cannot_consume_seat(self):
        compare = redesign.repair.difference

        def damage(*args):
            diff = compare(*args)
            if len(args[4]["windows"]) == 8:
                for side in ("added", "removed"):
                    diff[side]["volume_mm3"] -= 40
            return diff

        with patch.object(redesign.repair, "difference", side_effect=damage):
            program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(row["trials"][13]["status"], "unverified")

    def test_requires_adaptive_and_shared_window_budget(self):
        with patch.object(redesign, "attempt") as worker:
            self.action["relocate"]["adaptive"] = False
            with self.assertRaises(ValueError):
                self.act()
            self.action["relocate"]["adaptive"] = True
            self.action["rounding_windows"] *= 3
            with self.assertRaises(ValueError):
                self.act()
        worker.assert_not_called()
