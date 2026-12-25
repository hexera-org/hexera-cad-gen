import math
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from data_gen.cad import clamp, fastener, flange_joint, flank_contact, thread
from data_gen.cad import joint_strength as strength
from data_gen.strict import loads
from ops import flange_job, grip_study, strength_review, strength_study

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
POLICY = strength.Policy(**loads((EXAMPLES / "joint-strength.json").read_bytes()))
PAIR = thread.Pair(
    length=20,
    head=2.8,
    flats=7,
    shank=2,
    nut=3.2,
    projection=1.7,
    pitch=0.7,
    turns=9,
    depth=0.3,
    relief=0.08,
)
DEEP = replace(PAIR, length=22, nut=5.2, turns=12)


def model(pair=DEEP, radius=23.795, policy=POLICY):
    window = clamp.window(
        torque_nm=14,
        axial_n=700,
        radius_mm=radius,
        count=6,
        core_mm2=8.39333884,
        seat_mm2=27.913,
        policy=clamp.Policy(),
    )
    sections = strength.sections(pair, 0.04, policy)
    spring = strength.springs(pair, 15.1, 8.39333884, 27.913, 47.713, 0.8, policy)
    return strength.evaluate(window, sections, spring, policy)


class StrengthTests(unittest.TestCase):
    def test_scalar_winding_is_alignment_independent_and_sensitive(self):
        from data_gen.cad.thread_scan_worker import rail_lead

        for pitch in (0.7, -0.7, 0.70000005):
            turns = np.arange(379) / 48
            theta = 2 * math.pi * (turns + 0.067)
            rail = np.stack([np.cos(theta), np.sin(theta), pitch * turns], axis=1)
            ref = rail_lead(rail, scalar=True)
            self.assertAlmostEqual(ref, pitch, places=13)
            for shift in range(8):
                buf = np.zeros(rail.size + 8)
                aligned = buf[shift : shift + rail.size].reshape(rail.shape)
                aligned[:] = rail
                self.assertEqual(rail_lead(aligned, scalar=True), ref)
            rail[1] = rail[0]
            with self.assertRaisesRegex(ValueError, "unresolved"):
                rail_lead(rail, scalar=True)

    def test_replay_rejects_geometry_change_and_extra_artifact(self):
        with TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            for index, root in enumerate((a, b)):
                root.mkdir(mode=0o700)
                (root / "assembly.step").write_bytes(b"assembly")
                (root / "part.step").write_bytes(
                    f"FILE_NAME('Open CASCADE Shape Model','2000-01-01T00:00:0{index}'\nDATA;geometry".encode()
                )
            grip_study.compare(a, b)
            (b / "assembly.step").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "b/assembly.step"):
                grip_study.compare(a, b)
            (b / "assembly.step").write_bytes(b"assembly")
            (b / "part.step").write_bytes((b / "part.step").read_bytes() + b"extra")
            with self.assertRaisesRegex(ValueError, "b/part.step"):
                grip_study.compare(a, b)
            (b / "extra").touch()
            with self.assertRaisesRegex(ValueError, "artifact set"):
                grip_study.compare(a, b)

    def test_contact_bracket_samples_opposite_flanks(self):
        bounds = flank_contact.bracket(DEEP)
        self.assertAlmostEqual(bounds["ideal_deg"], 24)
        for sign in (-1, 1):
            for name, inside in (("clear_deg", False), ("interfering_deg", True)):
                a, b = flank_contact.witness(DEEP, sign, bounds[name])

                def radius(x, y, z):
                    return DEEP.radius(math.atan2(y, x) / math.tau - z / DEEP.pitch)

                self.assertEqual(math.hypot(*a[:2]) < radius(*a), inside)
                self.assertEqual(math.hypot(*b[:2]) > radius(*b) + DEEP.relief, inside)

    def test_cli_extended_grip_and_tampered_last_station(self):
        spec = loads((EXAMPLES / "strength-drive.json").read_bytes())
        edit = loads((EXAMPLES / "strength-flange.json").read_bytes())
        policy = strength.Policy(
            **loads((EXAMPLES / "joint-adverse.json").read_bytes())
        )
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "trial"
            result = flange_job.run(
                output,
                spec,
                edit,
                policy=vars(clamp.Policy()),
                strength=vars(policy),
                deep=True,
                extended=True,
            )
            self.assertEqual(result["status"], "screen_pass")
            self.assertFalse(result["manufacturing_qualified"])
            for label in ("nominal", "short"):
                name = label + "-installed"
                joint = loads((output / name / "joint.json").read_bytes())
                installed = loads(
                    (output / "threaded" / name / "installation.json").read_bytes()
                )
                self.assertAlmostEqual(joint["access"]["request"]["upper"], 11.32)
                self.assertAlmostEqual(joint["access"]["request"]["lower"], -11.82)
                self.assertIn(
                    "spacer,12,custom", (output / name / "parts.csv").read_text()
                )
                rating = result["cases"][label]["clamp"]["strength"]
                self.assertEqual(rating["release"], "HOLD")
                self.assertAlmostEqual(rating["window_width_n"], 24.579, places=3)
                self.assertAlmostEqual(rating["thread"]["credited_turns"], 6.8)
                if label == "nominal":
                    folder = output / "threaded" / name
                    contact = flank_contact.check(folder, joint, installed["sha256"])
                    self.assertEqual(len(contact["measurements"]["stations"]), 6)
                    with self.assertRaisesRegex(ValueError, "changed contact assembly"):
                        flank_contact.check(folder, joint, "wrong")
                self.assertLess(
                    rating["window_width_n"],
                    min(r["window_width_n"] for r in rating["models"].values()),
                )
                installed["stations"][-1]["nut"][-1]["samples"] -= 1
                with self.assertRaisesRegex(ValueError, "thread engagement"):
                    strength.screen(joint, installed, 14, 700, clamp.Policy(), policy)
                installed["stations"][-1]["nut"][-1]["samples"] += 1
                joint["members"]["nut_5"]["bounds"][2] += 0.01
                with self.assertRaisesRegex(ValueError, "bearing stack"):
                    strength.screen(joint, installed, 14, 700, clamp.Policy(), policy)

    def test_individual_passes_cannot_replace_common_interval(self):
        row = {
            "minimum_target_per_bolt_n": 10,
            "maximum_target_per_bolt_n": 12,
            "status": "feasible",
        }
        cases = {
            f"{k}-{p}": row for k in ("nominal", "short") for p in ("base", "adverse")
        }
        self.assertEqual(
            strength_review.intersect(cases), {"paired": True, "width_n": 2}
        )
        cases["short-adverse"] = {
            **row,
            "minimum_target_per_bolt_n": 13,
            "maximum_target_per_bolt_n": 16,
        }
        self.assertEqual(
            strength_review.intersect(cases), {"paired": False, "width_n": -1}
        )
        del cases["short-base"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            strength_review.intersect(cases)

    def test_extended_grip_changes_actual_stack_and_tool_datums(self):
        spec = loads((EXAMPLES / "strength-drive.json").read_bytes())
        edit = loads((EXAMPLES / "strength-flange.json").read_bytes())
        dims = flange_joint.revise(spec["dimensions"], edit, 18, 50)
        pattern, stack, recipe = flange_joint.hardware(
            dims, edit, 18, 50, deep=True, extended=True
        )
        places, _ = fastener.layout(pattern, stack)
        plan = fastener.plan(pattern, stack)
        self.assertAlmostEqual(plan["grip_mm"], 23.1)
        self.assertAlmostEqual(places["bolt_0"][1][2], 11.3)
        self.assertAlmostEqual(places["nut_0"][1][2], -17.3)
        self.assertEqual(recipe["dimensions"]["plate_inner"], 15)
        self.assertEqual(stack.washer, 4.8)
        self.assertEqual(stack.nut, 5.5)
        for delta in (1, -1):
            with self.assertRaisesRegex(ValueError, "extended grip"):
                flange_joint.hardware(
                    dims, {**edit, "plate": 7 + delta}, 18, 50, deep=True, extended=True
                )
        with self.assertRaisesRegex(ValueError, "extended grip"):
            flange_joint.hardware(dims, edit, 18, 50, extended=True)

    def test_strip_planes_vs_sampled_material_arcs(self):
        # Independent integration around a pitch, not the closed form.
        record = strength.sections(PAIR, 0.04, POLICY)
        error = PAIR.profile_error() + 0.015
        n = 20000
        bolt = nut = 0
        for i in range(n):
            r = PAIR.radius((i + 0.5) / n)
            bolt += r - error >= record["bolt_shear_radius_mm"]
            nut += r + PAIR.relief + error <= record["nut_shear_radius_mm"]
        for count in (bolt, nut):
            self.assertAlmostEqual(count / n, record["material_fraction"], delta=2 / n)
        self.assertAlmostEqual(record["engagement_mm"], 2.46)
        self.assertAlmostEqual(record["areas_mm2"]["flank_pressure"], 7.68116, places=5)
        deep = strength.sections(DEEP, 0.04, POLICY)
        for mode, limit in record["ceilings_n"].items():
            self.assertAlmostEqual(deep["ceilings_n"][mode] / limit, 4.46 / 2.46)
        with self.assertRaises(ValueError):
            strength.sections(PAIR, 2.5, POLICY)

    def test_compatibility_and_force_equilibrium(self):
        spring = strength.springs(DEEP, 15.1, 8.39333884, 27.913, 47.713, 0.8, POLICY)
        result = model()
        bolt, member = spring["bolt_n_mm"], spring["members_n_mm"]
        self.assertAlmostEqual(
            result["added_bolt_load_n"] + result["member_unloading_n"], 175
        )
        self.assertAlmostEqual(
            result["added_bolt_load_n"] / bolt, result["member_unloading_n"] / member
        )
        self.assertAlmostEqual(
            spring["settlement_loss_n"] * (1 / bolt + 1 / member), 0.002
        )
        residual = (
            0.675 * result["minimum_target_per_bolt_n"]
            - spring["settlement_loss_n"]
            - result["member_unloading_n"]
        )
        self.assertAlmostEqual(residual * 0.15 * 6 * 23.795, 21000)
        self.assertAlmostEqual(
            result["maximum_target_per_bolt_n"] * 1.25 + 175, 300 * 8.39333884
        )

    def test_deep_nut_is_not_sufficient(self):
        self.assertEqual(model(PAIR)["weakest_section"], "flank_pressure")
        self.assertEqual(model(PAIR)["status"], "blocked")
        self.assertEqual(model(radius=22.496)["status"], "blocked")
        self.assertEqual(model()["status"], "feasible")
        self.assertAlmostEqual(model()["window_width_n"], 11.3, delta=0.1)
        self.assertLess(model()["settlement_budget_mm"], 0.0021)
        for p in (
            replace(POLICY, settlement_mm=0.003),
            replace(POLICY, peak_factor=1.875),
        ):
            self.assertEqual(model(policy=p)["status"], "blocked")
        for field, mode in (
            ("nut_shear_mpa", "nut_strip"),
            ("bolt_shear_mpa", "bolt_strip"),
        ):
            weak = model(policy=replace(POLICY, **{field: 40}))
            self.assertEqual(weak["weakest_section"], mode)
            self.assertEqual(weak["status"], "blocked")

    def test_no_credit_for_nonphysical_inputs(self):
        for field, bad in (
            ("peak_factor", 0.99),
            ("settlement_mm", -0.1),
            ("bolt_modulus_mpa", True),
            ("nut_shear_mpa", math.nan),
            ("member_modulus_mpa", math.inf),
            ("flank_pressure_mpa", 0),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                replace(POLICY, **{field: bad})
        with self.assertRaises(ValueError):
            strength.springs(DEEP, 10, 8, 28, 48, 0.8, POLICY)

    def test_deep_stack_is_explicit_and_preserves_projection(self):
        spec = loads((EXAMPLES / "strength-drive.json").read_bytes())
        edit = loads((EXAMPLES / "strength-flange.json").read_bytes())
        dims = flange_joint.revise(spec["dimensions"], edit, 18, 50)
        for deep, pair in ((False, PAIR), (True, DEEP)):
            pattern, stack, recipe = flange_joint.hardware(
                dims, edit, 18, 50, deep=deep
            )
            plan = fastener.plan(pattern, stack)
            self.assertAlmostEqual(plan["grip_mm"], 15.1)
            self.assertAlmostEqual(plan["selected"]["projection_mm"][1], 2.08)
            joint = {
                "hardware_recipe": recipe,
                "stations": [{"projection_mm": 1.7}] * 6,
            }
            self.assertEqual(clamp.pair_for(joint), pair)
            recipe["dimensions"]["nut"] = 4.2
            with self.assertRaisesRegex(ValueError, "unsupported hardware"):
                clamp.pair_for(joint)
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "invalid"
            for options in (
                {"deep": True},
                {"strength": vars(POLICY)},
                {"policy": vars(clamp.Policy()), "strength": {}},
            ):
                with self.assertRaises(ValueError):
                    flange_job.run(out, spec, edit, **options)
                self.assertFalse(out.exists())

    def test_reject_changed_source_before_rebuild(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("barrel/summary.json", "revise/summary.json", "stress.json"):
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "changed keeper"):
                next(strength_study.sources(root, root))

    def test_deep_helix_real_geometry(self):
        with TemporaryDirectory() as tmp:
            result = thread.run(Path(tmp) / "master", DEEP)
            self.assertAlmostEqual(result["engaged_turns"], 5.2 / 0.7)
            self.assertGreater(result["surface_samples"], 190000)
            self.assertGreater(result["radial_interlock_mm"], 0.2)
