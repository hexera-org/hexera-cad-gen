import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import redesign, session
from data_gen.strict import loads

from .test_cavities import BOUNDS, EXAMPLE, EXAMPLES


class CavityRoundingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = {"bounds": BOUNDS, "parameters": {}}
        self.base = deepcopy(EXAMPLE["program"])
        self.action = loads((EXAMPLES / "cavity-rounding.json").read_bytes())
        self.query = self.action["discover_access"]

    def test_round_only_opening_and_recheck_every_setting(self):
        self.public["parameters"] = {"seat_z": [6, 6.25, 5.75]}
        self.base[2]["shape"][3] = "=seat_z"
        program, row = session.act(self.action, self.base, self.public, self.root)
        self.assertEqual(row["selected"], 1)
        original, chosen, larger, outside = row["trials"]
        self.assertEqual(original["status"], "fail")
        self.assertEqual(chosen["corners"], [0, 1, 2, 4, 5])
        self.assertEqual(chosen["round_mm"], 1.05)
        self.assertEqual(larger["status"], "pass")
        self.assertLess(chosen["score"], larger["score"])
        self.assertEqual(outside["failed"], ["change_windows"])
        self.assertGreater(outside["settings"][0]["outside_mm3"], 0)
        self.assertEqual(len(chosen["settings"]), 3)
        for floor in chosen["settings"]:
            self.assertAlmostEqual(floor["added_mm3"], 30 * (1 - math.pi / 4) * 1.05**2)
            self.assertEqual(floor["removed_mm3"], 0)
            self.assertEqual(floor["outside_mm3"], 0)
            self.assertLessEqual(floor["largest_remnant_mm3"], 1)
        self.assertEqual(program[1]["shape"][0], "arcprofile")
        self.assertEqual(program[2:], self.base[2:])
        self.assertEqual(program[2]["shape"][3], "=seat_z")

    def test_box_keeps_driving_width(self):
        self.public["parameters"] = {"width": [57, 56]}
        self.base[1]["shape"] = ["box", 4, 4, 10, "=width-1", 36, 7]
        self.action["change_windows"] = [["box", 3, 3, 10, 58, 38, 6]]
        program, row = session.act(self.action, self.base, self.public, self.root)
        self.assertEqual(row["selected"], 1)
        self.assertEqual(len(row["trials"][1]["settings"]), 2)
        self.assertIn("=width-1", program[1]["shape"])
        self.assertIn("=(width-1)-1.05", program[1]["shape"])

    def test_tooling_first_and_wrong_target(self):
        self.query["maximum_remnant_mm3"] = 2
        with patch.object(redesign, "_round_mouth") as generate:
            program, row = session.act(self.action, self.base, self.public, self.root)
            generate.assert_not_called()
        self.assertEqual((row["status"], row["selected"]), ("pass", 0))
        self.assertEqual(program, self.base)
        self.action["id"] = "seat"
        folder = self.root / "wrong"
        folder.mkdir()
        _, row = session.act(self.action, self.base, self.public, folder)
        self.assertEqual((row["status"], row["selected"]), ("unverified", 0))

    def test_protected_void_vetoes_rounding(self):
        self.action["regions"].append(
            {
                "id": "corner",
                "expect": "void",
                "shape": ["box", 4.05, 4.05, 11, 0.1, 0.1, 4],
            }
        )
        program, row = session.act(self.action, self.base, self.public, self.root)
        self.assertEqual(program, self.base)
        self.assertEqual(row["selected"], 0)
        self.assertEqual(len(row["trials"]), 4)
        for trial in row["trials"][1:]:
            self.assertEqual(trial["failed"], ["region:corner"])

    def test_lower_defect_never_authorizes_mouth_edit(self):
        self.query["maximum_remnant_mm3"] = 0.5
        program, row = session.act(self.action, self.base, self.public, self.root)
        self.assertTrue(row["no_proposal"])
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 1)

    def test_cannot_change_child_or_island_inside_window(self):
        ring = [[0, 0, 0], [5, 0, 0], [5, 5, 0], [0, 5, 0]]
        before = {
            "nodes": [
                {"parent": -1, "depth_mm": 3, "contours": [ring, deepcopy(ring)]},
                {"parent": 0, "depth_mm": 5, "contours": [deepcopy(ring)]},
            ]
        }
        for level, loop in ((0, 1), (1, 0)):
            after = deepcopy(before)
            after["nodes"][level]["contours"][loop][1][0] += 0.1
            with self.assertRaisesRegex(ValueError, "protected cavity"):
                redesign._tree_unchanged(before, after)

    def test_wrong_piece_count_blocks_selection(self):
        compare = redesign.repair.difference

        def damage(*args):
            diff = compare(*args)
            diff["added"]["pieces"] = 4
            return diff

        with patch.object(redesign.repair, "difference", side_effect=damage):
            program, row = session.act(self.action, self.base, self.public, self.root)
        self.assertEqual(row["selected"], 0)
        self.assertEqual(program, self.base)
        self.assertEqual(
            [t["status"] for t in row["trials"][1:]],
            ["unverified", "unverified", "fail"],
        )

    def test_requires_mapped_limit(self):
        del self.query["maximum_remnant_mm3"]
        with patch.object(redesign, "attempt") as worker, self.assertRaises(ValueError):
            session.act(self.action, self.base, self.public, self.root)
        worker.assert_not_called()
