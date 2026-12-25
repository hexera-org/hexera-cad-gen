import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from data_gen.cad import (
    clamp,
    coupling,
    face_drive,
    face_friction,
    flange_joint,
    joint_strength,
    lug_contact,
    lug_couple,
    plate_sheet,
    product,
)
from data_gen.strict import key, loads
from ops import face_drive_study, flange_job

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def example(name):
    return loads((EXAMPLES / (name + ".json")).read_bytes())


class FaceDriveTests(unittest.TestCase):
    def test_free_couple_reverses_and_balances(self):
        for torque in (-21000, 21000):
            result = lug_couple.equilibrium(23.5, torque, (0j, 0j), (0, 0), 8750)
            self.assertAlmostEqual(math.hypot(*result["translation_mm"]), 0)
            angle = math.radians(result["angle_deg"])
            self.assertGreater(angle * torque, 0)
            self.assertAlmostEqual(
                47 * result["force_each_n"] * math.cos(angle / 2), abs(torque), places=4
            )
            self.assertAlmostEqual(result["moment_nmm"], torque, places=4)
            shifted = lug_couple.equilibrium(
                23.5, torque, (0.015j, 0.015j), (0, 0), 8750
            )
            self.assertAlmostEqual(shifted["translation_mm"][1], 0.015)
            self.assertAlmostEqual(shifted["angle_deg"], result["angle_deg"])
        with self.assertRaises(ValueError):
            lug_couple.equilibrium(23.5, 21000, (0.02j, 0j), (0, 0), 8750)

    def test_couple_size_and_position_sweep(self):
        sweep = lug_couple.sweep(23.5, 14, 1.5, 0.165, 1.5)
        self.assertEqual(sweep["pairs"], 300)
        self.assertGreater(sweep["remaining_clearance_mm"], 0.08)
        self.assertLess(sweep["worst"]["force_each_n"]["force_each_n"], 500)
        self.assertFalse(sweep["manufacturing_qualified"])

    def test_contact_equilibrium_vs_independent_quadrature(self):
        for k in (4375, 8750, 17500):
            displacement = lug_contact.solve(1033, 0.05, 3.995, 2.95, k)
            n = 10000
            total = 0
            for i in range(n):
                c = math.cos(math.tau * (i + 0.5) / n)
                total += (
                    k
                    * max(displacement * c - 0.05, 0)
                    * c
                    * math.tau
                    * 3.995
                    * 2.95
                    / n
                )
            self.assertAlmostEqual(total, 1033, delta=0.001)
        self.assertEqual(lug_contact.reaction(0.04, 0.05, 4, 3, 4375), 0)
        for bad in (0, True, math.nan, math.inf):
            with self.assertRaises(ValueError):
                lug_contact.solve(1000, 0.05, 4, 3, bad)

    def test_flexible_contact_reverses_rigid_pass(self):
        self.assertEqual(face_drive.floating(23.5, 0.115)["status"], "clear")
        high = lug_contact.challenge(23.5, 14, 1.5, 0.115, stiffness=4375)
        self.assertIn("bolt_clearance_not_proven", high["failures"])
        low = lug_contact.challenge(16.5, 2.4, 1.5, 0.115, stiffness=4375)
        self.assertIn("reversal_bound", low["failures"])
        for r, torque, shift in (
            (17, 2.4, 1),
            (18.5, 5, 1.5),
            (21.5, 9, 1.5),
            (23.5, 14, 1.5),
        ):
            for stiffness in (4375, 8750, 17500):
                revised = lug_contact.challenge(
                    r, torque, 1.5, 0.165, stiffness=stiffness, shift=shift
                )
                self.assertFalse(revised["failures"])
                self.assertGreater(revised["remaining_clearance_mm"], 0.03)

    def test_relieved_geometry_changes_both_sides(self):
        spec = example("cross-drive")
        edit = example("cross-flange")
        dims = flange_joint.revise(spec["dimensions"], edit, 12, 36)
        hub = coupling.recipe(dims, 12, 36)
        flange_joint.rotate_pattern(hub, "hub", edit["phase"])
        _, s, plate = flange_joint.hardware(
            dims, edit, 12, 36, deep=True, relieved=True
        )
        self.assertEqual(s.washer_id_radius, 2.2)
        for recipe, part in ((hub, "hub"), (plate, "plate")):
            face_drive.features(recipe, part, relieved=True)
            steps = product.expand(recipe)[part][0][-2:]
            self.assertEqual(recipe["dimensions"]["lug_inset"], 1)
            for step in steps:
                self.assertAlmostEqual(math.hypot(*step["shape"][1:3]), 17)

    def test_floating_clearance_is_not_fixed_axis_clearance(self):
        for r in (16.5, 18.5, 21.5, 23.5):
            result = face_drive.floating(r, 0.115)
            self.assertEqual(result["status"], "clear")
            self.assertGreater(
                result["station_shift_bound_mm"],
                face_drive.demand(r, 14, 1.5)["station_shift_mm"],
            )
            for j in range(91):
                q = 0.065 * math.sin(math.radians(j))
                t = 0.065 * math.cos(math.radians(j))
                self.assertLessEqual(
                    t + q * (r + 1.5) / r, result["station_shift_bound_mm"] + 1e-9
                )
            self.assertEqual(
                face_drive.floating(r, 0.115, offset=0.03)["status"], "unverified"
            )
        self.assertEqual(
            face_drive.floating(16.5, 0.115, offset=0.025)["status"], "unverified"
        )
        self.assertEqual(
            face_drive.floating(23.5, 0.115, offset=0.025)["status"], "clear"
        )

    def test_interference_volume_vs_slice_integration(self):
        self.assertEqual(face_drive.lens(0.02), 0)
        dy = 8 / 20000

        def width(y):
            return max(0, 0.09 + math.sqrt(16 - y * y) - math.sqrt(4.04**2 - y * y))

        total = 3 * dy * math.fsum(width(-4 + (j + 0.5) * dy) for j in range(20000))
        self.assertAlmostEqual(face_drive.lens(0.09), total, places=6)

    def test_sizing_and_fit_limits(self):
        result = face_drive.demand(23.5, 14, 1.5)
        self.assertAlmostEqual(result["tight_gap_mm"], 0.015)
        self.assertAlmostEqual(result["bottom_gap_mm"], 0.3)
        self.assertAlmostEqual(
            2 * 23.5 * math.sin(math.radians(result["reversal_deg"]) / 4), 0.065
        )
        self.assertGreater(result["one_lug_force_n"], 21000 / 23.5)
        self.assertLess(result["root_equivalent_mpa"], 100)
        self.assertGreater(face_drive.demand(23.5, 28, 1.5)["root_equivalent_mpa"], 100)
        for options in (
            {"offset": 0.031},
            {"radial_error": 0.02},
            {"axial_error": 0.2},
            {"offset": True},
            {"radial_error": math.nan},
        ):
            with self.assertRaises(ValueError):
                face_drive.demand(23.5, 14, 1.5, **options)

    def test_nonzero_clock_and_matching_pockets(self):
        spec = example("strength-drive")
        edit = {**example("strength-flange"), "phase": 47}
        dims = flange_joint.revise(spec["dimensions"], edit, 18, 50)
        hub = coupling.recipe(dims, 18, 50)
        flange_joint.rotate_pattern(hub, "hub", 47)
        plate = flange_joint.hardware(dims, edit, 18, 50, deep=True, extended=True)[-1]
        for recipe, part, op in ((hub, "hub", "add"), (plate, "plate", "cut")):
            face_drive.features(recipe, part)
            steps = product.expand(recipe)[part][0][-2:]
            for step, xy in zip(steps, face_drive.centers(50, 6, 47), strict=True):
                self.assertEqual(step["op"], op)
                self.assertLess(math.dist(step["shape"][1:3], xy), 1e-7)
        plate["dimensions"]["holes"] = 5
        with self.assertRaisesRegex(ValueError, "four- or six"):
            face_drive.features(plate, "plate")

    def test_pockets_are_not_bolt_stations(self):
        plate = {
            "id": 30,
            "od": 66,
            "holes": [],
            "pockets": [[23.5, 0, 8.08], [-23.5, 0, 8.08]],
        }
        full = math.pi * (33**2 - 15**2)
        with self.assertRaisesRegex(ValueError, "area"):
            face_friction.effective_radius(plate, full)
        r = face_friction.effective_radius(plate, full - 2 * math.pi * 4.04**2)
        self.assertGreater(r, 24)

    def test_reject_corrupt_motion_controls(self):
        request = {"radius_mm": 23.5}
        data = {"request_id": key(request), "removed_mm3": 96 * math.pi, "controls": {}}
        for sign in (-1, 1):
            data["controls"][str(sign)] = {
                "clear_deg": sign * math.degrees(2 * math.asin(0.02 / 47)),
                "stop_deg": sign * math.degrees(2 * math.asin(0.09 / 47)),
                "clear_mm3": 0,
                "bare_mm3": 0,
                "locked_mm3": 2 * face_drive.lens(0.09),
                "individual_mm3": [face_drive.lens(0.09)] * 2,
            }
        face_drive.verify_motion(request, data)
        for field, bad in (
            ("clear_mm3", 0.01),
            ("bare_mm3", 0.1),
            ("stop_deg", 0),
            ("individual_mm3", [1.8, 0]),
            ("locked_mm3", 2),
        ):
            changed = deepcopy(data)
            changed["controls"]["-1"][field] = bad
            with self.assertRaises(ValueError):
                face_drive.verify_motion(request, changed)
        del data["controls"]["1"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            face_drive.verify_motion(request, data)

    def test_failed_retention_stays_blocked(self):
        window = {"factored_opening_per_bolt_n": 175, "retained_fraction": 0.675}
        rating = {
            "maximum_target_per_bolt_n": 800,
            "models": {
                "a": {"spring": {"settlement_loss_n": 100}},
                "b": {"spring": {"settlement_loss_n": 200}},
            },
        }
        result = joint_strength.retention(rating, window)
        self.assertEqual(result["status"], "blocked")
        self.assertAlmostEqual(
            result["minimum_target_per_bolt_n"] * 0.675 - 175 - 200, 175
        )

    def test_no_automatic_reclassification(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "requires strength"):
                flange_job.run(
                    root / "out",
                    example("strength-drive"),
                    example("strength-flange"),
                    lugs=True,
                )
            (root / "review.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "unexpected strength"):
                next(face_drive_study.inputs(root))

    def test_relieved_installation_geometry_and_sensitivity(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "relieved"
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
            )
            self.assertEqual(job["status"], "screen_pass")
            self.assertEqual(len(job["contact_sensitivity"]), 3)
            self.assertGreater(
                min(v["remaining_clearance_mm"] for v in job["contact_sensitivity"]),
                0.03,
            )
            for label in ("nominal", "short"):
                name = label + "-installed"
                self.assertIn("4.4 ID", (root / name / "parts.csv").read_text())
                joint = loads((root / name / "joint.json").read_bytes())
                self.assertAlmostEqual(joint["stack"]["min_radial_mm"], 0.165)
                installed = loads(
                    (root / "threaded" / name / "installation.json").read_bytes()
                )
                for station in installed["stations"]:
                    for side in ("nut", "head"):
                        self.assertAlmostEqual(
                            station[side + "_seat_mm2"],
                            math.sqrt(3) * 49 / 2 - math.pi * 2.2**2,
                            places=5,
                        )

    def test_imported_stop_in_both_directions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "out"
            job = flange_job.run(
                root,
                example("strength-drive"),
                example("strength-flange"),
                policy=example("low-friction"),
                strength=example("joint-adverse"),
                deep=True,
                extended=True,
                lugs=True,
            )
            self.assertEqual(job["status"], "screen_pass")
            self.assertGreater(job["common_retention_width_n"], 0)
            self.assertEqual(job["release"], "HOLD")
            for label in ("nominal", "short"):
                row = job["cases"][label]["clamp"]
                self.assertIn("strength_window", row["friction_only_failures"])
                self.assertEqual(row["strength"]["status"], "blocked")
                self.assertEqual(row["face_drive"]["friction_credit"], 0)
                evidence = row["face_drive"]["evidence"]
                self.assertEqual(evidence["request"]["sha256"], row["assembly_sha256"])
                for motion in evidence["measured"]["controls"].values():
                    self.assertEqual(motion["bare_mm3"], 0)
                    self.assertGreater(motion["locked_mm3"], 1)
                folder = root / (label + "-installed")
                joint = loads((folder / "joint.json").read_bytes())
                plate = plate_sheet.dimensions(joint)
                self.assertEqual(len(plate["pockets"]), 2)
                self.assertEqual(len(plate["holes"]), 6)
                self.assertIn("BLIND", (folder / "plate.svg").read_text())
                overloaded = face_drive.assess(
                    joint, evidence, plate, 28, clamp.Policy()
                )
                self.assertIn("root_equivalent_mpa", overloaded["failures"])
                wrong = deepcopy(evidence)
                wrong["measured"]["walls"]["hub"] = []
                with self.assertRaises(ValueError):
                    face_drive.assess(joint, wrong, plate, 14, clamp.Policy())
