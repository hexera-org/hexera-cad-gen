import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import assembly, insertion
from data_gen.strict import loads

from .test_assembly import build, pin
from .test_session import HOLE, STOCK, TASK


def gap(distance):
    return {
        "distance_mm": distance,
        "nearest_mm": [[0, 0, 0], [distance, 0, 0]],
        "overlap_mm3": 0,
    }


class InsertionTests(unittest.TestCase):
    def test_invalid_requests_never_open_sessions(self):
        parts = [("plate", Path("plate")), ("pin", Path("pin"))]
        with patch.object(assembly.corpus, "_verify") as verify:
            for name, shift in [
                ("missing", [1, 0, 0]),
                ("pin", [0, 0, 0]),
                ("pin", [1, 0]),
                ("pin", [True, 0, 0]),
                ("pin", [float("nan"), 0, 0]),
                ("pin", [0, 0, 10001]),
            ]:
                with self.assertRaises(ValueError):
                    assembly.run(Path("output"), parts, 0, insertion=(name, shift))
            verify.assert_not_called()

    def test_narrow_gap_off_midpoint(self):
        # A fixed 16-step scan would miss a dip at 13/32 of the travel.
        def distance(t):
            return abs(32 * t - 13) + 0.05

        self.assertTrue(all(distance(i / 16) > 0.1 for i in range(17)))
        result = insertion.trace([32, 0, 0], 0.1, lambda t: gap(distance(t)))
        self.assertEqual(result["status"], "insufficient_clearance")
        self.assertEqual(result["fraction"], 13 / 32)
        self.assertEqual(result["offset_mm"], [19, 0, 0])

    def test_coverage_bound_and_budget(self):
        start = [3, 4, 0]
        result = insertion.trace(start, 0.3, lambda t: gap(1))
        self.assertEqual(result["status"], "clear")
        self.assertAlmostEqual(result["lower_bound_mm"], 1 - 5 / 8 - insertion.GUARD_MM)
        for distance in (0.3, 0.3001):
            result = insertion.trace(start, 0.3, lambda t, d=distance: gap(d))
            self.assertEqual(result["status"], "unverified")
            self.assertIn("unresolved_interval", result)
        self.assertEqual(
            insertion.trace(start, 0, lambda t: gap(0))["status"],
            "contact_or_unresolved",
        )

    def test_incomplete_or_inconsistent_evidence_rejected(self):
        series = [{"fraction": t, "measurement": gap(1)} for t in [0.0, 1.0, 0.5]]
        for bad in (
            [],
            series[:2],
            series[::-1],
            series + [None],
            series + [series[0]],
            [series[0], {"fraction": 1.0, "measurement": gap(10)}],
        ):
            with self.assertRaises(ValueError):
                insertion.verify(bad, [2, 0, 0], 0.3)
        self.assertEqual(insertion.verify(series, [2, 0, 0], 0.3)["status"], "clear")
        with self.assertRaisesRegex(ValueError, "uncovered"):
            insertion._check_coverage(series[:2], [2, 0, 0], 0.3)

    def test_guide_repair_compares_same_interior_pose(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shaft = pin(root / "shaft", "=radius-0.4")
            task = {
                "schema": TASK["schema"],
                "public": {
                    "brief": "Insertion guide with an opening for a flanged pin.",
                    "parameters": {},
                    "bounds": [0, 0, -14, 30, 20, -10],
                },
                "private": {
                    "regions": [
                        {
                            "id": "passage",
                            "expect": "void",
                            "shape": ["z", 15, 10, -14, 4, 4],
                        },
                        {
                            "id": "rim",
                            "expect": "material",
                            "shape": ["ring_z", 15, 10, -14, 4, 6, 8],
                        },
                    ]
                },
            }

            def guide(name, radius):
                return build(
                    root / name,
                    task,
                    [
                        {**STOCK, "shape": ["box", 0, 0, -14, 30, 20, 4]},
                        {**HOLE, "shape": ["z", 15, 10, -15, 6, radius]},
                    ],
                )

            original, fixed = guide("narrow", 4.5), guide("fixed", 5.5)
            out = root / "audit"
            result = assembly.run(
                out,
                [("pin", shaft), ("guide", original)],
                0.3,
                insertion=("pin", [0, 0, -38]),
                sections=[[15, 10, -12, 16]],
                replace=("guide", fixed),
                scope={
                    "windows": [["ring_z", 15, 10, -15, 6, 4.4, 5.6]],
                    "mode": "remove",
                },
            )
            self.assertEqual(result["status"], "clear")
            audit = loads((out / "audit.json").read_bytes())
            for before, after in zip(audit["original"], audit["revised"], strict=True):
                self.assertEqual(before["static_status"], "clear")
                self.assertEqual(before["status"], "interference")
                self.assertEqual(before["path"]["fraction"], 0.75)
                self.assertEqual(
                    before["sections"]["offsets_mm"], after["sections"]["offsets_mm"]
                )
                self.assertGreater(before["sections"]["shared_pixels"], 0)
                self.assertEqual(after["sections"]["shared_pixels"], 0)
                self.assertGreaterEqual(after["path"]["lower_bound_mm"], 0.3)

    def test_pin_can_only_enter_from_flange_side(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plate = build(root / "plate", TASK, [STOCK, HOLE])
            shaft = pin(root / "shaft", "=radius-0.4")
            parts = [("pin", shaft), ("plate", plate)]
            clear = assembly.run(
                root / "clear", parts, 0.3, insertion=("pin", [0, 0, -10])
            )
            self.assertEqual(clear["status"], "clear")
            self.assertEqual(clear["paths_checked"], 2)
            options = {"insertion": ("pin", [0, 0, 12]), "sections": [[15, 10, 3, 16]]}
            out = root / "blocked"
            blocked = assembly.run(out, parts, 0.3, **options)
            self.assertEqual(blocked["status"], "rejected")
            self.assertEqual(blocked["nonclear_pairs"], 2)
            audit = loads((out / "audit.json").read_bytes())
            for row in audit["original"]:
                self.assertEqual(row["static_status"], "clear")
                self.assertEqual(row["status"], "interference")
                self.assertEqual(row["path"]["fraction"], 0.5)
                self.assertGreater(row["path"]["measurement"]["overlap_mm3"], 0)
                self.assertGreater(row["sections"]["shared_pixels"], 0)
            replay = assembly.run(out, parts[::-1], 0.3, replay=True, **options)
            self.assertEqual(replay, {**blocked, "replayed": True})
            path = out / row["path"]["evidence"]
            path.write_text(json.dumps(loads(path.read_bytes())[:-1]))
            with self.assertRaisesRegex(ValueError, "changed assembly artifact"):
                assembly.run(out, parts, 0.3, replay=True, **options)
