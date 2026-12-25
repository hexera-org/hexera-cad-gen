import math
import unittest
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    face_drive,
    face_tolerance,
    flange_joint,
    lug_couple,
    plate_sheet,
)
from data_gen.strict import key, loads
from ops import flange_job

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def example(name):
    return loads((EXAMPLES / (name + ".json")).read_bytes())


class ToleranceTests(unittest.TestCase):
    def test_reproduce_prior_25um_misses_without_changing_load(self):
        for pcd, od, inner, count, torque, shift in (
            (36, 48, 8, 4, 2.4, 1),
            (40, 52, 9, 4, 5, 1.5),
            (46, 58, 10, 6, 9, 1.5),
            (50, 66, 15, 6, 14, 1.5),
        ):
            with self.subTest(pcd=pcd):
                old = face_drive.Profile(4, 3, 0.04, shift)
                result = face_tolerance.check(
                    old, pcd, od, inner, count, 6, 7.5, 0.165, torque, 1.5
                )
                self.assertIn("reversal_bound", result["failures"])
                if torque == 14:
                    self.assertIn("root_equivalent_mpa", result["failures"])
                new, total, passed, ratio = face_tolerance._search(
                    pcd, pcd + 16, inner, count, 6, 7.5, 0.165, torque, 1.5
                )
                self.assertEqual(total, 1848)
                self.assertTrue(0 < passed < total)
                self.assertLess(ratio, 1)
                result = face_tolerance.check(
                    new, pcd, pcd + 16, inner, count, 6, 7.5, 0.165, torque, 1.5
                )
                self.assertEqual(result["failures"], [])
                self.assertEqual(result["loads"]["relative_offset_mm"], 0.025)
                self.assertEqual(len(result["elastic"]), 3)
                self.assertTrue(
                    all(v["reversal_bound_deg"] <= 0.5 for v in result["elastic"])
                )

    def test_envelope_and_incompatible_options(self):
        spec = example("cross-drive")
        edit = example("cross-flange")
        dims = flange_joint.revise(spec["dimensions"], edit, 12, 36)
        pattern, stack, recipe = flange_joint.hardware(
            dims, edit, 12, 36, deep=True, relieved=True
        )
        with self.assertRaisesRegex(ValueError, "no 25 um"):
            face_tolerance.select(
                pattern, stack, 48, recipe["dimensions"]["plate_inner"], 0.165, 2.4, 1.5
            )
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "new"
            with self.assertRaisesRegex(ValueError, "requires relieved"):
                flange_job.run(output, spec, edit, tolerant=True)
            self.assertFalse(output.exists())
        profile = face_drive.Profile(4.25, 3.4, 0.044, 0)
        for changes in (
            {"gap": 0.035},
            {"shift": math.nan},
            {"height": True},
            {"radius": -1},
        ):
            with self.assertRaises(ValueError):
                replace(profile, **changes)

    def test_displaced_lens_vs_independent_slice_integral(self):
        for radius, gap in ((3, 0.04), (4, 0.041), (4.25, 0.044)):
            profile = face_drive.Profile(radius, 3.4, gap, 0)
            for stroke in (0.025, 0.065, 0.09, 0.115):
                n = 20000
                dy = 2 * radius / n
                slices = []
                for i in range(n):
                    y = dy * (i + 0.5) - radius
                    x = math.sqrt(radius**2 - y**2)
                    b = math.sqrt((radius + gap) ** 2 - y**2)
                    slices.append(max(0, min(2 * x, x + stroke - b)))
                self.assertAlmostEqual(
                    face_drive.lens(stroke, profile),
                    dy * 3.4 * math.fsum(slices),
                    delta=1e-6,
                )

    def test_paired_gate_vetoes_one_height_and_incomplete_sweep(self):
        entry = {
            "envelope": {
                "failures_by_um": {str(i): [] for i in range(15, 41)},
                "target": {"loads": {"one_lug_force_n": 100}},
            },
            "couple": {
                "pairs": 300,
                "remaining_clearance_mm": 0.1,
                "worst": {
                    "reversal_deg": {"reversal_deg": 0.4},
                    "force_each_n": {"force_each_n": 80},
                },
            },
        }
        rows = {"00-nominal": entry, "00-short": deepcopy(entry)}
        self.assertEqual(face_tolerance.paired(rows, [0])["25"], [0])
        rows["00-short"]["couple"]["pairs"] = 299
        self.assertEqual(face_tolerance.paired(rows, [0])["25"], [])
        rows["00-short"]["envelope"]["failures_by_um"]["26"] = ["reversal_bound"]
        self.assertEqual(face_tolerance.paired(rows, [0])["26"], [])

    def test_free_plate_at_target(self):
        profile = face_drive.Profile(4.25, 3.4, 0.044, 0)
        for sign in (-1, 1):
            result = lug_couple.equilibrium(
                25,
                sign * 21000,
                (0.025j, -0.025j),
                (-0.005, 0.005),
                4375,
                profile=profile,
            )
            self.assertAlmostEqual(result["moment_nmm"], sign * 21000, places=4)
            self.assertGreater(sign * result["angle_deg"], 0)
        with self.assertRaisesRegex(ValueError, "location"):
            lug_couple.equilibrium(
                25, 21000, (0.026j, 0j), (0, 0), 4375, profile=profile
            )

    def test_sized_build_and_imported_offset_witnesses(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "face"
            job = flange_job.run(
                root,
                example("strength-drive"),
                example("strength-flange"),
                policy=example("low-friction"),
                strength=example("joint-adverse"),
                deep=True,
                extended=True,
                lugs=True,
                relieved=True,
                tolerant=True,
            )
            self.assertEqual(job["status"], "screen_pass")
            self.assertEqual(job["release"], "HOLD")
            self.assertEqual(job["free_plate"]["pairs"], 300)
            self.assertFalse(job["manufacturing_qualified"])
            for label in ("nominal", "short"):
                case = job["cases"][label]["clamp"]
                self.assertIn("strength_window", case["friction_only_failures"])
                self.assertEqual(case["combined_25um"]["failures"], [])
                name = label + "-installed"
                joint = loads((root / name / "joint.json").read_bytes())
                d = joint["hardware_recipe"]["dimensions"]
                profile = face_drive.Profile.read(d)
                self.assertEqual(asdict(profile), job["tolerance_search"]["selected"])
                plate = plate_sheet.dimensions(joint)
                self.assertAlmostEqual(plate["pocket_depth"], 3.8)
                self.assertIn("Ø8.588", (root / name / "plate.svg").read_text())
                self.assertEqual(
                    case["combined_25um"],
                    face_tolerance.installed(joint, plate, 14, 1.5),
                )
                evidence = face_drive.inspect(
                    root / "threaded" / name,
                    joint,
                    case["assembly_sha256"],
                    offset_controls=True,
                )
                req, m = evidence["request"], evidence["measured"]
                self.assertEqual(case["offset_controls"], m["displaced"])
                self.assertEqual(len(m["displaced"]), 8)
                self.assertEqual(m["request_id"], key(req))
                for index in range(3):
                    bad = deepcopy(m)
                    bad["displaced"][-1]["overlap_mm3"][index] += 0.1
                    with self.assertRaisesRegex(ValueError, "displaced interference"):
                        face_drive.verify_offsets(req, bad, d)
                m["displaced"].pop()
                with self.assertRaises(ValueError):
                    face_drive.verify_offsets(req, m, d)
