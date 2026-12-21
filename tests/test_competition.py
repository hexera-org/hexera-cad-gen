import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import attachment, competition, invention, session
from data_gen.strict import loads

from .test_session import HOLE, STOCK, TASK


class CompetingStarts(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "run"

    def test_plan_once_compare_every_setting_and_exclude_renamed_duplicate(self):
        calls = []
        # Equal nominal geometry via a different primitive; the third
        # candidate has an additional passage through the entire plate.
        alternative = {
            "id": "outline",
            "op": "add",
            "shape": ["profile", 0, 0, 0, 6, 4, 0, 0, 30, 0, 30, 20, 0, 20],
        }
        relief = {"id": "clearance", "op": "cut", "shape": ["box", 1, 1, -1, 5, 18, 8]}
        programs = iter(
            [
                [STOCK, HOLE],
                [alternative, {**HOLE, "id": "other"}],
                [STOCK, HOLE, relief],
            ]
        )

        def adapter(stage, request):
            calls.append(stage)
            if stage in ("brief", "checks"):
                return TASK["public" if stage == "brief" else "private"]
            self.assertNotIn("secret_witness", json.dumps(request))
            if request["previous"]:
                return {"tool": "submit"}
            self.assertEqual(request["feedback"]["history"], [])
            self.assertEqual(request["feedback"]["restorable_turns"], [])
            return {"tool": "build", "program": next(programs)}

        report = invention.generate(
            "an adjustable interface", self.root, adapter, "control", 8, candidates=3
        )
        self.assertEqual(report, loads((self.root / "competition.json").read_bytes()))
        self.assertEqual(calls, ["brief", "checks"] + ["author"] * 6)
        self.assertEqual(report["turns"], 8)
        self.assertEqual(report["review_shortlist"], [0, 2])
        self.assertEqual(report["passed_candidates"], 3)
        self.assertFalse(report["novelty_established"])
        self.assertEqual(
            [r["relation"] for r in report["pairs"]],
            ["same_solid", "different_geometry", "different_geometry"],
        )
        self.assertTrue(all(len(r["settings"]) == 2 for r in report["pairs"]))
        self.assertTrue(report["pairs"][1]["settings"][0]["euler_changed"])
        self.assertFalse((self.root / "model.step").exists())

    def test_no_reward_leakage_or_fallback(self):
        programs = iter(
            [[STOCK, {**HOLE, "shape": ["z", 10, 10, -1, 8, "$radius"]}], [STOCK, HOLE]]
        )

        def adapter(req):
            if req["previous"]:
                return {"tool": "submit"}
            self.assertNotIn("rejected", str(req))
            self.assertEqual(req["feedback"]["history"], [])
            return {"tool": "build", "program": next(programs)}

        result = session.starts(TASK, self.root, adapter, "test", 5, candidates=2)
        self.assertEqual(result["allocations"], [3, 2])
        self.assertEqual(result["review_shortlist"], [1])
        self.assertEqual(result["candidates"][0]["status"], "rejected")
        self.assertFalse((self.root / "candidate-0/model.step").exists())

    def test_unknown_transport_error_stops_all_candidates(self):
        def timeout(_):
            raise ConnectionError

        result = session.starts(TASK, self.root, timeout, "test", 6, candidates=3)
        self.assertEqual(result["status"], "adapter_error")
        self.assertEqual(result["turns"], 1)
        self.assertFalse((self.root / "candidate-1").exists())

    def test_invalid_allocations_fail_before_planning(self):
        for count, turns in [(0, 8), (5, 14), (2, 5), (True, 6)]:
            with self.assertRaises(ValueError):
                invention.generate(
                    "goal",
                    self.root,
                    lambda *_: self.fail(),
                    "test",
                    turns,
                    candidates=count,
                )
        self.assertFalse(self.root.exists())

    def test_changed_step_cannot_create_a_diversity_claim(self):
        starts = 0

        def propose(req):
            nonlocal starts
            if req["previous"]:
                return {"tool": "submit"}
            starts += 1
            if starts == 2:
                path = self.root / "candidate-0/check-1/part.step"
                path.write_bytes(path.read_bytes() + b"modified")
            return {"tool": "build", "program": [STOCK, HOLE]}

        result = session.starts(TASK, self.root, propose, "test", 4, candidates=2)
        self.assertEqual(result["status"], "unverified")
        self.assertNotIn("review_shortlist", result)

    def test_rigid_or_scaled_collision_goes_to_review(self):
        a = {
            "area_mm2": 100,
            "volume_mm3": 80,
            "inertia_mm5": [4, 0, 0, 0, 8, 0, 0, 0, 9],
            "boundary_euler": 2,
        }
        b = {
            "area_mm2": 400,
            "volume_mm3": 640,
            "inertia_mm5": [256, 0, 0, 0, 128, 0, 0, 0, 288],
            "boundary_euler": 2,
        }
        diff = {
            "status": "pass",
            "before_sha256": attachment.digest(b""),
            "after_sha256": attachment.digest(b""),
            "iou": 0.125,
            "before_mm3": 80,
            "after_mm3": 640,
            "common_mm3": 80,
            "removed": {"volume_mm3": 0},
            "added": {"volume_mm3": 560},
            "symmetric_difference_mm3": 560,
        }
        with (
            patch.object(competition, "_solid", return_value=b""),
            patch.object(competition.edits, "compare", return_value=diff),
        ):
            row = competition.compare((None, None, [a]), (None, None, [b]))
        self.assertEqual(row["relation"], "similarity_review")
