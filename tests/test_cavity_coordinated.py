import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import redesign, session
from data_gen.strict import loads

from .test_cavities import BOUNDS, EXAMPLE, EXAMPLES, FINE


class CoordinatedTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = {"bounds": BOUNDS, "parameters": {}}
        self.base = deepcopy(EXAMPLE["program"])
        self.action = loads((EXAMPLES / "cavity-coordinated.json").read_bytes())
        self.query = self.action["discover_access"]

    def act(self):
        return session.act(self.action, self.base, self.public, self.root)

    def test_rank_final_solids_not_sum_of_overlapping_edits(self):
        self.base[2]["shape"][1] = "=seat_x"
        self.public["parameters"] = {"seat_x": [10, 10.25]}
        program, row = self.act()
        self.assertEqual(row["selected"], 4)
        trials = row["trials"]
        self.assertEqual(
            [t["index"] for t in trials if t["status"] == "pass"], [4, 5, 7, 8]
        )
        self.assertEqual(trials[3]["failed"], ["change_windows"])
        self.assertEqual(trials[6]["failed"], ["rounding_windows"])
        chosen = trials[4]
        self.assertEqual(chosen["relief_trial"], 1)
        self.assertEqual(trials[1]["status"], "fail")
        self.assertEqual(chosen["round_mm"], 2.05)
        self.assertEqual(len(chosen["settings"]), 2)
        self.assertEqual(program[2:], self.base[2:])
        self.assertEqual(program[1]["shape"][0], "arcprofile")
        for f in chosen["settings"]:
            self.assertAlmostEqual(f["rounding_added_mm3"], 27.05592655)
            self.assertAlmostEqual(f["added_mm3"], 16.65382771)
            self.assertAlmostEqual(f["removed_mm3"], 270.39790116)
            self.assertAlmostEqual(
                chosen["score"][0], f["added_mm3"] + f["removed_mm3"]
            )
            self.assertEqual(f["outside_mm3"], 0)
            self.assertLessEqual(f["largest_remnant_mm3"], 1)
            self.assertGreater(min(m["clearance_mm"] for m in f["holder_margins"]), 0)

    def test_floor_roundoff_but_not_displacement_preserves_selection(self):
        floor = redesign._floor

        def perturb(case, *args):
            result = floor(case, *args)
            if result["status"] == "pass":
                result["floor_mm"] += (
                    2e-15
                    if result["holder_margins"][-1]["clearance_mm"] < 0.1
                    else 1e-6
                )
            return result

        with patch.object(redesign, "_floor", side_effect=perturb):
            _, row = self.act()
        self.assertEqual(row["selected"], 4)
        self.assertEqual(row["trials"][7]["status"], "unverified")

    def test_inconsistent_final_overlap_cannot_promote(self):
        compare = redesign.repair.difference

        def damage(*args):
            diff = compare(*args)
            if args[4]["mode"] == "either":
                diff["removed"]["volume_mm3"] -= 1
            return diff

        with patch.object(redesign.repair, "difference", side_effect=damage):
            program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(row["selected"], 0)
        self.assertEqual(row["trials"][4]["status"], "unverified")

    def test_holder_permission_alone_cannot_round(self):
        del self.action["rounding_windows"]
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(row["selected"], 0)
        self.assertEqual(len(row["trials"]), 4)

    def test_addition_permission_cannot_expand_removal(self):
        self.action["rounding_windows"] = [["box", 0, 0, 10, 64, 44, 6]]
        self.action["change_windows"] = [["box", 3, 4, 10, 1, 36, 6]]
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 4)
        for trial in row["trials"][1:]:
            self.assertEqual(trial["failed"], ["change_windows"])

    def test_no_rounding_when_relief_suffices(self):
        self.query["maximum_remnant_mm3"] = 6
        program, row = self.act()
        self.assertEqual(row["selected"], 1)
        self.assertEqual(len(row["trials"]), 4)
        self.assertEqual(program[1]["shape"][0], "profile")

    def test_tooling_alone_still_wins(self):
        self.query["maximum_remnant_mm3"] = 6
        self.query["tools"].append(FINE)
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual((row["status"], row["selected"]), ("pass", 0))

    def test_requires_both_modes_and_explicit_windows(self):
        with patch.object(redesign, "attempt") as worker:
            for change in (
                {"holder_relief": False},
                {"rounding_windows": []},
                {
                    "discover_access": {
                        k: v
                        for k, v in self.query.items()
                        if k != "maximum_remnant_mm3"
                    }
                },
            ):
                with self.assertRaises(ValueError):
                    session.act(
                        {**self.action, **change}, self.base, self.public, self.root
                    )
        worker.assert_not_called()
