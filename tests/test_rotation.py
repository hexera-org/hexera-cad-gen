import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data_gen.cad import assembly, insertion
from data_gen.strict import loads
from ops import hinge_pilot as hinge
from ops import rotation_sweep

from .test_assembly import build
from .test_insertion import gap


def box(folder, bounds):
    x, y, z, X, Y, Z = bounds
    shape = ["box", x, y, z, X - x, Y - y, Z - z]
    task = {
        "schema": "data-gen/task/1",
        "public": {"brief": "Fixture block", "bounds": bounds, "parameters": {}},
        "private": {"regions": [{"id": "core", "expect": "material", "shape": shape}]},
    }
    return build(folder, task, [{"id": "block", "op": "add", "shape": shape}])


class RotationTests(unittest.TestCase):
    def test_small_oblique_clash(self):
        for case in rotation_sweep.cases():
            axis, _, _, angle, gap = case
            if axis == [2, 2, 1] and angle == 360 and gap < 0:
                self.assertEqual(rotation_sweep.check(case), "interference")
                return
        self.fail("missing oblique collision fixture")

    def test_no_unreviewed_sections_dispatched(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(hinge.astra_pilot, "metered") as send,
        ):
            root = Path(tmp)
            for consent, cents in ((False, 77), (True, 103), (1, 77)):
                with self.assertRaises(ValueError):
                    hinge.correct(root, consent=consent, cents=cents)
            with (
                patch.object(
                    hinge, "predictions", return_value=[{"drawing": {"slots": []}}]
                ),
                patch.object(hinge.critic, "_artifact", return_value=b"{}"),
                self.assertRaisesRegex(ValueError, "unreviewed"),
            ):
                hinge.correct(root, consent=True, cents=77)
            send.assert_not_called()

    def test_drawing_is_bounded_and_private(self):
        for slots in (
            [[True, 10, 12, 3]],
            [[1, 10, 59, 5]],
            [[1, 11, 22, 11]],
            [[1, 10, 11, 3], [1, 16, 19, 4]],
            [[1, 10.1, 15, 5]],
        ):
            with self.assertRaises(ValueError):
                hinge.drawing({"slots": slots})
        with patch.object(hinge.astra_pilot, "metered") as send:
            for flag, cents in ((1, 103), (False, 103), (True, 104), (True, 103.0)):
                with self.assertRaises(ValueError):
                    hinge.run(Path("unused"), consent=flag, cents=cents)
            send.assert_not_called()

    def test_variant_repair_shows_original_collision_pose(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "study"
            row = hinge.evaluate(folder, hinge.BRIEFS[0], {"slots": [[1, 36, 44, 8]]})
            self.assertEqual(row["status"], "clear")
            audit = loads((folder / "assembly/audit.json").read_bytes())
            self.assertEqual(audit["settings"], 2)
            for old, new in zip(audit["original"], audit["revised"], strict=True):
                self.assertEqual(
                    old["sections"]["rotations"], new["sections"]["rotations"]
                )
                self.assertGreater(old["sections"]["shared_pixels"], 0)
                self.assertEqual(new["sections"]["shared_pixels"], 0)
                self.assertGreaterEqual(new["path"]["lower_bound_mm"], 0.5)
            self.assertEqual(audit["changes"][0]["outside_mm3"], 0)

    def test_invalid_contracts_before_session_access(self):
        parts = [("a", Path("a")), ("b", Path("b"))]
        valid = ("a", [0, 0, 0], [0, 1, 0], -90)
        with patch.object(assembly.corpus, "_verify") as verify:
            for rotation in (
                ("c", *valid[1:]),
                ("a", [], [0, 0, 1], 90),
                ("a", [0] * 3, [0] * 3, 90),
                ("a", [0] * 3, [True, 0, 0], 90),
                *((*valid[:3], angle) for angle in (True, 0, 361, float("nan"))),
            ):
                with self.assertRaises(ValueError):
                    assembly.run(Path("out"), parts, 0.2, rotation=rotation)
            with self.assertRaises(ValueError):
                assembly.run(
                    Path("out"), parts, 0.2, rotation=valid, insertion=("a", [1, 0, 0])
                )
            verify.assert_not_called()

    def test_axis_distance_and_signed_pose(self):
        plan = insertion.rotation_contract(["lid"], ("lid", [2, 3, 4], [0, 0, 2], 90))
        sweep = insertion.sweep_bound(plan, [2, 3, -100, 5, 7, 100])
        self.assertAlmostEqual(sweep["radius_bound_mm"], 5 + insertion.GUARD_MM)
        for a, b in zip(
            insertion.rotate_point([5, 3, 5], insertion.rotation_pose(plan, 0)),
            [2, 6, 5],
            strict=True,
        ):
            self.assertAlmostEqual(a, b)
        with self.assertRaises(ValueError):
            insertion.sweep_bound(plan, [0, 0, 0, 1, 1, float("inf")])
        with self.assertRaises(ValueError):
            insertion.sweep_bound(plan, [0] * 6)

    def test_angular_coverage_not_endpoint_chord(self):
        plan = insertion.rotation_contract(["lid"], ("lid", [0] * 3, [1, 1, 1], 360))
        sweep = insertion.sweep_bound(plan, [-10] * 3 + [10] * 3)
        samples = []

        def probe(t):
            measurement = gap(2)
            samples.append({"fraction": t, "measurement": measurement})
            return measurement

        self.assertEqual(insertion.trace(sweep, 0.1, probe)["status"], "clear")
        self.assertGreater(len(samples), 16)
        self.assertEqual(insertion.verify(samples, sweep, 0.1)["status"], "clear")
        with self.assertRaises(ValueError):
            insertion.verify(samples[:-1], sweep, 0.1)
        self.assertEqual(
            insertion.trace(sweep, 0.1, lambda _: gap(0.11))["status"], "unverified"
        )

    def test_mid_arc_clash_and_section_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            lid = box(root / "lid", [0, -4, -1, 40, 4, 1])
            stop = box(root / "stop", [19, -2, 19, 21, 2, 21])
            parts = [("lid", lid), ("stop", stop)]
            rotation = ("lid", [0, 0, 0], [0, 1, 0], -90)
            options = {"rotation": rotation, "sections": [[20.1, 0.1, 20.1, 9]]}
            out = root / "run"
            result = assembly.run(out, parts, 0.2, **options)
            self.assertEqual(result["status"], "rejected")
            row = loads((out / "audit.json").read_bytes())["original"][0]
            self.assertEqual(row["static_status"], "clear")
            self.assertEqual(row["path"]["status"], "interference")
            self.assertEqual(row["path"]["rotation"]["angle_deg"], -45)
            self.assertGreater(row["sections"]["shared_pixels"], 0)
            self.assertGreaterEqual(row["path"]["radius_bound_mm"], math.hypot(40, 1))
            self.assertEqual(
                assembly.run(out, parts[::-1], 0.2, replay=True, **options),
                {**result, "replayed": True},
            )
            reverse = (*rotation[:3], 90)
            self.assertEqual(
                assembly.run(root / "opposite", parts, 0.2, rotation=reverse)["status"],
                "clear",
            )
            with self.assertRaisesRegex(ValueError, "replay mismatch"):
                assembly.run(out, parts, 0.2, rotation=reverse, replay=True)

    def test_thin_obstacle_between_uniform_samples(self):
        # 13/32 of a quarter turn, half-way between two of 17 uniform poses.
        angle = math.radians(90 * 13 / 32)
        x, z = 80 * math.cos(angle), 80 * math.sin(angle)
        self.assertGreater(80 * math.sin(math.pi / 64), 1 + math.sqrt(2) + 0.2)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            lid = box(root / "lid", [0, -4, -1, 90, 4, 1])
            stop = box(root / "stop", [x - 1, -2, z - 1, x + 1, 2, z + 1])
            result = assembly.run(
                root / "audit",
                [("a", stop), ("z", lid)],
                0.2,
                rotation=("z", [0, 3, 0], [0, -1, 0], 90),
            )
            self.assertEqual(result["status"], "rejected")
            row = loads((root / "audit/audit.json").read_bytes())["original"][0]
            self.assertEqual(row["path"]["fraction"], 19 / 32)
            self.assertEqual(row["path"]["status"], "interference")
            samples = loads((root / "audit" / row["path"]["evidence"]).read_bytes())
            self.assertTrue(
                all(s["measurement"]["distance_mm"] > 0.2 for s in samples[:2])
            )
