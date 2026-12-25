import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import clamp, thread
from data_gen.strict import loads
from ops import clamp_study

POLICY = clamp.Policy()
JOINT = {
    "torque_nm": 14,
    "axial_n": 700,
    "radius_mm": 25,
    "count": 4,
    "core_mm2": 8.39,
    "seat_mm2": 27.9,
}


class ClampTests(unittest.TestCase):
    def test_minimal_pattern_and_no_solution(self):
        result = clamp.size_pattern(JOINT, POLICY)
        self.assertEqual(result["selected"], {"holes": 6, "phase": 30})
        self.assertEqual(
            [t["window"]["status"] for t in result["trials"]], ["blocked", "feasible"]
        )
        self.assertIsNone(
            clamp.size_pattern(JOINT, replace(POLICY, friction=0.08))["selected"]
        )
        self.assertIsNone(clamp.size_pattern({**JOINT, "count": 6}, POLICY)["selected"])

    def test_interlock_cannot_clear_parent_rejection(self):
        with TemporaryDirectory() as tmp:
            row = {"failures": ["keeper_play"], "status": "reject"}
            result = clamp_study.upgrade(
                Path(tmp), Path(tmp), {"nominal": (row, (18, 14, 700, 50))}, POLICY
            )
            self.assertEqual(result["cases"]["nominal"]["status"], "blocked")
            self.assertIn("keeper_play", result["cases"]["nominal"]["failures"])
            self.assertFalse(result["masters"])

    def test_window_edges(self):
        for count in (3, 4, 5, 6):
            result = clamp.window(**{**JOINT, "count": count}, policy=POLICY)
            low = result["minimum_target_per_bolt_n"]
            high = result["maximum_target_per_bolt_n"]
            # Reconstruct total axial and tangential equilibrium independently.
            self.assertAlmostEqual((count * low * 0.75 * 0.9 - 1050) * 0.15 * 25, 21000)
            self.assertAlmostEqual((1.25 * high + 1050 / count) / 8.39, 300)
            self.assertEqual(result["status"] == "feasible", count == 6)
            self.assertEqual(result["minimum_friction_at_ceiling"] <= 0.15, count == 6)
            self.assertEqual(result["max_service_torque_nm"] >= 14, count == 6)
            self.assertFalse(result["manufacturing_qualified"])

    def test_seat_governs_and_no_clamp(self):
        result = clamp.window(**{**JOINT, "seat_mm2": 1}, policy=POLICY)
        self.assertEqual(result["governing_ceiling"], "seat_pressure")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["max_service_torque_nm"], 0)
        self.assertIsNone(result["minimum_friction_at_ceiling"])

    def test_reject_invalid_values(self):
        for changes in [
            {"loss": 1},
            {"factor": 0.5},
            {"friction": 0},
            {"friction": math.nan},
            {"scatter": True},
            {"tensile_limit_mpa": -1},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(POLICY, **changes)
        for changes in [
            {"count": 4.0},
            {"axial_n": -7},
            {"seat_mm2": 0},
            {"core_mm2": math.inf},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                clamp.window(**{**JOINT, **changes}, policy=POLICY)

    def test_small_pair_real_geometry(self):
        p = thread.Pair(
            length=20,
            head=2.8,
            flats=7,
            shank=2,
            nut=3.2,
            projection=1.2,
            pitch=0.7,
            turns=9,
            depth=0.30,
            relief=0.08,
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "pair"
            report = thread.run(root, p)
            self.assertAlmostEqual(report["engaged_turns"], 3.2 / 0.7)
            self.assertGreater(
                p.clearance(radial_error=0.015, lead_error=0.01)["distance_lower_mm"],
                0.015,
            )
            controls = loads((root / "scan.json").read_bytes())["scans"]["controls"]
            controls["straight"]["nut_local_mm"][0] += 1
            with self.assertRaisesRegex(ValueError, "inconsistent interference"):
                thread.validate_controls(p, controls)
            with self.assertRaises(ValueError):
                replace(p, pitch=0.69)

    def test_pin_source_before_build(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir(mode=0o700)
            (root / "summary.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "wrong flange"):
                clamp_study.run(root, Path(tmp) / "out")
            self.assertFalse((Path(tmp) / "out").exists())
