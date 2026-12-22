import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import edits, redesign, session
from data_gen.run import attempt
from data_gen.strict import loads

from .test_integrity import BOUNDS, PLATE, features
from .test_reach import LONG, RECT, SPLIT

PUBLIC = {"bounds": BOUNDS, "parameters": {}}
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ISLAND = [
    "profile",
    0,
    0,
    1,
    6,
    4,
    2,
    2,
    28,
    2,
    28,
    18,
    2,
    18,
    4,
    5,
    8,
    5,
    12,
    9,
    12,
    9,
    8,
]


def action(minimum=1):
    return {
        "tool": "redesign",
        "id": "feature_1",
        "discover_access": {
            "tools": [LONG],
            "minimum_floor_fraction": minimum,
            "single_entry": True,
        },
        "regions": [
            {"id": "base", "expect": "material", "shape": ["box", 0, 0, 0, 30, 20, 1]},
            {"id": "clear", "expect": "void", "shape": ["box", 5, 5, 2, 2, 2, 4]},
        ],
        "change_windows": [["box", 1, 1, 1, 28, 18, 5]],
    }


class RedesignTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_example_rechecks_coverage_then_vetoes_exterior_removal(self):
        self.root /= "draft"
        base = loads((EXAMPLES / "floor-coverage.json").read_bytes())["program"]
        request = loads((EXAMPLES / "redesign.json").read_bytes())
        actions = iter(
            [{"tool": "build", "program": base}, request, {"tool": "submit"}]
        )
        _, program = session.draft(
            {**PUBLIC, "brief": "Protect the lands and connecting channel."},
            self.root,
            lambda _: next(actions),
            "offline",
            3,
        )
        row = loads((self.root / "turn-2/observation.json").read_bytes())
        self.assertEqual(row["selected"], 2)
        original, wider, rounded, large = row["trials"]
        self.assertEqual(original["settings"][0]["entries"], 2)
        self.assertGreater(original["settings"][0]["missed_distance_mm"], 2)
        self.assertEqual(wider["settings"][0]["entries"], 1)
        self.assertEqual(wider["failed"], ["floor_access"])
        floor = rounded["settings"][0]
        self.assertEqual(floor["fraction"], 1)
        self.assertEqual(floor["outside_mm3"], 0)
        self.assertAlmostEqual(floor["removed_mm3"], 66)
        self.assertGreater(floor["added_mm3"], 35)
        self.assertAlmostEqual(large["settings"][0]["outside_mm3"], 2)
        self.assertEqual(large["failed"], ["change_windows"])
        self.assertEqual(program[-1]["shape"][0], "arcprofile")
        history = loads((self.root / "revisions.json").read_bytes())
        self.assertEqual(history["active_turn"], 2)
        self.assertEqual(history["events"][-1]["program"], program)

    def test_rounding_preserves_driving_formula_and_minimizes_added_material(self):
        shape = [*RECT[:4], "=span-1", *RECT[5:]]
        public = {**PUBLIC, "parameters": {"span": [25, 24, 23]}}
        program, row = session.act(action(), features(PLATE, shape), public, self.root)
        self.assertEqual(row["selected"], 1)
        self.assertIn("=span-1", program[-1]["shape"])
        scores = []
        for t in row["trials"][1:]:
            self.assertEqual(len(t["settings"]), 3)
            expected = 5 * (4 - math.pi) * t["round_mm"] ** 2
            self.assertAlmostEqual(t["score"][0], expected)
            self.assertAlmostEqual(t["score"][1], 3 * expected)
            scores.append(t["score"])
        self.assertEqual(scores, sorted(scores))

    def test_island_translation_beats_rounding_when_clearance_is_enough(self):
        query = action(0.99)
        query["change_windows"] = [["box", 4, 7, 1, 8, 6, 5]]
        program, row = session.act(query, features(PLATE, ISLAND), PUBLIC, self.root)
        self.assertEqual(row["selected"], 1)
        trial = row["trials"][1]
        self.assertAlmostEqual(trial["shift_mm"], 1.2)
        self.assertEqual(trial["settings"][0]["islands"], 1)
        self.assertAlmostEqual(trial["score"][0], 48)
        self.assertAlmostEqual(program[-1]["shape"][-8], 6.2)

    def test_later_setting_can_protect_a_corner(self):
        request = action()
        request["regions"].append(
            {
                "id": "corner",
                "expect": "void",
                "shape": ["box", "=3.1+2*(width-23)", 3.1, 2, 0.2, 0.2, 3],
            }
        )
        shape = [*RECT[:4], "$width", *RECT[5:]]
        public = {**PUBLIC, "parameters": {"width": [24, 23]}}
        base = features(PLATE, shape)
        program, row = session.act(request, base, public, self.root)
        self.assertEqual(program, base)
        self.assertEqual(row["selected"], 0)
        for t in row["trials"][1:]:
            self.assertEqual(t["failed"], ["region:corner"])
            self.assertEqual(t["setting"], 1)

    def test_no_op_and_exact_width_do_not_start_challengers(self):
        exact = SPLIT.copy()
        exact[11] = exact[13] = 4
        exact[23] = exact[25] = 8
        for shape, status in ((RECT, "pass"), (exact, "unverified")):
            folder = self.root / status
            folder.mkdir()
            base = features(PLATE, shape)
            with patch.object(redesign, "proposals") as propose:
                program, row = session.act(action(0.9), base, PUBLIC, folder)
            propose.assert_not_called()
            self.assertEqual(program, base)
            self.assertEqual(row["status"], status)

    def test_missing_coverage_changed_step_or_wrong_boundary_cannot_promote(self):
        def damage(case, folder, *args, **kwargs):
            row = attempt(case, folder, *args, **kwargs)
            if folder.name == "branch-1":
                del row["discovery"]["features"][0]["trials"][0]["zmax"]["coverage"]
            if folder.name == "branch-2":
                with (folder / case["id"] / "part.step").open("ab") as stream:
                    stream.write(b"corrupt")
            if folder.name == "branch-3":
                row["floor_trims_mm"][0][1][0] += 1
            return row

        with (
            patch.object(redesign, "attempt", side_effect=damage),
            patch.object(edits, "compare") as compare,
        ):
            _, row = session.act(action(), features(PLATE, RECT), PUBLIC, self.root)
        compare.assert_not_called()
        self.assertEqual(row["selected"], 0)
        self.assertEqual([t["status"] for t in row["trials"][1:]], ["unverified"] * 3)

    def test_invalid_contract_rejected_before_cad(self):
        base = features(PLATE, RECT)
        with patch.object(redesign, "attempt") as worker:
            for change in (
                {"id": "feature_0"},
                {"change_windows": []},
                {"regions": action()["regions"][:1]},
                {"discover_access": {"tools": [LONG]}},
                {
                    "discover_access": {
                        "tools": [LONG, LONG],
                        "minimum_floor_fraction": 0.99,
                    }
                },
                {"removal_windows": action()["change_windows"]},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    session.act({**action(), **change}, base, PUBLIC, self.root)
        worker.assert_not_called()

    def test_no_private_feedback_or_automatic_acceptance(self):
        base = features(PLATE, RECT)
        task = {
            "schema": "data-gen/task/1",
            "public": {
                **PUBLIC,
                "brief": "Preserve the central clearance in a pocket.",
            },
            "private": {
                "regions": [
                    {
                        "id": "private_corner",
                        "shape": ["box", 3.1, 3.1, 1, 0.1, 0.1, 4],
                        "expect": "void",
                    }
                ]
            },
        }
        actions = iter(
            [{"tool": "build", "program": base}, action(), {"tool": "submit"}]
        )
        root = self.root / "session"
        result = session.run(task, root, lambda _: next(actions), "scripted", 3)
        self.assertEqual(
            loads((root / "turn-2/observation.json").read_bytes())["selected"], 1
        )
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((root / "model.step").exists())
        for request in root.glob("turn-*/request.json"):
            self.assertNotIn("private_corner", request.read_text())
