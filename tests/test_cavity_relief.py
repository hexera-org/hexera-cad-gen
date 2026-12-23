import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import redesign, session
from data_gen.strict import loads

from .test_cavities import BOUNDS, EXAMPLE, EXAMPLES, FINE


class CavityReliefTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.public = {"bounds": BOUNDS, "parameters": {}}
        self.base = deepcopy(EXAMPLE["program"])
        self.action = loads((EXAMPLES / "cavity-relief.json").read_bytes())
        self.query = self.action["discover_access"]

    def act(self):
        return session.act(self.action, self.base, self.public, self.root)

    def test_one_wall_across_samples_and_window_veto(self):
        self.base[2]["shape"][1] = "=seat_x"
        self.public["parameters"] = {"seat_x": [10.25, 10, 10.5]}
        program, row = self.act()
        self.assertEqual(row["selected"], 1)
        original, chosen, larger, outside = row["trials"]
        self.assertEqual(original["settings"][0]["defect"]["tool_index"], 1)
        self.assertEqual(chosen["wall"], 5)
        self.assertEqual(chosen["extension_mm"], 1.3)
        self.assertLess(chosen["score"], larger["score"])
        self.assertEqual(outside["failed"], ["change_windows"])
        self.assertGreater(outside["settings"][0]["outside_mm3"], 0)
        self.assertEqual(len(chosen["settings"]), 3)
        for f in chosen["settings"]:
            self.assertAlmostEqual(f["removed_mm3"], 280.8)
            self.assertEqual(f["added_mm3"], 0)
            self.assertEqual(f["outside_mm3"], 0)
            self.assertTrue(all(m["clearance_mm"] > 0 for m in f["holder_margins"]))
        expected = deepcopy(self.base)
        expected[1]["shape"][6] = expected[1]["shape"][-2] = 2.7
        self.assertEqual(program, expected)

    def test_alternative_holder_beats_edit(self):
        self.query["tools"].append(FINE)
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual((row["selected"], row["status"]), (0, "pass"))
        self.assertEqual(len(row["trials"]), 1)

    def test_tied_wall_deficits_do_not_authorize_an_edit(self):
        self.base[2]["shape"][2] = 10
        self.action["regions"][1]["shape"][5] = 13
        program, row = self.act()
        self.assertTrue(row["no_proposal"])
        self.assertIsNone(row["trials"][0]["settings"][0]["wall"])
        self.assertEqual(program, self.base)

    def test_protected_land_vetoes_every_offset(self):
        self.action["regions"][0]["shape"][4] = 3
        program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(len(row["trials"]), 4)
        for t in row["trials"][1:]:
            self.assertEqual(t["failed"], ["region:land"])

    def test_missing_piece_evidence_cannot_promote(self):
        compare = redesign.repair.difference

        def damage(*args):
            diff = compare(*args)
            del diff["removed"]["pieces"]
            return diff

        with patch.object(redesign.repair, "difference", side_effect=damage):
            program, row = self.act()
        self.assertEqual(program, self.base)
        self.assertEqual(
            [t["status"] for t in row["trials"][1:]],
            ["unverified", "unverified", "fail"],
        )

    def test_explicit_mode_map_and_windows_required(self):
        with patch.object(redesign, "attempt") as worker:
            for change in (
                {"holder_relief": 1},
                {"holder_relief": False},
                {"change_windows": []},
                {"discover_access": {**self.query, "residual_map": False}},
            ):
                with self.assertRaises(ValueError):
                    session.act(
                        {**self.action, **change}, self.base, self.public, self.root
                    )
        worker.assert_not_called()
