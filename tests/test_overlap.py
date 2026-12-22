import subprocess
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import attachment, competition, edits, overlap, session
from ops.explore_bench import workload


def measurement(data, volume):
    return {
        "step_sha256": attachment.digest(data),
        "raw_mm3": volume,
        "axis_volumes_mm3": [[volume] * 3 for _ in range(3)],
    }


def partition(x=80, y=100):
    return {
        "status": "unverified",
        "before": measurement(b"first", x),
        "after": measurement(b"second", y),
        "imbalance": {
            "before_mm3": x,
            "after_mm3": y,
            "common_mm3": x,
            "added": {"volume_mm3": y - x + 0.01},
            "removed": {"volume_mm3": 0},
        },
    }


def separate(row):
    return overlap.separation(
        row,
        b"first",
        b"second",
        {"volume_mm3": row["before"]["raw_mm3"]},
        {"volume_mm3": row["after"]["raw_mm3"]},
    )


class OverlapTests(unittest.TestCase):
    def test_guarded_bounds_never_claim_exact_overlap(self):
        result = separate(partition())
        self.assertGreater(result["iou_upper_bound"], 0.8)
        self.assertLess(result["symmetric_difference_lower_bound_mm3"], 20)
        self.assertNotIn("iou", result)
        self.assertNotIn("symmetric_difference_mm3", result)
        for a, b in ((99, 100), (98.99999, 100), (100, 100), (1e-7, 2e-7)):
            with self.subTest(a=a, b=b), self.assertRaises(ValueError):
                separate(partition(a, b))

    def test_unbound_nonconverged_or_spurious_results_fail_closed(self):
        for defect in (
            "digest",
            "shape",
            "nonfinite",
            "coarse",
            "convergence",
            "balanced",
            "raw",
        ):
            row = partition()
            data = row["before"]
            if defect == "digest":
                data["step_sha256"] = "changed"
            if defect == "shape":
                data["axis_volumes_mm3"].pop()
            if defect == "nonfinite":
                data["axis_volumes_mm3"][0][0] = float("nan")
            if defect == "coarse":
                data["axis_volumes_mm3"][0][1] += 0.01
            if defect == "convergence":
                data["axis_volumes_mm3"][1][0] += 1e-7
            if defect == "balanced":
                row["imbalance"]["added"]["volume_mm3"] = 20
            if defect == "raw":
                row["imbalance"]["before_mm3"] += 1
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                separate(row)

    def test_bounds_cannot_bypass_moment_review_or_edit_policy(self):
        facts = {
            "volume_mm3": 80,
            "area_mm2": 100,
            "inertia_mm5": [4, 0, 0, 0, 8, 0, 0, 0, 9],
            "boundary_euler": 2,
        }
        other = {
            **facts,
            "area_mm2": 400,
            "volume_mm3": 640,
            "inertia_mm5": [128, 0, 0, 0, 256, 0, 0, 0, 288],
        }
        with (
            patch.object(competition, "_solid", side_effect=[b"first", b"second"]),
            patch.object(edits, "compare", return_value=partition(80, 640)),
        ):
            result = competition.compare((None, None, [facts]), (None, None, [other]))
        self.assertEqual(result["relation"], "similarity_review")
        with self.assertRaises(ValueError):
            edits.compare(b"", b"", {"mode": "add"}, competition=True)

    def test_real_rational_and_guided_solids_reimported_in_both_orders(self):
        public, action = workload()
        values = {k: v[0] for k, v in public["parameters"].items()}
        with TemporaryDirectory() as tmp:
            parts = []
            for i, program in enumerate(action["programs"][:2]):
                folder = Path(tmp) / str(i)
                folder.mkdir()
                row = session.measure(
                    program, public["bounds"], values, action["regions"], folder
                )
                self.assertEqual(row["status"], "pass")
                parts.append(
                    ((folder / "preview/part.step").read_bytes(), row["facts"])
                )
            (a, x), (b, y) = parts
            with self.assertRaises(subprocess.CalledProcessError):
                edits.compare(a, b, {})
            forward = competition._comparison(a, b, x, y)
            reverse = competition._comparison(b, a, y, x)
            self.assertAlmostEqual(
                forward["iou_upper_bound"], reverse["iou_upper_bound"]
            )
            self.assertLess(forward["iou_upper_bound"], 0.84)
            changed = deepcopy(x)
            changed["volume_mm3"] += 1
            with self.assertRaises(ValueError):
                overlap.separation(forward["measurements"], a, b, changed, y)
