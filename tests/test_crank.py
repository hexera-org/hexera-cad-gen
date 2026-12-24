import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import crank, insertion
from data_gen.strict import loads
from ops import crank_pilot, crank_repair
from ops.mechanical_vision import make

RULE = {
    "stroke_mm": [20, 21],
    "guide_x_mm": [27, 50],
    "guide_y_mm": 10,
    "max_rod_deg": 31,
    "minimum_mm": 0.4,
    "pin_radius_mm": 1.9,
    "radial_gap_mm": [0.05, 0.15],
    "return_ratio": [1.08, 1.11],
}


def links(root):
    def plate(name, z, length):
        return make(
            [
                ("add", ["box", -4, -4, z, length + 8, 8, 4]),
                *[
                    ("cut", ["z", x, 0, z - 1, 6, 2])
                    for x in ([0, length] if length else [0])
                ],
            ],
            root / name,
        )

    return [plate("crank", 0, 10), plate("rod", 5, 40), plate("slider", 0, 0)]


class CrankTests(unittest.TestCase):
    def test_relief_scope_and_image_gate(self):
        for invalid in (
            [True, 7, 12, 1],
            [1, 5, 10, 1],
            [1, 7, 26, 1],
            [1, 7, 15, 2.6],
            [-1, 7.01, 15, 2],
            [1, 9, 34, 1],
        ):
            with self.assertRaises(ValueError):
                crank_repair.relief({"relief": invalid}, 40)
        self.assertEqual(
            crank_repair.relief({"relief": [-1, 6, 23, 1.5]}, 40), (-1, 6, 23, 1.5)
        )
        with (
            TemporaryDirectory() as tmp,
            patch.object(crank_repair.mount_concepts, "_collect") as send,
        ):
            root = Path(tmp)
            for flag, cents in ((1, 77), (False, 77), (True, 77.0), (True, 78)):
                with self.assertRaises(ValueError):
                    crank_repair.run(root, consent=flag, cents=cents)
            with (
                patch.object(crank_repair.mount_concepts, "_restore", return_value=[]),
                patch.object(crank_repair.critic, "_artifact", return_value=b"[]"),
                self.assertRaisesRegex(ValueError, "unreviewed"),
            ):
                crank_repair.run(root, consent=True, cents=77)
            send.assert_not_called()

    def test_pilot_has_no_implicit_dispatch_or_unbounded_drawings(self):
        valid = dict(zip(crank_pilot.FIELDS, [10, 40, 2, 8.1], strict=True))
        for changed in (
            {"crank_mm": True},
            {"rod_mm": 40.005},
            {"bore_radius_mm": 2.3},
            {"extra": 1},
        ):
            with self.assertRaises(ValueError):
                crank_pilot.dimensions({**valid, **changed})
        with (
            TemporaryDirectory() as tmp,
            patch.object(crank_pilot.mount_concepts, "_collect") as send,
        ):
            for consent, cents in ((False, 77), (1, 77), (True, 78), (True, 77.0)):
                with self.assertRaises(ValueError):
                    crank_pilot.run(Path(tmp) / "batch", consent=consent, cents=cents)
            send.assert_not_called()
        stack = crank_pilot.corners(crank_pilot.dimensions(valid), RULE)
        self.assertEqual(len(stack["corners"]), 8)
        self.assertTrue(stack["bore_ok"])
        self.assertAlmostEqual(stack["web_mm"], 2.03)

    def test_pair_speed_bounds_for_both_guide_signs(self):
        boxes = [
            [-4, -4, z, l + 4, 4, z + 4] for z, l in ((0, 10), (5, 40), (0, 0), (5, 0))
        ]
        for h in (-15, 0, 15):
            metrics = crank.kinematics(10, 40, h)
            parts = [{"bounds_mm": b} for b in boxes]
            paths = list(crank.paths(parts, metrics, 0.4, tight=True))
            loose = list(crank.paths(parts, metrics, 0.4))
            self.assertLess(
                paths[4][2]["travel_bound_mm"], loose[4][2]["travel_bound_mm"]
            )

            def points(t, metrics=metrics):
                result = []
                for (x, y, a), box in zip(
                    crank.pose(metrics, t), boxes[:3], strict=True
                ):
                    c, s = math.cos(a), math.sin(a)
                    result.append(
                        (x + box[3] * c - box[4] * s, y + box[3] * s + box[4] * c)
                    )
                return [*result, (0, 0)]

            for k in range(100):
                start, end = points(k / 100), points((k + 1) / 100)
                for pair, _, bound in paths:
                    self.assertLessEqual(
                        sum(math.dist(start[i], end[i]) for i in pair),
                        bound["travel_bound_mm"] / 100,
                    )

    def test_pose_closure_and_dead_centers(self):
        for h in (-10, 0, 10):
            metrics = crank.kinematics(10, 40, h)
            self.assertAlmostEqual(metrics["extend_deg"] + metrics["retract_deg"], 360)
            self.assertEqual(metrics["extend_deg"] < metrics["retract_deg"], h > 0)
            self.assertAlmostEqual(metrics["return_ratio"], 1.09222360797 if h else 1)
            for i in range(121):
                _, (x, y, a), (u, v, _) = crank.pose(metrics, i / 120)
                self.assertAlmostEqual(math.hypot(x, y), 10)
                self.assertAlmostEqual(x + 40 * math.cos(a), u)
                self.assertAlmostEqual(y + 40 * math.sin(a), h)
                self.assertEqual(v, h)
                self.assertLessEqual(abs(math.degrees(a)), metrics["rod_deg"] + 1e-8)
            for index, x in enumerate(metrics["travel_mm"]):
                theta = math.atan2(h, x) + (0 if index else math.pi)
                self.assertAlmostEqual(crank.pose(metrics, theta / math.tau)[2][0], x)
        self.assertEqual(crank.kinematics(10, 20, 10)["failures"], ["no_full_turn"])

    def test_invalid_contracts(self):
        for changes in (
            {"minimum_mm": 0},
            {"guide_y_mm": False},
            {"pin_radius_mm": -1},
            {"radial_gap_mm": [1, 1]},
            {"stroke_mm": [0, 1]},
            {"max_rod_deg": 90},
        ):
            with self.assertRaises(ValueError):
                crank.contract({**RULE, **changes})

    def test_real_assembly_replay_and_collision(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            parts = links(root)
            fixture = make([("add", ["z", 22, -15, 5, 4, 2])], root / "post")
            files = [*parts, fixture]
            out = root / "free"
            result = crank.run(out, files, RULE)
            self.assertEqual(result["status"], "clear")
            self.assertEqual(len(result["paths"]), 6)
            self.assertTrue(all(p["lower_bound_mm"] >= 0.4 for p in result["paths"]))
            self.assertEqual(
                crank.run(out, files, RULE, replay=True), {**result, "replayed": True}
            )
            audit = loads((out / "audit.json").read_bytes())
            data = audit["evidence"]
            next(s for s in data["samples"] if s).pop()
            with self.assertRaises(ValueError):
                crank.verify(
                    data, {"contract": RULE, "step_sha256": audit["step_sha256"]}
                )
            post = make([("add", ["z", 22, 12, 5, 4, 1])], root / "stop")
            rejected = crank.run(root / "blocked", [*parts, post], RULE)
            self.assertEqual(rejected["status"], "rejected")
            path = next(
                p for p in rejected["paths"] if p["parts"] == ["rod", "fixture"]
            )
            self.assertEqual(path["status"], "interference")
            self.assertTrue(0 < path["fraction"] < 1)
            self.assertEqual(path["pose"][2][1], 10)
            self.assertNotIn("offset_mm", path)
            self.assertEqual(
                crank.run(root / "singular", files, {**RULE, "guide_y_mm": 30})[
                    "failures"
                ],
                ["no_full_turn"],
            )
            self.assertEqual(
                crank.run(root / "pin", files, {**RULE, "pin_radius_mm": 1.7})[
                    "failures"
                ],
                ["pin_clearance"],
            )
            self.assertEqual(
                crank.run(root / "wrong", [parts[2], *files[1:]], RULE)["status"],
                "unverified",
            )

    def test_zero_or_infinite_bound_rejected(self):
        for bad in (0, True, float("inf")):
            with self.assertRaises(ValueError):
                insertion.trace({"travel_bound_mm": bad}, 0.1, lambda _: None)

    def test_tight_relieved_rod_coverage_and_stable_rebuild(self):
        case = (*crank_pilot.CASES[2][:-1], [34, -6])

        def build():
            with TemporaryDirectory() as tmp:
                return crank_pilot._perturb(
                    Path(tmp), case, [18, 62, 2, 8.1], 6, relief=(-1, 15.5, 27, 1.2)
                )

        result = build()
        self.assertEqual(result["status"], "clear")
        self.assertLess(result["paths"][4]["poses"], insertion.LIMIT)
        self.assertGreaterEqual(result["paths"][4]["lower_bound_mm"], 0.5)
        self.assertEqual(result, build())
