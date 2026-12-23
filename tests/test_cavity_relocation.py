import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import redesign, session
from data_gen.strict import loads

from .test_cavities import BOUNDS, EXAMPLE, EXAMPLES, FINE


class RelocationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = {"bounds": BOUNDS, "parameters": {}}
        self.base = deepcopy(EXAMPLE["program"])
        self.action = loads((EXAMPLES / "cavity-relocation.json").read_bytes())
        self.query = self.action["discover_access"]

    def act(self):
        return session.act(self.action, self.base, self.public, self.root)

    def test_translation_beats_widening_across_settings(self):
        self.public["parameters"] = {"xpos": [10, 10.1]}
        self.base[2]["shape"][1] = "=xpos"
        program, row = self.act()
        self.assertEqual(row["selected"], 4)
        trials = row["trials"]
        self.assertEqual(trials[6]["failed"], ["floor_access"])
        self.assertAlmostEqual(trials[1]["score"][0], 172.8)
        self.assertAlmostEqual(trials[4]["score"][0], 115.2)
        self.assertEqual(trials[4]["shift_mm"], [0.8, 0, 0])
        self.assertEqual(len(trials[4]["settings"]), 2)
        for f in trials[4]["settings"]:
            self.assertAlmostEqual(f["added_mm3"], 57.6)
            self.assertAlmostEqual(f["removed_mm3"], 57.6)
            self.assertEqual(f["outside_mm3"], 0)
        expected = deepcopy(self.base)
        expected[2]["shape"][1] = "=(xpos)+0.800000000"
        self.assertEqual(program, expected)

    def test_seat_gauge_preserves_position(self):
        self.action["regions"][1]["shape"][1] = 10.2
        program, row = self.act()
        self.assertEqual(row["selected"], 1)
        self.assertEqual(program[2:], self.base[2:])
        self.assertEqual(row["trials"][4]["failed"], ["region:seat_clearance"])

    def test_mouth_windows_cannot_authorize_missing_strip(self):
        self.action["change_windows"] = [["box", 0, 0, 0, 64, 44, 16]]
        self.action["relocate"]["windows"].pop()
        _, row = self.act()
        self.assertEqual(row["selected"], 1)
        self.assertEqual(row["trials"][4]["failed"], ["relocate.windows"])

    def test_opposite_wall_blocks_moves(self):
        self.query["tools"][1]["holder_radius_mm"] = 8
        self.action["relocate"]["windows"] = [["box", 9, 11, 6, 20, 20, 4]]
        _, row = self.act()
        self.assertEqual(row["selected"], 1)
        for trial in row["trials"][4:]:
            self.assertEqual(trial["failed"], ["floor_access"])

    def test_tooling_wins_before_any_edits(self):
        self.query["tools"].append(FINE)
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual((row["status"], len(row["trials"])), ("pass", 1))

    def test_missing_piece_count_excludes_translation(self):
        compare = redesign.repair.difference

        def damage(*args):
            result = compare(*args)
            if args[4]["mode"] == "either":
                del result["added"]["pieces"]
            return result

        with patch.object(redesign.repair, "difference", side_effect=damage):
            _, row = self.act()
        self.assertEqual(row["selected"], 1)
        self.assertEqual(row["trials"][4]["status"], "unverified")

    def test_reject_invalid_permissions_before_worker(self):
        with patch.object(redesign, "attempt") as worker:
            for change in (
                {"holder_relief": False},
                {"relocate": {"id": "seat", "windows": []}},
                {"relocate": {"id": "slot", "windows": self.action["change_windows"]}},
                {"rounding_windows": self.action["change_windows"]},
            ):
                with self.assertRaises(ValueError):
                    session.act(
                        {**self.action, **change}, self.base, self.public, self.root
                    )
        worker.assert_not_called()
