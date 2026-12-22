import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import explore, session
from data_gen.run import attempt
from data_gen.strict import loads

from .test_discovery import LONG
from .test_integrity import BOUNDS, PLATE, features
from .test_reach import RECT, SLOT, SPLIT

PUBLIC = {
    "brief": "Keep a central clearance above the floor.",
    "bounds": BOUNDS,
    "parameters": {},
}
REGIONS = [{"id": "keep", "expect": "material", "shape": ["box", 0, 0, 0, 30, 20, 1]}]
SUBMIT = {"tool": "submit"}
PROMOTE = {"tool": "promote", "turn": 1, "index": 1}


def compare(minimum=0.99):
    return {
        "tool": "explore",
        "programs": [features(PLATE, s) for s in (RECT, SLOT, SPLIT)],
        "regions": REGIONS,
        "discover_access": {"tools": [LONG], "minimum_floor_fraction": minimum},
    }


class CoverageExploration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "session"

    def read(self, i):
        return loads((self.root / f"turn-{i}/observation.json").read_bytes())

    def test_reach_gates_promotion_but_not_private_evaluation(self):
        request = compare()
        actions = iter([request, {**PROMOTE, "index": 2}, PROMOTE, SUBMIT])
        task = {
            "schema": "data-gen/task/1",
            "public": PUBLIC,
            "private": {
                "regions": [
                    {
                        "id": "secret_corner",
                        "expect": "void",
                        "shape": ["box", 3, 3, 1, 2, 2, 5],
                    }
                ]
            },
        }
        result = session.run(task, self.root, lambda _: next(actions), "scripted", 4)
        observation = self.read(1)
        self.assertEqual(observation["frontier"], [1])
        self.assertEqual(
            [r["status"] for r in observation["candidates"]], ["fail", "pass", "fail"]
        )
        self.assertEqual(
            observation["candidates"][2]["floor_defect"]["center_components"], 2
        )
        self.assertIn("missed_point_mm", observation["candidates"][0]["floor_defect"])
        self.assertTrue(self.read(2)["invalid_action"])
        self.assertEqual(self.read(3)["minimum_floor_fraction"], 1)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((self.root / "model.step").exists())
        self.assertNotIn(
            "discover_access", loads((self.root / "check-0/case.json").read_bytes())
        )
        for path in self.root.glob("turn-*/request.json"):
            self.assertNotIn("secret_corner", path.read_text())

    def test_cache_separates_thresholds_and_remeasures_promotion(self):
        actions = iter([compare(0.8), compare(0.8), compare(0.99), PROMOTE, SUBMIT])
        with patch.object(explore, "attempt", wraps=attempt) as worker:
            _, program = session.draft(
                PUBLIC, self.root, lambda _: next(actions), "scripted", 5
            )
        self.assertEqual(worker.call_count, 7)
        self.assertEqual(program, features(PLATE, SLOT))
        self.assertEqual(self.read(2)["reused"], 3)
        self.assertEqual(self.read(3)["reused"], 0)
        first = self.read(1)["candidates"]
        self.assertEqual(first[2]["objectives"]["peak_floor_entries"], 2)
        self.assertGreater(first[2]["objectives"]["peak_floor_residual_mm2"], 18)
        self.assertEqual(first[1]["objectives"]["peak_floor_residual_mm2"], 0)

    def test_incomplete_measurement_never_promotes(self):
        def damage(case, folder, *args, **kwargs):
            row = attempt(case, folder, *args, **kwargs)
            if folder.name == "turn-2":
                del row["discovery"]["features"][0]["trials"][0]["zmax"]["coverage"]
            return row

        actions = iter([compare(), PROMOTE, SUBMIT])
        with patch.object(explore, "attempt", side_effect=damage):
            record, program = session.draft(
                PUBLIC, self.root, lambda _: next(actions), "offline", 3
            )
        self.assertIsNone(program)
        self.assertEqual(record["status"], "exhausted")
        self.assertEqual(self.read(2)["status"], "unverified")
        self.assertEqual(
            loads((self.root / "revisions.json").read_bytes())["events"], []
        )

    def test_exploration_needs_threshold_before_dispatch(self):
        action = compare()
        del action["discover_access"]["minimum_floor_fraction"]
        with patch.object(explore, "attempt") as worker:
            session.draft(PUBLIC, self.root, lambda _: action, "offline", 2)
        worker.assert_not_called()
        self.assertTrue(self.read(1)["invalid_action"])
