import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import cam, fit
from data_gen.strict import loads
from ops import cam_envelope, cam_pilot
from ops.mechanical_vision import make

RULE = {
    "stroke_mm": [5.99, 6.01],
    "max_pressure_deg": 12,
    "minimum_web_mm": 2,
    "minimum_overlap_mm": 5,
    "guide_y_mm": [13, 19],
}


def ring(x, y, r, bore, *, origin=(0, 0), z=0):
    return {
        "center_mm": [x, y],
        "bore_mm": list(origin),
        "radius_mm": r,
        "bore_radius_mm": bore,
        "z_mm": [z, z + 6],
        "volume_mm3": 6 * math.pi * (r * r - bore * bore),
    }


def model(folder, body):
    return make(
        [
            ("add", ["z", *body["center_mm"], body["z_mm"][0], 6, body["radius_mm"]]),
            (
                "cut",
                ["z", *body["bore_mm"], body["z_mm"][0] - 1, 8, body["bore_radius_mm"]],
            ),
        ],
        folder,
    )


class CamTests(unittest.TestCase):
    def test_zero_offset_interior_can_fail_despite_passing_corners(self):
        drawing = [11, 5, 3, 6, 6]
        case = cam_pilot.CASES[0]
        rule = {
            **RULE,
            "guide_y_mm": [10, 22],
            "max_pressure_deg": 15,
            "stroke_mm": [5.9401, 6.1],
        }
        for errors in cam_pilot.corners():
            result = cam.assess(*cam_pilot._bodies(case, drawing, errors), rule)
            self.assertFalse(result["failures"])
        limits = cam_envelope.check(0, drawing, rule)
        self.assertAlmostEqual(limits["stroke_mm"][0], 5.94)
        self.assertEqual(limits["failures"], ["stroke_mm"])

    def test_full_error_bounds_cover_interior_points(self):
        drawing = [14, 7, 4, 6, 6]
        for case in cam_pilot.CASES:
            limits = cam_envelope.envelope(case[0], drawing)
            for i in range(200):
                errors = [
                    v * math.cos((j + 1) * i)
                    for j, v in enumerate((0.05, 0.05, 0.03, 0.25, 0.5))
                ]
                observed = cam.geometry(*cam_pilot._bodies(case, drawing, errors))
                for name in ("stroke_mm", "guide_y_mm"):
                    lo, hi = limits[name]
                    for value in (
                        [observed[name]]
                        if name == "stroke_mm"
                        else observed["roller_center_y_mm"]
                    ):
                        self.assertTrue(lo - cam.EPS <= value <= hi + cam.EPS)
                self.assertLessEqual(
                    observed["max_pressure_deg"], limits["max_pressure_deg"] + cam.EPS
                )
                self.assertGreaterEqual(
                    observed["overlap_mm"], limits["minimum_overlap_mm"] - cam.EPS
                )

    def test_frozen_scope_and_corner_count(self):
        self.assertEqual(len(set(cam_pilot.corners())), 32)
        valid = dict(zip(cam_pilot.FIELDS, [11, 5, 3, 5, 6], strict=True))
        for change in (
            {"cam_radius": 9.001},
            {"roller_width": True},
            {"eccentricity": 0},
            {"x": 2},
        ):
            with self.assertRaises(ValueError):
                cam_pilot.dimensions({**valid, **change})
        with (
            TemporaryDirectory() as tmp,
            patch.object(cam_pilot.mount_concepts, "_collect") as send,
        ):
            for flag, cents in ((True, 77.0), (1, 77), (True, 78), (False, 77)):
                with self.assertRaises(ValueError):
                    cam_pilot.run(Path(tmp) / "audit", consent=flag, cents=cents)
            send.assert_not_called()

    def setUp(self):
        self.disk = ring(0, 3, 11, 3)
        self.roller = ring(0, 19, 5, 2, origin=(0, 19), z=1)

    def test_exact_extrema_with_lateral_guide(self):
        disk = ring(3, 0, 11, 3)
        roller = ring(3, 16, 5, 2, origin=(3, 16))
        metrics = cam.geometry(disk, roller)
        low, high = metrics["roller_center_y_mm"]
        self.assertAlmostEqual(
            metrics["max_pressure_deg"], math.degrees(math.asin(6 / 16))
        )
        poses = list(cam.poses(disk, roller, metrics))
        self.assertAlmostEqual(min(p["dy_mm"] for p in poses) + 16, low)
        self.assertAlmostEqual(max(p["dy_mm"] for p in poses) + 16, high)
        uniform = [
            3 * math.sin(a) + math.sqrt(16**2 - (3 - 3 * math.cos(a)) ** 2)
            for a in (math.tau * i / 24 for i in range(24))
        ]
        limit = (high + max(uniform)) / 2
        self.assertGreater(high, limit)
        self.assertLess(max(uniform), limit)
        self.assertIn(
            "guide_travel",
            cam.assess(disk, roller, {**RULE, "guide_y_mm": [0, limit]})["failures"],
        )

    def test_wrong_branch_gap_interference_and_unreachable(self):
        for y in (-13, 18.9, 19.1):
            roller = ring(0, y, 5, 2, origin=(0, y))
            self.assertIn(
                "initial_tangency", cam.assess(self.disk, roller, RULE)["failures"]
            )
        self.assertIn(
            "guide_out_of_reach",
            cam.assess(self.disk, ring(14, 7, 5, 2, origin=(14, 7)), RULE)["failures"],
        )
        self.assertIn(
            "eccentric_roller",
            cam.assess(self.disk, ring(0, 19, 5, 2, origin=(1, 19)), RULE)["failures"],
        )

    def test_contract_and_independent_constraints(self):
        self.assertFalse(cam.assess(self.disk, self.roller, RULE)["failures"])
        for name, value in (
            ("extra", 1),
            ("max_pressure_deg", 90),
            ("stroke_mm", [1, 1]),
            ("guide_y_mm", [0, True]),
            ("minimum_web_mm", float("nan")),
            ("minimum_overlap_mm", 0),
        ):
            with self.assertRaises(ValueError):
                cam.contract({**RULE, name: value})
        result = cam.assess(
            self.disk,
            self.roller,
            {
                **RULE,
                "minimum_web_mm": 4,
                "minimum_overlap_mm": 5.1,
                "stroke_mm": [2, 3],
                "max_pressure_deg": 9,
            },
        )
        self.assertEqual(
            set(result["failures"]),
            {"web", "axial_overlap", "stroke", "pressure_angle"},
        )

    def test_replay_and_no_blanket_contact_exemption(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = model(root / "disk", self.disk), model(root / "roller", self.roller)
            self.assertEqual(fit.check(a, b, 0)["status"], "contact_or_unresolved")
            out = root / "audit"
            result = cam.run(out, a, b, RULE)
            self.assertEqual(result["status"], "verified_contact")
            self.assertGreaterEqual(result["poses"], 24)
            self.assertEqual(
                cam.run(out, a, b, RULE, replay=True), {**result, "replayed": True}
            )
            audit = loads((out / "audit.json").read_bytes())
            data = {k: audit[k] for k in ("bodies", "samples", "step_sha256")}
            for kind in ("missing", "order", "overlap", "changed", "wrong_land"):
                bad = deepcopy(data)
                if kind == "missing":
                    bad["samples"].pop()
                if kind == "order":
                    bad["samples"].reverse()
                if kind == "overlap":
                    bad["samples"][0]["contact"]["overlap_mm3"] = 0.01
                if kind == "changed":
                    bad["step_sha256"].reverse()
                if kind == "wrong_land":
                    bad["samples"][0]["contact"]["nearest_mm"] = [[0, 0, 0], [0, 0, 0]]
                with self.assertRaises(ValueError):
                    cam.verify(bad, data["step_sha256"], RULE)
            (out / "audit.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "changed"):
                cam.run(out, a, b, RULE, replay=True)

    def test_unrecognized_cam_and_real_gap(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = model(root / "a", self.disk)
            roller = model(root / "b", ring(0, 19.1, 5, 2, origin=(0, 19.1)))
            self.assertEqual(
                cam.run(root / "gap", disk, roller, RULE)["status"], "rejected"
            )
            other = make([("add", ["box", 0, 0, 0, 3, 4, 5])], root / "box")
            self.assertEqual(
                cam.run(root / "bad", other, roller, RULE)["status"], "unverified"
            )

    def test_balanced_tangent_supports_and_forgery(self):
        def distance(y1, y2):
            return {"distance_mm": abs(y2 - y1), "nearest_mm": [[0, y1, 3], [0, y2, 3]]}

        evidence = {
            "contact_gap": distance(14, 14),
            "slabs": [distance(14, 15), distance(14, 13)],
        }
        pose = {"normal": [0, 1], "dy_mm": 0}
        cam._supports(self.disk, self.roller, pose, evidence)
        for slabs in (
            [distance(14, 15)],
            [distance(14, 15)] * 2,
            [distance(14, 14.99), distance(14, 13)],
        ):
            with self.assertRaises(ValueError):
                cam._supports(
                    self.disk, self.roller, pose, {**evidence, "slabs": slabs}
                )

    def test_coplanar_ends_do_not_break_tangent_volume_checks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            disk = model(root / "cam", ring(0, 2.98, 8.37, 3))
            roller = model(root / "roller", ring(0, 17.58, 6.23, 2, origin=(0, 17.58)))
            rule = cam_pilot.contract(cam_pilot.CASES[0], margin=True)
            result = cam.run(root / "check", disk, roller, rule)
            self.assertEqual(result["status"], "verified_contact")
